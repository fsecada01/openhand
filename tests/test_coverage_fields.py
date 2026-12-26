"""What each result checked and did not check (E1-T1, issue #11).

The lists are built per result: a screen that stops early must not claim
the checks it never reached.
"""

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.engine import eitc, medicaid, medicare, snap
from app.engine.runner import evaluate
from app.llm import explain
from app.main import app
from app.schemas import (
    Explanation,
    ExplanationSection,
    HouseholdProfile,
    Status,
)

AS_OF = date(2026, 12, 1)
STALE = date(2031, 1, 1)
CASES = json.loads(
    (Path(__file__).parent / "eval_households.json").read_text("utf-8")
)["cases"]


def _profile(**overrides) -> HouseholdProfile:
    base: dict[str, Any] = dict(
        state="OH", household_size=3, monthly_gross_income=2_000
    )
    base.update(overrides)
    return HouseholdProfile(**base)


def _result(program: str, as_of: date = AS_OF, **overrides):
    results = evaluate(_profile(**overrides), as_of=as_of)
    return next(d for d in results if d.program == program)


def _text(items: list[str]) -> str:
    return " | ".join(items).lower()


def test_every_eval_result_says_what_it_did_not_check():
    for case in CASES:
        profile = HouseholdProfile(**case["profile"])
        as_of = date.fromisoformat(case["as_of"])
        for det in evaluate(profile, as_of=as_of):
            assert det.not_modeled, (case["name"], det.program)
            for items in (det.modeled, det.not_modeled):
                assert len(items) == len(set(items)), (case["name"], items)


@pytest.mark.parametrize("module", [snap, medicare, eitc])
def test_each_program_module_exports_its_standing_limits(module):
    assert module.META.not_modeled


def test_medicaid_exports_limits_for_each_of_its_programs():
    ids = {medicaid.ADULT[0], medicaid.CHILDREN[0], medicaid.PREGNANT[0]}
    assert set(medicaid.META) == ids
    assert all(meta.not_modeled for meta in medicaid.META.values())


def test_stale_results_claim_no_checks():
    results = evaluate(_profile(num_children=1), as_of=STALE)
    stale = [d for d in results if d.data_stale]
    assert stale
    for det in stale:
        assert det.modeled == []
        assert "anything about your household" in _text(det.not_modeled)


# --- SNAP ------------------------------------------------------------


@pytest.mark.parametrize("state", ["AK", "HI"])
def test_snap_without_tables_claims_no_checks(state):
    assert _result("snap", state=state).modeled == []


def test_snap_stopped_by_savings_did_not_check_income():
    det = _result("snap", state="TN", liquid_assets=50_000)
    assert "savings" in _text(det.modeled)
    assert "income" not in _text(det.modeled)
    assert "income" in _text(det.not_modeled)


def test_snap_over_the_first_limit_did_not_estimate_deductions():
    det = _result(
        "snap", monthly_gross_income=9_000, has_elderly_or_disabled=False
    )
    assert "first income limit" in _text(det.modeled)
    assert "second income limit" not in _text(det.modeled)


def test_snap_lists_the_costs_it_was_given():
    det = _result("snap", monthly_housing_cost=900)
    assert "rent or mortgage" in _text(det.modeled)
    assert "utility costs" not in _text(det.modeled)
    assert "costs you didn't share" in _text(det.not_modeled)


def test_snap_says_when_the_age_and_disability_question_was_not_answered():
    unasked = _result("snap", monthly_gross_income=9_000)
    answered = _result("snap", has_elderly_or_disabled=False)
    assert "60 or older" in _text(unasked.not_modeled)
    assert "60 or older" not in _text(answered.not_modeled)


def test_snap_claims_the_work_rule_only_when_it_looked():
    may = _result("snap", monthly_gross_income=1_000)
    no = _result(
        "snap", monthly_gross_income=9_000, has_elderly_or_disabled=False
    )
    assert "3-month work rule may apply" in _text(may.modeled)
    assert "3-month work rule may apply" not in _text(no.modeled)


# --- Medicaid, Medicare, EITC ----------------------------------------


def test_medicaid_non_expansion_adult_did_not_check_income():
    det = _result("medicaid_adult", state="TX")
    assert "expanded medicaid" in _text(det.modeled)
    assert "income" not in _text(det.modeled)


def test_medicaid_expansion_adult_checked_income():
    assert "income" in _text(_result("medicaid_adult").modeled)


def test_medicare_lists_only_the_facts_its_path_used():
    by_age = _result("medicare_disability", adult_age=70)
    unknown_months = _result("medicare_disability", receives_ssdi=True)
    assert "65" in _text(by_age.modeled)
    assert "ssdi" not in _text(by_age.modeled)
    assert "how many months" not in _text(unknown_months.modeled)
    assert "how long" in _text(unknown_months.not_modeled)


def test_eitc_without_work_income_checked_nothing_else():
    det = _result("eitc", monthly_earned_income=0)
    assert det.modeled == ["Whether you have income from work"]


def test_eitc_says_which_facts_were_not_shared():
    det = _result("eitc", num_children=0)
    assert "investment income" in _text(det.not_modeled)
    assert "your age" in _text(det.not_modeled)
    shared = _result("eitc", adult_age=30, annual_investment_income=100)
    assert "investment income" in _text(shared.modeled)
    assert "your age" not in _text(shared.not_modeled)


def test_results_admit_that_all_income_was_assumed_to_be_work():
    assumed = _result("eitc", num_children=1)
    stated = _result("eitc", num_children=1, monthly_earned_income=2_000)
    assert "from work (you didn't say)" in _text(assumed.not_modeled)
    assert "from work (you didn't say)" not in _text(stated.not_modeled)


def test_medicare_says_whether_age_was_known():
    unknown = _result("medicare_disability", receives_ssdi=True)
    known = _result("medicare_disability", receives_ssdi=True, adult_age=40)
    assert "your age" in _text(unknown.not_modeled)
    assert "65 or older" in _text(known.modeled)


def test_medicaid_non_expansion_adult_says_income_was_not_compared():
    det = _result("medicaid_adult", state="TX")
    assert "your income" in _text(det.not_modeled)


def test_snap_says_medical_costs_were_left_out_for_younger_households():
    det = _result(
        "snap", has_elderly_or_disabled=False, monthly_medical_expenses=300
    )
    assert "medical costs (they only count" in _text(det.not_modeled)


def test_medicaid_work_rule_wording_stays_true_after_2027_begins():
    det = _result("medicaid_adult")
    assert "due to start" not in _text(det.not_modeled)


def test_a_combined_snap_result_keeps_elderly_only_checks_conditional():
    det = _result("snap", monthly_gross_income=3_800)
    assert det.status.value == "possibly_eligible"
    assert "medical costs for a member" not in _text(det.modeled)
    assert "after snap takes off" not in _text(det.modeled)
    assert "in case that's you" in _text(det.modeled)


def test_medicare_does_not_claim_to_know_about_ssdi_nobody_mentioned():
    det = _result("medicare_disability", has_als_or_esrd=True)
    assert "whether you get ssdi" not in _text(det.modeled)
    assert "none was counted" in _text(det.not_modeled)


@pytest.mark.parametrize("program", ["medicare_disability", "eitc"])
def test_stated_ages_that_are_not_yours_are_not_called_unsaid(program):
    det = _result(program, adult_ages=[70, 72], receives_ssdi=True)
    assert "your age (you didn't say" not in _text(det.not_modeled)
    assert "which age is yours" in _text(det.not_modeled)


@pytest.mark.parametrize("answer", [True, False])
def test_snap_lists_the_age_and_disability_answer_it_used(answer):
    det = _result("snap", has_elderly_or_disabled=answer)
    assert "60 or older or has a disability" in _text(det.modeled)


# --- API and explain pass --------------------------------------------


def test_api_results_carry_the_lists():
    payload = {
        "state": "OH",
        "household_size": 3,
        "monthly_gross_income": 2_000,
    }
    with TestClient(app) as client:
        body = client.post("/api/v1/evaluate", json=payload).json()
    assert body
    for det in body:
        assert det["not_modeled"]
        assert "modeled" in det


def test_the_lists_are_not_sent_to_the_explain_model(monkeypatch):
    sent = {}

    profile = _profile()
    determinations = evaluate(profile, as_of=AS_OF)
    # One section per program, as the explanation guard (#15) expects.
    summary = Explanation(
        intro="Hi.",
        sections=[
            ExplanationSection(heading=d.program_name, points=["See below."])
            for d in determinations
        ],
        closing="Bye.",
    )

    def parse(**kwargs):
        sent.update(kwargs)
        return SimpleNamespace(parsed_output=summary)

    client = SimpleNamespace(messages=SimpleNamespace(parse=parse))
    monkeypatch.setattr(explain, "get_client", lambda: client)
    explain.explain(profile, determinations)
    content = sent["messages"][0]["content"]
    assert "not_modeled" not in content
    assert '"modeled"' not in content


# --- from proctor's review ------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        # fails the gross test unless the household is elderly/disabled
        dict(monthly_gross_income=3_500, monthly_housing_cost=2_000),
        # fails the general savings limit, not the elderly one
        dict(state="TN", liquid_assets=4_000, monthly_housing_cost=900),
    ],
)
def test_snap_either_way_result_lists_what_the_other_reading_checked(
    overrides,
):
    det = _result("snap", **overrides)
    assert det.status.value == "possibly_eligible"
    missed = _text(det.not_modeled)
    assert "first income limit" not in missed
    assert "already decides" not in missed
    assert "income comes from a job" in missed
    checked = _text(det.modeled)
    assert "income and any costs you shared" in checked
    assert "in case that's you" in checked


@pytest.mark.parametrize("ages", [dict(adult_age=70), dict(adult_ages=[64])])
def test_snap_does_not_say_you_didnt_say_after_an_age_of_60(ages):
    det = _result("snap", household_size=1, **ages)
    line = next(x for x in det.not_modeled if "60 or older" in x)
    assert "you didn't say" not in line
    assert "age you gave" in line


def test_snap_only_names_costs_that_could_have_counted():
    det = _result(
        "snap", has_elderly_or_disabled=False, monthly_housing_cost=900
    )
    line = next(x for x in det.not_modeled if x.startswith("Costs you"))
    assert "utilities" in line
    assert "rent" not in line
    assert "medical" not in line


def test_snap_elderly_path_names_no_second_limit():
    det = _result("snap", has_elderly_or_disabled=True)
    assert "net income limit" in _text(det.modeled)
    assert "second" not in _text(det.modeled)


def test_medicaid_says_the_screener_did_not_compare_income():
    det = _result("medicaid_adult", state="WI")
    missed = _text(det.not_modeled)
    assert "turn on it" not in missed
    assert "doesn't check your state's adult income limits" in missed


@pytest.mark.parametrize(
    "overrides, words",
    [
        ({}, "as someone not filing jointly"),
        (
            dict(filing_status="head_of_household"),
            "as someone not filing jointly",
        ),
        (dict(filing_status="married_joint"), "as married filing jointly"),
    ],
)
def test_eitc_names_the_filing_status_it_used(overrides, words):
    det = _result("eitc", num_children=1, **overrides)
    assert words in _text(det.modeled)


def test_snap_either_way_no_still_lists_what_applies_to_everyone():
    det = _result(
        "snap", monthly_gross_income=9_000, monthly_medical_expenses=300
    )
    assert det.status.value == "likely_ineligible"
    checked = _text(det.modeled)
    assert "first income limit" in checked
    assert "in case that's you" in checked
    assert "medical costs for a member" not in checked
    assert "net income limit" not in checked
    assert "first income limit)" not in _text(det.not_modeled)


def test_snap_either_way_result_counts_household_size():
    det = _result("snap", state="TN", liquid_assets=4_000)
    assert "how many people" in _text(det.modeled)


@pytest.mark.parametrize(
    "program", ["snap", "medicaid_adult", "medicaid_chip_children", "eitc"]
)
def test_s_corp_results_say_other_household_income_was_left_out(program):
    owner = dict(
        num_children=1,
        is_self_employed=True,
        business_structure="s_corp",
        monthly_w2_wages_from_business=1_000,
    )
    det = _result(program, **owner)
    assert "besides your s-corp pay" in _text(det.not_modeled)
    plain = _result(program, num_children=1)
    assert "s-corp" not in _text(plain.not_modeled)


@pytest.mark.parametrize(
    "pay",
    [
        {"monthly_w2_wages_from_business": 0},
        {"monthly_k1_distributions": 2_000},
    ],
)
def test_an_s_corp_no_for_lack_of_wages_says_what_was_left_out(pay):
    det = _result(
        "eitc", is_self_employed=True, business_structure="s_corp", **pay
    )
    assert det.status == Status.likely_ineligible
    assert "besides your s-corp pay" in _text(det.not_modeled)
