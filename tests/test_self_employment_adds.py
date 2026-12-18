"""Net self-employment income is ADDED to other income (#85).

`monthly_gross_income` is the household's all-in monthly total before
taxes, with business income counted at gross receipts. When receipts
are also stated, the business is netted inside that total:

    counted = (total - receipts) + (receipts - expenses)

SNAP (7 CFR 273.11(a)(2)(i)), Medicaid MAGI (42 CFR 435.603(e)) and
the EITC all count wages and net business profit together. Households
are invented. Thresholds: FY2027 SNAP, 2026 FPL, TY2026 EITC.
"""

import datetime

import pytest

from app.engine import eitc, evaluate, medicaid, thresholds
from app.schemas import (
    BusinessStructure,
    HouseholdProfile,
    IntakeFacts,
    Status,
    SupplementalFacts,
)

AS_OF = datetime.date(2027, 2, 1)
TY2026 = thresholds.EITC_YEARS["TY2026"]


def household(**kw) -> HouseholdProfile:
    base = {
        "state": "OH",
        "household_size": 3,
        "monthly_gross_income": 3_300,
        "num_children": 2,
        "filing_status": "head_of_household",
        "adult_age": 34,
        "has_elderly_or_disabled": False,
        "monthly_gross_receipts": 500,
        "monthly_business_expenses": 200,
        "business_structure": BusinessStructure.sole_proprietor,
    }
    base.update(kw)
    return HouseholdProfile(**base)


def result(profile: HouseholdProfile, program: str):
    return next(d for d in evaluate(profile, AS_OF) if d.program == program)


# --- the profile figures ---------------------------------------------------


@pytest.mark.parametrize("flag", [True, None])
def test_wages_plus_side_business_adds_net_to_the_rest(flag):
    # $3,500 total = $3,000 other + $500 receipts; net is $400.
    p = household(
        monthly_gross_income=3_500,
        monthly_business_expenses=100,
        is_self_employed=flag,
    )
    assert p.magi_income_monthly == 3_400
    assert p.eitc_earned_income_monthly == 3_400


def test_stated_earned_income_is_taken_to_include_the_receipts():
    # Earned $3,500 includes the $500 receipts, so $3,000 is other
    # earned income and the $400 net is added to it.
    p = household(
        monthly_gross_income=3_500,
        monthly_earned_income=3_500,
        monthly_business_expenses=100,
    )
    assert p.eitc_earned_income_monthly == 3_400
    # Earned of $3,000 reads as $2,500 other + $500 receipts, so the
    # screen never counts more earned income than it was told about.
    p = household(
        monthly_gross_income=3_500,
        monthly_earned_income=3_000,
        monthly_business_expenses=100,
    )
    assert p.eitc_earned_income_monthly == 2_900


def test_total_below_receipts_means_only_the_business_was_stated():
    # A sole proprietor who gives $1,500 (their net) as the total, with
    # $2,000 receipts and $500 expenses, has $1,500 of income, not $0.
    p = household(
        monthly_gross_income=1_500,
        monthly_gross_receipts=2_000,
        monthly_business_expenses=500,
    )
    assert p.magi_income_monthly == 1_500
    assert p.eitc_earned_income_monthly == 1_500


def test_no_receipts_leaves_the_stated_total_alone():
    p = household(monthly_gross_receipts=None, monthly_business_expenses=None)
    assert p.magi_income_monthly == 3_300
    assert p.eitc_earned_income_monthly == 3_300


# --- hand-verified results, one per program --------------------------------


def test_snap_adds_net_business_income_to_wages():
    """OH, 3 people: $2,800 other + ($500 - $200) = $3,100, over the
    $2,960 gross limit. Judged on the $300 net alone it passed.
    """
    d = result(household(is_self_employed=True), "snap")
    assert d.status == Status.likely_ineligible
    assert any("$3,100" in r for r in d.reasons)


def test_snap_issue_example_counts_all_3500():
    d = result(
        household(
            state="CA",
            monthly_gross_income=3_500,
            monthly_earned_income=3_000,
            monthly_business_expenses=0,
            is_self_employed=True,
        ),
        "snap",
    )
    assert d.status == Status.likely_ineligible
    assert any("$3,500" in r for r in d.reasons)


def test_snap_takes_business_expenses_off_the_stated_total():
    """$3,000 total with $500 receipts and $100 expenses is $2,900,
    under the $2,960 gross limit. The flag was never stated; the
    receipts themselves are the evidence of a business.
    """
    d = result(
        household(
            monthly_gross_income=3_000,
            monthly_business_expenses=100,
            monthly_earned_income=3_000,
        ),
        "snap",
    )
    assert d.status == Status.likely_eligible
    assert any("$2,900" in r for r in d.reasons)


def test_snap_unsure_how_much_is_earned_still_counts_net_as_earned():
    """$1,700 total with $400 receipts and no expenses, earned unstated.

    All earned: 1,700 - 217 - 0.2 x 1,700 = $1,143 (within $1,330).
    Only the $400 of business income earned:
    1,700 - 217 - 0.2 x 400 = $1,403 (above $1,330).
    The business net is earned either way, so the pessimistic reading
    keeps its 20% deduction.
    """
    d = result(
        household(
            household_size=1,
            num_children=0,
            filing_status="single",
            monthly_gross_income=1_700,
            monthly_gross_receipts=400,
            monthly_business_expenses=0,
        ),
        "snap",
    )
    assert d.status == Status.possibly_eligible
    text = " ".join(d.reasons)
    assert "$1,143" in text
    assert "$1,403" in text


def test_medicaid_adds_net_business_income_to_wages():
    """OH, 3 people: 2026 FPL is (15,960 + 2 x 5,680) / 12 = $2,276.67 a
    month, so 138% is $3,141.84. $3,000 other + ($500 - $100) = $3,400
    is over it. Judged on the $400 net alone it was under.
    """
    p = household(
        monthly_gross_income=3_500,
        monthly_business_expenses=100,
        is_self_employed=True,
    )
    assert medicaid.screen_adult(p).status == Status.likely_ineligible
    # Children: 200% of FPL is $4,553.33, so $3,400 is well inside.
    kids = medicaid.screen_children(p)
    assert kids is not None
    assert kids.status == Status.likely_eligible


def test_eitc_adds_net_business_income_to_wages():
    """OH, head of household, 2 children, TY2026: $4,800 other +
    ($500 - $200) = $5,100 a month, $61,200 a year. Half of SE tax is
    $3,600 x 0.9235 x 0.153 / 2 = $254.33, leaving $60,945.67, over the
    $58,629 limit. Judged on the net alone it earned a credit.
    """
    p = household(monthly_gross_income=5_300, is_self_employed=True)
    assert eitc.half_self_employment_tax(p) == pytest.approx(254.33, abs=0.01)
    d = eitc.screen(p, TY2026)
    assert d.status == Status.likely_ineligible
    assert any("$60,946" in r for r in d.reasons)


# --- explicit "not self-employed" switches the business off ----------------


def test_explicit_not_self_employed_ignores_the_receipts():
    p = household(
        monthly_gross_income=3_500,
        monthly_business_expenses=100,
        is_self_employed=False,
    )
    assert p.self_employment_net_monthly is None
    assert p.magi_income_monthly == 3_500
    assert p.eitc_earned_income_monthly == 3_500
    assert eitc.half_self_employment_tax(p) == 0


# --- S-Corp owner with receipts only ----------------------------------------


@pytest.mark.parametrize("flag", [None, True, False])
def test_s_corp_receipts_alone_are_not_the_owners_income(flag):
    """CA, 1 person, $1,500 stated; the company took in $4,000.

    SNAP, Medicaid MAGI and EITC all read the stated $1,500: inside the
    $1,729 SNAP gross limit, the $1,835.40 (138% of $1,330) Medicaid
    limit, and the childless EITC range. EITC earned income is
    $18,000 against a $19,540 limit.
    """
    p = HouseholdProfile(
        state="CA",
        household_size=1,
        monthly_gross_income=1_500,
        monthly_earned_income=1_500,
        has_elderly_or_disabled=False,
        adult_age=30,
        business_structure=BusinessStructure.s_corp,
        monthly_gross_receipts=4_000,
        monthly_business_expenses=0,
        is_self_employed=flag,
    )
    assert p.magi_income_monthly == 1_500
    assert p.eitc_earned_income_monthly == 1_500
    assert eitc.half_self_employment_tax(p) == 0
    assert result(p, "snap").status == Status.likely_eligible
    assert result(p, "medicaid_adult").status == Status.likely_eligible
    assert result(p, "eitc").status == Status.likely_eligible


def test_s_corp_wages_and_distributions_still_split():
    p = household(
        business_structure=BusinessStructure.s_corp,
        monthly_gross_income=9_000,
        monthly_w2_wages_from_business=1_200,
        monthly_k1_distributions=300,
    )
    assert p.magi_income_monthly == 1_500
    assert p.eitc_earned_income_monthly == 1_200


# --- one meaning for monthly_gross_income, said where the LLM reads it ----


def test_prompts_and_schemas_give_gross_income_one_meaning():
    from app.llm import intake, supplemental
    from app.schemas import IntakeFacts, SupplementalSelfEmploymentFacts

    assert "GROSS RECEIPTS" in intake.SYSTEM
    assert "never subtract" in intake.SYSTEM.lower()
    fields = IntakeFacts.model_fields
    assert "gross receipts" in fields["monthly_gross_income"].description
    receipts = SupplementalSelfEmploymentFacts.model_fields[
        "monthly_gross_receipts"
    ]
    assert "Already counted inside monthly_gross_income" in (
        receipts.description
    )
    assert "never net" in supplemental.SYSTEM
    # The API field carries the same meaning for direct callers.
    api = HouseholdProfile.model_fields["monthly_gross_income"]
    assert "already included" in api.description


def test_intake_prompt_names_s_corp_only_in_the_exception():
    """The "convert whatever total" bullet used to list S-Corp too, so
    "my S-Corp makes $200K" could be read as $16,667 of income."""
    from app.llm import intake

    bullet = intake.SYSTEM.split("- Self-employment, contractor")[1]
    bullet = bullet.split("\n- ")[0]
    assert "but not an S-Corp" in bullet
    assert "(S-Corp," not in bullet


def test_se_tax_is_not_taken_on_more_than_the_counted_income():
    """Total $1,000 under receipts of $5,000: only $1,000 is counted,
    so the deductible half of SE tax comes off $1,000 a month, not off
    the $5,000 net (which would be about $4,238 a year)."""
    p = household(
        monthly_gross_income=1_000,
        monthly_gross_receipts=5_000,
        monthly_business_expenses=0,
        is_self_employed=True,
    )
    assert p.magi_income_monthly == 1_000
    # $12,000 a year x 0.9235 x 0.153 / 2
    assert eitc.half_self_employment_tax(p) == pytest.approx(847.7, abs=0.1)


# --- a phase-2 round that adds a business ---------------------------------


def _carried(**kw) -> HouseholdProfile:
    """A carried profile with wages only: $3,000 a month, no business."""
    return household(
        monthly_gross_income=3_000,
        monthly_gross_receipts=None,
        monthly_business_expenses=None,
        business_structure=None,
        **kw,
    )


def _business_round(**kw) -> SupplementalFacts:
    return SupplementalFacts(
        is_self_employed=True,
        business_structure=BusinessStructure.sole_proprietor,
        monthly_gross_receipts=500,
        monthly_business_expenses=200,
        **kw,
    )


@pytest.mark.parametrize("round_total", [None, 500])
def test_round_adding_a_business_keeps_the_carried_wages(round_total):
    """The carried $3,000 never held the new $500 of receipts. Whether
    the round leaves the total null or reports only the business, the
    household is $3,000 wages + $300 net = $3,300."""
    facts = IntakeFacts(monthly_gross_income=round_total)
    merged = _carried().updated_with(facts, _business_round())
    assert merged.monthly_gross_income == 3_500
    assert merged.magi_income_monthly == 3_300
    assert merged.eitc_earned_income_monthly == 3_300


def test_round_adding_a_business_raises_a_carried_earned_figure_too():
    merged = _carried(monthly_earned_income=3_000).updated_with(
        IntakeFacts(), _business_round()
    )
    assert merged.monthly_earned_income == 3_500
    assert merged.eitc_earned_income_monthly == 3_300


def test_round_total_above_the_receipts_is_trusted_as_the_all_in_figure():
    merged = _carried().updated_with(
        IntakeFacts(monthly_gross_income=3_800), _business_round()
    )
    assert merged.monthly_gross_income == 3_800
    assert merged.magi_income_monthly == 3_600


def test_carried_business_without_receipts_is_not_counted_twice():
    """The total already said it included the business, so the receipts
    that arrive later are inside it, not on top of it."""
    carried = _carried(is_self_employed=True)
    merged = carried.updated_with(IntakeFacts(), _business_round())
    assert merged.monthly_gross_income == 3_000
    assert merged.magi_income_monthly == 2_800


def test_corrected_receipts_move_the_total_by_the_difference():
    carried = household(monthly_gross_income=3_500)  # receipts 500
    merged = carried.updated_with(
        IntakeFacts(), SupplementalFacts(monthly_gross_receipts=800)
    )
    assert merged.monthly_gross_income == 3_800


def test_round_adding_an_s_corp_does_not_touch_the_total():
    merged = _carried().updated_with(
        IntakeFacts(),
        SupplementalFacts(
            is_self_employed=True,
            business_structure=BusinessStructure.s_corp,
            monthly_gross_receipts=9_000,
        ),
    )
    assert merged.monthly_gross_income == 3_000


def test_round_with_no_receipts_leaves_the_totals_alone():
    merged = _carried().updated_with(
        IntakeFacts(), SupplementalFacts(monthly_housing_cost=900)
    )
    assert merged.monthly_gross_income == 3_000
