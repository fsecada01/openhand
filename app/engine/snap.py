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

Three facts can be unstated, and each is handled rather than guessed:
the elderly/disabled flag (a "no" from an unasked question must not
produce a firm ineligible), how much income is earned (it decides
whether the 20% deduction applies, including an S-Corp owner's W-2
wages), and, via the profile, whether an S-Corp owner is
self-employed.
"""

from app.engine import thresholds as t
from app.schemas import (
    Determination,
    HouseholdProfile,
    Status,
)

APPLY_URL = "https://www.fns.usda.gov/snap/state-directory"
PROGRAM_NAME = "SNAP (food assistance)"
SOURCE_URL = t.SNAP_YEARS[t.SNAP_ACTIVE_YEAR].source_url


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


def _income_basis(profile: HouseholdProfile) -> tuple[float, float, bool]:
    """(income, earned income, earned income is only assumed).

    SNAP counts NET self-employment income (gross receipts minus
    business costs), never gross receipts — substitute it for gross
    income whenever it's available. There's no sourced SNAP-specific
    rule for the S-Corp wage/distribution split, so rather than
    falling back to a stale monthly_gross_income figure that can
    silently disagree with what Medicaid/EITC show for the same
    household in the same report, S-Corp households use the same
    MAGI-style total (W-2 wages + K-1 distributions) Medicaid uses
    for the income tests — that's the actual money reaching the
    household. Only the W-2 wages count toward the 20% earned-income
    deduction, since K-1 distributions aren't earned income. An owner
    who said they aren't self-employed is not treated as an S-Corp
    owner (see `HouseholdProfile.uses_s_corp_income`).

    Net receipts replace the household's income only when
    `is_self_employed` is True. Federal rules ADD net self-employment
    income to any other earned income (7 CFR 273.11(a)(2)(i)), so
    swapping it in for total income would drop wages for a household
    that has both and never said it is self-employed. Until the three
    programs add it properly (tracked separately), an unstated flag
    keeps the stated total.

    The last element is True when no earned figure was stated (the
    plain-income path with no `monthly_earned_income`, or an S-Corp
    owner who stated neither W-2 wages, distributions nor an earned
    figure): all income is assumed earned, which may overstate the 20%
    deduction. An
    S-Corp owner who stated distributions but no wages has no earned
    income in the figure at all.
    """
    self_employed_net = profile.self_employment_net_monthly
    is_s_corp = profile.uses_s_corp_income
    if (
        profile.is_self_employed
        and not is_s_corp
        and self_employed_net is not None
    ):
        return self_employed_net, self_employed_net, False
    if is_s_corp:
        income = profile.magi_income_monthly
        wages = profile.monthly_w2_wages_from_business
        if wages is None and profile.monthly_k1_distributions is not None:
            # Only distributions were stated, and `income` is just that
            # figure (no wages are in it), so none of it is earned.
            return income, 0.0, False
        if wages is None:
            # Neither wages nor distributions stated: `income` is the
            # stated total. If the household stated how much of it is
            # earned, use that, the way the plain-income path does. If
            # not, unstated W-2 wages are not $0: assume all of it is
            # earned and let the two-reading check test the opposite.
            earned = min(profile.earned, income)
            return income, earned, profile.monthly_earned_income is None
        return income, profile.eitc_earned_income_monthly, False
    return (
        profile.monthly_gross_income,
        profile.earned,
        profile.monthly_earned_income is None,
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
    gross_limit = t.snap_limit(
        year.gross_monthly, year.gross_each_additional, size
    )
    net_limit = t.snap_limit(year.net_monthly, year.net_each_additional, size)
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

    income, earned, earned_assumed = _income_basis(profile)
    det, est_net = _assess(profile, year, elderly, income, earned)
    if not earned_assumed:
        return det

    # No earned-income figure was stated, so `earned` above assumed all
    # of it is earned. The opposite assumption (none of it is) takes no
    # 20% deduction. When the two readings disagree, say so rather than
    # let a guess decide.
    det_none, est_net_none = _assess(profile, year, elderly, income, 0)
    if det_none.status == det.status:
        return det
    size = profile.household_size
    net_limit = t.snap_limit(year.net_monthly, year.net_each_additional, size)
    all_text, limit_text = _money_pair(est_net, net_limit)
    none_text, _ = _money_pair(est_net_none, net_limit)
    # An elderly/disabled reading never returns possibly_eligible, and
    # one with neither reading firmly eligible is, at best, the same
    # "can't tell" the engine reports for any such household over the
    # net limit. Don't let the collapse raise it above either reading.
    firmly_eligible = Status.likely_eligible in (det.status, det_none.status)
    status = (
        Status.undetermined
        if elderly and not firmly_eligible
        else Status.possibly_eligible
    )
    return _screen_det(
        year,
        status,
        [
            "Your result depends on how much of your income comes "
            "from a job. Wages get a 20% deduction that pensions, "
            "benefits, and child support don't. If all of it is from "
            f"work, estimated net income is {all_text}; if none is, "
            f"it is {none_text}. The net limit for {_people(size)} "
            f"is {limit_text}/month.",
            "Tell us how much of it is from work to firm this up.",
        ],
        det.estimated_benefit or det_none.estimated_benefit,
    )


def screen(profile: HouseholdProfile, year: t.SnapYear) -> Determination:
    """Screen against `year`'s tables.

    `year` is required: the runner resolves it from the as-of date and
    never calls this for a date no validity window covers, so there is
    no implicit "current" table to fall back on here.
    """
    if profile.state in ("AK", "HI"):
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
        income, _, _ = _income_basis(profile)
        size = profile.household_size
        gross_limit = t.snap_limit(
            year.gross_monthly, year.gross_each_additional, size
        )
        income_text, gross_text = _money_pair(income, gross_limit)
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
