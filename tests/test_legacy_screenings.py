"""The one-off conversion of pre-#7 `screening` rows."""

import json

from sqlalchemy import create_engine, inspect, text
from sqlmodel import Session, select

from app import legacy_screenings
from app.models import ScreeningSummary

OLD_PROFILE = {
    "state": "OH",
    "household_size": 3,
    "monthly_gross_income": 2345.67,
    "is_pregnant": True,
    "adult_age": 34,
    "disability_diagnosis_match": "Multiple sclerosis",
    "monthly_medical_expenses": 412,
}
OLD_DETERMINATIONS = [
    {"program": "snap", "status": "likely_eligible", "reasons": ["Jane"]},
    {"program": "medicaid_pregnant", "status": "likely_eligible"},
]


def _legacy_db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE screening (id INTEGER PRIMARY KEY, "
                "profile JSON, determinations JSON, "
                "engine_version VARCHAR NOT NULL, narrative VARCHAR, "
                "created_at DATETIME DEFAULT CURRENT_TIMESTAMP)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO screening (profile, determinations, "
                "engine_version, narrative, created_at) VALUES (:p, :d, "
                "'v1', 'Jane Doe story', '2026-11-02 14:05:09')"
            ),
            {"p": json.dumps(OLD_PROFILE), "d": json.dumps(OLD_DETERMINATIONS)},
        )
        conn.execute(
            text(
                "INSERT INTO screening (profile, determinations, "
                "engine_version) VALUES ('{\"state\": \"bad\"}', '[]', 'v0')"
            )
        )
    return engine


def test_report_only_changes_nothing(tmp_path):
    engine = _legacy_db(tmp_path)
    assert legacy_screenings.count_legacy_rows(engine) == 2
    assert inspect(engine).has_table("screening")


def test_convert_keeps_only_summaries_and_drops_the_old_table(tmp_path):
    engine = _legacy_db(tmp_path)

    assert legacy_screenings.convert(engine) == (1, 1)

    assert not inspect(engine).has_table("screening")
    with Session(engine) as session:
        rows = session.exec(select(ScreeningSummary)).all()
    assert len(rows) == 1
    row = rows[0]
    assert str(row.created_on) == "2026-11-02"
    assert row.facts["monthly_gross_income"] == "2000-2999"
    assert row.outcomes == {"snap": "likely_eligible"}
    saved = json.dumps(row.model_dump(mode="json")).lower()
    for value in ("jane", "pregnan", "sclerosis", "412", "34", "2345"):
        assert value not in saved


def test_convert_without_a_legacy_table_is_a_no_op(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'new.db'}")
    assert legacy_screenings.convert(engine) == (0, 0)
    assert legacy_screenings.count_legacy_rows(engine) == 0
