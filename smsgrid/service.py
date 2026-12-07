"""Ingest pipeline, seed loader, CSV export and encrypted backup/restore.

Ingest is the one path that must never fail: every extraction step is wrapped so
a weird SMS degrades to "classified, nothing extracted" instead of a 500.

Backup format
-------------
No third-party crypto is available (stdlib only — see build/CONTRACT.md §2), and
hand-rolling AES would be worse than not having it.  What we do instead is a
standard encrypt-then-MAC construction built from primitives in ``hashlib``:

    master  = scrypt(password, salt, n=2**14, r=8, p=1, dklen=64)
    enc_key = master[:32]        mac_key = master[32:]
    keystream = HMAC-SHA256(enc_key, nonce || counter) blocks
    ciphertext = payload XOR keystream
    tag = HMAC-SHA256(mac_key, magic || header || ciphertext)

That is an HMAC-SHA256 stream cipher (a PRF in counter mode) with a 32-byte
authentication tag — the same *shape* as AES-GCM, different primitive.  Wrong
password → tag mismatch → 400, never a partial import.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any

from . import config, db, extract as extract_mod, rules, store

log = logging.getLogger("smsgrid.service")

MAGIC = b"SMSGRID-BACKUP\x00v1\n"
KDF_N = 2**14
KDF_R = 8
KDF_P = 1
TAG_LEN = 32
BACKUP_FILENAME = "smsgrid-backup.smsbackup"


# --------------------------------------------------------------------------
# ingest
# --------------------------------------------------------------------------


DEDUPE_WINDOW_MS = 24 * 60 * 60 * 1000


def make_external_id(sender: str, body: str, received_at: int) -> str:
    """Content-address a message so a replay is recognised however late it lands.

    The timestamp is deliberately bucketed to the day rather than hashed raw.
    Callers that omit ``received_at`` get "now", so hashing the exact value
    meant an ingest that was retried a millisecond later produced a different id
    and the duplicate was stored twice. Day resolution keeps replays and
    re-syncs idempotent while still letting the same text legitimately arrive
    twice on different days (a recurring OTP, a weekly bill).
    """
    bucket = int(received_at) // DEDUPE_WINDOW_MS
    digest = hashlib.sha256(f"{sender}\x00{body}\x00{bucket}".encode("utf-8")).hexdigest()
    return digest[:40]


def ingest(
    con: sqlite3.Connection,
    *,
    sender: str,
    body: str,
    received_at: int | None = None,
    sim: str | None = None,
    direction: str = "in",
    external_id: str | None = None,
    thread_name: str | None = None,
    raw_meta: dict | None = None,
    user_rules: list[dict] | None = None,
) -> dict:
    """Insert one message, classify it, extract entities, write the children.

    Returns ``{message, thread, classification, extracted, duplicate}``.
    """
    sender = (sender or "").strip()
    body = (body or "").strip()
    if not sender:
        raise ValueError("sender is required")
    if not body:
        raise ValueError("body is required")
    if direction not in ("in", "out"):
        raise ValueError("direction must be 'in' or 'out'")

    received_at = int(received_at or db.now_ms())
    external_id = external_id or make_external_id(sender, body, received_at)

    existing = con.execute("SELECT * FROM messages WHERE external_id = ?", (external_id,)).fetchone()
    if existing:
        found = store.get_message(con, existing["id"])
        message, thread = found if found else (None, None)
        classification = {
            "category": existing["category"],
            "confidence": existing["confidence"],
            "scores": {},
            "evidence": [],
            "reason": "duplicate external_id",
        }
        return {
            "message": message,
            "thread": thread,
            "classification": classification,
            "extracted": extract_mod.empty(),
            "duplicate": True,
        }

    if user_rules is None:
        user_rules = store.user_rules_for_classifier(con)

    try:
        classification = rules.classify(sender, body, user_rules)
    except Exception:  # pragma: no cover - classify is already total
        log.exception("classification failed for %s", sender)
        classification = {
            "category": "personal",
            "confidence": 0.35,
            "scores": {},
            "evidence": [],
            "reason": "classifier error, defaulted to personal",
        }

    try:
        extracted = extract_mod.extract(body, classification["category"])
    except Exception:  # pragma: no cover - extract() is guarded internally
        log.exception("extraction failed for %s", sender)
        extracted = extract_mod.empty()

    category = classification["category"]
    thread = store.find_or_create_thread(con, sender, thread_name, category, received_at)

    cur = con.execute(
        """
        INSERT INTO messages(external_id, thread_id, sender, body, received_at, direction, sim,
                             category, confidence, raw_meta, created_at, read)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
        """,
        (
            external_id,
            thread["id"],
            sender,
            body,
            received_at,
            direction,
            sim,
            category,
            float(classification.get("confidence") or 0.0),
            json.dumps(raw_meta) if raw_meta else None,
            db.now_ms(),
        ),
    )
    message_id = int(cur.lastrowid)

    _write_children(con, message_id, body, extracted, received_at)
    con.commit()

    found = store.get_message(con, message_id)
    message, full_thread = found if found else (None, None)
    return {
        "message": message,
        "thread": full_thread,
        "classification": classification,
        "extracted": extracted,
        "duplicate": False,
    }


def _write_children(
    con: sqlite3.Connection, message_id: int, body: str, extracted: dict, received_at: int
) -> None:
    """Persist codes / transaction / reminder / delivery.  Each in its own guard."""
    now_ms = db.now_ms()

    for code in extracted.get("codes") or []:
        try:
            con.execute(
                "INSERT INTO codes(message_id, code, purpose, expires_at, used) VALUES (?, ?, ?, ?, 0)",
                (message_id, code["code"], code.get("purpose") or "other", code.get("expires_at")),
            )
        except (sqlite3.Error, KeyError) as exc:
            log.warning("code insert failed for message %s: %s", message_id, exc)

    txn = extracted.get("transaction")
    if txn and txn.get("amount"):
        try:
            con.execute(
                """
                INSERT INTO transactions(message_id, direction, amount, currency, account, merchant,
                                         category, balance, occurred_at, raw)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    message_id,
                    txn.get("direction") or "debit",
                    float(txn["amount"]),
                    txn.get("currency") or "INR",
                    txn.get("account"),
                    txn.get("merchant"),
                    txn.get("category") or "other",
                    txn.get("balance"),
                    int(txn.get("occurred_at") or received_at),
                    txn.get("raw") or body[:500],
                ),
            )
        except (sqlite3.Error, TypeError, ValueError) as exc:
            log.warning("transaction insert failed for message %s: %s", message_id, exc)

    reminder = extracted.get("reminder")
    if reminder and reminder.get("due_at"):
        try:
            con.execute(
                """
                INSERT INTO reminders(message_id, kind, title, due_at, amount, status, notes, created_at)
                VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)
                """,
                (
                    message_id,
                    reminder.get("kind") or "custom",
                    (reminder.get("title") or "Reminder")[:160],
                    int(reminder["due_at"]),
                    reminder.get("amount"),
                    reminder.get("notes"),
                    now_ms,
                ),
            )
        except (sqlite3.Error, TypeError, ValueError) as exc:
            log.warning("reminder insert failed for message %s: %s", message_id, exc)

    delivery = extracted.get("delivery")
    if delivery:
        try:
            con.execute(
                """
                INSERT INTO deliveries(message_id, courier, tracking_id, status, eta, merchant)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    message_id,
                    delivery.get("courier"),
                    delivery.get("tracking_id"),
                    delivery.get("status"),
                    delivery.get("eta"),
                    delivery.get("merchant"),
                ),
            )
        except sqlite3.Error as exc:
            log.warning("delivery insert failed for message %s: %s", message_id, exc)


def ingest_many(con: sqlite3.Connection, items: list[dict]) -> dict:
    """Bulk ingest.  One bad row is reported, never fatal."""
    inserted = 0
    duplicates = 0
    results: list[dict] = []
    errors: list[dict] = []
    for index, item in enumerate(items):
        try:
            result = ingest(
                con,
                sender=item.get("sender", ""),
                body=item.get("body", ""),
                received_at=store.iso_to_ms(item.get("received_at")) if isinstance(item.get("received_at"), str) else item.get("received_at"),
                sim=item.get("sim"),
                direction=item.get("direction") or "in",
                external_id=item.get("external_id"),
                thread_name=item.get("thread_name"),
            )
        except ValueError as exc:
            errors.append({"index": index, "error": str(exc)})
            continue
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("bulk ingest failed at index %s", index)
            errors.append({"index": index, "error": str(exc)})
            continue
        if result["duplicate"]:
            duplicates += 1
        else:
            inserted += 1
        results.append(result)
    return {"inserted": inserted, "duplicates": duplicates, "items": results, "errors": errors}


# --------------------------------------------------------------------------
# seed
# --------------------------------------------------------------------------


def load_seed(con: sqlite3.Connection, *, force: bool = False, path: str | Path | None = None) -> dict:
    """Load data/seed.json.  Idempotent: re-running changes nothing."""
    target = Path(path) if path else config.seed_file()
    payload = json.loads(target.read_text(encoding="utf-8"))
    messages = payload.get("messages") if isinstance(payload, dict) else payload
    if not isinstance(messages, list):
        raise ValueError("seed.json must be a list or {\"messages\": [...]}")

    if force:
        db.reset_all(con)

    already = con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    if already and not force:
        return {"seeded": 0, "messages": int(already), "skipped": True}

    user_rules = store.user_rules_for_classifier(con)
    inserted = 0
    for item in messages:
        try:
            result = ingest(
                con,
                sender=item["sender"],
                body=item["body"],
                received_at=store.iso_to_ms(item.get("received_at")),
                sim=item.get("sim") or "SIM 1",
                direction=item.get("direction") or "in",
                external_id=item.get("external_id"),
                thread_name=item.get("thread_name"),
                user_rules=user_rules,
            )
            if not result["duplicate"]:
                inserted += 1
        except Exception:  # pragma: no cover - a bad seed row must not abort the load
            log.exception("seed row failed: %r", item)

    total = int(con.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
    return {"seeded": inserted, "messages": total}


# --------------------------------------------------------------------------
# CSV
# --------------------------------------------------------------------------


def csv_text(con: sqlite3.Connection) -> str:
    import csv
    import io

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["id", "sender", "received_at", "direction", "category", "confidence", "starred", "read", "body"]
    )
    for row in store.export_rows(con):
        writer.writerow(row)
    return buffer.getvalue()


# --------------------------------------------------------------------------
# backup / restore
# --------------------------------------------------------------------------


def _derive_keys(password: str, salt: bytes) -> tuple[bytes, bytes]:
    if not password:
        raise ValueError("password is required")
    master = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=KDF_N, r=KDF_R, p=KDF_P, dklen=64, maxmem=64 * 1024 * 1024
    )
    return master[:32], master[32:]


def _keystream_xor(key: bytes, nonce: bytes, data: bytes) -> bytes:
    out = bytearray(len(data))
    counter = 0
    for offset in range(0, len(data), 32):
        block = hmac.new(key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        chunk = data[offset : offset + 32]
        for i, byte in enumerate(chunk):
            out[offset + i] = byte ^ block[i]
        counter += 1
    return bytes(out)


def _snapshot(con: sqlite3.Connection) -> dict:
    """Everything needed to rebuild the inbox on another machine."""
    tables = (
        "threads",
        "messages",
        "codes",
        "transactions",
        "reminders",
        "deliveries",
        "user_rules",
        "settings",
    )
    data: dict[str, list[dict]] = {}
    for table in tables:
        rows = con.execute(f"SELECT * FROM {table}").fetchall()
        data[table] = [dict(r) for r in rows]
    return {
        "format": "smsgrid-backup",
        "version": 1,
        "version_app": config.VERSION,
        "created_at": db.now_ms(),
        "tables": data,
    }


def export_backup(con: sqlite3.Connection, password: str) -> dict:
    """Encrypt a snapshot; returns metadata + the ciphertext for the download route."""
    if not password:
        raise ValueError("password is required")
    payload = json.dumps(_snapshot(con), separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    enc_key, mac_key = _derive_keys(password, salt)
    ciphertext = _keystream_xor(enc_key, nonce, payload)
    header = {
        "format": "smsgrid-backup",
        "version": 1,
        "kdf": {"name": "scrypt", "n": KDF_N, "r": KDF_R, "p": KDF_P, "salt": _b64(salt)},
        "cipher": {"name": "hmac-sha256-ctr", "nonce": _b64(nonce), "tag_len": TAG_LEN},
        "bytes": len(ciphertext),
        "created_at": db.now_ms(),
    }
    header_bytes = json.dumps(header, separators=(",", ":")).encode("utf-8")
    tag = hmac.new(mac_key, MAGIC + header_bytes + ciphertext, hashlib.sha256).digest()

    body = MAGIC + len(header_bytes).to_bytes(4, "big") + header_bytes + tag + ciphertext
    filename = BACKUP_FILENAME
    path = Path(os.environ.get("SMSGRID_BACKUP_DIR", str(Path.home() / ".local/share/smsgrid")))
    try:
        path.mkdir(parents=True, exist_ok=True)
        (path / filename).write_bytes(body)
    except OSError as exc:  # pragma: no cover - read-only host
        log.warning("could not cache the export on disk: %s", exc)

    _set_backup_cache(con, body)
    return {
        "file": filename,
        "bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
        "download_url": "/api/backup/download",
        "created_at": header["created_at"],
    }


def _b64(value: bytes) -> str:
    return base64.b64encode(value).decode("ascii")


def _set_backup_cache(con: sqlite3.Connection, blob: bytes) -> None:
    """Stash the last export so /api/backup/download can serve it in-process."""
    con.execute(
        "INSERT INTO settings(key, value) VALUES ('_last_backup', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (base64.b64encode(blob).decode("ascii"),),
    )
    con.commit()


def last_backup(con: sqlite3.Connection) -> bytes | None:
    row = con.execute("SELECT value FROM settings WHERE key = '_last_backup'").fetchone()
    if not row:
        return None
    try:
        return base64.b64decode(row["value"])
    except (ValueError, TypeError):
        return None


def decrypt_backup(blob: bytes, password: str) -> dict:
    """Verify + decrypt a backup, or raise ValueError with a usable message."""
    if not blob.startswith(MAGIC):
        raise ValueError("not a SMSGrid backup file")
    offset = len(MAGIC)
    header_len = int.from_bytes(blob[offset : offset + 4], "big")
    offset += 4
    header_bytes = blob[offset : offset + header_len]
    offset += header_len
    tag = blob[offset : offset + TAG_LEN]
    ciphertext = blob[offset + TAG_LEN :]
    try:
        header = json.loads(header_bytes)
    except ValueError as exc:
        raise ValueError("corrupt backup header") from exc

    try:
        salt = base64.b64decode(header["kdf"]["salt"])
        nonce = base64.b64decode(header["cipher"]["nonce"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("corrupt backup metadata") from exc

    enc_key, mac_key = _derive_keys(password, salt)
    expected = hmac.new(mac_key, MAGIC + header_bytes + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("wrong password or corrupted backup")
    payload = _keystream_xor(enc_key, nonce, ciphertext)
    try:
        return json.loads(payload)
    except ValueError as exc:
        raise ValueError("backup contents are not readable JSON") from exc


def import_backup(
    con: sqlite3.Connection,
    *,
    password: str,
    path: str | Path | None = None,
    content_b64: str | None = None,
    replace: bool = True,
) -> dict:
    """Restore a backup: verify first, then write in one transaction."""
    if content_b64:
        try:
            blob = base64.b64decode(content_b64)
        except (ValueError, TypeError) as exc:
            raise ValueError("content_b64 is not valid base64") from exc
    elif path:
        candidate = Path(path).expanduser()
        if not candidate.exists():
            raise FileNotFoundError(str(candidate))
        blob = candidate.read_bytes()
    else:
        blob = last_backup(con)
        if blob is None:
            raise ValueError("no backup to import — pass path or content_b64")

    snapshot = decrypt_backup(blob, password)
    tables = snapshot.get("tables") or {}
    if not isinstance(tables, dict) or "messages" not in tables:
        raise ValueError("backup has no messages table")

    if replace:
        db.reset_all(con)

    imported: dict[str, int] = {}
    order = ("threads", "messages", "codes", "transactions", "reminders", "deliveries", "user_rules", "settings")
    for table in order:
        rows = tables.get(table) or []
        if not rows:
            imported[table] = 0
            continue
        if table == "settings":
            for row in rows:
                key = row.get("key")
                if not key or key == "_last_backup":
                    continue
                con.execute(
                    "INSERT INTO settings(key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, row.get("value")),
                )
            imported[table] = len(rows)
            continue
        columns = list(rows[0].keys())
        placeholders = ", ".join("?" for _ in columns)
        sql = (
            f"INSERT OR REPLACE INTO {table}({', '.join(columns)}) VALUES ({placeholders})"
        )
        count = 0
        for row in rows:
            try:
                con.execute(sql, [row.get(c) for c in columns])
                count += 1
            except sqlite3.Error as exc:
                log.warning("import row skipped in %s: %s", table, exc)
        imported[table] = count

    # Rebuild the FTS index for the restored rows (triggers fired on insert, but a
    # restore into a pre-existing DB may have older rows missing).
    if db.has_fts(con):
        try:
            con.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")
        except sqlite3.OperationalError as exc:  # pragma: no cover
            log.warning("FTS rebuild skipped: %s", exc)
    con.commit()
    return {"imported": imported}


# --------------------------------------------------------------------------
# demo / dev helpers
# --------------------------------------------------------------------------


def auto_clean(con: sqlite3.Connection, days: int) -> int:
    """Archive promotions older than N days (settings.auto_clean_days)."""
    if not days or days <= 0:
        return 0
    cutoff = db.now_ms() - int(days) * 86_400_000
    cur = con.execute(
        "UPDATE messages SET archived = 1 WHERE category = 'promotion' "
        "AND received_at < ? AND archived = 0 AND deleted = 0",
        (cutoff,),
    )
    con.commit()
    return int(cur.rowcount or 0)


def uptime_probe(con: sqlite3.Connection) -> dict:
    started = time.time()
    con.execute("SELECT 1").fetchone()
    return {"db_ok": True, "roundtrip_ms": round((time.time() - started) * 1000, 2)}


__all__: list[Any] = [
    "ingest",
    "ingest_many",
    "load_seed",
    "csv_text",
    "export_backup",
    "import_backup",
    "decrypt_backup",
    "last_backup",
    "make_external_id",
]
