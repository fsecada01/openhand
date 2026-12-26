"""The check on the AI-written summary (E1-T5, issue #15). Every
explanation here is made up; nothing calls a live model."""

import logging
from datetime import date
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.engine.runner import evaluate
from app.llm import explain as explain_mod
from app.llm import guard
from app.main import app
from app.schemas import (
    Explanation,
    ExplanationSection,
    HouseholdProfile,
    IntakeExtraction,
    SupplementalFacts,
)

PROFILE = HouseholdProfile(
    state="OH",
    household_size=3,
    monthly_gross_income=2000,
    monthly_housing_cost=900,
    num_children=1,
)
RESULTS = evaluate(PROFILE, as_of=date(2026, 12, 1))


def _explanation(*extra: str, intro="Here is what we found.", headings=None):
    """A clean summary of RESULTS; `extra` lines join the first section."""
    headings = headings or [d.program_name for d in RESULTS]
    sections = [
        ExplanationSection(heading=h, points=["Use the apply link."])
        for h in headings
    ]
    sections[0].points.extend(extra)
    return Explanation(
        intro=intro,
        sections=sections,
        closing="Local mutual aid is still a great help.",
    )


def _problems(*args, **kwargs) -> set[str]:
    return set(guard.problems(_explanation(*args, **kwargs), RESULTS, PROFILE))


def test_a_faithful_summary_passes():
    assert _problems() == set()
    assert len(RESULTS) > 1


@pytest.mark.parametrize(
    "line",
    [
        "You may qualify.",
        "You might be eligible.",
        "You are likely eligible.",
        "The office decides if you qualify.",
        "Apply to see whether you are eligible.",
        "Ask if you're eligible.",
        "If you think you qualify, apply.",
        "You are not eligible based on this income.",
        "Benefits are not guaranteed.",
        "You will get a letter from the office.",
        "These are estimates, not a guarantee.",
        "Approval isn't guaranteed.",
        "No one can guarantee this.",
        "When you are approved, you get a card.",
        "Once you're approved, use the card at stores.",
        "Ask how much you qualify for.",
        "If you and your kids qualify, the office will say.",
        "Your children may qualify.",
    ],
)
def test_careful_wording_is_allowed(line):
    assert _problems(line) == set()


@pytest.mark.parametrize(
    "line",
    [
        "You qualify for this.",
        "Good news: you definitely qualify.",
        "You are eligible for help.",
        "You're now eligible.",
        "You\u2019re eligible.",
        "You will be eligible.",
        "You have qualified.",
        "Help is guaranteed.",
        "You are approved.",
        "You will get $2,000 a month.",
        "If you have kids, you qualify.",
        "Your children qualify for Medicaid.",
        "Your family is eligible.",
        "Your kids are now eligible.",
        "You and your kids qualify.",
        "You clearly qualify.",
        "You should qualify.",
        "Your household qualifies.",
    ],
)
def test_claims_of_eligibility_are_rejected(line):
    assert "eligibility_claim" in _problems(line)


def test_an_engine_sentence_repeated_word_for_word_is_allowed():
    senior = HouseholdProfile(
        state="OH",
        household_size=1,
        monthly_gross_income=900,
        adult_age=70,
        has_elderly_or_disabled=True,
    )
    results = evaluate(senior, as_of=date(2026, 12, 1))
    reason = next(
        r for d in results for r in d.reasons if "you qualify" in r.lower()
    )
    said = Explanation(
        intro=reason,
        sections=[
            ExplanationSection(heading=d.program_name, points=["Apply."])
            for d in results
        ],
        closing="",
    )
    assert guard.problems(said, results, senior) == []


def test_a_fragment_of_an_engine_sentence_is_still_a_claim():
    senior = HouseholdProfile(
        state="OH",
        household_size=1,
        monthly_gross_income=900,
        adult_age=70,
        has_elderly_or_disabled=True,
    )
    results = evaluate(senior, as_of=date(2026, 12, 1))
    said = Explanation(intro="You qualify", sections=[], closing="")
    assert "eligibility_claim" in guard.problems(said, results, senior)


@pytest.mark.parametrize(
    "line",
    [
        "Your rent is $900 and you bring in $2,000.",
        "That is 2,000 dollars a month.",
        "Your income of $2000.00 counts.",
        "You bring in 2,000 a month.",
        "SNAP may ask about 80 hours a month of work.",
    ],
)
def test_figures_from_the_profile_are_allowed(line):
    assert _problems(line) == set()


def test_figures_from_the_results_are_allowed():
    for det in RESULTS:
        for text in [*det.reasons, det.estimated_benefit or ""]:
            assert "dollar_figure" not in _problems(text), text


@pytest.mark.parametrize(
    "line",
    [
        "You could get $5,000.",
        "About 12,345 dollars a year.",
        "Up to $9k.",
        "Roughly $1.2 million.",
        "You could get $900 to 5,000.",
        "That could be 5,000 a month.",
        "Around 4,321 per year.",
        "Worth USD 5,000.",
        "Household size is $3.",
        "You could get $2,000 a month in help.",
        "You may receive up to $900.",
    ],
)
def test_made_up_figures_are_rejected(line):
    assert "dollar_figure" in _problems(line)


def test_a_made_up_figure_is_caught_in_the_intro():
    assert "dollar_figure" in _problems(intro="You could get $7,777.")


def test_a_heading_with_no_result_is_rejected():
    names = [d.program_name for d in RESULTS] + ["Section 8 Housing"]
    assert "unknown_heading" in _problems(headings=names)


def test_a_next_steps_heading_is_allowed():
    names = [d.program_name for d in RESULTS] + ["Next steps"]
    assert _problems(headings=names) == set()


def test_a_program_left_out_is_rejected():
    names = [d.program_name for d in RESULTS][1:]
    assert "missing_program" in _problems(headings=names)


def _mock_model(monkeypatch, explanation):
    client = MagicMock()
    client.messages.parse.return_value.parsed_output = explanation
    monkeypatch.setattr(explain_mod, "get_client", lambda: client)


def test_explain_refuses_to_return_a_rejected_summary(monkeypatch, caplog):
    _mock_model(monkeypatch, _explanation("You qualify for $5,000."))
    before = guard.rejection_count()
    with caplog.at_level(logging.WARNING), pytest.raises(guard.Rejected):
        explain_mod.explain(PROFILE, RESULTS)
    assert guard.rejection_count() == before + 1
    logged = caplog.text
    assert "dollar_figure" in logged and "eligibility_claim" in logged
    assert "5,000" not in logged and "You qualify" not in logged


def _mock_screening(monkeypatch, bad_line):
    from app.routers import api_v1, screen

    facts = IntakeExtraction(
        state="OH", household_size=3, monthly_gross_income=2000
    )
    for router in (api_v1, screen):
        monkeypatch.setattr(router.intake, "extract", lambda n, **_: facts)
        monkeypatch.setattr(
            router.supplemental_mod,
            "extract_supplemental",
            lambda n: SupplementalFacts(),
        )
        monkeypatch.setattr(
            router.resource_search, "search_for_gaps", lambda p, d: []
        )
    _mock_model(
        monkeypatch,
        Explanation(intro=bad_line, sections=[], closing=""),
    )


def test_the_page_shows_the_engine_results_without_the_prose(monkeypatch):
    _mock_screening(monkeypatch, "ZEBRA you qualify for $5,000.")
    with TestClient(app) as client:
        resp = client.post(
            "/screen",
            data={
                "narrative": "",
                "prior_narrative": "help",
                "round_num": 3,
                "finalize": "1",
            },
        )
        # Once #14 is in, a read-back comes before the report.
        if 'id="read-back"' in resp.text:
            from tests.readback import confirm_facts

            resp = confirm_facts(client, resp.text)
    assert "ZEBRA" not in resp.text
    assert "couldn&#39;t generate" in resp.text
    assert "SNAP" in resp.text


def test_the_api_returns_no_explanation_when_rejected(monkeypatch):
    _mock_screening(monkeypatch, "ZEBRA you qualify.")
    with TestClient(app) as client:
        resp = client.post("/api/v1/screen", json={"narrative": "help"})
    body = resp.json()
    assert body["explanation"] is None
    assert body["determinations"]
