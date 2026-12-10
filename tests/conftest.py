import os

import pytest

# sqlmodel_crud_utils resolves its SQL dialect at import time (kept
# for future backend records; nothing imports it today).
os.environ.setdefault("SQL_DIALECT", "sqlite")


@pytest.fixture(autouse=True)
def _reset_rate_limiters():
    """slowapi's in-memory limiter persists for the whole test session
    (no reset between tests) — without this, the total number of
    /screen or /api/v1/screen calls across the entire suite is
    silently bounded by RATE_LIMIT_SCREEN, regardless of which test
    made them.
    """
    from app.routers import api_v1, screen

    screen.limiter.reset()
    api_v1.limiter.reset()
    yield


@pytest.fixture
def tmp_engine(monkeypatch, tmp_path):
    """A fresh database for the test, so it never reads or writes the
    developer's openhand.db."""
    from sqlalchemy import create_engine

    from app import db

    engine = create_engine(
        f"sqlite:///{tmp_path / 'test.db'}",
        connect_args={"check_same_thread": False},
    )
    monkeypatch.setattr(db, "engine", engine)
    return engine


@pytest.fixture(autouse=True)
def _keep_tests_out_of_the_real_tally(request, monkeypatch):
    """Posting a check adds one to the day's count. Unless a test has
    pointed the app at a temporary database (`tmp_engine`), turn that
    off so the suite never bumps the developer's own openhand.db."""
    if "tmp_engine" in request.fixturenames:
        return
    from app import check_count

    monkeypatch.setattr(check_count, "record_check", lambda engine=None: None)
