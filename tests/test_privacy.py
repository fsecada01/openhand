"""What a screening leaves behind, and what reaches the search provider.

Tickets #6 and #7: a screening saves nothing at all, and no word the
person typed reaches Tavily.
"""

import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app import privacy
from app.llm import need_category
from app.schemas import (
    Determination,
    Explanation,
    HouseholdProfile,
    IntakeExtraction,
    Status,
    SupplementalFacts,
)
from app.services import resource_search

STORY = (
    "My name is Jane Q. Doe, jane.doe@example.com, 555-867-5309, "
    "SSN 123-45-6789, 42 Elm Street Springfield. I'm 34 and pregnant, "
    "I have multiple sclerosis, I've been on SSDI for 30 months and I "
    "spend $412 a month on medication."
)

# Identifying values from STORY that must never reach the search service.
PERSONAL_VALUES = [
    "Jane",
    "Doe",
    "jane.doe",
    "867",
    "5309",
    "123-45-6789",
    "Elm",
    "Springfield",
    "sclerosis",
]


def _sensitive_profile() -> HouseholdProfile:
    return HouseholdProfile(
        state="OH",
        household_size=2,
        monthly_gross_income=2345.67,
        monthly_earned_income=1750,
        is_pregnant=True,
        has_disability=True,
        has_elderly_or_disabled=True,
        adult_age=34,
        receives_ssdi=True,
        months_on_ssdi=30,
        disability_diagnosis_match="Multiple sclerosis",
        monthly_medical_expenses=412,
        monthly_housing_cost=1100,
        liquid_assets=640,
    )


# --- #7: a screening writes nothing to the database


def _row_counts(engine) -> dict[str, int]:
    with engine.connect() as conn:
        return {
            table: conn.execute(
                text(f'SELECT COUNT(*) FROM "{table}"')
            ).scalar_one()
            for table in inspect(engine).get_table_names()
        }


def _stub_llm(monkeypatch, router):
    profile = _sensitive_profile()
    monkeypatch.setattr(
        router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state=profile.state,
            household_size=profile.household_size,
            monthly_gross_income=profile.monthly_gross_income,
            monthly_earned_income=profile.monthly_earned_income,
            is_pregnant=True,
            adult_age=34,
            receives_ssdi=True,
            months_on_ssdi=30,
            has_elderly_or_disabled=True,
        ),
    )
    monkeypatch.setattr(
        router.supplemental_mod,
        "extract_supplemental",
        lambda n: SupplementalFacts(
            has_disability=True,
            monthly_medical_expenses=412,
            monthly_housing_cost=1100,
            liquid_assets=640,
        ),
    )
    monkeypatch.setattr(
        router.explain_mod,
        "explain",
        lambda profile, determinations: Explanation(
            intro="intro", sections=[], closing=""
        ),
    )
    monkeypatch.setattr(
        router.resource_search, "search_for_gaps", lambda p, d: []
    )


@pytest.mark.parametrize("path", ["/api/v1/screen", "/screen"])
def test_a_screening_writes_nothing_to_any_table(monkeypatch, path):
    """End to end with the LLM passes stubbed: every table, same rows."""
    from app.db import engine
    from app.main import app
    from app.routers import api_v1
    from app.routers import screen as screen_router

    _stub_llm(monkeypatch, api_v1 if path.startswith("/api") else screen_router)

    with TestClient(app) as client:
        before = _row_counts(engine)
        if path.startswith("/api"):
            resp = client.post(path, json={"narrative": STORY})
            assert resp.json()["complete"] is True
        else:
            resp = client.post(
                path,
                data={"narrative": STORY, "round_num": 2, "confirmed": "1"},
            )
        after = _row_counts(engine)

    assert resp.status_code == 200
    assert "SNAP" in resp.text
    assert after == before


def test_no_model_stores_screenings():
    from sqlmodel import SQLModel

    import app.models  # noqa: F401  (register tables)

    assert set(SQLModel.metadata.tables) == {"disabilitycondition"}


# --- #6: Tavily only ever sees program names, a fixed need, the state


class RecordingTavily:
    def __init__(self):
        self.queries: list[str] = []

    def search(self, query, max_results, search_depth):
        self.queries.append(query)
        return {"results": [{"title": "t", "url": "https://x", "content": ""}]}


def _allowed_queries(state: str, program_names: list[str]) -> set[str]:
    allowed = {
        resource_search._need_query(need, state) for need in need_category.Need
    }
    for name in program_names:
        allowed.add(resource_search._formal_query(name, state))
        allowed.add(resource_search._community_query(name, state))
    allowed.add(resource_search._community_query("veterans", state))
    allowed.add(
        f"VA disability, pension, and other veterans benefits in {state}"
    )
    return allowed


def test_every_tavily_query_comes_from_fixed_wording(monkeypatch):
    fake = RecordingTavily()
    monkeypatch.setattr(resource_search, "_get_client", lambda: fake)
    monkeypatch.setattr(
        need_category, "classify", lambda q: need_category.Need.health_care
    )

    determinations = [
        Determination(
            program="snap",
            program_name="SNAP",
            status=Status.undetermined,
            reasons=["Jane's income is $2,345"],
            apply_url="https://example.com",
            data_vintage="2026",
            source_url="https://example.com",
        )
    ]
    profile = _sensitive_profile().model_copy(update={"is_veteran": True})
    resource_search.search_for_gaps(profile, determinations)
    resource_search.search_for_question(STORY, profile.state)

    assert fake.queries, "expected searches to run"
    allowed = _allowed_queries(profile.state, ["SNAP"])
    assert [q for q in fake.queries if q not in allowed] == []
    for query in fake.queries:
        for value in PERSONAL_VALUES:
            assert value.lower() not in query.lower()


# --- Logs never carry an exception's message


def test_log_failure_withholds_the_exception_message(caplog):
    logger = logging.getLogger("test.privacy")
    try:
        raise ValueError(f"input_value='{STORY}'")
    except ValueError:
        with caplog.at_level(logging.ERROR):
            privacy.log_failure(logger, "intake failed")

    assert "intake failed: ValueError (message withheld)" in caplog.text
    assert "Jane" not in caplog.text
    assert "sclerosis" not in caplog.text


def test_client_libraries_never_log_at_debug():
    from app.logging_config import QUIET_LOGGERS, configure_logging

    configure_logging()
    for name in QUIET_LOGGERS:
        assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING
