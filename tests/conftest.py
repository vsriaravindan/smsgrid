"""Shared pytest fixtures: an isolated DB per test, never the real one."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from smsgrid import config, db, service  # noqa: E402


@pytest.fixture()
def db_path(tmp_path, monkeypatch) -> Path:
    """Point SMSGRID_DB at a temp file for the duration of one test."""
    path = tmp_path / "test.db"
    monkeypatch.setenv("SMSGRID_DB", str(path))
    # config.db_path() reads the env at call time, so nothing else is needed.
    db.ensure_db(path)
    return path


@pytest.fixture()
def conn(db_path):
    """A writable connection to the temp DB; closed at teardown."""
    con = db.connect(db_path)
    try:
        yield con
    finally:
        con.close()


@pytest.fixture()
def seeded(conn):
    """A connection with the demo inbox loaded."""
    result = service.load_seed(conn, force=True)
    assert result["messages"] > 60, result
    return conn


@pytest.fixture()
def client(db_path, monkeypatch):
    """TestClient against the real app with a temp DB.

    The app module builds its own connection per request from SMSGRID_DB, so
    pointing the env var before instantiating TestClient is enough.
    """
    from fastapi.testclient import TestClient

    monkeypatch.setenv("SMSGRID_DB", str(db_path))
    import smsgrid.api as api_module

    app = api_module.create_app(mount_static=False)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def seeded_client(db_path, monkeypatch):
    """TestClient whose DB already holds the demo inbox."""
    from fastapi.testclient import TestClient

    monkeypatch.setenv("SMSGRID_DB", str(db_path))
    with db.session(db_path) as con:
        service.load_seed(con, force=True)

    import smsgrid.api as api_module

    app = api_module.create_app(mount_static=False)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def sample_hdfc_body() -> str:
    return (
        "Rs 1,499.00 debited from A/c XX4321 on 06-12-26 to VPA swiggy@ybl "
        "(UPI Ref 641233981257). Avl Bal INR 21,408.53."
    )
