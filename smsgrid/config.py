"""Paths, constants and default settings.

The DB location is resolved at call time (not import time) so tests can point
``SMSGRID_DB`` at a temp file per test without re-importing the package.
"""

from __future__ import annotations

import os
from pathlib import Path

VERSION = "1.0.0"
APP_NAME = "SMSGrid"

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parent
DATA_DIR = PACKAGE_DIR / "data"
ASSETS_DIR = REPO_ROOT / "assets"

RULES_FILE = DATA_DIR / "rules.json"
SEED_FILE = DATA_DIR / "seed.json"

CATEGORIES = ("personal", "transaction", "order", "promotion", "spam")
# Tie-break order from the contract: earlier wins.
TIE_ORDER = ("transaction", "order", "spam", "promotion", "personal")

PURPOSES = ("otp", "login", "payment", "verification", "other")
REMINDER_KINDS = ("bill", "travel", "delivery", "appointment", "custom")
TXN_CATEGORIES = (
    "food",
    "shopping",
    "travel",
    "utilities",
    "entertainment",
    "income",
    "health",
    "education",
    "fuel",
    "transfer",
    "cash",
    "other",
)

DEFAULT_SETTINGS: dict = {
    "notifications": {c: True for c in CATEGORIES},
    "auto_clean_days": 0,
    "quiet_hours": [22, 7],
    "theme": "system",
    "density": "comfortable",
    "blocklist": [],
}


def db_path() -> Path:
    """Resolved database path: ``$SMSGRID_DB`` or the XDG data dir."""
    env = os.environ.get("SMSGRID_DB")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".local" / "share" / "smsgrid" / "smsgrid.db"


def assets_dir() -> Path:
    env = os.environ.get("SMSGRID_ASSETS")
    if env:
        return Path(env).expanduser()
    return ASSETS_DIR


def rules_file() -> Path:
    return RULES_FILE


def seed_file() -> Path:
    return SEED_FILE
