"""What a screen checked and what it did not.

Each program module keeps its wording beside its rules: `META` holds what
that screen never checks, and each result adds the checks its own path
actually ran. A screen that stops early must not claim later checks.
"""

from typing import NamedTuple

from app.schemas import Determination, HouseholdProfile

NOTHING_CHECKED = (
    "Anything about your household, because this screener's figures "
    "don't cover this date"
)


class Coverage(NamedTuple):
    modeled: tuple[str, ...] = ()
    not_modeled: tuple[str, ...] = ()

    def plus(
        self,
        modeled: tuple[str, ...] = (),
        not_modeled: tuple[str, ...] = (),
    ) -> "Coverage":
        """This coverage with more items, each listed once."""
        return Coverage(
            tuple(dict.fromkeys(self.modeled + modeled)),
            tuple(dict.fromkeys(self.not_modeled + not_modeled)),
        )


def income_left_out(profile: HouseholdProfile) -> tuple[str, ...]:
    """What the S-Corp reading of income leaves out, when it was used."""
    if not profile.s_corp_pay_stated:
        return ()
    return (
        "Household income besides your S-Corp pay, such as a second job "
        "or a spouse's wages",
    )


def with_coverage(det: Determination, coverage: Coverage) -> Determination:
    return det.model_copy(
        update={
            "modeled": list(coverage.modeled),
            "not_modeled": list(coverage.not_modeled),
        }
    )


def coverage_of(det: Determination) -> Coverage:
    return Coverage(tuple(det.modeled), tuple(det.not_modeled))
