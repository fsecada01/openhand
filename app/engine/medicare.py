"""Medicare disability-pathway screening.

Under-65 Medicare eligibility rides on SSDI: coverage begins
automatically after 24 months of SSDI entitlement (the statutory
waiting period) — it is 24 months of *benefit entitlement*, not of
diagnosis. The wait is waived for ALS, and ESRD has its own
dialysis/transplant-based rules. People 65+ qualify by age.

Disability-related hardship is one of the largest mutual aid request
categories, so this screen also surfaces the SSDI pathway itself when
someone reports a disability but no SSDI income.
"""

from app.engine.coverage import Coverage, coverage_of, with_coverage
from app.schemas import Determination, HouseholdProfile, Status

APPLY_URL = "https://www.ssa.gov/medicare/sign-up"
SOURCE_URL = "https://www.medicare.gov/basics/get-started-with-medicare"
DATA_VINTAGE = "Statutory rule (24-month SSDI waiting period)"
WAITING_MONTHS = 24

META = Coverage(
    not_modeled=(
        "Your work history, which Social Security checks",
        "Citizenship or residency rules",
        "Social Security's medical decision about a disability",
        "Help with paying Medicare costs",
        "Anyone else's age (only the person asking is checked)",
    )
)
_AGE = "Whether the person asking is 65 or older"
_SSDI = "Whether you get SSDI"
_ALS_ESRD = "That you mentioned ALS or kidney failure"
_MONTHS = "How many months you have had SSDI"
_NO_MONTHS = "How long you have had SSDI (you didn't say)"
_PATH = "Whether the SSDI path is worth a look"
_NO_AGE = "Your age (you didn't say)"
_WHICH_AGE = "Your age (we couldn't tell which age is yours)"
_NO_SSDI = "Whether you get SSDI (none was mentioned)"


def _det(
    status: Status, reasons: list[str], coverage: Coverage
) -> Determination:
    det = Determination(
        program="medicare_disability",
        program_name="Medicare (disability pathway)",
        status=status,
        reasons=reasons,
        apply_url=APPLY_URL,
        data_vintage=DATA_VINTAGE,
        source_url=SOURCE_URL,
    )
    return with_coverage(det, META.plus(*coverage))


def screen(profile: HouseholdProfile) -> Determination | None:
    det = _screen_path(profile)
    if det is None:
        return None
    # Every path reads the age first, so each result says whether it had it.
    checked = coverage_of(det)
    if profile.adult_age is None:
        missing = _WHICH_AGE if profile.adult_ages else _NO_AGE
        checked = checked.plus(not_modeled=(missing,))
    else:
        checked = checked.plus((_AGE,))
    return with_coverage(det, checked)


def _screen_path(profile: HouseholdProfile) -> Determination | None:
    age = profile.adult_age

    if age is not None and age >= 65:
        return _det(
            Status.likely_eligible,
            [
                "At 65 or older you qualify for Medicare by age, "
                "regardless of disability status.",
            ],
            Coverage(),
        )

    if profile.has_als_or_esrd:
        if profile.receives_ssdi:
            return _det(
                Status.likely_eligible,
                [
                    "With ALS, Medicare starts the same month SSDI "
                    "benefits begin — the 24-month wait is waived. "
                    "With end-stage renal disease, coverage is based "
                    "on dialysis or transplant dates.",
                ],
                Coverage((_ALS_ESRD, _SSDI)),
            )
        return _det(
            Status.possibly_eligible,
            [
                "ALS and end-stage renal disease have special "
                "Medicare rules that skip or shorten the usual "
                "24-month wait, but you need to apply through Social "
                "Security to start them.",
            ],
            # `receives_ssdi` is False when nobody mentioned it.
            Coverage((_ALS_ESRD,), (_NO_SSDI,)),
        )

    if profile.receives_ssdi:
        months = profile.months_on_ssdi
        if months is None:
            return _det(
                Status.possibly_eligible,
                [
                    "Medicare begins automatically after 24 months "
                    "of SSDI benefits. If you've received SSDI for "
                    "two years or more, you are likely already "
                    "enrolled or eligible now.",
                ],
                Coverage((_SSDI,), (_NO_MONTHS,)),
            )
        if months >= WAITING_MONTHS:
            return _det(
                Status.likely_eligible,
                [
                    f"You've received SSDI for {months} months — "
                    "past the 24-month waiting period, so Medicare "
                    "enrollment is automatic (check for your card or "
                    "contact Social Security if it hasn't arrived).",
                ],
                Coverage((_SSDI, _MONTHS)),
            )
        remaining = WAITING_MONTHS - months
        return _det(
            Status.likely_ineligible,
            [
                f"You've received SSDI for {months} months; Medicare "
                "starts automatically at month 25 — about "
                f"{remaining} more month(s).",
                "Until then, Medicaid or Marketplace coverage can "
                "bridge the gap (see the results above).",
            ],
            Coverage((_SSDI, _MONTHS)),
        )

    if profile.has_elderly_or_disabled:
        reasons = [
            "Medicare's disability pathway runs through SSDI: "
            "you first qualify for SSDI (a qualifying disability "
            "plus work history), then Medicare begins after 24 "
            "months of benefits.",
            "If you haven't applied for SSDI (or SSI, which "
            "brings Medicaid instead), that application is the "
            "place to start: ssa.gov/benefits/disability.",
        ]
        if profile.disability_diagnosis_match:
            reasons.insert(
                0,
                f"{profile.disability_diagnosis_match} is among the "
                "conditions SSA's own disability listings recognize "
                "— that can support an SSDI application.",
            )
        return _det(Status.undetermined, reasons, Coverage((_PATH,)))

    return None


# Who this program counts as the household, shown at read-back.
HOUSEHOLD = (
    "Medicare through disability",
    ("Looks at the person with the disability, not at household size."),
    "https://www.ssa.gov/benefits/disability/",
)
