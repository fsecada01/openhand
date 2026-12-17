"""SNAP must not turn an unstated fact into a firm answer.

Households are invented. Covers the elderly/disabled flag, earned
income, the S-Corp path, SSDI, and the elderly/disabled ceiling.
"""

import datetime

from app.engine import evaluate
from app.schemas import (
    BusinessStructure,
    HouseholdProfile,
    IntakeExtraction,
    Status,
    SupplementalFacts,
)

AS_OF = datetime.date(2026, 12, 14)


def snap(intake, sup=None):
    p = IntakeExtraction(**intake).to_profile(SupplementalFacts(**(sup or {})))
    d = next(d for d in evaluate(p, AS_OF) if d.program == "snap")
    return d


def oh(income, **kw):
    return {
        "state": "OH",
        "household_size": 1,
        "monthly_gross_income": income,
        **kw,
    }


MO = {
    "state": "MO",
    "household_size": 2,
    "monthly_gross_income": 2_500,
    "monthly_earned_income": 2_500,
}


# --- elderly/disabled flag unasked (#79) ---------------------------------


def test_unasked_flag_over_gross_limit_is_not_a_firm_no():
    d = snap(MO)
    assert d.status == Status.possibly_eligible
    assert any("60 or older" in r for r in d.reasons)


def test_explicit_no_over_gross_limit_is_still_ineligible():
    d = snap({**MO, "has_elderly_or_disabled": False})
    assert d.status == Status.likely_ineligible


def test_explicit_yes_is_judged_on_net_income():
    d = snap({**MO, "has_elderly_or_disabled": True})
    assert d.status == Status.likely_eligible


def test_profile_keeps_none_for_unasked_flag():
    p = IntakeExtraction(**MO).to_profile()
    assert p.has_elderly_or_disabled is None


def test_unasked_flag_far_above_any_limit_stays_ineligible():
    d = snap(oh(100_000))
    assert d.status == Status.likely_ineligible


def test_unasked_flag_passing_gross_test_is_unchanged():
    d = snap(oh(1_000, monthly_earned_income=1_000))
    assert d.status == Status.likely_eligible


# --- disability facts (#80) ----------------------------------------------


def test_ssdi_implies_elderly_or_disabled():
    said = snap(oh(1_800, monthly_earned_income=0, receives_ssdi=True))
    flagged = snap(
        oh(1_800, monthly_earned_income=0, has_elderly_or_disabled=True)
    )
    assert said == flagged
    assert said.status != Status.likely_ineligible


def test_ssdi_overrides_a_contradicting_no():
    p = HouseholdProfile(
        **oh(1_800), receives_ssdi=True, has_elderly_or_disabled=False
    )
    assert p.has_elderly_or_disabled is True


def test_self_described_disability_is_not_auto_flipped_or_screened_no():
    d = snap(oh(2_000), {"has_disability": True})
    assert d.status == Status.possibly_eligible
    assert any("SSDI" in r for r in d.reasons)


def test_disability_with_explicit_no_flag_is_not_overridden():
    d = snap(oh(2_000, has_elderly_or_disabled=False), {"has_disability": True})
    assert d.status == Status.likely_ineligible


# --- earned income unstated (#81) ----------------------------------------


def test_unstated_earned_income_that_changes_result_is_possibly_eligible():
    # All earned: net 1,063 within 1,330. None earned: net above it.
    d = snap(oh(1_600))
    assert d.status == Status.possibly_eligible
    assert any("how much of your income" in r for r in d.reasons)


def test_stated_earned_income_decides():
    assert (
        snap(oh(1_600, monthly_earned_income=1_600)).status
        == Status.likely_eligible
    )
    assert (
        snap(oh(1_600, monthly_earned_income=0)).status
        == Status.possibly_eligible
    )


def test_unstated_earned_income_that_does_not_change_result_is_unchanged():
    assert snap(oh(1_000)).status == Status.likely_eligible


def test_earned_income_flip_points_for_household_of_one():
    # Flip at net limit + standard deduction, and at that / 0.8.
    below = snap(oh(1_547)).status
    above = snap(oh(1_548)).status
    assert below == Status.likely_eligible
    assert above == Status.possibly_eligible
    assert snap(oh(1_933)).status == Status.possibly_eligible


# --- S-Corp path (#82) ---------------------------------------------------

S_CORP = {
    "business_structure": "s_corp",
    "monthly_w2_wages_from_business": 800,
}


def test_s_corp_with_explicit_not_self_employed_uses_stated_income():
    d = snap(
        oh(2_000, monthly_earned_income=2_000, has_elderly_or_disabled=False),
        {**S_CORP, "is_self_employed": False},
    )
    assert d.status == Status.likely_ineligible


def test_s_corp_with_unmentioned_self_employment_still_uses_s_corp_wages():
    d = snap(oh(2_000), S_CORP)
    assert d.status == Status.likely_eligible


def test_s_corp_with_self_employed_true_uses_s_corp_wages():
    d = snap(oh(2_000), {**S_CORP, "is_self_employed": True})
    assert d.status == Status.likely_eligible


def test_medicaid_and_eitc_helpers_skip_s_corp_when_not_self_employed():
    base = {
        "state": "OH",
        "household_size": 1,
        "monthly_gross_income": 2_000,
        "business_structure": BusinessStructure.s_corp,
        "monthly_w2_wages_from_business": 800,
    }
    said_no = HouseholdProfile(**base, is_self_employed=False)
    never = HouseholdProfile(**base)
    assert said_no.magi_income_monthly == 2_000
    assert said_no.eitc_earned_income_monthly == 2_000
    assert never.magi_income_monthly == 800
    assert never.eitc_earned_income_monthly == 800


# --- elderly/disabled far above the limit (#83) --------------------------


def test_elderly_disabled_far_above_limit_is_ineligible():
    d = snap(oh(100_000, has_elderly_or_disabled=True))
    assert d.status == Status.likely_ineligible
    assert any("SNAP office" in r for r in d.reasons)


def test_elderly_disabled_near_limit_stays_undetermined():
    d = snap(
        oh(2_000, monthly_earned_income=2_000, has_elderly_or_disabled=True)
    )
    assert d.status == Status.undetermined


# --- wording --------------------------------------------------------------


def test_household_of_one_reads_person_not_people():
    d = snap(oh(1_000, monthly_earned_income=1_000))
    text = " ".join(d.reasons) + (d.estimated_benefit or "")
    assert "1 person" in text
    assert "1 people" not in text


def test_reasons_show_cents_when_rounded_figures_match():
    d = snap(
        oh(
            1_933.76,
            monthly_earned_income=1_933.76,
            has_elderly_or_disabled=True,
        )
    )
    text = " ".join(d.reasons)
    assert "$1,330.01 is above the $1,330.00" in text


def test_gross_limit_reason_shows_cents_just_over():
    d = snap(
        {
            "state": "OH",
            "household_size": 3,
            "monthly_gross_income": 2_960.01,
            "has_elderly_or_disabled": False,
        }
    )
    assert d.status == Status.likely_ineligible
    assert "$2,960.01" in " ".join(d.reasons)
