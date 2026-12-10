"""What OpenHand may keep or log about a screening.

OpenHand has no accounts and never asks for a name, but a person's
story can still hold names, contact details and health information,
and the household profile built from it holds health facts
(pregnancy, disability, SSDI, a named diagnosis, medical costs). This
module decides how little of that outlives the request:

- `summarize` builds the only record that is saved: the day, the
  engine version, the profile fields flagged KEEP in
  `app.schemas.HouseholdProfile`, the BAND fields as ranges, and the
  outcome of each screen whose result says nothing about health. No
  story, reasons text, ages, exact amounts or health facts.
- `log_failure` logs an exception's type and stack without its
  message, because messages (validation errors above all) can echo
  what the person typed.

What reaches the web-search provider is decided in
`app.services.resource_search` and `app.llm.need_category`.
"""

import logging
import sys
import traceback
from collections.abc import Callable
from datetime import UTC, datetime

from app.models import ScreeningSummary
from app.schemas import Determination, HouseholdProfile

# Screens whose outcome reveals nothing about health. The pregnancy
# and Medicare-disability screens only run, or only pass, for someone
# who is pregnant or disabled, so even their status is health data.
STORED_PROGRAMS = frozenset(
    {"snap", "medicaid_adult", "medicaid_chip_children", "eitc"}
)


def _income_band(monthly: float) -> str:
    if monthly <= 0:
        return "0"
    if monthly >= 5000:
        return "5000+"
    low = int(monthly // 1000) * 1000
    return f"{low}-{low + 999}"


def _capped(cap: int) -> Callable[[int], str]:
    def band(value: int) -> str:
        return f"{cap}+" if value >= cap else str(value)

    return band


# How each BAND field is coarsened. A test checks that every BAND
# field has an entry here.
BANDS: dict[str, Callable] = {
    "monthly_gross_income": _income_band,
    "household_size": _capped(6),
    "num_children": _capped(3),
}


def persist_flag(field: str) -> str | None:
    extra = HouseholdProfile.model_fields[field].json_schema_extra
    return extra.get("persist") if isinstance(extra, dict) else None


def household_facts(profile: HouseholdProfile) -> dict:
    """The profile reduced to what its `persist` flags allow."""
    facts: dict = {}
    for name in HouseholdProfile.model_fields:
        flag = persist_flag(name)
        value = getattr(profile, name)
        if flag == "keep":
            facts[name] = value.value if hasattr(value, "value") else value
        elif flag == "band":
            facts[name] = BANDS[name](value)
        elif flag != "drop":
            # Unflagged: refuse to guess. Tests catch this first.
            raise ValueError(f"HouseholdProfile.{name} has no persist flag")
    return facts


def summarize(
    profile: HouseholdProfile,
    determinations: list[Determination],
    engine_version: str,
) -> ScreeningSummary:
    return ScreeningSummary(
        created_on=datetime.now(UTC).date(),
        engine_version=engine_version,
        facts=household_facts(profile),
        outcomes={
            d.program: d.status.value
            for d in determinations
            if d.program in STORED_PROGRAMS
        },
    )


def log_failure(logger: logging.Logger, message: str) -> None:
    """Log the active exception without its message.

    Call from an `except` block in place of `logger.exception`.
    """
    exc = sys.exc_info()[1]
    if exc is None:
        logger.error(message)
        return
    stack = "".join(traceback.format_tb(exc.__traceback__))
    logger.error(
        "%s: %s (message withheld)\n%s",
        message,
        type(exc).__name__,
        stack.rstrip(),
    )
