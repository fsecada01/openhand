"""SNAP screening (48 states + DC, FY2027 USDA tables).

Screening-level test only: gross income test (130% FPL, skipped for
elderly/disabled households) plus an estimated net income test (100%
FPL) using the standard deduction, the 20% earned income deduction,
and — when volunteered — the excess shelter, dependent-care, and
elderly/disabled medical expense deductions. A federal asset test
(general / elderly-or-disabled limits in app.engine.thresholds)
applies only in the handful of states confirmed to still enforce it
(no Broad-Based Categorical Eligibility waiver); other states are
treated as if the test doesn't bind, since state-specific BBCE asset
limits aren't sourced here. When shelter/dependent-care/medical facts aren't
volunteered, a failed net test is reported as undetermined rather than
ineligible, since those deductions could plausibly flip the result. The
one exception is an elderly/disabled household whose estimated net
income is more than SNAP_ELDERLY_CEILING_MULTIPLE times the net limit:
policy has no hard ceiling, so that cutoff is a screening judgment call.

The income tests are not the whole program: a working-age adult without
a young child, a disability, or a pregnancy is capped at three months of
SNAP in a 36-month period under the work-requirement time limit, so
`time_limit_caveat` reports that beside the result instead of letting
"likely eligible" stand alone.

Three facts can be unstated, and each is handled rather than guessed:
the elderly/disabled flag (a "no" from an unasked question must not
produce a firm ineligible), how much income is earned (it decides
whether the 20% deduction applies, including an S-Corp owner's W-2
wages), and, via the profile, whether an S-Corp owner is
self-employed.
"""

from typing import NamedTuple

from app.engine import thresholds as t
from app.schemas import (
    Caveat,
    Determination,
    HouseholdProfile,
    Status,
)

APPLY_URL = "https://www.fns.usda.gov/snap/state-directory"
PROGRAM_NAME = "SNAP (food assistance)"
SOURCE_URL = t.SNAP_YEARS[t.SNAP_ACTIVE_YEAR].source_url

# --- the work-requirement time limit ------------------------------------
#
# A 2025 change (effective 2025-07-04) raised the age above which the
# limit stops applying to 64, narrowed the dependent-child exemption to a
# child under 14, and removed the exemptions for homeless people,
# veterans, and foster youth. The income tests say nothing about it, so a
# childless adult who passes them would be told "likely eligible" with no
# mention of the three-month cap (issue #3). The figures live in
# app.engine.thresholds, next to their citation.

# AK and HI have separate USDA tables that aren't loaded: their
# determination disclaims the screener's coverage outright.
_UNCOVERED_STATES = ("AK", "HI")

_TIME_LIMIT_RULE = (
    f"an adult aged {t.SNAP_TIME_LIMIT_AGE_MIN}"
    f"-{t.SNAP_TIME_LIMIT_AGE_MAX} who lives "
    f"with no child under {t.SNAP_TIME_LIMIT_CHILD_AGE}, and who has no "
    "disability and is not pregnant, is limited to "
    f"{t.SNAP_TIME_LIMIT_MONTHS} months of SNAP in any "
    f"{t.SNAP_TIME_LIMIT_PERIOD_MONTHS}"
    "-month period unless they meet a work requirement (a job, a work "
    "program, or another qualifying activity)"
)


def _screen_det(
    year: t.SnapYear,
    status: Status,
    reasons: list[str],
    benefit: str | None = None,
) -> Determination:
    return Determination(
        program="snap",
        program_name=PROGRAM_NAME,
        status=status,
        reasons=reasons,
        estimated_benefit=benefit,
        apply_url=APPLY_URL,
        data_vintage=year.vintage,
        source_url=year.source_url,
    )


def _people(size: int) -> str:
    return "1 person" if size == 1 else f"{size} people"


def _money_pair(amount: float, limit: float) -> tuple[str, str]:
    """Format an amount and its limit, with cents only when whole
    dollars would make two different figures read as equal.
    """
    if amount != limit and f"{amount:,.0f}" == f"{limit:,.0f}":
        return f"${amount:,.2f}", f"${limit:,.2f}"
    return f"${amount:,.0f}", f"${limit:,.0f}"


class _IncomeBasis(NamedTuple):
    """What SNAP counts as the household's income, and how sure it is."""

    income: float
    earned: float
    # True when no earned figure was stated and `earned` assumes all of
    # `income` is earned, which may overstate the 20% deduction.
    earned_assumed: bool
    # The part of `income` that is earned however the rest is read:
    # net business profit is always earned. The pessimistic reading of
    # an unstated earned figure keeps its 20% deduction.
    earned_floor: float = 0.0


def _income_basis(profile: HouseholdProfile) -> _IncomeBasis:
    """Income SNAP counts, the earned part of it, and whether the
    earned part is only assumed.

    SNAP counts NET self-employment income (gross receipts minus
    business costs), never gross receipts, and ADDS it to any other
    earned income (7 CFR 273.11(a)(2)(i)). `monthly_gross_income` is
    the all-in total with the receipts inside it, so the profile
    swaps the receipts for their net (`magi_income_monthly`): wages
    stay, and a side business adds only its profit. Net business
    profit is earned income, which is why `earned_floor` carries it.

    "Net" is tax-style here, stated expenses only. SNAP also lets a
    household count principal payments on business assets as costs
    (7 CFR 273.11(a)(1)), which the tax programs don't; a household
    that lists such payments as expenses is read right here and a
    little low by Medicaid and EITC (issue #85, decision 2).

    An S-Corp owner is different: the corporation's receipts are not
    the owner's income, what reaches the household is W-2 wages plus
    K-1 distributions. When either is stated, SNAP uses the same
    MAGI-style total Medicaid uses (`magi_income_monthly`) so the
    programs agree in one report. Only wages are earned income, so
    distributions get no 20% deduction. When neither is stated there
    is nothing to split, and the stated total stands in all three
    programs. An owner who said they aren't self-employed gets no
    business adjustment at all, receipts included (see
    `HouseholdProfile.self_employment_net_monthly`).

    Without a stated earned figure, all income is assumed earned and
    the caller tests the opposite reading too.
    """
    if profile.s_corp_pay_stated:
        income = profile.magi_income_monthly
        if profile.monthly_w2_wages_from_business is None:
            # Only distributions were stated, and `income` is just
            # that figure, so none of it is earned.
            return _IncomeBasis(income, 0.0, False)
        return _IncomeBasis(income, profile.eitc_earned_income_monthly, False)
    net = profile.self_employment_net_monthly
    income = profile.magi_income_monthly
    return _IncomeBasis(
        income,
        profile.eitc_earned_income_monthly,
        profile.monthly_earned_income is None,
        # Never more earned than is counted: when the stated total is
        # below the receipts the total stands and the net inside it
        # cannot exceed that (see `receipts_exceed_stated_total`).
        min(net or 0.0, income),
    )


def _limits(profile: HouseholdProfile, year: t.SnapYear) -> tuple[int, int]:
    """(gross income limit, net income limit) for the household size."""
    size = profile.household_size
    return (
        t.snap_limit(year.gross_monthly, year.gross_each_additional, size),
        t.snap_limit(year.net_monthly, year.net_each_additional, size),
    )


def _assess(
    profile: HouseholdProfile,
    year: t.SnapYear,
    elderly: bool,
    income: float,
    earned: float,
) -> tuple[Determination, float]:
    """Income tests for one reading of the three unstated facts.

    Returns the determination and the estimated net income.
    """

    def _det(status, reasons, benefit=None):
        return _screen_det(year, status, reasons, benefit)

    size = profile.household_size
    who = _people(size)
    gross_limit, net_limit = _limits(profile, year)
    max_allotment = t.snap_limit(
        year.max_allotment, year.allotment_each_additional, size
    )

    # Adjusted income: standard deduction, 20% of earned income,
    # dependent-care cost, and (elderly/disabled only) unreimbursed
    # medical expenses over the federal floor.
    dependent_care = profile.monthly_dependent_care_cost or 0
    medical_deduction = 0.0
    if elderly and profile.monthly_medical_expenses:
        medical_deduction = max(
            profile.monthly_medical_expenses - t.SNAP_MEDICAL_EXPENSE_FLOOR, 0
        )
    adjusted = (
        income
        - year.standard_deduction_for(size)
        - earned * t.SNAP_EARNED_INCOME_DEDUCTION_PCT
        - dependent_care
        - medical_deduction
    )
    adjusted = max(adjusted, 0)

    # Excess shelter deduction: shelter cost above half of adjusted
    # income, capped unless the household has an elderly or disabled
    # member (uncapped for them).
    shelter_costs = (profile.monthly_housing_cost or 0) + (
        profile.monthly_utility_cost or 0
    )
    excess_shelter = max(shelter_costs - 0.5 * adjusted, 0)
    if not elderly:
        excess_shelter = min(excess_shelter, year.shelter_deduction_cap)
    est_net = max(adjusted - excess_shelter, 0)
    deductions_applied = (
        excess_shelter > 0 or dependent_care > 0 or medical_deduction > 0
    )
    benefit = f"up to ${max_allotment}/month for {who}"

    # Households with an elderly (60+) or disabled member skip the
    # gross test and are judged on net income alone.
    if elderly:
        net_text, limit_text = _money_pair(est_net, net_limit)
        if est_net <= net_limit:
            return (
                _det(
                    Status.likely_eligible,
                    [
                        "Households with an elderly or disabled member "
                        "only need to pass the net income test.",
                        f"Estimated net income {net_text} is within "
                        f"the {limit_text}/month limit for {who}.",
                    ],
                    benefit,
                ),
                est_net,
            )
        if est_net > net_limit * t.SNAP_ELDERLY_CEILING_MULTIPLE:
            return (
                _det(
                    Status.likely_ineligible,
                    [
                        f"Estimated net income {net_text} is more than "
                        f"double the {limit_text}/month limit for {who}. "
                        "Medical and housing costs would have to be "
                        "unusually large to close a gap that big. Your "
                        "SNAP office can confirm if you think they are.",
                    ],
                ),
                est_net,
            )
        if deductions_applied:
            return (
                _det(
                    Status.undetermined,
                    [
                        f"Estimated net income {net_text}, after the "
                        "housing, dependent-care, and medical costs you "
                        "shared, is still above the "
                        f"{limit_text}/month limit. Other deductions "
                        "this screener doesn't estimate could still "
                        "change this — worth applying or asking your "
                        "SNAP office.",
                    ],
                ),
                est_net,
            )
        return (
            _det(
                Status.undetermined,
                [
                    f"Estimated net income {net_text} is above the "
                    f"{limit_text}/month limit, but medical and housing "
                    "cost deductions (not estimated here) often change "
                    "this for elderly or disabled households. Worth "
                    "applying or asking your SNAP office.",
                ],
            ),
            est_net,
        )

    income_text, gross_text = _money_pair(income, gross_limit)
    if income > gross_limit:
        return (
            _det(
                Status.likely_ineligible,
                [
                    f"Monthly income {income_text} is above the "
                    f"{gross_text} gross limit (130% of poverty) for "
                    f"{who}.",
                ],
            ),
            est_net,
        )

    net_text, limit_text = _money_pair(est_net, net_limit)
    if est_net <= net_limit:
        return (
            _det(
                Status.likely_eligible,
                [
                    f"Monthly income {income_text} is within the "
                    f"{gross_text} gross limit for {who}.",
                    f"Estimated net income {net_text} is within the "
                    f"{limit_text} net limit.",
                ],
                benefit,
            ),
            est_net,
        )

    if deductions_applied:
        return (
            _det(
                Status.possibly_eligible,
                [
                    f"Monthly income {income_text} passes the gross "
                    f"test. Estimated net income {net_text}, after "
                    "the housing/dependent-care/medical costs you "
                    f"shared, is still above the {limit_text} limit, "
                    "but other unestimated deductions could still "
                    "bring it under.",
                ],
                benefit,
            ),
            est_net,
        )
    return (
        _det(
            Status.possibly_eligible,
            [
                f"Monthly income {income_text} passes the gross test, "
                "and housing or childcare cost deductions (not "
                "estimated here) may bring net income under the "
                f"{limit_text} limit.",
            ],
            benefit,
        ),
        est_net,
    )


def _screen_known(
    profile: HouseholdProfile, year: t.SnapYear, elderly: bool
) -> Determination:
    """Screen with the elderly/disabled flag taken as `elderly`."""

    asset_limit = (
        year.asset_limit_elderly_disabled
        if elderly
        else year.asset_limit_general
    )
    if (
        profile.state in t.SNAP_ASSET_TEST_STATES
        and profile.liquid_assets is not None
        and profile.liquid_assets > asset_limit
    ):
        return _screen_det(
            year,
            Status.likely_ineligible,
            [
                f"{profile.state} still applies SNAP's federal asset "
                f"limit. Countable cash and bank balances "
                f"${profile.liquid_assets:,.0f} are above the "
                f"${asset_limit:,} limit for this household.",
            ],
        )

    basis = _income_basis(profile)
    det, est_net = _assess(profile, year, elderly, basis.income, basis.earned)
    if not basis.earned_assumed:
        return det

    # No earned-income figure was stated, so `earned` above assumed all
    # of it is earned. The opposite assumption (none of it is, apart
    # from business profit) takes a smaller 20% deduction. When the
    # two readings disagree, say so rather than let a guess decide.
    det_none, est_net_none = _assess(
        profile, year, elderly, basis.income, basis.earned_floor
    )
    if det_none.status == det.status:
        return det
    size = profile.household_size
    _, net_limit = _limits(profile, year)
    all_text, limit_text = _money_pair(est_net, net_limit)
    none_text, _ = _money_pair(est_net_none, net_limit)
    # The readings disagree, so neither is firm. Only call it "possibly"
    # when at least one reading says the household may qualify; if the
    # best either can say is "can't tell" (an elderly household over
    # the net limit in one reading, past the ceiling in the other),
    # that is all the combined result can say either.
    may_qualify = {Status.likely_eligible, Status.possibly_eligible}
    status = (
        Status.possibly_eligible
        if may_qualify & {det.status, det_none.status}
        else Status.undetermined
    )
    # Business profit is earned however the rest is read.
    none_case = (
        "if only your business profit is"
        if basis.earned_floor > 0
        else "if none is"
    )
    return _screen_det(
        year,
        status,
        [
            "Your result depends on how much of your income comes "
            "from a job. Wages get a 20% deduction that pensions, "
            "benefits, and child support don't. If all of it is from "
            f"work, estimated net income is {all_text}; {none_case}, "
            f"it is {none_text}. The net limit for {_people(size)} "
            f"is {limit_text}/month.",
            "Tell us how much of it is from work to firm this up.",
        ],
        det.estimated_benefit or det_none.estimated_benefit,
    )


def _stated_adult_ages(profile: HouseholdProfile) -> list[int]:
    """Every adult age the household stated, however it arrived: the
    person asking (`adult_age`) and the list of everyone's (`adult_ages`,
    from E0-T4). Either may be missing, and both may be partial.

    `adult_ages` includes the person asking, so when the asker's age
    arrived in both fields it counts once: counting the same person
    twice inflates the number of distinct adults whose ages are known
    and can stop the partial-ages hedge below from firing for exactly
    the households it exists for. One occurrence is dropped, not all —
    two members may share the asker's age and both are distinct adults.
    """
    rest = list(profile.adult_ages or [])
    if profile.adult_age is None:
        return rest
    if profile.adult_age in rest:
        rest.remove(profile.adult_age)
    return [profile.adult_age] + rest


def time_limit_caveat(profile: HouseholdProfile) -> Caveat | None:
    """SNAP's work-requirement time limit, when this household may face
    it, else None.

    The limit runs to 64 since the 2025 change, and a child under 14, a
    disability, or a pregnancy takes a person out of the work
    requirement, so any of those facts suppresses this (SSDI counts as
    disability to SNAP in its own right, 7 CFR 271.2 — see
    `HouseholdProfile.snap_elderly_or_disabled`, so a household that
    only mentioned SSDI does not get a caveat the flagged version of
    the same household does not). The elderly/disabled income-test flag
    is a member-level fact and the limit binds per person, so it never
    takes the household out on its own: an exempt 70+ co-resident does
    not exempt a childless 30-year-old, and the flag alone cannot rule
    one out. Ages suppress this only when every implied adult's age is
    stated and none falls inside the range the limit binds; an 18-year-old
    recorded in `child_ages` counts as an adult there too. The veteran
    and homeless exemptions were removed, so neither `is_veteran` nor a
    homeless fact suppresses this.

    No age stated is not the same as no time limit: the person most
    likely to need the warning is the one whose age was never asked, so
    that reads as a hedged caveat rather than silence.
    """
    if profile.has_disability or profile.is_pregnant or profile.receives_ssdi:
        return None

    adult_ages = _stated_adult_ages(profile)
    if any(
        age < t.SNAP_TIME_LIMIT_CHILD_AGE for age in profile.child_ages or []
    ):
        return None

    # An 18-year-old can be recorded in `child_ages` (which counts
    # under-19s), but for the time limit they are an adult, so an age
    # inside the range counts wherever it arrived.
    stated_ages = [
        *adult_ages,
        *(
            a
            for a in profile.child_ages or []
            if a >= t.SNAP_TIME_LIMIT_AGE_MIN
        ),
    ]
    if stated_ages and not any(
        t.SNAP_TIME_LIMIT_AGE_MIN <= age <= t.SNAP_TIME_LIMIT_AGE_MAX
        for age in stated_ages
    ):
        # Every stated age is under the range or past it, so the limit
        # binds none of them. But the ages may be partial (only the ones
        # stated), so while more adults are implied than accounted for,
        # an unstated adult could still be a childless 18-64 the limit
        # binds: hedge rather than go silent.
        implied_adults = max(profile.household_size - profile.num_children, 0)
        if len(adult_ages) < implied_adults:
            return Caveat(
                text=(
                    "Not every age in your household is known, so SNAP's "
                    "work-requirement time limit may apply: "
                    f"{_TIME_LIMIT_RULE}. Telling us everyone's age would "
                    "settle it."
                )
            )
        return None

    # Children counted but some of their ages never given (the list may
    # be partial, "three kids, one is 5"): the under-14 exemption may
    # well apply to the unstated ones, so don't assert that it doesn't.
    unstated_children = profile.num_children - sum(
        1 for age in profile.child_ages or [] if age < 19
    )
    if not adult_ages or unstated_children > 0:
        return Caveat(
            text=(
                "Not every age in your household is known, so SNAP's "
                "work-requirement time limit may apply: "
                f"{_TIME_LIMIT_RULE}. Telling us everyone's age would "
                "settle it."
            )
        )
    return Caveat(
        text=(
            "SNAP has a work-requirement time limit: "
            f"{_TIME_LIMIT_RULE}. Your state SNAP office can tell you "
            "whether anyone in your household meets that requirement."
        )
    )


def screen(profile: HouseholdProfile, year: t.SnapYear) -> Determination:
    """Screen against `year`'s tables, with the time-limit caveat.

    The caveat rides on whatever the income tests decided and never
    changes their status (issue #3) — except in the states whose tables
    the screener doesn't cover at all, where the determination is
    already a disclaimer and a second caveat would only stack on it.
    """
    determination = _screen(profile, year)
    if profile.state in _UNCOVERED_STATES:
        return determination
    caveat = time_limit_caveat(profile)
    if caveat is None:
        return determination
    return determination.model_copy(update={"caveat": caveat})


def _screen(profile: HouseholdProfile, year: t.SnapYear) -> Determination:
    """The income tests alone.

    `year` is required: the runner resolves it from the as-of date and
    never calls this for a date no validity window covers, so there is
    no implicit "current" table to fall back on here.
    """
    if profile.state in _UNCOVERED_STATES:
        return _screen_det(
            year,
            Status.undetermined,
            [
                "Alaska and Hawaii use separate SNAP income tables "
                "that this screener does not include yet. Your state "
                "SNAP office can check for you."
            ],
        )

    flag = profile.snap_elderly_or_disabled
    if flag is not None:
        return _screen_known(profile, year, flag)

    # The elderly/disabled question was never answered. Screen as "no"
    # first; that answer can only be firm when "yes" would not change
    # it. A firm "likely ineligible" from an unasked question is the
    # answer most likely to stop someone applying.
    general = _screen_known(profile, year, False)
    if general.status != Status.likely_ineligible:
        return general
    elderly = _screen_known(profile, year, True)
    if elderly.status == Status.likely_ineligible:
        # Both readings are firm-ineligible, so the "no" stands — but
        # the ground it states has to bind. The general reading's
        # grounds (the gross test, or the general asset limit) don't
        # apply to a household with a 60+/disabled member, so state
        # the elderly reading's ground instead — unless the assets
        # clear the elderly limit too, where both readings fail on
        # assets and the general reason tells the same story.
        assets_fail_under_both = (
            profile.state in t.SNAP_ASSET_TEST_STATES
            and profile.liquid_assets is not None
            and profile.liquid_assets > year.asset_limit_elderly_disabled
        )
        return general if assets_fail_under_both else elderly
    if profile.has_disability:
        note = (
            "You mentioned a disability. SNAP counts someone as "
            "disabled mainly when they get disability-based benefits "
            "(such as SSI, SSDI, or VA or railroad disability "
            "payments). If that's you, or if anyone in your home is "
            "60 or older, you may still qualify under different "
            "rules."
        )
    else:
        note = (
            "If anyone in your home is 60 or older or gets disability "
            "benefits, you may still qualify under different rules "
            "(no gross income test, and medical costs count)."
        )
    # The general reading here is firm-ineligible on the general asset
    # limit whenever it failed on assets at all (that check runs first
    # and returns immediately). Elderly/disabled households face the
    # higher limit — and provably pass it, since the elderly reading
    # above isn't ineligible — so don't assert the general limit.
    if (
        profile.state in t.SNAP_ASSET_TEST_STATES
        and profile.liquid_assets is not None
        and profile.liquid_assets > year.asset_limit_general
    ):
        base_reasons = [
            f"{profile.state} still applies SNAP's federal asset "
            f"limit. Countable cash and bank balances "
            f"${profile.liquid_assets:,.0f} are above the "
            f"${year.asset_limit_general:,} limit for households "
            f"without an elderly or disabled member, but within the "
            f"${year.asset_limit_elderly_disabled:,} limit if your "
            "household has one."
        ]
    else:
        # The general reading is firm-ineligible here only via the
        # gross test (an asset failure takes the branch above), and
        # households with an elderly or disabled member skip that
        # test — so state where the income stands relative to the
        # limit that doesn't apply to them, rather than reusing the
        # flat gross-limit reason under a "may still qualify" status.
        gross_limit, _ = _limits(profile, year)
        income_text, gross_text = _money_pair(
            _income_basis(profile).income, gross_limit
        )
        base_reasons = [
            f"Monthly income {income_text} is above the {gross_text} "
            "gross limit (130% of poverty) for households without an "
            "elderly or disabled member."
        ]
    return _screen_det(
        year,
        Status.possibly_eligible,
        [*base_reasons, note],
        elderly.estimated_benefit,
    )
