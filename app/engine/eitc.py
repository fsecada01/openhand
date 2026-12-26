"""EITC screening against one tax year's parameters.

The runner picks the year from the validity windows in `thresholds`:
the tax year whose return the household will file next.
"""

from app.engine import thresholds as t
from app.engine.coverage import (
    Coverage,
    coverage_of,
    income_left_out,
    with_coverage,
)
from app.schemas import (
    Determination,
    FilingStatus,
    HouseholdProfile,
    Status,
)

APPLY_URL = (
    "https://www.irs.gov/credits-deductions/individuals/"
    "earned-income-tax-credit"
)

META = Coverage(
    not_modeled=(
        "Social Security numbers and immigration status",
        "Rules for married people who file separately",
        "Any state earned income credit",
        "Whether someone else can claim you as a dependent",
        "The exact amount your tax return will show",
    )
)
_WORK = "Whether you have income from work"
_INVESTMENT = "Your investment income against the IRS limit"
_NO_INVESTMENT = "Investment income (you didn't share any)"
_AGE = "Your age, because you have no qualifying children"
_NO_AGE = "Your age (you didn't say, and it matters without children)"
_WHICH_AGE = (
    "Your age (we couldn't tell which age is yours, and it matters "
    "without children)"
)
_TOTAL = "Your yearly income against the IRS limit for your number of children"
_AMOUNT = "An estimate of the credit amount"
_CHILD_TESTS = (
    "Each child's relationship, residency and age tests, including "
    "students under 24 and children with disabilities"
)
_NO_SPLIT = "How much of your income is from work (you didn't say)"


def estimate_credit(
    bracket: t.EitcBracket,
    annual_earned: float,
    annual_income: float,
    married_joint: bool,
) -> int:
    """Estimated credit in whole dollars (26 U.S.C. 32(a)).

    The credit builds at `credit_rate` on earned income up to the
    maximum, then is reduced by `phaseout_rate` on whichever is larger,
    AGI or earned income, above the phaseout threshold. The IRS's own
    table works in $50 bands, so a filed amount can differ by a few
    dollars; callers present this as "about".
    """
    credit = min(bracket.credit_rate * annual_earned, bracket.max_credit)
    start = (
        bracket.phaseout_start_mfj if married_joint else bracket.phaseout_start
    )
    over = max(annual_income, annual_earned) - start
    if over > 0:
        credit -= bracket.phaseout_rate * over
    return max(0, round(credit))


def half_self_employment_tax(profile: HouseholdProfile) -> float:
    """Annual deductible half of self-employment tax, or 0.

    Applies where net profit counts as earned income: gross receipts
    were reported, the business isn't an S-Corp (an S-Corp owner's W-2
    wages carry payroll tax, not self-employment tax, and K-1
    distributions carry neither), and the person didn't say they
    aren't self-employed.
    """
    if profile.uses_s_corp_income:
        return 0.0
    net_monthly = profile.self_employment_net_monthly
    if net_monthly is None:
        return 0.0
    # When the stated total is below the receipts only the total is
    # counted (see `receipts_exceed_stated_total`), so the business
    # can't be taxed on more than that.
    net_monthly = min(net_monthly, profile.magi_income_monthly)
    net_earnings = net_monthly * 12 * t.SE_NET_EARNINGS_SHARE
    if net_earnings < t.SE_TAX_MIN_NET_EARNINGS:
        return 0.0
    return net_earnings * t.SE_TAX_RATE / 2


def _children(kids: int) -> str:
    """'no qualifying children', '1 qualifying child', '3 or more ...'."""
    if kids == 0:
        return "no qualifying children"
    if kids == 1:
        return "1 qualifying child"
    if kids >= 3:
        return "3 or more qualifying children"
    return f"{kids} qualifying children"


def _det(year: t.EitcYear, status, reasons, coverage, benefit=None):
    det = Determination(
        program="eitc",
        program_name="Earned Income Tax Credit (EITC)",
        status=status,
        reasons=reasons,
        estimated_benefit=benefit,
        apply_url=APPLY_URL,
        data_vintage=year.vintage,
        source_url=year.source_url,
    )
    return with_coverage(det, META.plus(*coverage))


def screen(profile: HouseholdProfile, year: t.EitcYear) -> Determination:
    det = _screen_readings(profile, year)
    if profile.monthly_earned_income is None and not profile.s_corp_pay_stated:
        checked = coverage_of(det).plus(not_modeled=(_NO_SPLIT,))
        return with_coverage(det, checked)
    return det


def _screen_readings(
    profile: HouseholdProfile, year: t.EitcYear
) -> Determination:
    # S-Corp with wages or K-1 stated: only W-2 wages count as earned
    # income (K-1 distributions are explicitly excluded by the IRS).
    # Sole proprietor/1099: net profit ADDED to other earned income,
    # not receipts and not instead of wages. Everyone else (including
    # an S-Corp owner with neither stated): the stated figures.
    # Self-employed: net profit less the deductible half of
    # self-employment tax, for both earned income and AGI.
    se_deduction = half_self_employment_tax(profile)
    det = _screen_on_earned(
        profile,
        year,
        se_deduction,
        profile.eitc_earned_income_monthly * 12 - se_deduction,
    )
    net = profile.self_employment_net_monthly
    if profile.monthly_earned_income is not None or net is None:
        return det
    # A business is in the mix and no earned figure was stated, so
    # `eitc_earned_income_monthly` above assumed ALL of the rest is
    # earned. Wages count toward EITC earned income; SSDI and other
    # unearned income don't. The opposite reading keeps only the
    # business net, which is earned however the rest is read — the
    # same two-reading hedge SNAP runs. The readings can agree on a
    # status and still differ on the credit, so compare both.
    floor = min(net, profile.eitc_earned_income_monthly)
    alt = _screen_on_earned(
        profile, year, se_deduction, floor * 12 - se_deduction
    )
    if (alt.status, alt.estimated_benefit) == (
        det.status,
        det.estimated_benefit,
    ):
        return det
    # Neither reading is firm. Only call it "possibly" when at least
    # one says the household may qualify (SNAP's collapse rule).
    may_qualify = {Status.likely_eligible, Status.possibly_eligible}
    status = (
        Status.possibly_eligible
        if may_qualify & {det.status, alt.status}
        else Status.undetermined
    )
    kids = min(profile.num_children, 3)
    bracket = year.brackets[kids]
    is_mfj = profile.filing_status == FilingStatus.married_joint
    annual = profile.magi_income_monthly * 12 - se_deduction

    def credit(monthly_earned: float) -> str:
        earned = monthly_earned * 12 - se_deduction
        if earned <= 0:
            return "no credit"
        return f"about ${estimate_credit(bracket, earned, annual, is_mfj):,}"

    both = coverage_of(det).plus(*coverage_of(alt))
    return _det(
        year,
        status,
        [
            "Your result depends on how much of your income comes "
            "from work. The EITC is built on earned income — wages "
            "and business profit — while SSDI and other unearned "
            "income don't count. If all of your income apart from "
            f"the business is earned, the credit is "
            f"{credit(profile.eitc_earned_income_monthly)}; if only "
            f"the business profit is earned, it is {credit(floor)}.",
            "Tell us how much of it is from work to firm this up.",
        ],
        both,
        det.estimated_benefit or alt.estimated_benefit,
    )


def _screen_on_earned(
    profile: HouseholdProfile,
    year: t.EitcYear,
    se_deduction: float,
    annual_earned: float,
) -> Determination:
    """The full screen on one reading of annual earned income."""
    if annual_earned <= 0:
        return _det(
            year,
            Status.likely_ineligible,
            [
                "The EITC requires income from work (a job or "
                "self-employment) during the tax year.",
            ],
            Coverage((_WORK,), income_left_out(profile)),
        )

    kids = min(profile.num_children, 3)
    checked = Coverage((_WORK,), income_left_out(profile))
    if profile.annual_investment_income is None:
        checked = checked.plus(not_modeled=(_NO_INVESTMENT,))
    else:
        checked = checked.plus((_INVESTMENT,))
    if kids > 0:
        checked = checked.plus(not_modeled=(_CHILD_TESTS,))

    invest = profile.annual_investment_income or 0
    if invest > year.investment_income_limit:
        return _det(
            year,
            Status.likely_ineligible,
            [
                f"Investment income ${invest:,.0f} is over the "
                f"${year.investment_income_limit:,} limit.",
            ],
            checked,
        )

    bracket = year.brackets[kids]
    is_mfj = profile.filing_status == FilingStatus.married_joint
    limit = (
        bracket.completed_phaseout_mfj if is_mfj else bracket.completed_phaseout
    )
    # Use the same MAGI-style figure as Medicaid (other income plus
    # net business profit; the stated total when there is no business
    # to net) rather than raw gross receipts.
    annual = profile.magi_income_monthly * 12 - se_deduction

    if kids == 0:
        lo, hi = t.EITC_CHILDLESS_AGE_RANGE
        if profile.adult_age is None:
            missing = _WHICH_AGE if profile.adult_ages else _NO_AGE
            checked = checked.plus(not_modeled=(missing,))
        else:
            checked = checked.plus((_AGE,))
        if profile.adult_age is not None and not (
            lo <= profile.adult_age <= hi
        ):
            return _det(
                year,
                Status.likely_ineligible,
                [
                    "Without qualifying children, the EITC requires "
                    f"the filer to be {lo}-{hi} years old.",
                ],
                checked,
            )

    # The credit phases out on AGI or earned income, whichever is
    # larger (26 U.S.C. 32(a)(2)(B)), so the limit applies to both.
    phaseout_income = max(annual, annual_earned)
    filing = (
        "married filing jointly" if is_mfj else "someone not filing jointly"
    )
    checked = checked.plus((f"{_TOTAL}, as {filing}",))
    if phaseout_income > limit:
        return _det(
            year,
            Status.likely_ineligible,
            [
                f"Estimated annual income ${phaseout_income:,.0f} is above "
                f"the ${limit:,} limit for {_children(kids)}.",
            ],
            checked,
        )

    estimate = estimate_credit(bracket, annual_earned, annual, is_mfj)
    if estimate == 0:
        return _det(
            year,
            Status.likely_ineligible,
            [
                f"Estimated annual income ${phaseout_income:,.0f} is at "
                "the top of the phaseout range, where the credit works out "
                "to $0.",
            ],
            checked,
        )
    checked = checked.plus((_AMOUNT,))
    benefit = (
        f"about ${estimate:,} when you file your tax return "
        f"(the most for {_children(kids)} is ${bracket.max_credit:,})"
    )
    reasons = [
        f"You have income from work and estimated annual income "
        f"${phaseout_income:,.0f} is within the ${limit:,} limit for "
        f"{_children(kids)}.",
    ]
    if se_deduction > 0:
        reasons.append(
            "Self-employment income is counted after taking off the "
            f"deductible half of self-employment tax (about "
            f"${se_deduction:,.0f} a year)."
        )
    if kids > 0:
        reasons.append(
            "Note: the IRS 'qualifying child' test also checks "
            "relationship, residency (lived with you more than half "
            "the year), and that the child doesn't file a joint "
            "return — worth double-checking each child against those "
            "rules before filing."
        )
    if kids == 0 and profile.adult_age is None:
        reasons.append(
            "Note: with no qualifying children you must be 25-64 "
            "years old to claim it."
        )
        return _det(year, Status.possibly_eligible, reasons, checked, benefit)
    return _det(year, Status.likely_eligible, reasons, checked, benefit)


# Who this program counts as the household, shown at read-back.
HOUSEHOLD = (
    "EITC",
    (
        "Counts qualifying children, not everyone in the home: the "
        "child must meet IRS tests for relationship, age and where they "
        "lived."
    ),
    "https://www.irs.gov/credits-deductions/individuals/earned-income-tax-credit/qualifying-child-rules",
)
