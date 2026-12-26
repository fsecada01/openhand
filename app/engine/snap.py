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

from typing import NamedTuple

from app.engine import thresholds as t
from app.engine.coverage import (
    Coverage,
    coverage_of,
    income_left_out,
    with_coverage,
)
from app.schemas import (
    CHILD_AGE_LIMIT,
    Caveat,
    Determination,
    HouseholdProfile,
    Status,
)

APPLY_URL = "https://www.fns.usda.gov/snap/state-directory"
PROGRAM_NAME = "SNAP (food assistance)"
SOURCE_URL = t.SNAP_YEARS[t.SNAP_ACTIVE_YEAR].source_url

META = Coverage(
    not_modeled=(
        "Immigration status",
        "Rules for students",
        "Who buys and cooks food together",
        "Your state's set utility amount (we only count bills you share)",
        "Child support you pay",
        "Higher income limits that some states use",
        "Strikes, past penalties and other rules that can block help",
        "The proof and interview the office will ask for",
        "Hours you work, and areas where the 3-month work rule is waived",
    )
)
_SIZE = "How many people are in your household"
_GROSS = "Your monthly income before taxes against the first income limit"
_NET = (
    "Your income after SNAP takes off some costs, against the second "
    "income limit"
)
_NET_ELDERLY = (
    "Your income after SNAP takes off some costs, against the net income limit"
)
_IF_ELDERLY = (
    "Your income and any costs you shared, under the rules for a home "
    "with someone 60 or older or disabled, in case that's you"
)
_ELDERLY = "Whether anyone is 60 or older or has a disability"
_NO_ELDERLY = (
    "Whether anyone is 60 or older or gets disability benefits (you "
    "didn't say, and it changes the rules)"
)
_AGE_NOT_USED = (
    "Whether anyone is 60 or older or has a disability (this screen "
    "needs that answered directly, and didn't use the age you gave to "
    "decide it)"
)
_SAVINGS = "Your cash and bank savings against your state's limit"
_NO_SAVINGS = (
    "Your savings (your state has a limit, and you didn't share a balance)"
)
_OTHER_SAVINGS = "Savings or property limits your state may set"
_SAVINGS_DECIDED = "Your income (the savings limit already decides this result)"
_GROSS_DECIDED = (
    "Rent, utility, child care and medical costs (they don't change the "
    "first income limit)"
)
_NO_SPLIT = "How much of your income comes from a job (you didn't say)"
_MEDICAL_LEFT_OUT = (
    "Medical costs (they only count for a member who is 60 or older or "
    "disabled)"
)
_WORK_RULE = "Whether SNAP's 3-month work rule may apply"
_NO_TABLES = (
    "Anything about your household, because this screener has no Alaska "
    "or Hawaii SNAP tables yet"
)


def _savings_coverage(profile: HouseholdProfile) -> Coverage:
    if profile.state not in t.SNAP_ASSET_TEST_STATES:
        return Coverage(not_modeled=(_OTHER_SAVINGS,))
    if profile.liquid_assets is None:
        return Coverage(not_modeled=(_NO_SAVINGS,))
    return Coverage((_SAVINGS,))


def _cost_coverage(profile: HouseholdProfile, elderly: bool) -> Coverage:
    """The costs that went into the net income estimate."""
    costs = [
        (profile.monthly_housing_cost, "Your rent or mortgage", "rent"),
        (profile.monthly_utility_cost, "Your utility costs", "utilities"),
        (
            profile.monthly_dependent_care_cost,
            "Your child or adult care costs",
            "child or adult care",
        ),
    ]
    if elderly:
        costs.append(
            (
                profile.monthly_medical_expenses,
                "Medical costs for a member who is 60 or older or disabled",
                "medical",
            )
        )
    shared = tuple(label for value, label, _ in costs if value is not None)
    unshared = [name for value, _, name in costs if value is None]
    missed = (
        (f"Costs you didn't share ({', '.join(unshared)})",) if unshared else ()
    )
    if not elderly and profile.monthly_medical_expenses:
        missed += (_MEDICAL_LEFT_OUT,)
    return Coverage(shared, missed)


def _screen_det(
    year: t.SnapYear,
    status: Status,
    reasons: list[str],
    coverage: Coverage,
    benefit: str | None = None,
) -> Determination:
    det = Determination(
        program="snap",
        program_name=PROGRAM_NAME,
        status=status,
        reasons=reasons,
        estimated_benefit=benefit,
        apply_url=APPLY_URL,
        data_vintage=year.vintage,
        source_url=year.source_url,
    )
    return with_coverage(det, coverage)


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

    # `_unasked` takes `_ELDERLY` back out when the flag was assumed.
    checked = META.plus(*_savings_coverage(profile)).plus(
        (_SIZE, _ELDERLY), income_left_out(profile)
    )

    def _det(status, reasons, benefit=None, coverage=None):
        if coverage is None:
            coverage = checked
        return _screen_det(year, status, reasons, coverage, benefit)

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

    with_net = checked.plus((_NET_ELDERLY,)).plus(
        *_cost_coverage(profile, elderly)
    )

    # Households with an elderly (60+) or disabled member skip the
    # gross test and are judged on net income alone.
    if elderly:
        checked = with_net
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
    checked = checked.plus((_GROSS,))
    if income > gross_limit:
        return (
            _det(
                Status.likely_ineligible,
                [
                    f"Monthly income {income_text} is above the "
                    f"{gross_text} gross limit (130% of poverty) for "
                    f"{who}.",
                ],
                coverage=checked.plus(not_modeled=(_GROSS_DECIDED,)),
            ),
            est_net,
        )

    checked = checked.plus((_NET,)).plus(*_cost_coverage(profile, elderly))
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
            META.plus((_ELDERLY, _SAVINGS), (_SAVINGS_DECIDED,)),
        )

    basis = _income_basis(profile)
    det, est_net = _assess(profile, year, elderly, basis.income, basis.earned)
    if not basis.earned_assumed:
        return det
    det = with_coverage(det, coverage_of(det).plus(not_modeled=(_NO_SPLIT,)))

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
        coverage_of(det),
        det.estimated_benefit or det_none.estimated_benefit,
    )


def _unasked(det: Determination, profile: HouseholdProfile) -> Determination:
    """A reading that took the elderly/disabled flag on assumption: it
    did not check it, and says so.
    """
    ages = [profile.adult_age, *(profile.adult_ages or ())]
    over_60 = any(age is not None and age >= 60 for age in ages)
    checked = coverage_of(det).plus(
        not_modeled=(_AGE_NOT_USED if over_60 else _NO_ELDERLY,)
    )
    modeled = tuple(x for x in checked.modeled if x != _ELDERLY)
    return with_coverage(det, Coverage(modeled, checked.not_modeled))


def _either_way(general: Coverage, elderly: Coverage) -> Coverage:
    """Coverage when only the elderly/disabled reading leaves a chance.

    What that reading checked holds only if the household has such a
    member, so it is listed as one conditional check. The general
    reading stopped early, but its "not checked because that already
    decides it" notes no longer hold: the other reading went on.
    """
    missed = tuple(
        x
        for x in general.not_modeled
        if x not in (_SAVINGS_DECIDED, _GROSS_DECIDED)
    )
    return Coverage(general.modeled, missed).plus(
        (_SIZE, _IF_ELDERLY), elderly.not_modeled
    )


def _screen_status(
    profile: HouseholdProfile, year: t.SnapYear
) -> Determination:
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
            Coverage(not_modeled=(_NO_TABLES,)),
        )

    flag = profile.snap_elderly_or_disabled
    if flag is not None:
        return _screen_known(profile, year, flag)

    # The elderly/disabled question was never answered. Screen as "no"
    # first; that answer can only be firm when "yes" would not change
    # it. A firm "likely ineligible" from an unasked question is the
    # answer most likely to stop someone applying.
    general = _unasked(_screen_known(profile, year, False), profile)
    if general.status != Status.likely_ineligible:
        return general
    elderly = _unasked(_screen_known(profile, year, True), profile)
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
        if assets_fail_under_both:
            return general
        return with_coverage(
            elderly, _either_way(coverage_of(general), coverage_of(elderly))
        )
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
        _either_way(coverage_of(general), coverage_of(elderly)),
        elderly.estimated_benefit,
    )


# --- Work-requirement time limit (ABAWD) -----------------------------
#
# Source: FNS "OBBB Implementation SNAP ABAWD Exceptions Revised"
# (https://www.fns.usda.gov/snap/obbb-abawd-exemptions-implementation),
# implementing P.L. 119-21 section 10102(a), effective 2025-07-04:
# adults 18 through 64 are subject to the time limit; the dependent-child
# exception is a child under 14; the homeless, veteran and former-foster-
# youth exceptions ended; Indians, Urban Indians and California Indians
# became exempt. Pregnancy and being unfit for work stay exceptions.

TIME_LIMIT_MIN_AGE = 18
TIME_LIMIT_MAX_AGE = 64
DEPENDENT_CHILD_UNDER = 14

TIME_LIMIT_CODE = "snap_time_limit"

_TIME_LIMIT_RULE = (
    "adults 18 to 64 with no child under 14 at home can usually get "
    "SNAP for only 3 months in any 3 years, unless they work or train "
    "about 20 hours a week (80 hours a month) or fit an exception, "
    "such as a disability, pregnancy, or being Native American."
)
_TIME_LIMIT_APPLIES = (
    f"Work rule: {_TIME_LIMIT_RULE} Ask your SNAP office which applies to you."
)
_TIME_LIMIT_MAY_APPLY = (
    f"Work rule that may apply: {_TIME_LIMIT_RULE} We can't tell "
    "from what you shared whether this applies to you, so ask your "
    "SNAP office."
)
_VETERAN_NOTE = " Being a veteran no longer counts as an exception by itself."


def _known_adult_ages(profile: HouseholdProfile) -> list[int]:
    """The ages stated for the household's adults, from both fields.

    `adult_ages` lists them (the person asking included); the older
    single `adult_age` is the person asking. Both come from the same
    intake and are filled independently, so an age in only one of them
    still counts. An `adult_age` already in the list is the same person,
    not a second adult; one that differs is kept as another adult. That
    fills in a missing age, but when the two are really the same person
    it hides an adult whose age is unknown, so the carried profile is
    reconciled between rounds (`HouseholdProfile.updated_with`). A
    profile that arrived another way (the API, the carried JSON) is read
    as given, a differing pair counting as two adults.
    """
    ages = list(profile.adult_ages or [])
    if profile.adult_age is not None and profile.adult_age not in ages:
        ages.append(profile.adult_age)
    return ages


def time_limit_caveat(profile: HouseholdProfile) -> Caveat | None:
    """The work-requirement time limit warning for this household, if
    the facts leave it open.

    Screening-level, one household-wide answer: a stated disability,
    pregnancy or SSDI, or a stated child under 14, is read as an
    exception for the whole household, so no caveat. Ages that are
    missing never suppress it: an unknown adult age, or children whose
    ages cannot rule out one under 14, give the "may apply" wording.
    The `has_elderly_or_disabled` flag alone is not an exception (a
    60 to 64 year old is still subject), so it only softens the
    wording. Not modeled: caring for an incapacitated person, student
    status, the Native American exception, hours worked, ALS or ESRD
    (`has_als_or_esrd` is not read here), and state exemptions and area
    waivers. The text states the rule in force since 2025-07-04; it is
    not dated, because the SNAP year tables it rides on do not carry
    the date.
    """
    if profile.is_pregnant or profile.has_disability or profile.receives_ssdi:
        return None
    child_ages = profile.child_ages or []
    if any(age < DEPENDENT_CHILD_UNDER for age in child_ages):
        return None

    stated_adults = _known_adult_ages(profile)
    # An 18-year-old is counted among the children but is subject too.
    working_age_known = any(
        TIME_LIMIT_MIN_AGE <= age <= TIME_LIMIT_MAX_AGE
        for age in [*stated_adults, *child_ages]
    )
    # No floor at 1: when every member is a child there is no adult,
    # stated or not, so no unknown adult age can keep the caveat open.
    adults = max(profile.household_size - profile.num_children, 0)
    some_adult_age_unknown = adults > len(stated_adults)
    # `num_children` counts minors only; an age of 19 or more filed in
    # `child_ages` is not one of them and settles nothing about them.
    minors_stated = sum(1 for age in child_ages if age < CHILD_AGE_LIMIT)
    children_settled = (
        profile.num_children == 0 or minors_stated >= profile.num_children
    )
    # Children whose ages are not all stated cannot rule out one in the
    # 18-64 range, so silence is reserved for a fully settled household.
    if (
        not working_age_known
        and not some_adult_age_unknown
        and children_settled
    ):
        return None
    firm = (
        working_age_known
        and children_settled
        and profile.has_elderly_or_disabled is not True
    )
    certainty, text = (
        ("applies", _TIME_LIMIT_APPLIES)
        if firm
        else ("may_apply", _TIME_LIMIT_MAY_APPLY)
    )
    if profile.is_veteran:
        text += _VETERAN_NOTE
    return Caveat(code=TIME_LIMIT_CODE, certainty=certainty, text=text)


def screen(profile: HouseholdProfile, year: t.SnapYear) -> Determination:
    """Screen against `year`'s tables and attach what the status does
    not cover.

    `year` is required: the runner resolves it from the as-of date and
    never calls this for a date no validity window covers. The time
    limit caveat rides on a result that could be read as "you can
    get SNAP" (likely or possibly eligible); the status itself is never
    changed by it.
    """
    det = _screen_status(profile, year)
    if det.status in (Status.likely_eligible, Status.possibly_eligible):
        det = with_coverage(det, coverage_of(det).plus((_WORK_RULE,)))
        caveat = time_limit_caveat(profile)
        if caveat is not None:
            return det.model_copy(update={"caveats": [*det.caveats, caveat]})
    return det


# Who this program counts as the household, shown at read-back.
HOUSEHOLD = (
    "SNAP",
    (
        "People who live together and usually buy and prepare food "
        "together. Spouses, people under 22 living with a parent, and "
        "children under 18 in the care of an adult who is not their "
        "parent (foster children aside) are counted together even if "
        "they eat separately."
    ),
    "https://www.ecfr.gov/current/title-7/section-273.1",
)
