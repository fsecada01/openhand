"""Published program thresholds; SNAP re-verified 2026-10-11 (FY2027).

Guideline-year is PER PROGRAM, not global: SNAP FY2027 uses the fixed
USDA COLA table (derived from 2026 FPL); Medicaid/CHIP screening in
mid-2026 uses the 2026 HHS poverty guidelines; EITC uses tax year 2025
until 2026-12-08 and tax year 2026 from 2026-12-09, the tax year whose
return a household will file next.

Sources:
- HHS poverty guidelines: https://aspe.hhs.gov/topics/
  poverty-economic-mobility/poverty-guidelines
- USDA SNAP FY2027 COLA memo (2026-08-21): https://www.usda.gov/sites/
  default/files/guidance-documents/fna.snap-cola2027.pdf
- KFF Medicaid expansion tracker: https://www.kff.org/medicaid/
  status-of-state-medicaid-expansion-decisions/
- IRS EITC parameters: Rev. Proc. 2024-40 (tax year 2025),
  https://www.irs.gov/pub/irs-drop/rp-24-40.pdf, section 3.06; and
  Rev. Proc. 2025-32 (tax year 2026),
  https://www.irs.gov/pub/irs-drop/rp-25-32.pdf, section 4.06.
"""

from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import date
from types import MappingProxyType

# --- HHS poverty guidelines (annual dollars) -------------------------

FPL_2026 = {
    "default": {"first_person": 15_960, "each_additional": 5_680},
    "AK": {"first_person": 19_950, "each_additional": 7_100},
    "HI": {"first_person": 18_360, "each_additional": 6_530},
}


def fpl_annual(household_size: int, state: str) -> float:
    """2026 poverty guideline for a household, by state group."""
    table = FPL_2026.get(state, FPL_2026["default"])
    extra = (household_size - 1) * table["each_additional"]
    return table["first_person"] + extra


def fpl_monthly(household_size: int, state: str) -> float:
    return fpl_annual(household_size, state) / 12


# --- SNAP, 48 states + DC --------------------------------------------
# AK and HI have separate USDA tables not loaded yet -> undetermined.
# USDA resets every table on Oct 1; FY2026 is kept alongside the
# active year so a stale-vs-current regression stays visible.


@dataclass(frozen=True)
class SnapYear:
    """One fiscal year of SNAP COLA values for the 48 states + DC."""

    vintage: str
    source_url: str
    gross_monthly: Mapping[int, int]
    gross_each_additional: int
    net_monthly: Mapping[int, int]
    net_each_additional: int
    max_allotment: Mapping[int, int]
    allotment_each_additional: int
    minimum_allotment: int
    standard_deduction: Mapping[int, int]
    standard_deduction_6_plus: int
    shelter_deduction_cap: int
    asset_limit_general: int
    asset_limit_elderly_disabled: int

    def standard_deduction_for(self, size: int) -> int:
        if size >= 6:
            return self.standard_deduction_6_plus
        return self.standard_deduction[size]

    def __post_init__(self):
        # frozen=True is shallow; make the tables read-only too.
        for f in fields(self):
            value = getattr(self, f.name)
            if isinstance(value, dict):
                object.__setattr__(self, f.name, MappingProxyType(value))


_SNAP_SOURCE = (
    "https://www.fns.usda.gov/snap/"
    "supplemental-nutrition-assistance-program-snap-"
    "income-eligibility-standards"
)
_SNAP_FY2027_COLA_SOURCE = (
    "https://www.usda.gov/sites/default/files/guidance-documents/"
    "fna.snap-cola2027.pdf"
)

SNAP_YEARS = {
    "FY2026": SnapYear(
        vintage="FY2026 (2025-10-01 to 2026-09-30)",
        source_url=_SNAP_SOURCE,
        gross_monthly={
            1: 1_696,
            2: 2_292,
            3: 2_888,
            4: 3_483,
            5: 4_079,
            6: 4_675,
            7: 5_271,
            8: 5_867,
        },
        gross_each_additional=596,
        net_monthly={
            1: 1_305,
            2: 1_763,
            3: 2_221,
            4: 2_680,
            5: 3_138,
            6: 3_596,
            7: 4_055,
            8: 4_513,
        },
        net_each_additional=459,
        max_allotment={
            1: 298,
            2: 546,
            3: 785,
            4: 994,
            5: 1_183,
            6: 1_421,
            7: 1_571,
            8: 1_789,
        },
        allotment_each_additional=218,
        minimum_allotment=24,
        standard_deduction={1: 209, 2: 209, 3: 209, 4: 223, 5: 261},
        standard_deduction_6_plus=299,
        shelter_deduction_cap=744,
        asset_limit_general=3_000,
        asset_limit_elderly_disabled=4_500,
    ),
    "FY2027": SnapYear(
        vintage="FY2027 (2026-10-01 to 2027-09-30)",
        source_url=_SNAP_FY2027_COLA_SOURCE,
        gross_monthly={
            1: 1_729,
            2: 2_345,
            3: 2_960,
            4: 3_575,
            5: 4_191,
            6: 4_806,
            7: 5_421,
            8: 6_037,
        },
        gross_each_additional=616,
        net_monthly={
            1: 1_330,
            2: 1_804,
            3: 2_277,
            4: 2_750,
            5: 3_224,
            6: 3_697,
            7: 4_170,
            8: 4_644,
        },
        net_each_additional=474,
        max_allotment={
            1: 306,
            2: 562,
            3: 808,
            4: 1_023,
            5: 1_217,
            6: 1_463,
            7: 1_616,
            8: 1_841,
        },
        allotment_each_additional=225,
        minimum_allotment=25,
        standard_deduction={1: 217, 2: 217, 3: 217, 4: 229, 5: 268},
        standard_deduction_6_plus=308,
        shelter_deduction_cap=769,
        asset_limit_general=3_000,
        asset_limit_elderly_disabled=4_750,
    ),
}

SNAP_ACTIVE_YEAR = "FY2027"
_SNAP = SNAP_YEARS[SNAP_ACTIVE_YEAR]

SNAP_STATES_COVERED = "48_states_dc"
SNAP_DATA_VINTAGE = _SNAP.vintage

SNAP_GROSS_MONTHLY = _SNAP.gross_monthly
SNAP_GROSS_EACH_ADDITIONAL = _SNAP.gross_each_additional
SNAP_NET_MONTHLY = _SNAP.net_monthly
SNAP_NET_EACH_ADDITIONAL = _SNAP.net_each_additional
SNAP_MAX_ALLOTMENT = _SNAP.max_allotment
SNAP_ALLOTMENT_EACH_ADDITIONAL = _SNAP.allotment_each_additional
SNAP_MIN_ALLOTMENT = _SNAP.minimum_allotment
SNAP_STANDARD_DEDUCTION = _SNAP.standard_deduction
SNAP_STANDARD_DEDUCTION_6_PLUS = _SNAP.standard_deduction_6_plus
SNAP_EARNED_INCOME_DEDUCTION_PCT = 0.20

# Excess shelter deduction cap, 48 states + DC. Uncapped for
# households with an elderly or disabled member.
SNAP_SHELTER_DEDUCTION_CAP = _SNAP.shelter_deduction_cap

# Elderly/disabled households can deduct unreimbursed medical expenses
# over this monthly floor. Statutory, so absent from the COLA memo;
# unchanged for FY2027.
SNAP_MEDICAL_EXPENSE_FLOOR = 35

# An elderly/disabled household's estimated net income is reported as
# "likely ineligible" only past this multiple of the net limit. Policy
# has no hard ceiling (the medical and shelter deductions are uncapped
# for these households), so this is a screening judgment call: closer
# than this, the unestimated deductions could still decide it.
SNAP_ELDERLY_CEILING_MULTIPLE = 2

# Federal asset limits: general, and for a household with an elderly
# (60+) or disabled member.
SNAP_ASSET_LIMIT_GENERAL = _SNAP.asset_limit_general
SNAP_ASSET_LIMIT_ELDERLY_DISABLED = _SNAP.asset_limit_elderly_disabled

# States that have NOT adopted Broad-Based Categorical Eligibility and
# so still apply the federal asset test above. A handful of other
# states (AR, ID, IN, NE, TX) use BBCE but with their own higher/custom
# asset limits — deliberately excluded here since those limits aren't
# sourced, so the app treats them like any other BBCE state (no asset
# gate) rather than guessing a wrong number. Source: USDA FNS BBCE
# overview + Propel (https://www.propel.app/snap/asset-limits-states/),
# verified 2026-07-13.
SNAP_ASSET_TEST_STATES = {"KS", "MS", "MO", "SD", "TN", "UT", "WY"}

# SNAP work-requirement time limit (issue #3): an adult aged 18-64 who
# lives with no child under 14, has no disability, and is not pregnant
# is limited to 3 months of SNAP in any 36-month period unless they
# meet a work requirement. The 2025 act, effective 2025-07-04, raised
# the age limit to 64, narrowed the dependent-child exemption to under
# 14, and removed the exemptions for homeless people, veterans, and
# foster youth. Source: 7 CFR 273.24(b)(7),
# https://www.ecfr.gov/current/title-7/section-273.24. No validity
# window is loaded for this rule: it doesn't expire, and the earliest
# SNAP window below (FY2026, from 2025-10-01) already starts after the
# 2025-07-04 effective date, so every date the engine answers is
# governed by the amended rule.
SNAP_TIME_LIMIT_AGE_MIN = 18
SNAP_TIME_LIMIT_AGE_MAX = 64
SNAP_TIME_LIMIT_CHILD_AGE = 14
SNAP_TIME_LIMIT_MONTHS = 3
SNAP_TIME_LIMIT_PERIOD_MONTHS = 36


def snap_limit(
    table: Mapping[int, int], each_additional: int, size: int
) -> int:
    if size <= 8:
        return table[size]
    return table[8] + (size - 8) * each_additional


def snap_standard_deduction(size: int) -> int:
    return _SNAP.standard_deduction_for(size)


# --- Medicaid / CHIP (mid-2026) ---------------------------------------

MEDICAID_DATA_VINTAGE = "2026 FPL guidelines; expansion map May 2026"
MEDICAID_NON_EXPANSION = {
    "AL",
    "FL",
    "GA",
    "KS",
    "MS",
    "SC",
    "TN",
    "TX",
    "WI",
    "WY",
}
MEDICAID_ADULT_EXPANSION_PCT = 1.38
# Nearly all states cover children to >=200% FPL; national median 255%.
CHILD_FLOOR_PCT = 2.00
CHILD_MEDIAN_PCT = 2.55
# Pregnant coverage: statutory floor 138%; 38 states at/above 200%.
PREGNANT_FLOOR_PCT = 1.38
PREGNANT_COMMON_PCT = 2.00

# --- EITC ---------------------------------------------------------------
# One table per tax year, selected by the validity windows below. The
# credit and phaseout percentages are fixed by statute (26 U.S.C.
# 32(b)(1)); the dollar amounts are inflation-adjusted every year by an
# IRS revenue procedure.


@dataclass(frozen=True)
class EitcBracket:
    """EITC parameters for one number of qualifying children."""

    credit_rate: float
    earned_income_amount: int
    max_credit: int
    phaseout_rate: float
    phaseout_start: int
    phaseout_start_mfj: int
    completed_phaseout: int
    completed_phaseout_mfj: int


@dataclass(frozen=True)
class EitcYear:
    """One tax year of EITC parameters."""

    vintage: str
    source_url: str
    investment_income_limit: int
    # {qualifying children (3 means 3 or more): bracket}
    brackets: Mapping[int, EitcBracket]

    def __post_init__(self):
        object.__setattr__(self, "brackets", MappingProxyType(self.brackets))


EITC_YEARS = {
    "TY2025": EitcYear(
        vintage="Tax year 2025 (Rev. Proc. 2024-40)",
        source_url="https://www.irs.gov/pub/irs-drop/rp-24-40.pdf",
        investment_income_limit=11_950,
        brackets={
            0: EitcBracket(
                0.0765, 8_490, 649, 0.0765, 10_620, 17_730, 19_104, 26_214
            ),
            1: EitcBracket(
                0.34, 12_730, 4_328, 0.1598, 23_350, 30_470, 50_434, 57_554
            ),
            2: EitcBracket(
                0.40, 17_880, 7_152, 0.2106, 23_350, 30_470, 57_310, 64_430
            ),
            3: EitcBracket(
                0.45, 17_880, 8_046, 0.2106, 23_350, 30_470, 61_555, 68_675
            ),
        },
    ),
    "TY2026": EitcYear(
        vintage="Tax year 2026 (Rev. Proc. 2025-32)",
        source_url="https://www.irs.gov/pub/irs-drop/rp-25-32.pdf",
        investment_income_limit=12_200,
        brackets={
            0: EitcBracket(
                0.0765, 8_680, 664, 0.0765, 10_860, 18_140, 19_540, 26_820
            ),
            1: EitcBracket(
                0.34, 13_020, 4_427, 0.1598, 23_890, 31_160, 51_593, 58_863
            ),
            2: EitcBracket(
                0.40, 18_290, 7_316, 0.2106, 23_890, 31_160, 58_629, 65_899
            ),
            3: EitcBracket(
                0.45, 18_290, 8_231, 0.2106, 23_890, 31_160, 62_974, 70_244
            ),
        },
    ),
}
EITC_CHILDLESS_AGE_RANGE = (25, 64)

# Self-employment tax: 15.3% (26 U.S.C. 1401(a)-(b)) on net earnings,
# which are 92.35% of net profit (26 U.S.C. 1402(a)(12)), owed only once
# net earnings reach $400 (26 U.S.C. 1402(b)). Half of it is deducted
# above the line (26 U.S.C. 164(f)), which lowers both AGI and EITC
# earned income (IRS Pub. 596, Worksheet B). The Social Security part
# stops at the wage base, far above every EITC income limit, so the
# flat rate is exact for anyone the EITC screen can find eligible.
SE_TAX_RATE = 0.153
SE_NET_EARNINGS_SHARE = 0.9235
SE_TAX_MIN_NET_EARNINGS = 400


# --- Validity windows -------------------------------------------------


@dataclass(frozen=True)
class ThresholdSet:
    """One published table with the dates it may be applied to.

    `program` groups sets that compete for the same date ("snap",
    "medicaid", "eitc"); `key` names the set within the group.
    `effective_through` is inclusive. A date no set covers must never
    be answered with a computed result.
    """

    program: str
    key: str
    vintage: str
    effective_from: date
    effective_through: date
    source_url: str
    last_verified: date

    def covers(self, as_of: date) -> bool:
        return self.effective_from <= as_of <= self.effective_through


_POVERTY_SOURCE = (
    "https://aspe.hhs.gov/topics/poverty-economic-mobility/poverty-guidelines"
)

THRESHOLD_SETS = (
    ThresholdSet(
        program="snap",
        key="FY2026",
        vintage=SNAP_YEARS["FY2026"].vintage,
        effective_from=date(2025, 10, 1),
        effective_through=date(2026, 9, 30),
        source_url=_SNAP_SOURCE,
        last_verified=date(2026, 7, 13),
    ),
    ThresholdSet(
        program="snap",
        key="FY2027",
        vintage=SNAP_YEARS["FY2027"].vintage,
        effective_from=date(2026, 10, 1),
        effective_through=date(2027, 9, 30),
        source_url=_SNAP_SOURCE,
        last_verified=date(2026, 10, 11),
    ),
    # The 2026 HHS guidelines apply until the 2027 guidelines take
    # effect for Medicaid/CHIP, historically around April 1.
    ThresholdSet(
        program="medicaid",
        key="2026",
        vintage=MEDICAID_DATA_VINTAGE,
        effective_from=date(2026, 1, 1),
        effective_through=date(2027, 3, 31),
        source_url=_POVERTY_SOURCE,
        last_verified=date(2026, 7, 13),
    ),
    # Tax year 2026 applies from 2026-12-09: by then the tax-year-2025
    # filing season is long over and the next return a household files
    # is for 2026. Load tax year 2027 once its revenue procedure is out.
    ThresholdSet(
        program="eitc",
        key="TY2025",
        vintage=EITC_YEARS["TY2025"].vintage,
        effective_from=date(2026, 1, 1),
        effective_through=date(2026, 12, 8),
        source_url=EITC_YEARS["TY2025"].source_url,
        last_verified=date(2026, 12, 9),
    ),
    ThresholdSet(
        program="eitc",
        key="TY2026",
        vintage=EITC_YEARS["TY2026"].vintage,
        effective_from=date(2026, 12, 9),
        effective_through=date(2027, 12, 31),
        source_url=EITC_YEARS["TY2026"].source_url,
        last_verified=date(2026, 12, 9),
    ),
)


def _check_snap_sets_match_years() -> None:
    """Fail at import if a SNAP window and its table drift apart."""
    keys = {ts.key for ts in THRESHOLD_SETS if ts.program == "snap"}
    if keys != set(SNAP_YEARS):
        raise RuntimeError(
            "SNAP validity windows and SNAP_YEARS disagree: "
            f"windows={sorted(keys)}, tables={sorted(SNAP_YEARS)}"
        )
    for ts in THRESHOLD_SETS:
        if ts.program == "snap" and ts.vintage != SNAP_YEARS[ts.key].vintage:
            raise RuntimeError(f"SNAP {ts.key} vintage mismatch")


_check_snap_sets_match_years()


def _check_eitc_sets_match_years() -> None:
    """Fail at import if an EITC window and its table drift apart."""
    keys = {ts.key for ts in THRESHOLD_SETS if ts.program == "eitc"}
    if keys != set(EITC_YEARS):
        raise RuntimeError(
            "EITC validity windows and EITC_YEARS disagree: "
            f"windows={sorted(keys)}, tables={sorted(EITC_YEARS)}"
        )
    for ts in THRESHOLD_SETS:
        if ts.program == "eitc" and ts.vintage != EITC_YEARS[ts.key].vintage:
            raise RuntimeError(f"EITC {ts.key} vintage mismatch")


_check_eitc_sets_match_years()


def resolve(program: str, as_of: date) -> ThresholdSet | None:
    """The set for `program` whose window covers `as_of`, if any."""
    for ts in THRESHOLD_SETS:
        if ts.program == program and ts.covers(as_of):
            return ts
    return None
