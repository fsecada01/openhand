"""The check on the AI-written summary (E1-T5, issue #15). Every
explanation here is made up; nothing calls a live model."""

import logging
import re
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


# --- from proctor's review ------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "There is no doubt you qualify.",
        "There's no question you are eligible.",
        "Not only do you qualify, so do your kids.",
        "Not just that, you qualify.",
    ],
)
def test_a_nearby_negation_that_does_not_deny_is_still_a_claim(line):
    assert "eligibility_claim" in _problems(line)


@pytest.mark.parametrize(
    "line",
    [
        "Find out what you qualify for.",
        "See which programs you qualify for.",
        "Do you qualify?",
        "Does your family qualify?",
        "Apply to see if you or your children qualify.",
        "Ask whether you and your kids are eligible.",
        "This is no guarantee.",
        "Nothing is guaranteed.",
        "We can't say for sure that you qualify.",
        "Only the office can decide that you are eligible.",
    ],
)
def test_wording_that_claims_nothing_is_allowed(line):
    assert _problems(line) == set()


@pytest.mark.parametrize(
    "line",
    [
        "Your rent is $900 and 2 kids live with you.",
        "You pay $900 to 1 landlord.",
        "You pay $900 in rent.",
        "You bring in $2,000 and 3 people live there.",
    ],
)
def test_a_count_after_a_dollar_figure_is_not_money(line):
    assert "dollar_figure" not in _problems(line)


@pytest.mark.parametrize(
    "line",
    [
        "You could get as much as $2,000.",
        "SNAP could give you $2,000 a month.",
        "The program may pay you up to $900.",
        "That is a benefit of $2,000.",
        "That means $2,000 in benefits.",
        "You might see 5,000/month.",
        "It comes to 5,000 monthly.",
    ],
)
def test_more_ways_of_making_up_a_benefit_are_rejected(line):
    assert "dollar_figure" in _problems(line)


def _two_reading_eitc():
    owner = HouseholdProfile(
        state="OH",
        household_size=1,
        monthly_gross_income=1_500,
        is_self_employed=True,
        monthly_gross_receipts=500,
    )
    return owner, evaluate(owner, as_of=date(2026, 12, 1))


def test_either_credit_of_a_two_reading_result_may_be_quoted():
    owner, results = _two_reading_eitc()
    eitc = next(d for d in results if d.program == "eitc")
    amounts = re.findall(r"about (\$[\d,]+)", " ".join(eitc.reasons))
    assert len(set(amounts)) == 2
    for amount in amounts:
        said = Explanation(
            intro=f"You could get about {amount}.",
            sections=[
                ExplanationSection(heading=d.program_name, points=["Apply."])
                for d in results
            ],
            closing="",
        )
        assert guard.problems(said, results, owner) == []


def test_an_acronym_in_brackets_will_do_as_a_heading():
    names = [d.program_name for d in RESULTS]
    names = ["EITC" if "(EITC)" in n else n for n in names]
    assert "EITC" in names
    assert _problems(headings=names) == set()


@pytest.mark.parametrize(
    "line",
    [
        "These are estimates, not a decision or a guarantee.",
        "This is not a final decision that you qualify.",
        "This is not a promise or a guarantee.",
        "We do not make any promise or guarantee.",
        "If approved, you will get a card in the mail.",
        "If you qualify, you will get a letter about $0.",
        "Once the office approves you, you will get $0 until then.",
        "You would qualify if your income were lower.",
        "You'd be eligible if you were older.",
    ],
)
def test_a_hedge_further_from_the_claim_is_still_a_hedge(line):
    assert "eligibility_claim" not in _problems(line)


@pytest.mark.parametrize(
    "line",
    [
        "Don't worry, this is guaranteed.",
        "There is nothing to fear: help is guaranteed.",
        "Not only that, it is guaranteed.",
        "You automatically qualify.",
        "You are automatically eligible.",
        "Your kids totally qualify.",
        "You should be eligible.",
        "You would be eligible.",
        "You'd qualify.",
        "If you have kids, you will get $2,000.",
    ],
)
def test_more_ways_of_saying_you_qualify_are_rejected(line):
    assert "eligibility_claim" in _problems(line)


@pytest.mark.parametrize(
    "line",
    [
        "You bring in $2,000 and 138% is the line.",
        "You bring in $2,000 to 130 percent of the line.",
        "You bring in $2,000 and 2026 rules apply.",
        "You bring in $2,000 and 120 hours of work.",
    ],
)
def test_a_percent_a_year_or_hours_after_a_figure_is_not_money(line):
    assert "dollar_figure" not in _problems(line)


@pytest.mark.parametrize(
    "line",
    [
        "Your benefit could be $2,000 a month.",
        "Your credit could be worth $2,000.",
        "SNAP may be worth $2,000.",
        "Your SNAP benefit is $2,000.",
        "The aid might be about $900.",
    ],
)
def test_a_benefit_that_could_be_a_figure_must_be_an_estimate(line):
    assert "dollar_figure" in _problems(line)


def test_a_hedged_payment_of_the_estimate_may_be_shown():
    estimate = next(d.estimated_benefit for d in RESULTS if d.program == "snap")
    amount = re.search(r"\$[\d,]+", estimate)[0]
    line = f"If approved, you will get up to {amount} a month."
    assert _problems(line) == set()


def _family_eitc():
    family = HouseholdProfile(
        state="OH",
        household_size=3,
        monthly_gross_income=2_000,
        num_children=2,
        adult_age=30,
    )
    return family, evaluate(family, as_of=date(2026, 12, 1))


def _payment_problems(line, profile, results):
    text = _explanation(line, headings=[d.program_name for d in results])
    return guard.problems(text, results, profile)


def test_the_most_a_credit_can_be_is_not_the_persons_estimate():
    family, results = _family_eitc()
    benefit = next(d for d in results if d.program == "eitc").estimated_benefit
    estimate, maximum = re.findall(r"\$[\d,]+", benefit)
    said = f"You could get about {estimate}."
    assert _payment_problems(said, family, results) == []
    said = f"You could get up to {maximum}."
    assert _payment_problems(said, family, results) == ["dollar_figure"]


def test_a_tax_deduction_is_not_a_benefit():
    owner = HouseholdProfile(
        state="OH",
        household_size=2,
        monthly_gross_income=4_000,
        num_children=1,
        is_self_employed=True,
        monthly_gross_receipts=3_000,
        monthly_earned_income=2_000,
    )
    results = evaluate(owner, as_of=date(2026, 12, 1))
    deduction = re.search(
        r"tax \(about (\$[\d,]+) a year", str([d.reasons for d in results])
    )[1]
    said = f"You could get about {deduction}."
    assert _payment_problems(said, owner, results) == ["dollar_figure"]


@pytest.mark.parametrize(
    "line",
    [
        "You don't pay rent so you qualify.",
        "If you don't have insurance you qualify.",
        "Don't worry - help is guaranteed.",
        "Don't worry \u2013 it is guaranteed.",
        "You don't pay rent so it is guaranteed.",
        "What a relief you qualify.",
    ],
)
def test_a_negation_about_something_else_does_not_deny(line):
    assert "eligibility_claim" in _problems(line)


@pytest.mark.parametrize(
    "line",
    [
        "The office decides how much food help you qualify for.",
        "See which food programs you qualify for.",
        "Learn what kind of help you qualify for.",
        "If it turns out you qualify, apply.",
        "It is not certain you qualify.",
        "This does not mean you are eligible.",
        "We cannot promise you qualify.",
        "We can't be sure you qualify.",
        "No one can say you qualify until you apply.",
        "Don't assume you'll be approved.",
        "It's not guaranteed that you qualify.",
    ],
)
def test_more_careful_wording_is_allowed(line):
    assert "eligibility_claim" not in _problems(line)


def test_a_limit_said_as_much_as_is_not_a_payment():
    assert not guard._stated_benefits(
        "You can have as much as $3,000 in the bank."
    )


@pytest.mark.parametrize(
    "line",
    [
        "You'll qualify for SNAP.",
        "You'll definitely qualify.",
        "You're going to qualify.",
        "Your kids are going to qualify.",
        "Your daughter qualifies for CHIP.",
        "Your son is eligible.",
        "Your baby will be eligible.",
        "You and your spouse qualify.",
        "You qualify even if you work.",
    ],
)
def test_more_subjects_and_tenses_are_still_claims(line):
    assert "eligibility_claim" in _problems(line)


@pytest.mark.parametrize(
    "line",
    [
        "You are eligible if your income is under the limit.",
        "You qualify for this only if you apply.",
        "You will get $0 a month if you're approved.",
        "You'll get $0 once you are accepted.",
        "It doesn't look like you qualify.",
        "It doesn't seem you are eligible.",
        "It is unlikely you will qualify.",
        "Apply for the help you qualify for.",
        "These are the programs you may or may not know you qualify for.",
    ],
)
def test_conditions_and_doubts_are_not_claims(line):
    assert "eligibility_claim" not in _problems(line)


@pytest.mark.parametrize(
    "line",
    [
        "You could get a $2,000 credit.",
        "You could receive an extra $2,000.",
        "You may get an additional $900.",
    ],
)
def test_an_article_before_a_made_up_payment_does_not_hide_it(line):
    assert "dollar_figure" in _problems(line)
