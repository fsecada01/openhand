"""SNAP's work-requirement time limit (E0-T3, issue #3).

The 2025 act raised the age limit to 64, narrowed the dependent-child
exemption to a child under 14, and removed the homeless, veteran, and
foster-youth exemptions, effective 2025-07-04. A childless adult aged
18-64 who passes the income tests is still limited to three months of
SNAP in a 36-month period unless they meet a work requirement, so
`time_limit_caveat` has to say so — on the determination, without
downgrading the status the income tests earned.

Households are invented; nothing here touches the network or the API.
"""

import datetime

import pytest

from app.engine import evaluate
from app.schemas import HouseholdProfile, Status

AS_OF = datetime.date(2027, 2, 1)

# An adult and one child, both ages stated: the shape the dependent
# question turns on.
FAMILY = {"household_size": 2, "num_children": 1, "adult_ages": [32]}


def profile(**overrides) -> HouseholdProfile:
    base = {
        "state": "OH",
        "household_size": 1,
        "monthly_gross_income": 1_000,
        "monthly_earned_income": 1_000,
        "has_elderly_or_disabled": False,
    }
    base.update(overrides)
    return HouseholdProfile(**base)


def caveat_for(**overrides):
    """The time-limit caveat for one household, or None."""
    from app.engine.snap import time_limit_caveat

    return time_limit_caveat(profile(**overrides))


def determination_for(**overrides):
    return next(
        d for d in evaluate(profile(**overrides), AS_OF) if d.program == "snap"
    )


# --- the caveat's own rule ------------------------------------------------


@pytest.mark.parametrize(
    "ages",
    [
        # The ends of the age range, and both places an age can arrive:
        # the person asking (`adult_age`) or a list of everyone's
        # (`adult_ages`, from E0-T4). "I'm 40" alone is the commonest
        # shape a household arrives in.
        {"adult_age": 18},
        {"adult_age": 64},
        {"adult_ages": [30]},
        {"adult_age": 25, "adult_ages": [25, 40]},
    ],
)
def test_caveat_for_a_working_age_adult_with_no_dependents(ages):
    assert caveat_for(**ages) is not None


@pytest.mark.parametrize("age", [17, 65])
def test_no_caveat_outside_the_time_limit_age_range(age):
    # The limit is for adults 18-64; a child and an older adult are not
    # counted against it, whichever age field carries them.
    assert caveat_for(adult_age=age) is None


@pytest.mark.parametrize("child_age", [0, 5, 13])
def test_a_child_under_14_suppresses_the_caveat(child_age):
    assert caveat_for(**FAMILY, child_ages=[child_age]) is None


@pytest.mark.parametrize("child_age", [14, 16, 18])
def test_a_child_14_or_older_does_not_suppress_the_caveat(child_age):
    # The exemption was narrowed to a child under 14 in 2025, so a
    # 14-year-old no longer takes the household out of it.
    assert caveat_for(**FAMILY, child_ages=[child_age]) is not None


@pytest.mark.parametrize(
    "fact",
    [
        {"has_disability": True},
        {"is_pregnant": True},
        # SSDI is disability to SNAP in its own right (7 CFR 271.2).
        {"receives_ssdi": True},
    ],
)
def test_a_disability_or_pregnancy_fact_suppresses_the_caveat(fact):
    assert caveat_for(adult_age=30, **fact) is None


@pytest.mark.parametrize("fact", [{"is_veteran": True}, {"is_homeless": True}])
def test_the_exemptions_the_act_removed_do_not_suppress_it(fact):
    """Veterans and homeless people lost theirs in 2025.

    `is_homeless` is not a profile field today and pydantic ignores
    unknown keys, so this pins the rule whether or not one is added
    later: neither fact may switch the caveat off.
    """
    assert caveat_for(adult_age=30, **fact) is not None


def test_an_unknown_age_says_the_limit_may_apply():
    """No age stated is not the same as no time limit.

    Silence here is the bug this ticket is about: the person most
    likely to need the warning is the one whose age was never asked.
    """
    caveat = caveat_for()
    assert caveat is not None
    lowered = caveat.text.lower()
    assert "may" in lowered, "an unknown age has to stay hedged"
    assert "work" in lowered


# --- what the caveat says -------------------------------------------------


def test_the_caveat_names_the_limit_and_the_work_requirement():
    lowered = caveat_for(adult_age=30).text.lower()
    assert "3 months" in lowered or "three months" in lowered
    assert "work" in lowered


# --- on the determination -------------------------------------------------


def test_the_caveat_does_not_downgrade_the_status():
    d = determination_for(adult_age=30)
    assert d.status == Status.likely_eligible
    assert d.caveat is not None
    assert d.caveat.text.strip()


def test_no_caveat_on_the_determination_when_the_limit_does_not_apply():
    d = determination_for(**FAMILY, child_ages=[7])
    assert d.status == Status.likely_eligible
    assert d.caveat is None


def test_the_caveat_field_is_optional_on_every_determination():
    from app.schemas import Determination

    assert "caveat" in Determination.model_fields
    assert Determination.model_fields["caveat"].default is None


# --- the flag and partial ages never buy silence --------------------------


def test_the_elderly_flag_with_no_ages_still_hedges():
    """The flag is a member-level fact: with no age stated it cannot
    rule out a childless 18-64 co-resident, so the caveat stays —
    hedged, not silent."""
    caveat = caveat_for(has_elderly_or_disabled=True)
    assert caveat is not None
    assert "may" in caveat.text.lower()


def test_the_elderly_flag_with_partial_ages_still_hedges():
    # One 75-year-old is stated but the household holds three people:
    # the flag cannot rule out an unstated 18-64 adult either.
    caveat = caveat_for(
        has_elderly_or_disabled=True, adult_ages=[75], household_size=3
    )
    assert caveat is not None
    assert "may" in caveat.text.lower()


def test_an_18_year_old_in_child_ages_is_an_adult_for_the_limit():
    # Two exempt 70+ adults plus an 18-year-old child: the 18-year-old
    # is a childless adult the limit binds, so the age counts wherever
    # it arrived and the caveat must not go silent.
    caveat = caveat_for(
        has_elderly_or_disabled=True,
        adult_ages=[75, 70],
        num_children=1,
        child_ages=[18],
        household_size=3,
    )
    assert caveat is not None


# --- on the determination -------------------------------------------------


def test_no_caveat_stacks_on_the_uncovered_states_disclaimer():
    # AK's determination already says the screener doesn't cover its
    # tables; the work-requirement caveat must not stack on top.
    d = determination_for(state="AK", adult_age=30)
    assert d.status == Status.undetermined
    assert d.caveat is None


def test_the_explain_prompt_carries_the_caveat():
    """The plain-language pass sees `caveat` in the determination
    payload, but its prompt forbids going beyond the reasons — which
    carry the caveat nowhere — so the prompt needs an explicit rule
    keeping the warning in the summary."""
    from app.llm import explain

    assert "`caveat`" in explain.SYSTEM
    assert "never drop" in explain.SYSTEM.lower()
