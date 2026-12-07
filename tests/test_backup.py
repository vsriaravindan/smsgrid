"""Backup / restore tests.

The format is encrypt-then-MAC with an HMAC-SHA256 stream cipher (see the
module docstring in ``smsgrid/service.py``). These tests pin the security
properties that matter — wrong password never yields plaintext, a tampered
blob is rejected, and a restore is byte-for-byte faithful — plus the
idempotent-ingest behaviour that a restore depends on.
"""

from __future__ import annotations

import base64
import hashlib

import pytest

from smsgrid import db, service, store

PASSWORD = "correct horse battery staple"


def _blob(con) -> bytes:
    """The last exported backup, asserted present (keeps type checkers honest)."""
    body = service.last_backup(con)
    assert body is not None, "no backup was cached"
    return body


# --------------------------------------------------------------------------
# export
# --------------------------------------------------------------------------


def test_export_returns_metadata(seeded):
    result = service.export_backup(seeded, PASSWORD)
    assert result["bytes"] > 1000
    assert len(result["sha256"]) == 64
    assert result["download_url"].endswith("/api/backup/download")


def test_export_requires_a_password(seeded):
    with pytest.raises(ValueError):
        service.export_backup(seeded, "")


def test_export_is_actually_encrypted(seeded):
    """No seed text and no plaintext JSON may survive in the ciphertext."""
    service.export_backup(seeded, PASSWORD)
    body = _blob(seeded)
    for needle in (b"debited", b"OTP", b'\\"messages\\"', b"Avl Bal"):
        assert needle not in body, f"plaintext {needle!r} found in the backup"


def test_export_digest_matches_the_bytes(seeded):
    result = service.export_backup(seeded, PASSWORD)
    body = _blob(seeded)
    assert len(body) == result["bytes"]
    assert hashlib.sha256(body).hexdigest() == result["sha256"]


def test_backup_is_retrievable_in_process(seeded):
    result = service.export_backup(seeded, PASSWORD)
    body = _blob(seeded)
    assert len(body) == result["bytes"]


# --------------------------------------------------------------------------
# decrypt: wrong password / tampering
# --------------------------------------------------------------------------


def test_wrong_password_is_rejected(seeded):
    service.export_backup(seeded, PASSWORD)
    body = _blob(seeded)
    with pytest.raises(ValueError, match="(?i)password|corrupt"):
        service.decrypt_backup(body, "not the password")


def test_tampered_ciphertext_is_rejected(seeded):
    service.export_backup(seeded, PASSWORD)
    body = bytearray(_blob(seeded))
    body[-1] ^= 0xFF  # flip a bit in the payload
    with pytest.raises(ValueError):
        service.decrypt_backup(bytes(body), PASSWORD)


def test_tampered_tag_is_rejected(seeded):
    service.export_backup(seeded, PASSWORD)
    body = bytearray(_blob(seeded))
    magic_len = len(service.MAGIC)
    tag_offset = magic_len + 4 + int.from_bytes(body[magic_len : magic_len + 4], "big")
    body[tag_offset] ^= 0x01
    with pytest.raises(ValueError):
        service.decrypt_backup(bytes(body), PASSWORD)


def test_non_backup_bytes_are_rejected():
    with pytest.raises(ValueError, match="(?i)not a .*backup"):
        service.decrypt_backup(b"just some bytes", PASSWORD)


def test_truncated_backup_is_rejected(seeded):
    service.export_backup(seeded, PASSWORD)
    body = _blob(seeded)
    with pytest.raises(ValueError):
        service.decrypt_backup(body[: len(body) // 2], PASSWORD)


# --------------------------------------------------------------------------
# import: round-trip fidelity
# --------------------------------------------------------------------------


def test_restore_brings_every_table_back(seeded):
    before = store.counts(seeded)
    export = service.export_backup(seeded, PASSWORD)

    db.reset_all(seeded)
    assert store.counts(seeded)["messages"] == 0

    report = service.import_backup(seeded, password=PASSWORD)
    after = store.counts(seeded)
    assert after == before, f"{after} != {before}"
    assert report["imported"]["messages"] == before["messages"]
    assert export["bytes"] > 0


def test_restore_preserves_message_bodies(seeded):
    original = seeded.execute(
        "SELECT external_id, sender, body, category FROM messages ORDER BY id LIMIT 5"
    ).fetchall()
    service.export_backup(seeded, PASSWORD)
    db.reset_all(seeded)
    service.import_backup(seeded, password=PASSWORD)
    restored = seeded.execute(
        "SELECT external_id, sender, body, category FROM messages ORDER BY id LIMIT 5"
    ).fetchall()
    assert [tuple(r) for r in original] == [tuple(r) for r in restored]


def test_restore_preserves_ledger_totals(seeded):
    before = store.ledger(seeded)["summary"]
    service.export_backup(seeded, PASSWORD)
    db.reset_all(seeded)
    service.import_backup(seeded, password=PASSWORD)
    after = store.ledger(seeded)["summary"]
    assert after["count"] == before["count"]
    assert abs(after["debit"] - before["debit"]) < 0.01


def test_restore_from_explicit_path(seeded, tmp_path):
    service.export_backup(seeded, PASSWORD)
    body = _blob(seeded)
    target = tmp_path / "backup.smsbackup"
    target.write_bytes(body)

    db.reset_all(seeded)
    service.import_backup(seeded, password=PASSWORD, path=target)
    assert store.counts(seeded)["messages"] > 60


def test_restore_from_base64_content(seeded):
    service.export_backup(seeded, PASSWORD)
    encoded = base64.b64encode(_blob(seeded)).decode()
    db.reset_all(seeded)
    service.import_backup(seeded, password=PASSWORD, content_b64=encoded)
    assert store.counts(seeded)["messages"] > 60


def test_import_with_no_source_raises(conn):
    with pytest.raises(ValueError, match="(?i)no backup"):
        service.import_backup(conn, password=PASSWORD)


def test_import_of_a_missing_file_raises(conn, tmp_path):
    with pytest.raises(FileNotFoundError):
        service.import_backup(conn, password=PASSWORD, path=tmp_path / "nope.smsbackup")


def test_import_of_garbage_says_so(conn):
    with pytest.raises(ValueError):
        service.import_backup(conn, password=PASSWORD, content_b64=base64.b64encode(b"junk").decode())


# --------------------------------------------------------------------------
# idempotent ingest (a restore replays rows; nothing may double)
# --------------------------------------------------------------------------


def test_replayed_seed_does_not_double_the_inbox(seeded):
    """load_seed(force=True) after a restore must not duplicate the inbox."""
    before = store.counts(seeded)["messages"]
    service.export_backup(seeded, PASSWORD)
    db.reset_all(seeded)
    service.import_backup(seeded, password=PASSWORD)
    service.load_seed(seeded, force=True)
    assert store.counts(seeded)["messages"] == before


def test_make_external_id_is_stable_for_the_same_day():
    a = service.make_external_id("VM-HDFCBANK", "Rs 10 debited", 1_700_000_000_000)
    b = service.make_external_id("VM-HDFCBANK", "Rs 10 debited", 1_700_000_003_600)
    assert a == b, "a second-later replay must produce the same id"


def test_make_external_id_differs_across_days():
    a = service.make_external_id("VM-HDFCBANK", "Rs 10 debited", 1_700_000_000_000)
    b = service.make_external_id("VM-HDFCBANK", "Rs 10 debited", 1_700_000_000_000 + 24 * 60 * 60 * 1000)
    assert a != b, "the same text on a different day is a new message"


def test_make_external_id_differs_by_sender_and_body():
    base = service.make_external_id("A", "body", 1_700_000_000_000)
    assert base != service.make_external_id("B", "body", 1_700_000_000_000)
    assert base != service.make_external_id("A", "other", 1_700_000_000_000)


def test_ingest_twice_reports_a_duplicate(conn):
    first = service.ingest(conn, sender="VM-HDFCBANK", body="Rs 99.00 debited from A/c XX1.")
    second = service.ingest(conn, sender="VM-HDFCBANK", body="Rs 99.00 debited from A/c XX1.")
    assert first["duplicate"] is False
    assert second["duplicate"] is True
    assert second["message"]["id"] == first["message"]["id"]
    assert store.counts(conn)["messages"] == 1


def test_bulk_ingest_is_idempotent(conn):
    rows = [{"sender": "VM-X", "body": f"Rs {i}.00 debited."} for i in range(5)]
    first = service.ingest_many(conn, rows)
    second = service.ingest_many(conn, rows)
    assert first["inserted"] == 5
    assert second["inserted"] == 0
    assert second["duplicates"] == 5
    assert store.counts(conn)["messages"] == 5


# --------------------------------------------------------------------------
# csv
# --------------------------------------------------------------------------


def test_csv_has_a_header_row(seeded):
    text = service.csv_text(seeded)
    header = text.splitlines()[0].lower()
    assert "sender" in header and "body" in header and "category" in header


def test_csv_row_count_matches_the_inbox(seeded):
    text = service.csv_text(seeded)
    # header + one line per message, allowing for quoted newlines inside bodies
    assert text.count("\n") >= store.counts(seeded)["messages"]
