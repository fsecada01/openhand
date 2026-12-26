"""Medicaid / CHIP screening using 2026 HHS poverty guidelines.

Adult screening uses the ACA expansion MAGI limit (138% FPL) plus the
KFF non-expansion state list. Child and pregnancy screening uses
conservative national bands (floor 200% / median 255% for children;
floor 138% / common 200% for pregnancy) because exact upper limits are
state-specific — results between bands report possibly_eligible.
"""

from app.engine import thresholds as t
from app.engine.coverage import Coverage, income_left_out, with_coverage
from app.schemas import Determination, HouseholdProfile, Status

APPLY_URL = "https://www.healthcare.gov/medicaid-chip/"
SOURCE_URL = (
    "https://www.kff.org/medicaid/status-of-state-medicaid-expansion-decisions/"
)


ADULT = ("medicaid_adult", "Medicaid (adults)")
CHILDREN = ("medicaid_chip_children", "Medicaid/CHIP (children)")
PREGNANT = ("medicaid_pregnant", "Medicaid (pregnancy)")

_IMMIGRATION = "Immigration status"
_TAX_HOUSEHOLD = "Who counts in your tax household"
META = {
    ADULT[0]: Coverage(
        not_modeled=(
            _IMMIGRATION,
            "Your age (people 65 and older follow other rules)",
            "Disability, Medicare-related and long-term care paths",
            "Savings or property",
            "Health coverage you have now",
            _TAX_HOUSEHOLD,
            "Work rules for some adults that start in 2027",
        )
    ),
    CHILDREN[0]: Coverage(
        not_modeled=(
            "Your state's exact income limit",
            "Each child's age",
            _IMMIGRATION,
            "Health coverage the children have now",
            _TAX_HOUSEHOLD,
        )
    ),
    PREGNANT[0]: Coverage(
        not_modeled=(
            "Counting the baby in your household size",
            "Your state's exact income limit",
            _IMMIGRATION,
            "Coverage after the birth",
            "Health coverage you have now",
        )
    ),
}
_EXPANDED = "Whether your state has expanded Medicaid to adults"
_ADULT_INCOME = (
    "Your household size and monthly income against the income limit "
    "(138% of the poverty line)"
)
_NO_INCOME = (
    "Your income (this screener doesn't check your state's adult income limits)"
)
_CHILD_INCOME = (
    "Your household size and monthly income against the usual Medicaid "
    "and CHIP limits across states"
)
_PREGNANT_INCOME = (
    "Your household size and monthly income against the usual pregnancy "
    "Medicaid limits across states"
)


def _children_apply(profile: HouseholdProfile) -> bool:
    return profile.num_children >= 1


def _pregnant_applies(profile: HouseholdProfile) -> bool:
    return bool(profile.is_pregnant)


def applicable_programs(profile: HouseholdProfile) -> list[tuple[str, str]]:
    """(program id, display name) for each Medicaid screen that applies.

    Single source for which screens exist, shared by the live path
    (`screen_*`) and the runner's stale-data fail-safe.
    """
    programs = [ADULT]
    if _children_apply(profile):
        programs.append(CHILDREN)
    if _pregnant_applies(profile):
        programs.append(PREGNANT)
    return programs


def _det(program, name, status, reasons, modeled, not_modeled=()):
    det = Determination(
        program=program,
        program_name=name,
        status=status,
        reasons=reasons,
        apply_url=APPLY_URL,
        data_vintage=t.MEDICAID_DATA_VINTAGE,
        source_url=SOURCE_URL,
    )
    return with_coverage(det, META[program].plus(modeled, not_modeled))


def screen_adult(profile: HouseholdProfile) -> Determination:
    fpl = t.fpl_monthly(profile.household_size, profile.state)
    limit = fpl * t.MEDICAID_ADULT_EXPANSION_PCT
    income = profile.magi_income_monthly
    pct = income / fpl * 100

    if profile.state in t.MEDICAID_NON_EXPANSION:
        reasons = [
            f"{profile.state} has not expanded Medicaid to "
            "low-income adults, so adult eligibility depends on "
            "narrower state categories (pregnancy, disability, "
            "caring for young children).",
            "If your income is between 100% and 400% of poverty, "
            "you may instead qualify for reduced-cost Marketplace "
            "coverage at healthcare.gov.",
        ]
        if profile.has_disability:
            reasons.insert(
                0,
                "Since you mentioned a disability, your state's "
                "disability-based Medicaid category (sometimes called "
                "'ABD' — Aged, Blind, and Disabled) is a separate "
                "path worth applying for, independent of the "
                "adult-expansion pathway above.",
            )
        return _det(
            *ADULT,
            Status.undetermined,
            reasons,
            (_EXPANDED,),
            (_NO_INCOME,),
        )

    if income <= limit:
        return _det(
            *ADULT,
            Status.likely_eligible,
            [
                f"Monthly income ${income:,.0f} is about "
                f"{pct:.0f}% of the poverty level — within the 138% "
                f"expansion limit (${limit:,.0f}/month) for "
                f"{profile.household_size} people in {profile.state}.",
            ],
            (_EXPANDED, _ADULT_INCOME),
            income_left_out(profile),
        )

    return _det(
        *ADULT,
        Status.likely_ineligible,
        [
            f"Monthly income ${income:,.0f} is about {pct:.0f}% of "
            "the poverty level, above the 138% expansion limit "
            f"(${limit:,.0f}/month).",
            "You may still qualify for subsidized Marketplace "
            "coverage at healthcare.gov.",
        ],
        (_EXPANDED, _ADULT_INCOME),
        income_left_out(profile),
    )


def screen_children(profile: HouseholdProfile) -> Determination | None:
    if not _children_apply(profile):
        return None
    fpl = t.fpl_monthly(profile.household_size, profile.state)
    income = profile.magi_income_monthly
    pct = income / fpl * 100

    if income <= fpl * t.CHILD_FLOOR_PCT:
        status = Status.likely_eligible
        reasons = [
            f"Household income is about {pct:.0f}% of the poverty "
            "level. Nearly every state covers children through "
            "Medicaid/CHIP up to at least 200%.",
        ]
    elif income <= fpl * t.CHILD_MEDIAN_PCT:
        status = Status.possibly_eligible
        reasons = [
            f"Household income is about {pct:.0f}% of the poverty "
            "level — above the 200% floor but under the 255% national "
            "median CHIP limit. Coverage depends on your state's "
            "exact limit.",
        ]
    else:
        status = Status.possibly_eligible
        reasons = [
            f"Household income is about {pct:.0f}% of the poverty "
            "level, above most states' CHIP limits — but some states "
            "(e.g., NY) cover children up to roughly 400%. Check "
            "your state's limit.",
        ]
    return _det(
        *CHILDREN,
        status,
        reasons,
        (_CHILD_INCOME,),
        income_left_out(profile),
    )


def screen_pregnant(profile: HouseholdProfile) -> Determination | None:
    if not _pregnant_applies(profile):
        return None
    fpl = t.fpl_monthly(profile.household_size, profile.state)
    income = profile.magi_income_monthly
    pct = income / fpl * 100

    if income <= fpl * t.PREGNANT_FLOOR_PCT:
        status = Status.likely_eligible
        reasons = [
            f"Household income is about {pct:.0f}% of the poverty "
            "level — under the 138% floor every state must cover for "
            "pregnancy Medicaid.",
        ]
    elif income <= fpl * t.PREGNANT_COMMON_PCT:
        status = Status.likely_eligible
        reasons = [
            f"Household income is about {pct:.0f}% of the poverty "
            "level; 38 states cover pregnancy at or above 200%.",
        ]
    else:
        status = Status.possibly_eligible
        reasons = [
            f"Household income is about {pct:.0f}% of the poverty "
            "level — above 200%, but several states cover pregnancy "
            "higher (up to ~380%). Check your state's limit.",
        ]
    return _det(
        *PREGNANT,
        status,
        reasons,
        (_PREGNANT_INCOME,),
        income_left_out(profile),
    )


# Who this program counts as the household, shown at read-back.
HOUSEHOLD = (
    "Medicaid and CHIP",
    (
        "Mostly your tax household: you, your spouse, and your tax "
        "dependents. Other rules apply if you neither file nor are "
        "claimed. A pregnant person counts as one plus each baby "
        "expected; this screener does not add expected babies, so don't "
        "raise the number above for them."
    ),
    "https://www.ecfr.gov/current/title-42/section-435.603",
)
