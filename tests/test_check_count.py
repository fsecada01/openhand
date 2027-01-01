"""The daily tally: one number per day, counted once per check.

OpenHand keeps nothing from a check. The tally is the one exception,
so these tests pin what it is allowed to hold (a day and a count) and
which requests move it.
"""

import logging
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlmodel import SQLModel

from app import check_count
from tests.readback import confirm_facts
from tests.test_privacy import PERSONAL_VALUES, STORY, _stub_llm

TODAY = date(2026, 12, 10)

# conftest swaps `check_count.record_check` for a no-op unless a test
# redirects the database, so tests that hand it their own engine keep
# the real one from before that patch.
real_record_check = check_count.record_check


@pytest.fixture
def engine(tmp_path):
    import app.models  # noqa: F401  (register tables)

    eng = create_engine(f"sqlite:///{tmp_path / 'tally.db'}")
    SQLModel.metadata.create_all(eng)
    return eng


@pytest.fixture
def today(monkeypatch):
    day = {"now": TODAY}
    monkeypatch.setattr(check_count, "today", lambda: day["now"])
    return day


def _tally(engine) -> dict[str, int]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT day, count FROM daily_check_count ORDER BY day")
        ).all()
    return {str(day): count for day, count in rows}


def test_the_tally_holds_a_day_and_a_count_and_nothing_else(engine):
    columns = {
        c["name"] for c in inspect(engine).get_columns("daily_check_count")
    }
    assert columns == {"day", "count"}


def test_each_check_adds_one_to_its_day(engine, today):
    real_record_check(engine)
    real_record_check(engine)
    today["now"] = TODAY + timedelta(days=1)
    real_record_check(engine)

    assert _tally(engine) == {"2026-12-10": 2, "2026-12-11": 1}


def test_counting_never_raises(tmp_path, caplog):
    """No table, so the write fails; the check must not."""
    empty = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    with caplog.at_level(logging.ERROR):
        real_record_check(empty)
    assert "check count failed" in caplog.text
    assert "message withheld" in caplog.text


def test_counting_never_raises_when_the_engine_cannot_be_found(
    monkeypatch, caplog
):
    """The default engine is looked up inside the guard too."""
    from app import db

    monkeypatch.delattr(db, "engine")
    with caplog.at_level(logging.ERROR):
        real_record_check()
    assert "check count failed" in caplog.text


def test_a_count_run_across_midnight_describes_one_window(
    engine, monkeypatch, capsys
):
    """The headline, the lines and the total all read one clock."""
    days = iter([TODAY, TODAY + timedelta(days=1)])
    monkeypatch.setattr(check_count, "today", lambda: next(days, None))
    monkeypatch.setattr("app.db.engine", engine)
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO daily_check_count (day, count) VALUES (:d, 4)"),
            {"d": TODAY},
        )

    check_count.main(["--days", "2"])

    out = capsys.readouterr().out
    assert f"{TODAY} to {TODAY} (UTC): 4" in out


def _post(client, path):
    if path.startswith("/api"):
        return client.post(path, json={"narrative": STORY})
    resp = client.post(
        path, data={"narrative": STORY, "round_num": 2, "confirmed": "1"}
    )
    return confirm_facts(client, resp.text)


@pytest.mark.parametrize("path", ["/api/v1/screen", "/screen"])
def test_a_check_with_a_report_counts_once_and_stores_no_text(
    monkeypatch, tmp_engine, path
):
    from app.main import app
    from app.routers import api_v1
    from app.routers import screen as screen_router

    _stub_llm(monkeypatch, api_v1 if path.startswith("/api") else screen_router)

    with TestClient(app) as client:
        assert _post(client, path).status_code == 200
        assert _post(client, path).status_code == 200

    with tmp_engine.connect() as conn:
        rows = conn.execute(text("SELECT * FROM daily_check_count")).all()
    assert [r[1] for r in rows] == [2]
    stored = repr(rows)
    for value in PERSONAL_VALUES:
        assert value not in stored


def test_only_the_first_report_of_a_check_counts(monkeypatch, tmp_engine):
    """Clarifying rounds, the confirm step, a check that ends without a
    report and phase-2 refreshes of an existing report are not checks."""
    from app.main import app
    from app.routers import screen as screen_router
    from app.schemas import IntakeExtraction

    _stub_llm(monkeypatch, screen_router)

    with TestClient(app) as client:
        # Confirm step: facts in hand, nothing confirmed yet.
        resp = client.post("/screen", data={"narrative": STORY, "round_num": 1})
        assert resp.status_code == 200
        assert "SNAP" not in resp.text

        # The report: counted.
        resp = client.post(
            "/screen",
            data={"narrative": STORY, "round_num": 2, "confirmed": "1"},
        )
        assert _tally(tmp_engine) == {}  # the read-back is not a report
        confirm_facts(client, resp.text)
        assert _tally(tmp_engine) == {check_count.today().isoformat(): 1}

        # Required facts missing and the person ends here: no report.
        monkeypatch.setattr(
            screen_router.intake,
            "extract",
            lambda n, **_: IntakeExtraction(
                missing_required=["state"],
                clarifying_question="Which state?",
            ),
        )
        resp = client.post(
            "/screen",
            data={"narrative": "help", "round_num": 3, "finalize": "1"},
        )
        assert resp.status_code == 200
        assert "alert-error" not in resp.text  # it ended, it didn't fail
        assert "SNAP" not in resp.text  # and there is no report
        assert sum(_tally(tmp_engine).values()) == 1


def test_an_api_call_that_needs_more_facts_is_not_counted(
    monkeypatch, tmp_engine
):
    from app.main import app
    from app.routers import api_v1
    from app.schemas import IntakeExtraction

    monkeypatch.setattr(
        api_v1.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            missing_required=["state"],
            clarifying_question="Which state?",
        ),
    )
    with TestClient(app) as client:
        resp = client.post("/api/v1/screen", json={"narrative": "help"})
    assert resp.json()["complete"] is False
    assert _tally(tmp_engine) == {}


def test_a_failed_count_does_not_cost_the_person_their_report(
    monkeypatch, tmp_engine
):
    from app.main import app
    from app.routers import api_v1

    _stub_llm(monkeypatch, api_v1)
    monkeypatch.setattr(
        check_count,
        "_BUMP",
        text("INSERT INTO no_such_table VALUES (1)"),
    )
    with TestClient(app) as client:
        resp = client.post("/api/v1/screen", json={"narrative": STORY})
    assert resp.status_code == 200
    assert resp.json()["complete"] is True


def test_daily_counts_covers_the_window_and_includes_today(engine, today):
    with engine.begin() as conn:
        for offset, count in [(0, 3), (1, 5), (29, 2), (30, 99)]:
            conn.execute(
                text("INSERT INTO daily_check_count VALUES (:d, :c)"),
                {"d": (TODAY - timedelta(days=offset)).isoformat(), "c": count},
            )

    rows = check_count.daily_counts(engine, 30)

    assert [c for _, c in rows] == [2, 5, 3]  # day 30 back is outside
    assert rows[-1][0] == TODAY
    assert check_count.first_day(engine) == TODAY - timedelta(days=30)


def test_cli_reports_the_window_and_says_what_it_counts(
    monkeypatch, engine, today, capsys
):
    from app import db

    monkeypatch.setattr(db, "engine", engine)
    with engine.begin() as conn:
        for offset, count in [(0, 3), (2, 4), (40, 50)]:
            conn.execute(
                text("INSERT INTO daily_check_count VALUES (:d, :c)"),
                {"d": (TODAY - timedelta(days=offset)).isoformat(), "c": count},
            )

    check_count.main(["--days", "30"])
    out = capsys.readouterr().out

    assert "(UTC): 7" in out  # 3 + 4; the 40-day-old row is outside
    assert "2026-12-10  3" in out
    assert "checks, not people" in out


def test_cli_says_when_counting_began_after_the_window_start(
    monkeypatch, engine, today, capsys
):
    from app import db

    monkeypatch.setattr(db, "engine", engine)
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO daily_check_count VALUES (:d, 4)"),
            {"d": (TODAY - timedelta(days=2)).isoformat()},
        )

    check_count.main([])

    out = capsys.readouterr().out
    assert "First check counted on 2026-12-08" in out
    # The headline covers only the days that could have been counted,
    # not the 30 the window asked for.
    assert "Checks run, 2026-12-08 to 2026-12-10 (UTC): 4" in out
    assert "2026-11-11" not in out


def test_cli_does_not_create_a_missing_database(monkeypatch, tmp_path, capsys):
    from app import db

    path = tmp_path / "nope.db"
    monkeypatch.setattr(db, "engine", create_engine(f"sqlite:///{path}"))

    check_count.main([])

    assert "Database file not found" in capsys.readouterr().out
    assert not path.exists()


def test_cli_shows_days_with_no_checks_as_zero(
    monkeypatch, engine, today, capsys
):
    from app import db

    monkeypatch.setattr(db, "engine", engine)
    with engine.begin() as conn:
        for offset, count in [(0, 3), (2, 4)]:
            conn.execute(
                text("INSERT INTO daily_check_count VALUES (:d, :c)"),
                {"d": (TODAY - timedelta(days=offset)).isoformat(), "c": count},
            )

    check_count.main(["--days", "30"])
    out = capsys.readouterr().out

    assert "2026-12-08  4" in out
    assert "2026-12-09  0" in out  # a quiet day, not missing data
    assert "2026-12-10  3" in out


def test_cli_tells_a_missing_table_from_no_checks(
    monkeypatch, tmp_path, capsys
):
    """No table means the counter was never deployed here, which must
    not read like 'nobody has used the site'."""
    from app import db

    eng = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE disabilitycondition (id INTEGER)"))
    monkeypatch.setattr(db, "engine", eng)

    check_count.main([])
    out = capsys.readouterr().out

    assert "No daily_check_count table" in out
    assert "No checks counted yet" not in out


@pytest.mark.parametrize("days", ["0", "-1", "3651", "99999999"])
def test_cli_rejects_a_window_it_cannot_compute(monkeypatch, engine, days):
    from app import db

    monkeypatch.setattr(db, "engine", engine)
    with pytest.raises(SystemExit) as exc:
        check_count.main(["--days", days])
    assert exc.value.code == 2
