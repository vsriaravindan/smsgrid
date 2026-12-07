"""Queries, aggregations and row→JSON serialisation for the API.

Everything the FastAPI layer needs to read lives here so routes stay thin and
the shapes stay in one place (the contract in build/CONTRACT.md §6).

Rules of the road:
* every list query filters ``messages.deleted = 0`` unless explicitly told not to
* floats are rounded to 2dp at the boundary, never in the DB
* ``?`` placeholders only — no f-strings with user data anywhere in this file
"""

from __future__ import annotations

import logging
import re
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

from . import config, db


log = logging.getLogger("smsgrid.store")


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------


def _r(value: Any, nd: int = 2) -> Any:
    if value is None:
        return None
    try:
        return round(float(value), nd)
    except (TypeError, ValueError):
        return value


def ms_to_iso(ms: int | None) -> str | None:
    if not ms:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()


def iso_to_ms(value: Any) -> int | None:
    """Accept ISO-8601 strings, epoch seconds, epoch ms, or None."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return int(number * 1000) if number < 1e11 else int(number)
    text = str(value).strip()
    if text.isdigit():
        number = int(text)
        return number if number > 1e11 else number * 1000
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * 1000)


def day_key(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


# --------------------------------------------------------------------------
# serialisers
# --------------------------------------------------------------------------


def message_row(con: sqlite3.Connection, row: sqlite3.Row | dict) -> dict:
    keys = row.keys() if hasattr(row, "keys") else row
    has_code = row["has_code"] if "has_code" in keys else None
    amount = row["amount"] if "amount" in keys else None
    thread_name = row["thread_name"] if "thread_name" in keys else None
    msg_id = row["id"]
    if has_code is None:
        has_code = _has_code(con, msg_id)
    if amount is None:
        amount = _message_amount(con, msg_id)
    if thread_name is None:
        thread_name = _thread_name(con, row["thread_id"])
    return {
        "id": msg_id,
        "thread_id": row["thread_id"],
        "sender": row["sender"],
        "thread_name": thread_name,
        "body": row["body"],
        "received_at": row["received_at"],
        "direction": row["direction"],
        "sim": row["sim"],
        "category": row["category"],
        "confidence": _r(row["confidence"], 3),
        "starred": bool(row["starred"]),
        "read": bool(row["read"]),
        "archived": bool(row["archived"]),
        "blocked": bool(row["blocked"]),
        "has_code": bool(has_code),
        "amount": _r(amount),
    }


def thread_summary_row(row: sqlite3.Row | dict) -> dict:
    keys = row.keys() if hasattr(row, "keys") else row
    last_message = None
    if "last_body" in keys and row["last_body"] is not None:
        last_message = {
            "body": row["last_body"],
            "received_at": row["last_at"],
            "category": row["last_category"],
        }
    return {
        "id": row["id"],
        "address": row["address"],
        "name": row["name"] or row["address"],
        "category": row["category"],
        "last_at": row["last_at"],
        "unread_count": int(row["unread_count"] or 0) if "unread_count" in keys else 0,
        "message_count": int(row["message_count"] or 0) if "message_count" in keys else 0,
        "muted": bool(row["muted"]),
        "archived": bool(row["archived"]),
        "last_message": last_message,
    }


def thread_row(con: sqlite3.Connection, row: sqlite3.Row) -> dict:
    counts = con.execute(
        "SELECT COUNT(*) AS n, SUM(CASE WHEN read = 0 AND direction = 'in' THEN 1 ELSE 0 END) AS unread "
        "FROM messages WHERE thread_id = ? AND deleted = 0",
        (row["id"],),
    ).fetchone()
    last = con.execute(
        "SELECT body, received_at, category FROM messages WHERE thread_id = ? AND deleted = 0 "
        "ORDER BY received_at DESC LIMIT 1",
        (row["id"],),
    ).fetchone()
    return {
        "id": row["id"],
        "address": row["address"],
        "name": row["name"] or row["address"],
        "category": row["category"],
        "last_at": row["last_at"],
        "unread_count": int(counts["unread"] or 0),
        "message_count": int(counts["n"] or 0),
        "muted": bool(row["muted"]),
        "archived": bool(row["archived"]),
        "last_message": (
            {"body": last["body"], "received_at": last["received_at"], "category": last["category"]}
            if last
            else None
        ),
    }


def code_row(row: sqlite3.Row, now_ms: int | None = None) -> dict:
    now_ms = now_ms if now_ms is not None else db.now_ms()
    expires = row["expires_at"]
    return {
        "id": row["id"],
        "code": row["code"],
        "purpose": row["purpose"],
        "expires_at": expires,
        "used": bool(row["used"]),
        "message_id": row["message_id"],
        "thread_id": row["thread_id"],
        "sender": row["sender"],
        "snippet": (row["body"] or "")[:140],
        "active": bool(not row["used"] and (expires is None or expires > now_ms)),
    }


def txn_row(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "direction": row["direction"],
        "amount": _r(row["amount"]),
        "currency": row["currency"],
        "account": row["account"],
        "merchant": row["merchant"],
        "category": row["category"],
        "balance": _r(row["balance"]),
        "occurred_at": row["occurred_at"],
        "message_id": row["message_id"],
    }


def reminder_row(row: sqlite3.Row) -> dict:
    keys = row.keys()
    return {
        "id": row["id"],
        "kind": row["kind"],
        "title": row["title"],
        "due_at": row["due_at"],
        "amount": _r(row["amount"]),
        "status": row["status"],
        "notes": row["notes"],
        "message_id": row["message_id"],
        "sender": row["sender"] if "sender" in keys else None,
    }


def delivery_row(row: sqlite3.Row) -> dict:
    keys = row.keys()
    return {
        "id": row["id"],
        "courier": row["courier"],
        "tracking_id": row["tracking_id"],
        "status": row["status"],
        "eta": row["eta"],
        "merchant": row["merchant"],
        "message_id": row["message_id"],
        "snippet": row["body"][:140] if "body" in keys and row["body"] else None,
        "received_at": row["received_at"] if "received_at" in keys else None,
        "sender": row["sender"] if "sender" in keys else None,
    }


# --------------------------------------------------------------------------
# per-message lookups (used by the serialisers)
# --------------------------------------------------------------------------

_has_code_cache: dict[int, bool] = {}


def _has_code(con: sqlite3.Connection, message_id: int) -> bool:
    row = con.execute(
        "SELECT 1 FROM codes WHERE message_id = ? AND used = 0 LIMIT 1", (message_id,)
    ).fetchone()
    return row is not None


def _message_amount(con: sqlite3.Connection, message_id: int) -> float | None:
    row = con.execute(
        "SELECT amount FROM transactions WHERE message_id = ? ORDER BY id LIMIT 1", (message_id,)
    ).fetchone()
    return row["amount"] if row else None


def _thread_name(con: sqlite3.Connection, thread_id: int) -> str | None:
    row = con.execute("SELECT name, address FROM threads WHERE id = ?", (thread_id,)).fetchone()
    if not row:
        return None
    return row["name"] or row["address"]


# --------------------------------------------------------------------------
# messages
# --------------------------------------------------------------------------

MESSAGE_SELECT = """
SELECT m.*, t.name AS thread_name,
       (SELECT 1 FROM codes c WHERE c.message_id = m.id AND c.used = 0 LIMIT 1) AS has_code,
       (SELECT amount FROM transactions x WHERE x.message_id = m.id ORDER BY x.id LIMIT 1) AS amount
  FROM messages m
  LEFT JOIN threads t ON t.id = m.thread_id
"""


def _message_filters(
    category: str | None = None,
    sender: str | None = None,
    q: str | None = None,
    starred: bool | None = None,
    unread: bool | None = None,
    thread_id: int | None = None,
    include_deleted: bool = False,
) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if not include_deleted:
        clauses.append("m.deleted = 0")
    if category and category not in ("all", "any", "*"):
        clauses.append("m.category = ?")
        params.append(category)
    if sender:
        clauses.append("m.sender = ?")
        params.append(sender)
    if starred:
        clauses.append("m.starred = 1")
    if unread:
        clauses.append("m.read = 0")
    if thread_id is not None:
        clauses.append("m.thread_id = ?")
        params.append(thread_id)
    if q:
        clauses.append("(m.body LIKE ? OR m.sender LIKE ?)")
        like = f"%{q}%"
        params.extend([like, like])
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return where, params


def list_messages(
    con: sqlite3.Connection,
    *,
    category: str | None = None,
    sender: str | None = None,
    q: str | None = None,
    starred: bool | None = None,
    unread: bool | None = None,
    thread_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
    include_deleted: bool = False,
) -> tuple[list[dict], int]:
    where, params = _message_filters(category, sender, q, starred, unread, thread_id, include_deleted)
    total = con.execute(f"SELECT COUNT(*) FROM messages m{where}", params).fetchone()[0]
    rows = con.execute(
        f"{MESSAGE_SELECT}{where} ORDER BY m.received_at DESC, m.id DESC LIMIT ? OFFSET ?",
        [*params, limit, offset],
    ).fetchall()
    return [message_row(con, row) for row in rows], int(total)


def get_message(con: sqlite3.Connection, message_id: int) -> tuple[dict, dict] | None:
    row = con.execute(f"{MESSAGE_SELECT} WHERE m.id = ?", (message_id,)).fetchone()
    if not row:
        return None
    message = message_row(con, row)
    thread = con.execute("SELECT * FROM threads WHERE id = ?", (row["thread_id"],)).fetchone()
    return message, thread_row(con, thread) if thread else None  # type: ignore[return-value]


def update_message(con: sqlite3.Connection, message_id: int, patch: dict) -> dict | None:
    row = con.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
    if not row:
        return None

    sets: list[str] = []
    params: list[Any] = []
    for field in ("category", "starred", "read", "archived", "blocked", "deleted"):
        if field in patch and patch[field] is not None:
            value = patch[field]
            if field == "category":
                if value not in config.CATEGORIES:
                    raise ValueError(f"unknown category {value!r}")
                sets.append("category = ?")
                params.append(value)
            else:
                sets.append(f"{field} = ?")
                params.append(1 if value else 0)

    if not sets:
        found = get_message(con, message_id)
        return found[0] if found else None

    params.append(message_id)
    con.execute(f"UPDATE messages SET {', '.join(sets)} WHERE id = ?", params)

    # A category move on the message also re-files the conversation when the
    # message is the newest in that thread (the UI moves by thread too).
    if "category" in patch and patch["category"] in config.CATEGORIES:
        con.execute(
            "UPDATE threads SET category = ? WHERE id = ?",
            (patch["category"], row["thread_id"]),
        )
    if "blocked" in patch and patch["blocked"]:
        con.execute(
            "INSERT OR IGNORE INTO settings(key, value) VALUES ('blocklist', '[]')"
        )
        import json

        current = json.loads(
            con.execute("SELECT value FROM settings WHERE key = 'blocklist'").fetchone()[0]
        )
        if row["sender"] not in current:
            current.append(row["sender"])
            con.execute(
                "UPDATE settings SET value = ? WHERE key = 'blocklist'",
                (json.dumps(current),),
            )
    con.commit()
    found = get_message(con, message_id)
    return found[0] if found else None


def delete_message(con: sqlite3.Connection, message_id: int) -> bool:
    """Hard delete (triggers drop codes/txns/reminders/deliveries + FTS)."""
    cur = con.execute("DELETE FROM messages WHERE id = ?", (message_id,))
    con.execute(
        "DELETE FROM threads WHERE id NOT IN (SELECT DISTINCT thread_id FROM messages)"
    )
    con.commit()
    return cur.rowcount > 0


# --------------------------------------------------------------------------
# threads
# --------------------------------------------------------------------------


def list_threads(
    con: sqlite3.Connection,
    *,
    category: str | None = None,
    limit: int = 100,
    offset: int = 0,
    include_archived: bool = True,
) -> list[dict]:
    clauses = ["(SELECT COUNT(*) FROM messages m WHERE m.thread_id = t.id AND m.deleted = 0) > 0"]
    params: list[Any] = []
    if category and category not in ("all", "any", "*"):
        clauses.append("t.category = ?")
        params.append(category)
    if not include_archived:
        clauses.append("t.archived = 0")
    where = " WHERE " + " AND ".join(clauses)
    sql = f"""
        SELECT t.*,
               (SELECT COUNT(*) FROM messages m WHERE m.thread_id = t.id AND m.deleted = 0) AS message_count,
               (SELECT COUNT(*) FROM messages m WHERE m.thread_id = t.id AND m.deleted = 0
                    AND m.read = 0 AND m.direction = 'in') AS unread_count,
               lb.body AS last_body, lb.category AS last_category
          FROM threads t
          LEFT JOIN (
                SELECT thread_id, body, category, MAX(received_at) AS max_at
                  FROM messages WHERE deleted = 0 GROUP BY thread_id
          ) lb ON lb.thread_id = t.id
         {where}
         ORDER BY t.last_at DESC, t.id DESC
         LIMIT ? OFFSET ?
    """
    rows = con.execute(sql, [*params, limit, offset]).fetchall()
    return [thread_summary_row(row) for row in rows]


def get_thread(con: sqlite3.Connection, thread_id: int) -> dict | None:
    row = con.execute("SELECT * FROM threads WHERE id = ?", (thread_id,)).fetchone()
    if not row:
        return None
    thread = thread_row(con, row)
    messages = con.execute(
        f"{MESSAGE_SELECT} WHERE m.thread_id = ? AND m.deleted = 0 ORDER BY m.received_at ASC, m.id ASC",
        (thread_id,),
    ).fetchall()
    thread["messages"] = [message_row(con, m) for m in messages]
    return thread


def update_thread(con: sqlite3.Connection, thread_id: int, patch: dict) -> dict | None:
    row = con.execute("SELECT * FROM threads WHERE id = ?", (thread_id,)).fetchone()
    if not row:
        return None
    sets: list[str] = []
    params: list[Any] = []
    rule_created = None

    if patch.get("name") is not None:
        sets.append("name = ?")
        params.append(str(patch["name"])[:120])
    if patch.get("category") is not None:
        category = patch["category"]
        if category not in config.CATEGORIES:
            raise ValueError(f"unknown category {category!r}")
        sets.append("category = ?")
        params.append(category)
        # Move the thread's messages so filtering stays coherent.
        con.execute("UPDATE messages SET category = ? WHERE thread_id = ?", (category, thread_id))
        if patch.get("create_rule"):
            # Teaching the ruleset: map this sender to the chosen category.
            pattern = "^" + re.escape(row["address"]) + "$"
            existing = con.execute(
                "SELECT id FROM user_rules WHERE kind = 'sender' AND pattern = ? AND category = ?",
                (pattern, category),
            ).fetchone()
            if not existing:
                cur = con.execute(
                    "INSERT INTO user_rules(kind, pattern, category, weight, created_at) "
                    "VALUES ('sender', ?, ?, 9.0, ?)",
                    (pattern, category, db.now_ms()),
                )
                rule_created = {
                    "id": cur.lastrowid,
                    "kind": "sender",
                    "pattern": pattern,
                    "category": category,
                    "weight": 9.0,
                }
    for field in ("muted", "archived"):
        if patch.get(field) is not None:
            sets.append(f"{field} = ?")
            params.append(1 if patch[field] else 0)

    if sets:
        params.append(thread_id)
        con.execute(f"UPDATE threads SET {', '.join(sets)} WHERE id = ?", params)
        con.commit()
    updated = get_thread(con, thread_id)
    if updated is not None:
        updated["rule_created"] = rule_created
    return updated


def find_or_create_thread(
    con: sqlite3.Connection, address: str, name: str | None, category: str, at_ms: int
) -> sqlite3.Row:
    row = con.execute("SELECT * FROM threads WHERE address = ?", (address,)).fetchone()
    if row:
        con.execute(
            "UPDATE threads SET last_at = MAX(COALESCE(last_at, 0), ?) WHERE id = ?",
            (at_ms, row["id"]),
        )
        return con.execute("SELECT * FROM threads WHERE id = ?", (row["id"],)).fetchone()
    con.execute(
        "INSERT INTO threads(address, name, last_at, category, created_at) VALUES (?, ?, ?, ?, ?)",
        (address, name, at_ms, category, db.now_ms()),
    )
    return con.execute("SELECT * FROM threads WHERE address = ?", (address,)).fetchone()


# --------------------------------------------------------------------------
# codes
# --------------------------------------------------------------------------


def list_codes(
    con: sqlite3.Connection, *, active: bool = True, limit: int = 100, purpose: str | None = None
) -> list[dict]:
    now_ms = db.now_ms()
    clauses = ["m.deleted = 0"]
    params: list[Any] = []
    if active:
        clauses.append("c.used = 0")
        clauses.append("(c.expires_at IS NULL OR c.expires_at > ?)")
        params.append(now_ms)
    if purpose:
        clauses.append("c.purpose = ?")
        params.append(purpose)
    where = " WHERE " + " AND ".join(clauses)
    rows = con.execute(
        f"""
        SELECT c.*, m.sender, m.body, m.thread_id
          FROM codes c JOIN messages m ON m.id = c.message_id
          {where}
         ORDER BY c.used ASC, COALESCE(c.expires_at, 0) DESC, c.id DESC LIMIT ?
        """,
        [*params, limit],
    ).fetchall()
    return [code_row(row, now_ms) for row in rows]


def mark_code_used(con: sqlite3.Connection, code_id: int) -> bool:
    cur = con.execute("UPDATE codes SET used = 1 WHERE id = ?", (code_id,))
    con.commit()
    return cur.rowcount > 0


# --------------------------------------------------------------------------
# ledger / transactions
# --------------------------------------------------------------------------


def ledger(
    con: sqlite3.Connection,
    *,
    from_ms: int | None = None,
    to_ms: int | None = None,
    account: str | None = None,
    limit: int = 200,
) -> dict:
    clauses = ["m.deleted = 0"]
    params: list[Any] = []
    if from_ms is not None:
        clauses.append("x.occurred_at >= ?")
        params.append(from_ms)
    if to_ms is not None:
        clauses.append("x.occurred_at <= ?")
        params.append(to_ms)
    if account:
        clauses.append("x.account = ?")
        params.append(account)
    where = " WHERE " + " AND ".join(clauses)

    summary = con.execute(
        f"""
        SELECT
          COALESCE(SUM(CASE WHEN x.direction = 'debit'  THEN x.amount END), 0) AS debit,
          COALESCE(SUM(CASE WHEN x.direction = 'credit' THEN x.amount END), 0) AS credit,
          COUNT(*) AS count
          FROM transactions x JOIN messages m ON m.id = x.message_id {where}
        """,
        params,
    ).fetchone()

    # Both rollups are labelled "by spend" in the UI, so they must count debits
    # only. Summing credits in made an incoming ₹50k salary look like the user
    # had spent it at that merchant, and the rollup total exceeded the "Spent"
    # KPI. Credits per merchant are reported separately instead of being mixed.
    by_merchant = con.execute(
        f"""
        SELECT COALESCE(x.merchant, 'Unknown') AS name,
               COALESCE(SUM(CASE WHEN x.direction = 'debit' THEN x.amount END), 0) AS amount,
               COALESCE(SUM(CASE WHEN x.direction = 'credit' THEN x.amount END), 0) AS credit,
               SUM(CASE WHEN x.direction = 'debit' THEN 1 ELSE 0 END) AS count,
               COUNT(*) AS total_count
          FROM transactions x JOIN messages m ON m.id = x.message_id {where}
         GROUP BY name
         HAVING COALESCE(SUM(CASE WHEN x.direction = 'debit' THEN x.amount END), 0) > 0
             OR COALESCE(SUM(CASE WHEN x.direction = 'credit' THEN x.amount END), 0) > 0
         ORDER BY amount DESC, credit DESC LIMIT 12
        """,
        params,
    ).fetchall()
    by_category = con.execute(
        f"""
        SELECT x.category AS name,
               COALESCE(SUM(CASE WHEN x.direction = 'debit' THEN x.amount END), 0) AS amount,
               SUM(CASE WHEN x.direction = 'debit' THEN 1 ELSE 0 END) AS count
          FROM transactions x JOIN messages m ON m.id = x.message_id {where}
         GROUP BY x.category
         HAVING COALESCE(SUM(CASE WHEN x.direction = 'debit' THEN x.amount END), 0) > 0
         ORDER BY amount DESC LIMIT 12
        """,
        params,
    ).fetchall()
    rows = con.execute(
        f"""
        SELECT x.* FROM transactions x JOIN messages m ON m.id = x.message_id
        {where} ORDER BY x.occurred_at DESC, x.id DESC LIMIT ?
        """,
        [*params, limit],
    ).fetchall()

    debit = _r(summary["debit"])
    credit = _r(summary["credit"])
    return {
        "summary": {
            "debit": debit,
            "credit": credit,
            "net": _r((credit or 0) - (debit or 0)),
            "count": int(summary["count"]),
        },
        "by_merchant": [
            {
                "name": r["name"],
                "amount": _r(r["amount"]),
                "credit": _r(r["credit"]),
                "count": int(r["count"]),
                "total_count": int(r["total_count"]),
            }
            for r in by_merchant
        ],
        "by_category": [
            {"name": r["name"], "amount": _r(r["amount"]), "count": int(r["count"])} for r in by_category
        ],
        "transactions": [txn_row(r) for r in rows],
    }


# --------------------------------------------------------------------------
# reminders
# --------------------------------------------------------------------------


def list_reminders(con: sqlite3.Connection, *, status: str | None = None) -> list[dict]:
    clauses = ["m.deleted = 0"]
    params: list[Any] = []
    if status and status not in ("all", "*"):
        clauses.append("r.status = ?")
        params.append(status)
    rows = con.execute(
        f"""
        SELECT r.*, m.sender FROM reminders r JOIN messages m ON m.id = r.message_id
         WHERE {' AND '.join(clauses)}
         ORDER BY (r.due_at IS NULL), r.due_at ASC, r.id DESC LIMIT 200
        """,
        params,
    ).fetchall()
    return [reminder_row(r) for r in rows]


def update_reminder(con: sqlite3.Connection, reminder_id: int, patch: dict) -> dict | None:
    row = con.execute(
        "SELECT r.*, m.sender FROM reminders r JOIN messages m ON m.id = r.message_id WHERE r.id = ?",
        (reminder_id,),
    ).fetchone()
    if not row:
        return None
    if patch.get("snooze_minutes"):
        try:
            minutes = int(patch["snooze_minutes"])
        except (TypeError, ValueError):
            raise ValueError("snooze_minutes must be an integer")
        if minutes <= 0 or minutes > 60 * 24 * 30:
            raise ValueError("snooze_minutes out of range")
        base = row["due_at"] or db.now_ms()
        con.execute(
            "UPDATE reminders SET due_at = ?, status = 'pending' WHERE id = ?",
            (base + minutes * 60_000, reminder_id),
        )
    if patch.get("status") is not None:
        status = patch["status"]
        if status not in ("done", "pending", "dismissed"):
            raise ValueError("status must be done|pending|dismissed")
        con.execute("UPDATE reminders SET status = ? WHERE id = ?", (status, reminder_id))
    con.commit()
    fresh = con.execute(
        "SELECT r.*, m.sender FROM reminders r JOIN messages m ON m.id = r.message_id WHERE r.id = ?",
        (reminder_id,),
    ).fetchone()
    return reminder_row(fresh) if fresh else None


# --------------------------------------------------------------------------
# deliveries / orders
# --------------------------------------------------------------------------


def list_orders(con: sqlite3.Connection, *, limit: int = 100) -> list[dict]:
    rows = con.execute(
        """
        SELECT d.*, m.body, m.received_at, m.sender
          FROM deliveries d JOIN messages m ON m.id = d.message_id
         WHERE m.deleted = 0
         ORDER BY COALESCE(d.eta, m.received_at) DESC, d.id DESC LIMIT ?
        """,
        (limit,),
    ).fetchall()
    # One card per tracking id: keep the newest event as the current state.
    seen: set[str] = set()
    out: list[dict] = []
    for row in rows:
        key = row["tracking_id"] or f"msg:{row['message_id']}"
        if key in seen:
            continue
        seen.add(key)
        out.append(delivery_row(row))
    return out


# --------------------------------------------------------------------------
# search
# --------------------------------------------------------------------------


_FTS_SAFE = re.compile(r"[^\w\s\u0900-\u097F]+", re.UNICODE)


def _fts_query(q: str) -> str:
    tokens = [t for t in _FTS_SAFE.sub(" ", q).split() if t]
    if not tokens:
        return ""
    return " ".join(f'"{t}"*' for t in tokens[:8])


def search(
    con: sqlite3.Connection, q: str, *, limit: int = 50, offset: int = 0
) -> tuple[list[dict], int, float]:
    started = time.perf_counter()
    q = (q or "").strip()
    if not q:
        return [], 0, 0.0

    if db.has_fts(con):
        match = _fts_query(q)
        if match:
            try:
                total = con.execute(
                    "SELECT COUNT(*) FROM messages_fts f JOIN messages m ON m.id = f.rowid "
                    "WHERE messages_fts MATCH ? AND m.deleted = 0",
                    (match,),
                ).fetchone()[0]
                rows = con.execute(
                    f"""
                    SELECT m.*, t.name AS thread_name,
                           (SELECT 1 FROM codes c WHERE c.message_id = m.id AND c.used = 0 LIMIT 1) AS has_code,
                           (SELECT amount FROM transactions x WHERE x.message_id = m.id ORDER BY x.id LIMIT 1) AS amount,
                           bm25(messages_fts) AS rank
                      FROM messages_fts f
                      JOIN messages m ON m.id = f.rowid
                      LEFT JOIN threads t ON t.id = m.thread_id
                     WHERE messages_fts MATCH ? AND m.deleted = 0
                     ORDER BY rank, m.received_at DESC
                     LIMIT ? OFFSET ?
                    """,
                    (match, limit, offset),
                ).fetchall()
                took = (time.perf_counter() - started) * 1000
                return [message_row(con, r) for r in rows], int(total), round(took, 2)
            except sqlite3.OperationalError as exc:
                log.warning("FTS query failed (%s), falling back to LIKE", exc)

    like = f"%{q}%"
    total = con.execute(
        "SELECT COUNT(*) FROM messages WHERE deleted = 0 AND (body LIKE ? OR sender LIKE ?)",
        (like, like),
    ).fetchone()[0]
    rows = con.execute(
        f"{MESSAGE_SELECT} WHERE m.deleted = 0 AND (m.body LIKE ? OR m.sender LIKE ?) "
        "ORDER BY m.received_at DESC LIMIT ? OFFSET ?",
        (like, like, limit, offset),
    ).fetchall()
    took = (time.perf_counter() - started) * 1000
    return [message_row(con, r) for r in rows], int(total), round(took, 2)


# --------------------------------------------------------------------------
# stats
# --------------------------------------------------------------------------


def stats(con: sqlite3.Connection) -> dict:
    now = datetime.now(timezone.utc)
    month_start = int(
        datetime(now.year, now.month, 1, tzinfo=timezone.utc).timestamp() * 1000
    )

    by_category = {c: 0 for c in config.CATEGORIES}
    for row in con.execute(
        "SELECT category, COUNT(*) AS n FROM messages WHERE deleted = 0 GROUP BY category"
    ):
        if row["category"] in by_category:
            by_category[row["category"]] = int(row["n"])

    unread = con.execute(
        "SELECT COUNT(*) FROM messages WHERE deleted = 0 AND read = 0 AND direction = 'in'"
    ).fetchone()[0]
    starred = con.execute(
        "SELECT COUNT(*) FROM messages WHERE deleted = 0 AND starred = 1"
    ).fetchone()[0]
    total_messages = con.execute("SELECT COUNT(*) FROM messages WHERE deleted = 0").fetchone()[0]

    top_senders = [
        {"sender": r["sender"], "name": _thread_name_for_sender(con, r["sender"]), "count": int(r["n"])}
        for r in con.execute(
            "SELECT sender, COUNT(*) AS n FROM messages WHERE deleted = 0 "
            "GROUP BY sender ORDER BY n DESC LIMIT 8"
        )
    ]

    daily_rows = con.execute(
        "SELECT received_at FROM messages WHERE deleted = 0 AND received_at >= ?",
        (month_start - 13 * 86_400_000,),
    ).fetchall()
    buckets: dict[str, int] = {}
    for row in daily_rows:
        key = day_key(row["received_at"])
        buckets[key] = buckets.get(key, 0) + 1
    daily = []
    for i in range(13, -1, -1):
        day = day_key(db.now_ms() - i * 86_400_000)
        daily.append({"day": day, "count": buckets.get(day, 0)})

    money = con.execute(
        """
        SELECT
          COALESCE(SUM(CASE WHEN x.direction = 'debit'  THEN x.amount END), 0) AS month_debit,
          COALESCE(SUM(CASE WHEN x.direction = 'credit' THEN x.amount END), 0) AS month_credit,
          COUNT(*) AS month_count
          FROM transactions x JOIN messages m ON m.id = x.message_id
         WHERE m.deleted = 0 AND x.occurred_at >= ?
        """,
        (month_start,),
    ).fetchone()
    all_time = con.execute(
        """
        SELECT COALESCE(SUM(CASE WHEN x.direction = 'debit' THEN x.amount END), 0) AS debit,
               COALESCE(SUM(CASE WHEN x.direction = 'credit' THEN x.amount END), 0) AS credit
          FROM transactions x JOIN messages m ON m.id = x.message_id WHERE m.deleted = 0
        """
    ).fetchone()

    return {
        "by_category": by_category,
        "unread": int(unread),
        "starred": int(starred),
        "messages": int(total_messages),
        "top_senders": top_senders,
        "daily": daily,
        "money": {
            "month_debit": _r(money["month_debit"]),
            "month_credit": _r(money["month_credit"]),
            "month_net": _r((money["month_credit"] or 0) - (money["month_debit"] or 0)),
            "month_count": int(money["month_count"]),
            "total_debit": _r(all_time["debit"]),
            "total_credit": _r(all_time["credit"]),
        },
    }


def _thread_name_for_sender(con: sqlite3.Connection, sender: str) -> str | None:
    row = con.execute("SELECT name FROM threads WHERE address = ?", (sender,)).fetchone()
    return (row["name"] or sender) if row else None


# --------------------------------------------------------------------------
# counts (health)
# --------------------------------------------------------------------------


def counts(con: sqlite3.Connection) -> dict:
    def _count(table: str, where: str = "") -> int:
        try:
            return int(con.execute(f"SELECT COUNT(*) FROM {table} {where}").fetchone()[0])
        except sqlite3.Error:
            return 0

    return {
        "messages": _count("messages", "WHERE deleted = 0"),
        "threads": _count("threads"),
        "codes": _count("codes", "WHERE used = 0"),
        "transactions": _count("transactions"),
        "reminders": _count("reminders", "WHERE status = 'pending'"),
        "deliveries": _count("deliveries"),
        "user_rules": _count("user_rules"),
    }


# --------------------------------------------------------------------------
# blocklist & settings
# --------------------------------------------------------------------------


def get_blocklist(con: sqlite3.Connection) -> list[str]:
    row = con.execute("SELECT value FROM settings WHERE key = 'blocklist'").fetchone()
    if not row:
        return []
    import json

    try:
        value = json.loads(row["value"])
    except ValueError:
        return []
    return [str(v) for v in value] if isinstance(value, list) else []


def set_blocklist(con: sqlite3.Connection, addresses: Iterable[str]) -> list[str]:
    import json

    cleaned: list[str] = []
    for address in addresses:
        text = str(address or "").strip()
        if text and text not in cleaned:
            cleaned.append(text)
    con.execute(
        "INSERT INTO settings(key, value) VALUES ('blocklist', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (json.dumps(cleaned),),
    )
    con.commit()
    return cleaned


def block_sender(con: sqlite3.Connection, address: str) -> list[str]:
    address = (address or "").strip()
    if not address:
        raise ValueError("address is required")
    current = get_blocklist(con)
    if address not in current:
        current.append(address)
    set_blocklist(con, current)
    con.execute("UPDATE messages SET blocked = 1 WHERE sender = ?", (address,))
    con.execute("UPDATE threads SET muted = 1 WHERE address = ?", (address,))
    con.commit()
    return current


def unblock_sender(con: sqlite3.Connection, address: str) -> list[str]:
    current = [a for a in get_blocklist(con) if a != address]
    set_blocklist(con, current)
    con.execute("UPDATE messages SET blocked = 0 WHERE sender = ?", (address,))
    con.execute("UPDATE threads SET muted = 0 WHERE address = ?", (address,))
    con.commit()
    return current


def get_settings(con: sqlite3.Connection) -> dict:
    import json

    settings = dict(config.DEFAULT_SETTINGS)
    for row in con.execute("SELECT key, value FROM settings"):
        try:
            settings[row["key"]] = json.loads(row["value"])
        except ValueError:
            settings[row["key"]] = row["value"]
    notifications = settings.get("notifications")
    if not isinstance(notifications, dict):
        notifications = dict(config.DEFAULT_SETTINGS["notifications"])
    settings["notifications"] = {**config.DEFAULT_SETTINGS["notifications"], **notifications}
    settings["blocklist"] = get_blocklist(con)
    return settings


def put_settings(con: sqlite3.Connection, patch: dict) -> dict:
    """Merge-write known settings keys; unknown keys are rejected by the route."""
    import json

    if "blocklist" in patch and isinstance(patch["blocklist"], list):
        set_blocklist(con, patch["blocklist"])
        patch = {k: v for k, v in patch.items() if k != "blocklist"}
    for key, value in patch.items():
        con.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )
    con.commit()
    return get_settings(con)


# --------------------------------------------------------------------------
# user rules
# --------------------------------------------------------------------------


def list_user_rules(con: sqlite3.Connection) -> list[dict]:
    rows = con.execute("SELECT * FROM user_rules ORDER BY id DESC").fetchall()
    return [
        {
            "id": r["id"],
            "kind": r["kind"],
            "pattern": r["pattern"],
            "category": r["category"],
            "weight": _r(r["weight"]),
            "created_at": r["created_at"],
        }
        for r in rows
    ]


def add_user_rule(
    con: sqlite3.Connection, kind: str, pattern: str, category: str, weight: float | None
) -> dict:
    if kind not in ("sender", "body"):
        raise ValueError("kind must be sender or body")
    if category not in config.CATEGORIES:
        raise ValueError(f"unknown category {category!r}")
    if not pattern or len(pattern) > 300:
        raise ValueError("pattern is required (max 300 chars)")
    try:
        re.compile(pattern)
    except re.error as exc:
        raise ValueError(f"invalid regular expression: {exc}") from exc
    cur = con.execute(
        "INSERT INTO user_rules(kind, pattern, category, weight, created_at) VALUES (?, ?, ?, ?, ?)",
        (kind, pattern, category, float(weight if weight is not None else 9.0), db.now_ms()),
    )
    con.commit()
    return {
        "id": cur.lastrowid,
        "kind": kind,
        "pattern": pattern,
        "category": category,
        "weight": _r(weight if weight is not None else 9.0),
        "created_at": db.now_ms(),
    }


def delete_user_rule(con: sqlite3.Connection, rule_id: int) -> bool:
    cur = con.execute("DELETE FROM user_rules WHERE id = ?", (rule_id,))
    con.commit()
    return cur.rowcount > 0


def user_rules_for_classifier(con: sqlite3.Connection) -> list[dict]:
    rows = con.execute(
        "SELECT kind, pattern, category, weight FROM user_rules ORDER BY id"
    ).fetchall()
    return [dict(r) for r in rows]


# --------------------------------------------------------------------------
# csv export
# --------------------------------------------------------------------------


def export_rows(con: sqlite3.Connection) -> list[Sequence[Any]]:
    rows = con.execute(
        "SELECT id, sender, received_at, direction, category, confidence, starred, read, body "
        "FROM messages WHERE deleted = 0 ORDER BY received_at DESC"
    ).fetchall()
    return [
        (
            r["id"],
            r["sender"],
            ms_to_iso(r["received_at"]),
            r["direction"],
            r["category"],
            _r(r["confidence"], 3),
            int(r["starred"]),
            int(r["read"]),
            r["body"],
        )
        for r in rows
    ]
