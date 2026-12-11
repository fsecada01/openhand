"""Deleting the screening tables older versions saved."""

from sqlalchemy import create_engine, inspect, text

from app import legacy_screenings


def _legacy_db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE screening (id INTEGER PRIMARY KEY, "
                "profile JSON, narrative VARCHAR)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO screening (profile, narrative) "
                "VALUES ('{\"is_pregnant\": true}', 'Jane Doe story')"
            )
        )
        conn.execute(
            text("CREATE TABLE disabilitycondition (id INTEGER PRIMARY KEY)")
        )
    return engine


def test_report_only_changes_nothing(tmp_path):
    engine = _legacy_db(tmp_path)
    assert legacy_screenings.legacy_row_counts(engine) == {"screening": 1}
    assert inspect(engine).has_table("screening")


def test_apply_drops_only_the_screening_tables(tmp_path):
    engine = _legacy_db(tmp_path)

    assert legacy_screenings.drop_legacy_tables(engine) == {"screening": 1}

    tables = set(inspect(engine).get_table_names())
    assert tables == {"disabilitycondition"}


def test_no_legacy_tables_is_a_no_op(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'new.db'}")
    assert legacy_screenings.drop_legacy_tables(engine) == {}


def test_apply_says_so_when_there_is_nothing_to_delete(
    monkeypatch, tmp_path, capsys
):
    from app import db

    monkeypatch.setattr(
        db, "engine", create_engine(f"sqlite:///{tmp_path}/x.db")
    )
    legacy_screenings.main(["--apply"])
    assert "Nothing deleted" in capsys.readouterr().out


def _wal_legacy_db(tmp_path, timeout=5):
    """The legacy database as the app sees it: WAL mode, with a second
    connection left open the way a running app's pool does."""
    path = tmp_path / "old.db"
    engine = create_engine(
        f"sqlite:///{path}", connect_args={"timeout": timeout}
    )
    with engine.begin() as conn:
        conn.exec_driver_sql("PRAGMA journal_mode=WAL")
        conn.exec_driver_sql(
            "CREATE TABLE screening (id INTEGER PRIMARY KEY, narrative TEXT)"
        )
        conn.exec_driver_sql(
            "INSERT INTO screening (narrative) VALUES ('Jane Doe story')"
        )
    return engine, path


def test_apply_leaves_nothing_waiting_in_the_wal(tmp_path):
    """In WAL mode the drop only reaches the main file at a checkpoint,
    and a connection the app holds open stops the usual one on close."""
    import sqlite3

    engine, path = _wal_legacy_db(tmp_path)
    app_connection = sqlite3.connect(path)  # the running app, idle
    try:
        app_connection.execute("SELECT 1").fetchall()

        legacy_screenings.drop_legacy_tables(engine)

        wal = path.with_name(path.name + "-wal")
        assert not wal.exists() or wal.stat().st_size == 0
        assert not inspect(engine).has_table("screening")
    finally:
        app_connection.close()


def test_a_reader_that_blocks_the_flush_is_reported(tmp_path, caplog):
    import sqlite3

    engine, path = _wal_legacy_db(tmp_path, timeout=0.1)
    reader = sqlite3.connect(path, timeout=0.1)
    try:
        # An open read transaction pins the log, so it can't be emptied.
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM screening").fetchall()

        with caplog.at_level("WARNING", logger="app.legacy_screenings"):
            counts = legacy_screenings.drop_legacy_tables(engine)

        assert counts == {"screening": 1}  # the drop itself still happened
        assert "could not finish checkpointing" in caplog.text
        assert "Jane Doe" not in caplog.text
    finally:
        reader.close()


def test_flush_wal_is_quiet_when_there_is_no_wal(tmp_path):
    """A rollback-journal database has nothing to flush."""
    engine = create_engine(f"sqlite:///{tmp_path / 'plain.db'}")
    assert legacy_screenings.flush_wal(engine) is True


def test_flush_wal_skips_databases_that_are_not_sqlite():
    from types import SimpleNamespace

    postgres = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    assert legacy_screenings.flush_wal(postgres) is True


def test_only_legacy_tables_can_be_named(tmp_path):
    import pytest

    engine = create_engine(f"sqlite:///{tmp_path / 'x.db'}")
    with pytest.raises(ValueError):
        legacy_screenings._quoted(engine, "disabilitycondition")
