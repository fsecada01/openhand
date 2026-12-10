"""What a screening leaves behind, and what reaches the search provider.

Tickets #6 and #7: no story, health fact, age or exact amount is saved,
and no word the person typed reaches Tavily.
"""

import json
import logging

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import privacy
from app.llm import need_category
from app.models import ScreeningSummary
from app.schemas import (
    Determination,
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

# Values from STORY or the profile below that must never be saved.
NEVER_SAVED = [
    "Jane",
    "Doe",
    "jane.doe",
    "867",
    "5309",
    "123-45-6789",
    "Elm",
    "Springfield",
    "sclerosis",
    "pregnan",
    "ssdi",
    "412",
    "2345",
    "1750",
    "medicaid_pregnant",
    "medicare_disability",
    "reason",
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


# --- #7: every profile field is flagged, and only flagged facts persist


def test_every_profile_field_has_a_persist_flag():
    unflagged = [
        name
        for name in HouseholdProfile.model_fields
        if privacy.persist_flag(name) not in {"keep", "band", "drop"}
    ]
    assert unflagged == [], (
        "Give these HouseholdProfile fields a persist flag "
        "(KEEP, BAND or DROP in app.schemas): " + ", ".join(unflagged)
    )


def test_every_band_field_has_a_banding_rule():
    band_fields = {
        name
        for name in HouseholdProfile.model_fields
        if privacy.persist_flag(name) == "band"
    }
    assert band_fields == set(privacy.BANDS)


@pytest.mark.parametrize(
    "field",
    [
        "is_pregnant",
        "has_disability",
        "has_elderly_or_disabled",
        "receives_ssdi",
        "months_on_ssdi",
        "has_als_or_esrd",
        "disability_diagnosis_match",
        "monthly_medical_expenses",
        "adult_age",
        "monthly_earned_income",
        "liquid_assets",
        "monthly_housing_cost",
    ],
)
def test_health_facts_ages_and_amounts_are_dropped(field):
    assert privacy.persist_flag(field) == "drop"


def test_household_facts_keep_only_coarse_values():
    facts = privacy.household_facts(_sensitive_profile())

    assert facts == {
        "state": "OH",
        "household_size": "2",
        "monthly_gross_income": "2000-2999",
        "num_children": "0",
        "filing_status": "single",
        "is_veteran": False,
        "is_self_employed": False,
        "business_structure": None,
    }


@pytest.mark.parametrize(
    ("income", "band"),
    [
        (0, "0"),
        (1, "0-999"),
        (999.99, "0-999"),
        (1000, "1000-1999"),
        (4999, "4000-4999"),
        (5000, "5000+"),
        (250000, "5000+"),
    ],
)
def test_income_is_saved_only_as_a_range(income, band):
    profile = HouseholdProfile(
        state="OH", household_size=1, monthly_gross_income=income
    )
    assert privacy.household_facts(profile)["monthly_gross_income"] == band


def test_large_households_are_capped():
    profile = HouseholdProfile(
        state="WY", household_size=14, num_children=9, monthly_gross_income=1
    )
    facts = privacy.household_facts(profile)
    assert facts["household_size"] == "6+"
    assert facts["num_children"] == "3+"


def test_health_gated_screens_are_not_saved():
    determinations = [
        Determination(
            program=program,
            program_name=program,
            status=Status.likely_eligible,
            reasons=["because Jane is pregnant"],
            apply_url="https://example.com",
            data_vintage="2026",
            source_url="https://example.com",
        )
        for program in ("snap", "medicaid_pregnant", "medicare_disability")
    ]
    summary = privacy.summarize(_sensitive_profile(), determinations, "x")
    assert summary.outcomes == {"snap": "likely_eligible"}


def test_a_screening_saves_nothing_sensitive(monkeypatch):
    """End to end through /api/v1/screen with the LLM passes stubbed."""
    from app.db import engine
    from app.main import app
    from app.routers import api_v1

    profile = _sensitive_profile()
    monkeypatch.setattr(
        api_v1.intake,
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
        api_v1.supplemental_mod,
        "extract_supplemental",
        lambda n: SupplementalFacts(
            has_disability=True,
            monthly_medical_expenses=412,
            monthly_housing_cost=1100,
            liquid_assets=640,
        ),
    )

    with TestClient(app) as client:
        resp = client.post("/api/v1/screen", json={"narrative": STORY})
    assert resp.status_code == 200
    assert resp.json()["complete"] is True

    with Session(engine) as session:
        row = session.exec(
            select(ScreeningSummary).order_by(ScreeningSummary.id.desc())
        ).first()
    assert row is not None
    saved = json.dumps(row.model_dump(mode="json")).lower()
    leaked = [value for value in NEVER_SAVED if value.lower() in saved]
    assert leaked == []
    assert set(row.model_dump()) == {
        "id",
        "created_on",
        "engine_version",
        "facts",
        "outcomes",
    }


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
        for value in NEVER_SAVED[:9]:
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
