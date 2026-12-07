"""SQLite schema, migrations, FTS5 sync triggers and connection helpers.

One connection per request (``connect()``), WAL mode, FTS5 kept in sync by
triggers so every write path — ingest, PATCH, reset — updates the index without
the callers knowing search exists.

Timestamps are integer epoch **milliseconds** UTC everywhere.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from . import config

log = logging.getLogger("smsgrid.db")

SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS threads (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    address     TEXT NOT NULL UNIQUE,
    name        TEXT,
    last_at     INTEGER,
    category    TEXT,
    muted       INTEGER NOT NULL DEFAULT 0,
    archived    INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER
);

CREATE TABLE IF NOT EXISTS messages (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    external_id  TEXT NOT NULL UNIQUE,
    thread_id    INTEGER NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
    sender       TEXT NOT NULL,
    body         TEXT NOT NULL,
    received_at  INTEGER NOT NULL,
    direction    TEXT NOT NULL DEFAULT 'in',
    sim          TEXT,
    category     TEXT NOT NULL DEFAULT 'personal',
    confidence   REAL NOT NULL DEFAULT 0.0,
    starred      INTEGER NOT NULL DEFAULT 0,
    read         INTEGER NOT NULL DEFAULT 0,
    archived     INTEGER NOT NULL DEFAULT 0,
    blocked      INTEGER NOT NULL DEFAULT 0,
    deleted      INTEGER NOT NULL DEFAULT 0,
    raw_meta     TEXT,
    created_at   INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS codes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id  INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    code        TEXT NOT NULL,
    purpose     TEXT NOT NULL DEFAULT 'other',
    expires_at  INTEGER,
    used        INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS transactions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id   INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    direction    TEXT NOT NULL,
    amount       REAL NOT NULL,
    currency     TEXT NOT NULL DEFAULT 'INR',
    account      TEXT,
    merchant     TEXT,
    category     TEXT NOT NULL DEFAULT 'other',
    balance      REAL,
    occurred_at  INTEGER NOT NULL,
    raw          TEXT
);

CREATE TABLE IF NOT EXISTS reminders (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id  INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL DEFAULT 'custom',
    title       TEXT NOT NULL,
    due_at      INTEGER,
    amount      REAL,
    status      TEXT NOT NULL DEFAULT 'pending',
    notes       TEXT,
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS deliveries (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id   INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    courier      TEXT,
    tracking_id  TEXT,
    status       TEXT,
    eta          INTEGER,
    merchant     TEXT
);

CREATE TABLE IF NOT EXISTS user_rules (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    pattern     TEXT NOT NULL,
    category    TEXT NOT NULL,
    weight      REAL NOT NULL DEFAULT 9.0,
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_thread     ON messages(thread_id, received_at DESC);
CREATE INDEX IF NOT EXISTS idx_messages_received   ON messages(received_at DESC);
CREATE INDEX IF NOT EXISTS idx_messages_category   ON messages(category, received_at DESC);
CREATE INDEX IF NOT EXISTS idx_messages_starred    ON messages(starred, received_at DESC);
CREATE INDEX IF NOT EXISTS idx_messages_sender     ON messages(sender);
CREATE INDEX IF NOT EXISTS idx_threads_last        ON threads(last_at DESC);
CREATE INDEX IF NOT EXISTS idx_codes_message       ON codes(message_id);
CREATE INDEX IF NOT EXISTS idx_codes_active        ON codes(used, expires_at);
CREATE INDEX IF NOT EXISTS idx_txn_message         ON transactions(message_id);
CREATE INDEX IF NOT EXISTS idx_txn_occurred        ON transactions(occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_txn_account         ON transactions(account);
CREATE INDEX IF NOT EXISTS idx_reminders_due       ON reminders(status, due_at);
CREATE INDEX IF NOT EXISTS idx_deliveries_message  ON deliveries(message_id);
CREATE INDEX IF NOT EXISTS idx_deliveries_tracking ON deliveries(tracking_id);
"""

# FTS5 is the search path.  If the build lacks it (rare) we fall back to LIKE
# and the app still works, just slower.
FTS_TABLE = """
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    body, sender, thread_name, tokenize='unicode61 remove_diacritics 2'
);
"""

# Only installed when the virtual table exists — a trigger that touches a
# missing FTS table would break every insert.
FTS_TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS messages_fts_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, body, sender, thread_name)
    VALUES (new.id, new.body, new.sender,
            COALESCE((SELECT name FROM threads WHERE id = new.thread_id), ''));
END;

CREATE TRIGGER IF NOT EXISTS messages_fts_ad AFTER DELETE ON messages BEGIN
    DELETE FROM messages_fts WHERE rowid = old.id;
END;

CREATE TRIGGER IF NOT EXISTS messages_fts_au AFTER UPDATE ON messages BEGIN
    DELETE FROM messages_fts WHERE rowid = old.id;
    INSERT INTO messages_fts(rowid, body, sender, thread_name)
    VALUES (new.id, new.body, new.sender,
            COALESCE((SELECT name FROM threads WHERE id = new.thread_id), ''));
END;

CREATE TRIGGER IF NOT EXISTS threads_fts_au AFTER UPDATE OF name ON threads BEGIN
    UPDATE messages_fts
       SET thread_name = COALESCE(new.name, '')
     WHERE rowid IN (SELECT id FROM messages WHERE thread_id = new.id);
END;

CREATE TRIGGER IF NOT EXISTS threads_fts_ad AFTER DELETE ON threads BEGIN
    DELETE FROM messages_fts WHERE rowid IN (SELECT id FROM messages WHERE thread_id = old.id);
END;

CREATE TRIGGER IF NOT EXISTS codes_ad AFTER DELETE ON messages BEGIN
    DELETE FROM codes WHERE message_id = old.id;
END;

CREATE TRIGGER IF NOT EXISTS txn_ad AFTER DELETE ON messages BEGIN
    DELETE FROM transactions WHERE message_id = old.id;
END;

CREATE TRIGGER IF NOT EXISTS reminders_ad AFTER DELETE ON messages BEGIN
    DELETE FROM reminders WHERE message_id = old.id;
END;

CREATE TRIGGER IF NOT EXISTS deliveries_ad AFTER DELETE ON messages BEGIN
    DELETE FROM deliveries WHERE message_id = old.id;
END;
"""


def now_ms() -> int:
    return int(time.time() * 1000)


def has_fts(con: sqlite3.Connection) -> bool:
    """True when the messages_fts virtual table exists."""
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'messages_fts'"
    ).fetchone()
    return row is not None


def _configure(con: sqlite3.Connection) -> None:
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA busy_timeout = 5000")
    con.execute("PRAGMA synchronous = NORMAL")


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    """Open a configured connection.  Caller closes it (use it as a context
    manager via :func:`session` for request-scoped work)."""
    target = Path(path) if path is not None else config.db_path()
    if str(target) != ":memory:":
        target.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(target), check_same_thread=False)
    _configure(con)
    try:
        con.execute("PRAGMA journal_mode = WAL")
    except sqlite3.DatabaseError:  # e.g. a read-only mount; keep going
        log.debug("could not enable WAL for %s", target)
    return con


@contextmanager
def session(path: str | Path | None = None) -> Iterator[sqlite3.Connection]:
    """Request/work-unit scoped connection: commits on success, rolls back on
    error, always closes."""
    con = connect(path)
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def init_db(path: str | Path | None = None, *, seed_settings: bool = True) -> Path:
    """Create the schema if needed and apply migrations.  Returns the DB path."""
    con = connect(path)
    try:
        migrate(con, seed_settings=seed_settings)
    finally:
        con.close()
    return Path(path) if path is not None else config.db_path()


def migrate(con: sqlite3.Connection, *, seed_settings: bool = True) -> None:
    """Idempotent schema creation + versioned migrations."""
    con.executescript(SCHEMA)
    try:
        con.executescript(FTS_TABLE)
        con.executescript(FTS_TRIGGERS)
    except sqlite3.OperationalError as exc:  # pragma: no cover - depends on build
        log.warning("FTS5 unavailable, search falls back to LIKE: %s", exc)

    version = con.execute("PRAGMA user_version").fetchone()[0]
    if version < 1:
        pass  # base schema above is v1
    if version < 2:
        # v2: soft-delete flag for messages (PATCH /api/messages/{id} {deleted}).
        cols = {r["name"] for r in con.execute("PRAGMA table_info(messages)")}
        if "deleted" not in cols:
            con.execute("ALTER TABLE messages ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0")
    con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    if seed_settings:
        import json

        for key, value in config.DEFAULT_SETTINGS.items():
            con.execute(
                "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
                (key, json.dumps(value)),
            )
    con.commit()


def ensure_db(path: str | Path | None = None) -> Path:
    """Make sure the DB exists with the current schema; return its path."""
    target = Path(path) if path is not None else config.db_path()
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
    con = connect(target)
    try:
        migrate(con)
    finally:
        con.close()
    return target


def reset_all(con: sqlite3.Connection) -> None:
    """Wipe every row but keep schema and settings (``/api/dev/reset``)."""
    for table in (
        "codes",
        "transactions",
        "reminders",
        "deliveries",
        "messages",
        "threads",
        "user_rules",
    ):
        con.execute(f"DELETE FROM {table}")
    con.execute("DELETE FROM sqlite_sequence WHERE name IN "
                "('codes','transactions','reminders','deliveries','messages','threads','user_rules')")
    con.commit()
