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


def test_only_legacy_tables_can_be_named(tmp_path):
    import pytest

    engine = create_engine(f"sqlite:///{tmp_path / 'x.db'}")
    with pytest.raises(ValueError):
        legacy_screenings._quoted(engine, "disabilitycondition")
