"""The SQLite connect hook that turns on write-ahead logging."""

import logging

import pytest

from app import db


class FakeCursor:
    def __init__(self, answer=None, error=None):
        self.answer, self.error = answer, error

    def execute(self, sql):
        assert sql == "PRAGMA journal_mode=WAL"
        if self.error:
            raise self.error

    def fetchone(self):
        return (self.answer,)

    def close(self):
        pass


class FakeConnection:
    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def cursor(self):
        return FakeCursor(**self.kwargs)


@pytest.fixture(autouse=True)
def _fresh_warning_flag(monkeypatch):
    monkeypatch.setattr(db, "_wal_warned", False)


def test_a_database_that_turns_wal_on_logs_nothing(caplog):
    with caplog.at_level(logging.DEBUG, logger="app.db"):
        db._sqlite_wal(FakeConnection(answer="wal"), None)
    assert caplog.text == ""


def test_a_filesystem_that_keeps_its_old_mode_is_reported(caplog):
    """The pragma answers with the mode it kept instead of raising."""
    with caplog.at_level(logging.WARNING, logger="app.db"):
        db._sqlite_wal(FakeConnection(answer="delete"), None)
    assert "stayed in 'delete' mode" in caplog.text


def test_a_failed_pragma_is_reported_and_does_not_raise(caplog):
    with caplog.at_level(logging.ERROR, logger="app.db"):
        db._sqlite_wal(
            FakeConnection(error=RuntimeError("readonly database")), None
        )
    assert "WAL pragma failed" in caplog.text


def test_the_fallback_is_reported_once_not_per_connection(caplog):
    with caplog.at_level(logging.WARNING, logger="app.db"):
        for _ in range(5):
            db._sqlite_wal(FakeConnection(answer="delete"), None)
            db._sqlite_wal(FakeConnection(error=RuntimeError("x")), None)
    assert len(caplog.records) == 1
