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
from app.schemas import Explanation, HouseholdProfile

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
    assert "gross income limit" in _text(det.modeled)
    assert "deductions" not in _text(det.modeled)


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

    def parse(**kwargs):
        sent.update(kwargs)
        summary = Explanation(intro="Hi.", sections=[], closing="Bye.")
        return SimpleNamespace(parsed_output=summary)

    client = SimpleNamespace(messages=SimpleNamespace(parse=parse))
    monkeypatch.setattr(explain, "get_client", lambda: client)
    profile = _profile()
    explain.explain(profile, evaluate(profile, as_of=AS_OF))
    content = sent["messages"][0]["content"]
    assert "not_modeled" not in content
    assert '"modeled"' not in content
