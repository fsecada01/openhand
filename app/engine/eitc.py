"""EITC screening against one tax year's parameters.

The runner picks the year from the validity windows in `thresholds`:
the tax year whose return the household will file next.
"""

from app.engine import thresholds as t
from app.schemas import Determination, FilingStatus, HouseholdProfile, Status

APPLY_URL = (
    "https://www.irs.gov/credits-deductions/individuals/"
    "earned-income-tax-credit"
)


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


def _children(kids: int) -> str:
    """'no qualifying children', '1 qualifying child', '3 or more ...'."""
    if kids == 0:
        return "no qualifying children"
    if kids == 1:
        return "1 qualifying child"
    if kids >= 3:
        return "3 or more qualifying children"
    return f"{kids} qualifying children"


def _det(year: t.EitcYear, status, reasons, benefit=None):
    return Determination(
        program="eitc",
        program_name="Earned Income Tax Credit (EITC)",
        status=status,
        reasons=reasons,
        estimated_benefit=benefit,
        apply_url=APPLY_URL,
        data_vintage=year.vintage,
        source_url=year.source_url,
    )


def screen(profile: HouseholdProfile, year: t.EitcYear) -> Determination:
    # S-Corp: only W-2 wages count as earned income (K-1 distributions
    # are explicitly excluded by the IRS). Sole proprietor/1099: net
    # profit, not gross receipts. Everyone else: unchanged.
    annual_earned = profile.eitc_earned_income_monthly * 12
    if annual_earned <= 0:
        return _det(
            year,
            Status.likely_ineligible,
            [
                "The EITC requires income from work (a job or "
                "self-employment) during the tax year.",
            ],
        )

    invest = profile.annual_investment_income or 0
    if invest > year.investment_income_limit:
        return _det(
            year,
            Status.likely_ineligible,
            [
                f"Investment income ${invest:,.0f} is over the "
                f"${year.investment_income_limit:,} limit.",
            ],
        )

    kids = min(profile.num_children, 3)
    bracket = year.brackets[kids]
    is_mfj = profile.filing_status == FilingStatus.married_joint
    limit = (
        bracket.completed_phaseout_mfj if is_mfj else bracket.completed_phaseout
    )
    # Self-employed/S-Corp households: use the same MAGI-style figure
    # as Medicaid (falls back to unchanged monthly_gross_income when
    # not self-employed) rather than raw gross receipts.
    annual = profile.magi_income_monthly * 12

    if kids == 0:
        lo, hi = t.EITC_CHILDLESS_AGE_RANGE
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
            )

    # The credit phases out on AGI or earned income, whichever is
    # larger (26 U.S.C. 32(a)(2)(B)), so the limit applies to both.
    phaseout_income = max(annual, annual_earned)
    if phaseout_income > limit:
        return _det(
            year,
            Status.likely_ineligible,
            [
                f"Estimated annual income ${phaseout_income:,.0f} is above "
                f"the ${limit:,} limit for {_children(kids)}.",
            ],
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
        )
    benefit = (
        f"about ${estimate:,} when you file your tax return "
        f"(the most for {_children(kids)} is ${bracket.max_credit:,})"
    )
    reasons = [
        f"You have income from work and estimated annual income "
        f"${phaseout_income:,.0f} is within the ${limit:,} limit for "
        f"{_children(kids)}.",
    ]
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
        return _det(year, Status.possibly_eligible, reasons, benefit)
    return _det(year, Status.likely_eligible, reasons, benefit)
