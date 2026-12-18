"""SNAP must not turn an unstated fact into a firm answer.

Households are invented. Covers the elderly/disabled flag, earned
income, the S-Corp path, SSDI, and the elderly/disabled ceiling.
"""

import datetime

from app.engine import eitc, evaluate
from app.schemas import (
    BusinessStructure,
    HouseholdProfile,
    IntakeExtraction,
    IntakeFacts,
    Status,
    SupplementalFacts,
)

AS_OF = datetime.date(2026, 12, 14)


def snap(intake, sup=None):
    p = IntakeExtraction(**intake).to_profile(SupplementalFacts(**(sup or {})))
    d = next(d for d in evaluate(p, AS_OF) if d.program == "snap")
    return d


def snap_status(profile):
    return next(
        d for d in evaluate(profile, AS_OF) if d.program == "snap"
    ).status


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
    assert p.snap_elderly_or_disabled is True


def test_ssdi_is_not_stored_as_a_stated_fact():
    p = HouseholdProfile(**oh(1_800), receives_ssdi=True)
    assert p.has_elderly_or_disabled is None


def test_correcting_ssdi_in_a_later_round_undoes_the_disability():
    first = HouseholdProfile(
        **oh(2_000, monthly_earned_income=0), receives_ssdi=True
    )
    later = first.updated_with(IntakeFacts(receives_ssdi=False))
    assert later.snap_elderly_or_disabled is None
    fresh = HouseholdProfile(**oh(2_000, monthly_earned_income=0))
    assert snap_status(later) == snap_status(fresh)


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


# --- wages plus a side business, flag never stated -------------------------


def test_unstated_self_employment_flag_does_not_drop_wages():
    """$3,000 of wages plus $500 of business receipts is not $500.

    7 CFR 273.11(a)(2)(i) adds net self-employment income to other
    earned income. The $3,500 total already holds the $500 receipts,
    with no expenses, so the household is judged on $3,000 plus $500
    of net, above the CA limit for 3, whatever the flag says.
    """
    d = snap(
        {
            "state": "CA",
            "household_size": 3,
            "monthly_gross_income": 3_500,
            "monthly_earned_income": 3_000,
            "has_elderly_or_disabled": False,
        },
        {"monthly_gross_receipts": 500, "monthly_business_expenses": 0},
    )
    assert d.status == Status.likely_ineligible
    assert any("$3,500" in r for r in d.reasons)


def test_s_corp_with_unstated_wages_is_not_a_firm_no_under_the_ceiling():
    # Wages unstated are not $0: with them stated as all earned the
    # household is undetermined, so the ceiling must not decide it.
    kw = {"has_elderly_or_disabled": True, "monthly_gross_income": 2_900}
    d = snap(
        {"state": "NY", "household_size": 1, **kw},
        {"is_self_employed": True, "business_structure": "s_corp"},
    )
    # The readings are undetermined (all earned) and ceiling-ineligible
    # (none earned); the collapse reports the former, not a firm no.
    assert d.status == Status.undetermined
    stated = snap(
        {"state": "NY", "household_size": 1, **kw},
        {
            "is_self_employed": True,
            "business_structure": "s_corp",
            "monthly_w2_wages_from_business": 2_900,
        },
    )
    assert stated.status == Status.undetermined


def test_s_corp_with_stated_zero_wages_still_gets_no_earned_deduction():
    d = snap(
        {
            "state": "NY",
            "household_size": 1,
            "monthly_gross_income": 2_900,
            "has_elderly_or_disabled": True,
        },
        {
            "is_self_employed": True,
            "business_structure": "s_corp",
            "monthly_w2_wages_from_business": 0,
            "monthly_k1_distributions": 2_900,
        },
    )
    assert d.status == Status.likely_ineligible


def test_s_corp_owner_who_stated_earned_income_is_not_asked_again():
    """Wages and distributions unstated, but earned income was stated.

    The plain-income path takes the stated figure at face value; the
    S-Corp path must too, not hedge on how much is from work.
    """

    def status(**kw):
        return snap(
            oh(1_700, has_elderly_or_disabled=False, **kw),
            {"business_structure": "s_corp"},
        )

    all_earned = status(monthly_earned_income=1_700)
    assert all_earned.status == Status.likely_eligible
    assert not any("from work" in r for r in all_earned.reasons)
    none_earned = status(monthly_earned_income=0)
    # $1,700 less the $217 standard deduction is $1,483 against $1,330.
    assert none_earned.status == Status.possibly_eligible
    assert not any("from work" in r for r in none_earned.reasons)
    unstated = status()
    assert unstated.status == Status.possibly_eligible
    assert any("from work" in r for r in unstated.reasons)


def test_s_corp_with_only_distributions_takes_no_earned_deduction():
    """K-1 distributions aren't earned income, so no 20% deduction.

    $1,500 of distributions, nothing else: net is $1,500 less the
    $217 standard deduction, $1,283. Treating it all as earned showed
    $983.
    """
    d = snap(
        {
            "state": "CA",
            "household_size": 1,
            "monthly_gross_income": 4_000,
            "has_elderly_or_disabled": False,
        },
        {"business_structure": "s_corp", "monthly_k1_distributions": 1_500},
    )
    assert d.status == Status.likely_eligible
    text = " ".join(d.reasons)
    assert "$1,283" in text
    assert "$983" not in text


def test_s_corp_with_only_distributions_flips_at_the_right_net_limit():
    # Net limit for 1 is $1,330, so distributions of $1,547 or less pass
    # on net income with no earned deduction. Above that, undisclosed
    # shelter costs could still bring net under the limit, so it is a
    # "maybe" until the gross limit ($1,729) is passed.
    def status(k1):
        return snap(
            {
                "state": "CA",
                "household_size": 1,
                "monthly_gross_income": 4_000,
                "has_elderly_or_disabled": False,
            },
            {"business_structure": "s_corp", "monthly_k1_distributions": k1},
        ).status

    assert status(1_547) == Status.likely_eligible
    assert status(1_548) == Status.possibly_eligible
    assert status(1_729) == Status.possibly_eligible
    assert status(1_730) == Status.likely_ineligible


def test_half_se_tax_agrees_with_the_s_corp_rule():
    """Neither an S-Corp owner nor someone who said they aren't
    self-employed owes self-employment tax on stated receipts.
    """
    base = {
        "state": "TX",
        "household_size": 2,
        "monthly_gross_income": 3_000,
        "num_children": 1,
        "business_structure": BusinessStructure.s_corp,
        "monthly_gross_receipts": 3_000,
        "monthly_business_expenses": 0,
    }
    said_no = HouseholdProfile(**base, is_self_employed=False)
    owner = HouseholdProfile(**base, is_self_employed=True)
    assert not said_no.uses_s_corp_income
    assert eitc.half_self_employment_tax(said_no) == 0
    assert owner.uses_s_corp_income
    assert eitc.half_self_employment_tax(owner) == 0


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


# --- two-reading collapse never beats either reading ---------------------


def test_collapse_for_elderly_with_neither_reading_eligible_is_undetermined():
    """Earned 3000 is undetermined, earned 0 is over the 2x ceiling.

    An SSDI-only household that didn't say how much is from work must
    not be reported above both of those readings.
    """
    d = snap(oh(3_000, receives_ssdi=True))
    assert d.status == Status.undetermined
    assert d.estimated_benefit is None
    stated_all = snap(
        oh(3_000, receives_ssdi=True, monthly_earned_income=3_000)
    )
    assert stated_all.status == Status.undetermined
    stated_none = snap(oh(3_000, receives_ssdi=True, monthly_earned_income=0))
    assert stated_none.status == Status.likely_ineligible


def test_collapse_keeps_possibly_eligible_when_one_reading_is_eligible():
    # Gross 1,900 for 1 in CA: all earned is likely_eligible, none
    # earned is undetermined. That is a real "maybe", so it stays one.
    d = snap(
        {
            "state": "CA",
            "household_size": 1,
            "monthly_gross_income": 1_900,
            "has_elderly_or_disabled": True,
        }
    )
    assert d.status == Status.possibly_eligible


# --- explicit "not self-employed" on an S-Corp profile -------------------


def test_s_corp_owner_saying_not_self_employed_ignores_the_receipts():
    """Settled in #85: an explicit "not self-employed" switches off
    every business adjustment, so SNAP, Medicaid MAGI and EITC all read
    the stated total, with no netting of expenses and no half of
    self-employment tax. Before, Medicaid and EITC read the receipts as
    a sole proprietor's net profit while SNAP read the stated total.
    An unset or True flag keeps the S-Corp wages.
    """
    base = {
        "state": "CA",
        "household_size": 2,
        "monthly_gross_income": 3_000,
        "business_structure": BusinessStructure.s_corp,
        "monthly_w2_wages_from_business": 1_800,
        "monthly_gross_receipts": 500,
        "monthly_business_expenses": 0,
    }
    said_no = HouseholdProfile(**base, is_self_employed=False)
    assert said_no.magi_income_monthly == 3_000
    assert said_no.eitc_earned_income_monthly == 3_000
    assert eitc.half_self_employment_tax(said_no) == 0
    for flag in (None, True):
        owner = HouseholdProfile(**base, is_self_employed=flag)
        assert owner.magi_income_monthly == 1_800
        assert owner.eitc_earned_income_monthly == 1_800
        assert eitc.half_self_employment_tax(owner) == 0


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


# --- S-Corp receipts are the company's revenue, not the owner's pay ---------


def test_s_corp_receipts_without_wages_or_k1_keep_the_stated_total():
    """Business receipts alone say nothing about what the owner takes
    home, so they must not replace the household's stated income.

    CA, 1 person, $1,500 stated; the company took in $4,000. Judged on
    the receipts this was a firm "no" over the $1,729 gross limit.
    """
    for flag in (None, True):
        sup = {
            "business_structure": "s_corp",
            "monthly_gross_receipts": 4_000,
            "monthly_business_expenses": 0,
        }
        if flag is not None:
            sup["is_self_employed"] = flag
        d = snap(
            {
                "state": "CA",
                "household_size": 1,
                "monthly_gross_income": 1_500,
                "monthly_earned_income": 1_500,
                "has_elderly_or_disabled": False,
            },
            sup,
        )
        assert d.status == Status.likely_eligible, flag
        assert any("$1,500" in r for r in d.reasons), flag
        assert not any("$4,000" in r for r in d.reasons), flag


def test_s_corp_wages_still_beat_the_stated_total():
    d = snap(
        {
            "state": "CA",
            "household_size": 1,
            "monthly_gross_income": 9_000,
            "has_elderly_or_disabled": False,
        },
        {
            "business_structure": "s_corp",
            "monthly_w2_wages_from_business": 1_200,
            "monthly_gross_receipts": 4_000,
        },
    )
    assert d.status == Status.likely_eligible
    assert any("$1,200" in r for r in d.reasons)


# --- SNAP "can't tell" still leads somewhere (round 4) ---------------------


def test_undetermined_snap_gets_a_next_step_but_other_programs_do_not():
    from app.engine import evaluate as run
    from app.ui import catalog

    p = IntakeExtraction(**oh(3_000, receives_ssdi=True)).to_profile(
        SupplementalFacts()
    )
    determinations = run(p, AS_OF)
    by_program = {d.program: d for d in determinations}
    assert by_program["snap"].status == Status.undetermined
    html = catalog.render("NextSteps", determinations=determinations)
    assert "Check SNAP" in html
    assert "Start the application" in html
    undetermined_others = [
        d.program_name
        for d in determinations
        if d.program != "snap" and d.status == Status.undetermined
    ]
    for name in undetermined_others:
        assert f"Check {name}" not in html


def test_next_steps_without_any_match_keeps_the_211_fallback():
    from app.engine import evaluate as run
    from app.ui import catalog

    p = HouseholdProfile(
        state="CA",
        household_size=1,
        monthly_gross_income=40_000,
        has_elderly_or_disabled=False,
    )
    html = catalog.render("NextSteps", determinations=run(p, AS_OF))
    assert "Check SNAP" not in html
    assert "Call 211" in html
