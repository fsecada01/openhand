"""Results that depend on immigration status, which is not modeled.

One coarse fact (E0-T5): when someone in the household is not a U.S.
citizen, or the person would rather not say, SNAP and Medicaid give no
result instead of one that could be wrong. Category rules are not
modeled. The answer only ever withholds a result.

Sources:
- SNAP, limits in force since 2025-07-04 (USDA FNS memo, 2025-10-31):
  https://www.fns.usda.gov/sites/default/files/resource-files/OBBB-Implementation-Memo-Alien-SNAP-Eligibility-Oct31.pdf
- Medicaid and CHIP, limits from 2026-10-01 (CMS letter SHO 26-001):
  https://www.medicaid.gov/federal-policy-guidance/downloads/sho26001.pdf
- Marketplace plans for lawfully present immigrants, savings limited
  from 2027 (HealthCare.gov):
  https://www.healthcare.gov/immigrants/lawfully-present-immigrants
"""

from app.schemas import (
    Caveat,
    Determination,
    HouseholdProfile,
    NoncitizenAnswer,
    Status,
)

CODE = "immigration_category"
HELP_URL = "https://www.lawhelp.org/"

REASON = (
    "This screener does not check immigration status rules, so it can't "
    "give a result for this program."
)
# Copy awaiting expert review (#54).
_RULES = {
    "snap": "Rules changed in 2025: fewer non-citizens can get SNAP.",
    "medicaid": (
        "Rules changed in 2025, with new Medicaid and CHIP limits from "
        "October 2026: fewer non-citizens can get full coverage. Lawfully "
        "present immigrants can still buy a plan at healthcare.gov, though "
        "fewer get savings on it from 2027."
    ),
}
_OPENING = {
    NoncitizenAnswer.yes: (
        "For people who are not U.S. citizens, this depends on their "
        "immigration status."
    ),
    NoncitizenAnswer.prefer_not_to_say: (
        "If anyone in your household is not a U.S. citizen, this "
        "depends on their immigration status."
    ),
}
_CLOSING = (
    "Others in your household, such as children who are U.S. citizens, "
    "may still qualify even if one person does not. A free legal aid "
    "group or benefits navigator can check your situation."
)


def apply(profile: HouseholdProfile, det: Determination) -> Determination:
    """`det`, withheld if it is a program these rules reach."""
    answer = profile.household_has_noncitizen_member
    group = det.program.split("_")[0]
    if answer not in _OPENING or group not in _RULES:
        return det
    caveat = Caveat(
        code=CODE,
        certainty=(
            "applies" if answer is NoncitizenAnswer.yes else "may_apply"
        ),
        text=f"{_OPENING[answer]} {_RULES[group]} {_CLOSING}",
        help_url=HELP_URL,
    )
    return det.model_copy(
        update={
            "status": Status.undetermined,
            # A result out of date keeps saying why.
            "reasons": det.reasons if det.data_stale else [REASON],
            "estimated_benefit": None,
            "modeled": [],
            "caveats": [caveat, *det.caveats],
        }
    )
