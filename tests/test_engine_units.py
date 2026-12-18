"""Unit tests for individual program screens and the architecture
rule that the engine package never touches the LLM layer.
"""

from pathlib import Path

import pytest

from app.engine import eitc, medicaid, medicare, snap, thresholds
from app.schemas import HouseholdProfile, Status


def profile(**kw) -> HouseholdProfile:
    base = {
        "state": "OH",
        "household_size": 1,
        "monthly_gross_income": 1000,
    }
    base.update(kw)
    return HouseholdProfile(**base)


def _screen_fy2027(profile: HouseholdProfile):
    return snap.screen(profile, thresholds.SNAP_YEARS["FY2027"])


TY2026 = thresholds.EITC_YEARS["TY2026"]


# --- architecture guard ------------------------------------------------


def test_engine_never_imports_llm():
    engine_dir = Path(snap.__file__).parent
    for py in engine_dir.glob("*.py"):
        source = py.read_text()
        assert "anthropic" not in source, f"LLM import in {py.name}"
        assert "app.llm" not in source, f"LLM import in {py.name}"


# --- thresholds --------------------------------------------------------


def test_fpl_2026_contiguous():
    assert thresholds.fpl_annual(1, "OH") == 15_960
    assert thresholds.fpl_annual(4, "OH") == 33_000
    assert thresholds.fpl_annual(1, "AK") == 19_950
    assert thresholds.fpl_annual(1, "HI") == 18_360


def test_snap_limit_extends_past_8():
    assert (
        thresholds.snap_limit(
            thresholds.SNAP_GROSS_MONTHLY,
            thresholds.SNAP_GROSS_EACH_ADDITIONAL,
            10,
        )
        == 6_037 + 2 * 616
    )


# --- SNAP ---------------------------------------------------------------


def test_snap_gross_fail():
    d = _screen_fy2027(
        profile(monthly_gross_income=2_000, has_elderly_or_disabled=False)
    )
    assert d.status == Status.likely_ineligible


def test_snap_elderly_skips_gross_test():
    d = _screen_fy2027(
        profile(
            monthly_gross_income=1_400,
            monthly_earned_income=0,
            has_elderly_or_disabled=True,
        )
    )
    assert d.status == Status.likely_eligible


# --- EITC ---------------------------------------------------------------


def test_eitc_requires_earned_income():
    d = eitc.screen(profile(monthly_earned_income=0), TY2026)
    assert d.status == Status.likely_ineligible


def test_eitc_childless_age_gate():
    d = eitc.screen(profile(monthly_gross_income=1_000, adult_age=22), TY2026)
    assert d.status == Status.likely_ineligible


def test_eitc_investment_income_gate():
    d = eitc.screen(
        profile(annual_investment_income=12_500, adult_age=30), TY2026
    )
    assert d.status == Status.likely_ineligible


# --- Medicare disability -------------------------------------------------


def test_medicare_absent_without_disability_signal():
    assert medicare.screen(profile(adult_age=30)) is None


def test_medicare_ssdi_waiting_period_boundary():
    d24 = medicare.screen(profile(receives_ssdi=True, months_on_ssdi=24))
    d23 = medicare.screen(profile(receives_ssdi=True, months_on_ssdi=23))
    assert d24.status == Status.likely_eligible
    assert d23.status == Status.likely_ineligible


def test_medicare_als_waiver():
    d = medicare.screen(profile(receives_ssdi=True, has_als_or_esrd=True))
    assert d.status == Status.likely_eligible


def test_medicare_disabled_without_ssdi_points_to_pathway():
    d = medicare.screen(profile(has_elderly_or_disabled=True))
    assert d.status == Status.undetermined
    assert any("SSDI" in r for r in d.reasons)


# --- SNAP: shelter/dependent-care/medical deductions ---------------------


def test_snap_shelter_deduction_uncapped_flips_elderly_household():
    baseline = _screen_fy2027(
        profile(
            monthly_gross_income=1_600,
            monthly_earned_income=0,
            has_elderly_or_disabled=True,
        )
    )
    assert baseline.status == Status.undetermined

    with_shelter = _screen_fy2027(
        profile(
            monthly_gross_income=1_600,
            monthly_earned_income=0,
            has_elderly_or_disabled=True,
            monthly_housing_cost=800,
            monthly_utility_cost=100,
        )
    )
    assert with_shelter.status == Status.likely_eligible


def test_snap_shelter_deduction_capped_for_non_elderly():
    d = _screen_fy2027(
        profile(
            household_size=8,
            monthly_gross_income=5_867,
            monthly_earned_income=0,
            monthly_housing_cost=3_000,
            monthly_utility_cost=1_000,
        )
    )
    # Even after the (capped, non-elderly) shelter deduction, net
    # income stays above the size-8 net limit.
    assert d.status == Status.possibly_eligible


def test_snap_dependent_care_deduction_flips_result():
    baseline = _screen_fy2027(
        profile(monthly_gross_income=1_600, monthly_earned_income=0)
    )
    assert baseline.status == Status.possibly_eligible

    with_dependent_care = _screen_fy2027(
        profile(
            monthly_gross_income=1_600,
            monthly_earned_income=0,
            monthly_dependent_care_cost=100,
        )
    )
    assert with_dependent_care.status == Status.likely_eligible


def test_snap_medical_deduction_only_over_floor_for_elderly():
    d = _screen_fy2027(
        profile(
            monthly_gross_income=1_600,
            monthly_earned_income=0,
            has_elderly_or_disabled=True,
            monthly_medical_expenses=135,
        )
    )
    assert d.status == Status.likely_eligible


# --- SNAP: asset test ------------------------------------------------------


def test_snap_asset_test_fails_in_covered_state():
    d = _screen_fy2027(
        profile(
            state="KS",
            monthly_gross_income=800,
            monthly_earned_income=800,
            liquid_assets=5_000,
        )
    )
    assert d.status == Status.likely_ineligible
    assert any("asset" in r.lower() for r in d.reasons)


def test_snap_asset_test_ignored_outside_covered_states():
    d = _screen_fy2027(
        profile(
            monthly_gross_income=800,
            monthly_earned_income=800,
            liquid_assets=50_000,
        )
    )
    assert d.status == Status.likely_eligible


# --- SNAP: self-employment -------------------------------------------------


def test_snap_self_employed_sole_prop_uses_net_income():
    d = _screen_fy2027(
        profile(
            monthly_gross_income=5_000,
            is_self_employed=True,
            monthly_gross_receipts=5_000,
            monthly_business_expenses=4_200,
        )
    )
    assert d.status == Status.likely_eligible


def test_snap_self_employed_s_corp_uses_magi_style_income():
    # A stale/rough monthly_gross_income (as first volunteered) must
    # not silently outrank the more precise W-2 + K-1 breakdown
    # gathered later — SNAP should agree with Medicaid/EITC on the
    # same household's income, not use a different, unreconciled
    # figure just because it's an S-Corp.
    d = _screen_fy2027(
        profile(
            monthly_gross_income=10_000,
            is_self_employed=True,
            business_structure="s_corp",
            monthly_w2_wages_from_business=800,
            monthly_k1_distributions=0,
        )
    )
    assert d.status == Status.likely_eligible


def test_snap_self_employed_s_corp_k1_still_counts_toward_income_test():
    d = _screen_fy2027(
        profile(
            monthly_gross_income=1_000,
            is_self_employed=True,
            business_structure="s_corp",
            monthly_w2_wages_from_business=1_000,
            monthly_k1_distributions=4_000,
        )
    )
    assert d.status == Status.likely_ineligible


# --- Medicaid: MAGI + dedicated disability question -----------------------


def test_medicaid_magi_s_corp_uses_wages_plus_distributions():
    d = medicaid.screen_adult(
        profile(
            state="OH",
            monthly_gross_income=5_000,
            business_structure="s_corp",
            monthly_w2_wages_from_business=1_000,
            monthly_k1_distributions=200,
        )
    )
    assert d.status == Status.likely_eligible


def test_medicaid_magi_sole_prop_uses_net_profit():
    d = medicaid.screen_adult(
        profile(
            state="OH",
            monthly_gross_income=5_000,
            is_self_employed=True,
            monthly_gross_receipts=5_000,
            monthly_business_expenses=4_500,
        )
    )
    assert d.status == Status.likely_eligible


def test_medicaid_non_expansion_disability_gets_dedicated_reason():
    d = medicaid.screen_adult(
        profile(state="TX", monthly_gross_income=2_000, has_disability=True)
    )
    assert d.status == Status.undetermined
    assert any("disability" in r.lower() for r in d.reasons)


# --- EITC: self-employment + qualifying-child caveat -----------------------


def test_eitc_s_corp_excludes_k1_from_earned_income():
    d = eitc.screen(
        profile(
            monthly_gross_income=3_000,
            business_structure="s_corp",
            monthly_w2_wages_from_business=0,
            monthly_k1_distributions=3_000,
            adult_age=30,
        ),
        TY2026,
    )
    assert d.status == Status.likely_ineligible
    assert any("income from work" in r for r in d.reasons)


def test_eitc_s_corp_distributions_still_count_toward_income_limit():
    d = eitc.screen(
        profile(
            monthly_gross_income=5_500,
            business_structure="s_corp",
            monthly_w2_wages_from_business=500,
            monthly_k1_distributions=5_000,
            adult_age=30,
        ),
        TY2026,
    )
    assert d.status == Status.likely_ineligible


def test_eitc_qualifying_child_caveat_present():
    d = eitc.screen(
        profile(monthly_gross_income=1_000, num_children=1, adult_age=30),
        TY2026,
    )
    assert d.status == Status.likely_eligible
    assert any("relationship" in r.lower() for r in d.reasons)


def test_eitc_qualifying_child_caveat_absent_without_children():
    d = eitc.screen(
        profile(monthly_gross_income=1_000, num_children=0, adult_age=30),
        TY2026,
    )
    assert not any("relationship" in r.lower() for r in d.reasons)


# --- EITC: credit estimate (26 U.S.C. 32(a)) -------------------------------
# Expected amounts are worked by hand from Rev. Proc. 2025-32 sec. 4.06
# and the statutory credit and phaseout percentages.


def _oh_parent(monthly: int) -> HouseholdProfile:
    """A head of household in Ohio with two children, earning `monthly`."""
    return profile(
        household_size=3,
        monthly_gross_income=monthly,
        monthly_earned_income=monthly,
        num_children=2,
        filing_status="head_of_household",
        adult_age=34,
    )


def test_eitc_phase_in_estimate():
    # $16,800 a year x 40% = $6,720, below the $7,316 maximum.
    d = eitc.screen(_oh_parent(1_400), TY2026)
    assert d.status == Status.likely_eligible
    assert d.estimated_benefit.startswith("about $6,720 ")
    assert "$7,316" in d.estimated_benefit


def test_eitc_plateau_pays_the_maximum():
    # $20,400 is past the $18,290 earned income amount and under the
    # $23,890 phaseout threshold.
    d = eitc.screen(_oh_parent(1_700), TY2026)
    assert d.estimated_benefit.startswith("about $7,316 ")


def test_eitc_phaseout_estimate_head_of_household():
    # $7,316 - 21.06% x ($40,200 - $23,890) = $3,881.11
    d = eitc.screen(_oh_parent(3_350), TY2026)
    assert d.estimated_benefit.startswith("about $3,881 ")


def test_eitc_phaseout_estimate_married_joint():
    # $7,316 - 21.06% x ($40,200 - $31,160) = $5,412.18
    d = eitc.screen(
        profile(
            household_size=4,
            monthly_gross_income=3_350,
            monthly_earned_income=3_350,
            num_children=2,
            filing_status="married_joint",
            adult_age=34,
        ),
        TY2026,
    )
    assert d.estimated_benefit.startswith("about $5,412 ")


def test_eitc_tables_are_internally_consistent():
    """Each published amount follows from the statutory percentages.

    Catches a mistyped table value: the maximum credit is the earned
    income amount times the credit rate, and the credit reaches $0 at
    the completed phaseout amount (both to within the IRS's rounding).
    """
    for year in thresholds.EITC_YEARS.values():
        for kids, b in year.brackets.items():
            assert (
                abs(b.earned_income_amount * b.credit_rate - b.max_credit) <= 1
            ), (
                year.vintage,
                kids,
            )
            for start, done in (
                (b.phaseout_start, b.completed_phaseout),
                (b.phaseout_start_mfj, b.completed_phaseout_mfj),
            ):
                zero_at = start + b.max_credit / b.phaseout_rate
                assert abs(zero_at - done) <= 1, (year.vintage, kids, done)


def test_eitc_credit_that_rounds_to_zero_is_ineligible():
    # $58,628.40 is just under the $58,629 completed phaseout:
    # $7,316 - 21.06% x ($58,628.40 - $23,890) = $0.09, which rounds to $0.
    d = eitc.screen(_oh_parent(4_885.70), TY2026)
    assert d.status == Status.likely_ineligible
    assert d.estimated_benefit is None
    assert any("works out to $0" in r for r in d.reasons)


def test_eitc_limit_uses_earned_income_when_larger_than_agi():
    # The credit phases out on AGI or earned income, whichever is
    # larger, so $60,000 earned is over the $58,629 limit even when the
    # income figure used for AGI is lower.
    d = eitc.screen(
        profile(
            household_size=3,
            monthly_gross_income=1_000,
            monthly_earned_income=5_000,
            num_children=2,
            filing_status="head_of_household",
            adult_age=34,
        ),
        TY2026,
    )
    assert d.status == Status.likely_ineligible
    assert any("$60,000 is above the $58,629 limit" in r for r in d.reasons)


def test_eitc_wording_uses_singular_for_one_child():
    d = eitc.screen(
        profile(monthly_gross_income=1_000, num_children=1, adult_age=30),
        TY2026,
    )
    assert "the most for 1 qualifying child is $4,427" in d.estimated_benefit
    assert any("1 qualifying child." in r for r in d.reasons)


def test_eitc_wording_without_children():
    d = eitc.screen(
        profile(monthly_gross_income=1_000, num_children=0, adult_age=30),
        TY2026,
    )
    assert "the most for no qualifying children is $664" in d.estimated_benefit


# --- EITC: self-employment tax ---------------------------------------------
# Net earnings are 92.35% of net profit; half of the 15.3% tax on them
# (7.064775% of net profit) comes off both earned income and AGI.


def _oh_sole_proprietor(monthly_net: float) -> HouseholdProfile:
    """A head of household in Ohio with two children and a sole
    proprietorship netting `monthly_net` ($500 a month of expenses)."""
    return profile(
        household_size=3,
        monthly_gross_income=monthly_net,
        num_children=2,
        filing_status="head_of_household",
        adult_age=34,
        is_self_employed=True,
        business_structure="sole_proprietor",
        monthly_gross_receipts=monthly_net + 500,
        monthly_business_expenses=500,
    )


def test_half_self_employment_tax():
    # $18,000 x 92.35% x 15.3% / 2 = $1,271.66
    deduction = eitc.half_self_employment_tax(_oh_sole_proprietor(1_500))
    assert deduction == pytest.approx(1_271.6595)


def test_eitc_self_employed_phase_in():
    # ($18,000 - $1,271.66) x 40% = $6,691.34
    d = eitc.screen(_oh_sole_proprietor(1_500), TY2026)
    assert d.estimated_benefit.startswith("about $6,691 ")
    assert any("about $1,272 a year" in r for r in d.reasons)


def test_eitc_self_employed_phaseout():
    # $42,000 - $2,967.21 = $39,032.79
    # $7,316 - 21.06% x ($39,032.79 - $23,890) = $4,126.93
    d = eitc.screen(_oh_sole_proprietor(3_500), TY2026)
    assert d.estimated_benefit.startswith("about $4,127 ")


def test_eitc_self_employment_deduction_can_bring_income_under_limit():
    # $62,400 of profit is over the $58,629 limit, but less the
    # $4,408.42 deduction it is $57,991.58:
    # $7,316 - 21.06% x ($57,991.58 - $23,890) = $134.21
    d = eitc.screen(_oh_sole_proprietor(5_200), TY2026)
    assert d.status == Status.likely_eligible
    assert d.estimated_benefit.startswith("about $134 ")


def test_no_self_employment_tax_under_400_of_net_earnings():
    # $360 x 92.35% = $332.46, under $400, so no tax and no deduction:
    # $360 x 40% = $144.
    p = _oh_sole_proprietor(30)
    assert eitc.half_self_employment_tax(p) == 0
    assert eitc.screen(p, TY2026).estimated_benefit.startswith("about $144 ")


def test_s_corp_wages_carry_no_self_employment_deduction():
    p = profile(
        household_size=3,
        monthly_gross_income=1_400,
        num_children=2,
        filing_status="head_of_household",
        adult_age=34,
        is_self_employed=True,
        business_structure="s_corp",
        monthly_w2_wages_from_business=1_400,
        monthly_k1_distributions=0,
    )
    assert eitc.half_self_employment_tax(p) == 0
    assert eitc.screen(p, TY2026).estimated_benefit.startswith("about $6,720 ")


def test_wage_earners_carry_no_self_employment_deduction():
    assert eitc.half_self_employment_tax(_oh_parent(1_400)) == 0
