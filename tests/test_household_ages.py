"""Household member ages in the profile and intake (E0-T4, issue #4).

`child_ages` and `adult_ages` are None when nobody stated any ages —
which is different from an empty list and from a guess. The LLM
extracts only ages the person actually gave; `num_children` is derived
from the ages in Python, never left for the model to guess.

The Anthropic client is mocked throughout — these must never hit the
live API (see tests/conftest.py and the project's no-live-API rule).
"""

from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from app.llm import intake
from app.schemas import (
    HouseholdProfile,
    IntakeExtraction,
    IntakeFacts,
)

AGE_FIELDS = ("child_ages", "adult_ages")


def _fake_client(facts: IntakeFacts):
    response = SimpleNamespace(parsed_output=facts)
    messages = SimpleNamespace(parse=lambda **kwargs: response)
    return SimpleNamespace(messages=messages)


def _profile(**overrides) -> HouseholdProfile:
    base: dict[str, Any] = dict(
        state="OH", household_size=4, monthly_gross_income=2_000
    )
    base.update(overrides)
    return HouseholdProfile(**base)


def _extract(monkeypatch, facts: IntakeFacts) -> IntakeExtraction:
    monkeypatch.setattr(intake, "get_client", lambda: _fake_client(facts))
    return intake.extract("help")


# --- schema: both models stay in sync --------------------------------


@pytest.mark.parametrize("name", AGE_FIELDS)
def test_age_fields_exist_on_every_model_with_a_description(name):
    for model in (IntakeFacts, IntakeExtraction, HouseholdProfile):
        field = model.model_fields[name]
        assert field.description, f"{model.__name__}.{name} has no description"
        assert field.default is None, (
            f"{model.__name__}.{name} must default to None (not stated), "
            "never an empty list"
        )


def test_every_intake_field_exists_on_the_profile():
    """pydantic ignores unknown keys, so a field added to IntakeFacts
    but not to HouseholdProfile would be extracted, then silently
    dropped by `to_profile` and `updated_with`. Covers the ages."""
    missing = set(IntakeFacts.model_fields) - set(HouseholdProfile.model_fields)
    assert not missing, f"IntakeFacts fields the profile lacks: {missing}"
    assert set(IntakeFacts.model_fields) <= set(IntakeExtraction.model_fields)


def test_intake_schema_stays_inside_the_structured_output_limits():
    """Anthropic caps a request at 24 optional and 16 union-typed
    parameters (structured-outputs schema rules). Every IntakeFacts
    field is optional and nullable, so each counts toward both. The
    live intake call sends only this schema."""
    fields = IntakeFacts.model_fields
    assert len(fields) <= 16, (
        f"IntakeFacts has {len(fields)} nullable fields; the API allows "
        "16 union-typed parameters per request. Split the extraction "
        "into a second call, as the supplemental facts are."
    )


def test_age_lists_in_the_llm_schema_carry_no_unsupported_constraints():
    """Structured outputs reject array constraints beyond minItems 0/1
    and numeric min/max; range checks belong on HouseholdProfile."""
    schema = IntakeFacts.model_json_schema()
    for name in AGE_FIELDS:
        text = str(schema["properties"][name])
        for banned in ("maxItems", "minimum", "maximum", "exclusiveM"):
            assert banned not in text, f"{name} schema has {banned}"


# --- profile validation ---------------------------------------------


def test_profile_ages_default_to_not_stated():
    p = _profile()
    assert p.child_ages is None
    assert p.adult_ages is None


def test_profile_accepts_stated_ages():
    p = _profile(child_ages=[4, 9], adult_ages=[34, 61])
    assert p.child_ages == [4, 9]
    assert p.adult_ages == [34, 61]


@pytest.mark.parametrize("name", AGE_FIELDS)
@pytest.mark.parametrize("bad", [[-1], [131], [5, 200]])
def test_profile_rejects_impossible_ages(name, bad):
    with pytest.raises(ValidationError):
        _profile(**{name: bad})


@pytest.mark.parametrize("name", AGE_FIELDS)
def test_profile_rejects_more_ages_than_a_household_can_have(name):
    with pytest.raises(ValidationError):
        _profile(**{name: [10] * 21})


def test_profile_raises_num_children_to_the_ages_it_was_given():
    assert _profile(num_children=0, child_ages=[4, 9]).num_children == 2


def test_profile_keeps_a_larger_num_children_when_ages_are_partial():
    # "Three kids, one of them is 5": only one age is known.
    p = _profile(num_children=3, child_ages=[5])
    assert p.num_children == 3
    assert p.child_ages == [5]


def test_profile_adult_ages_do_not_change_num_children():
    assert _profile(num_children=1, adult_ages=[30, 31]).num_children == 1


def test_an_adult_child_age_does_not_raise_num_children():
    # num_children counts children under 19; a 20-year-old stated in
    # child_ages (a disabled adult child, a college student) must not
    # inflate the count the engine uses.
    assert _profile(num_children=0, child_ages=[20]).num_children == 0


# --- intake extraction (mocked LLM) ---------------------------------


def test_extract_stated_child_ages_reach_the_profile_derived(monkeypatch):
    facts = IntakeFacts(
        state="OH",
        household_size=3,
        monthly_gross_income=2_000,
        child_ages=[4, 9],
        adult_ages=[34],
    )
    result = _extract(monkeypatch, facts)

    assert result.child_ages == [4, 9]
    assert result.adult_ages == [34]
    # The extraction passes the model's count through (None when the
    # model stated none); deriving it here would synthesize a number
    # from this round's text alone, and a phase-2 overlay would write
    # it over a larger carried count. The derivation happens on the
    # profile instead.
    assert result.num_children is None
    assert result.to_profile().num_children == 2


def test_extract_partial_ages_keep_the_stated_child_count(monkeypatch):
    facts = IntakeFacts(
        state="OH",
        household_size=4,
        monthly_gross_income=2_000,
        num_children=3,
        child_ages=[5],
    )
    result = _extract(monkeypatch, facts)

    assert result.num_children == 3
    assert result.child_ages == [5]
    assert result.adult_ages is None


def test_more_ages_than_a_stated_count_win_on_the_profile(monkeypatch):
    facts = IntakeFacts(
        state="OH",
        household_size=4,
        monthly_gross_income=2_000,
        num_children=1,
        child_ages=[4, 9],
    )
    assert _extract(monkeypatch, facts).to_profile().num_children == 2


def test_extract_absent_ages_stay_unstated(monkeypatch):
    facts = IntakeFacts(
        state="OH", household_size=2, monthly_gross_income=2_000
    )
    result = _extract(monkeypatch, facts)

    assert result.child_ages is None
    assert result.adult_ages is None
    assert result.num_children is None


def test_extract_empty_age_list_derives_nothing(monkeypatch):
    facts = IntakeFacts(
        state="OH",
        household_size=2,
        monthly_gross_income=2_000,
        child_ages=[],
    )
    assert _extract(monkeypatch, facts).num_children is None


def test_to_profile_carries_the_ages_to_the_engine(monkeypatch):
    facts = IntakeFacts(
        state="OH",
        household_size=3,
        monthly_gross_income=2_000,
        child_ages=[4, 9],
        adult_ages=[34],
    )
    profile = _extract(monkeypatch, facts).to_profile()

    assert profile.child_ages == [4, 9]
    assert profile.adult_ages == [34]
    assert profile.num_children == 2


def test_to_profile_without_ages_leaves_them_unstated(monkeypatch):
    facts = IntakeFacts(
        state="OH", household_size=2, monthly_gross_income=2_000
    )
    profile = _extract(monkeypatch, facts).to_profile()

    assert profile.child_ages is None
    assert profile.adult_ages is None
    assert profile.num_children == 0


def test_intake_prompt_says_to_extract_only_stated_ages():
    text = intake.SYSTEM
    assert "child_ages" in text and "adult_ages" in text
    lowered = text.lower()
    assert "only" in lowered and "stated" in lowered
    assert "num_children" in text


# --- phase-2 overlay ------------------------------------------------


def test_updated_with_adds_ages_a_later_round_states():
    carried = _profile(num_children=0)
    merged = carried.updated_with(
        IntakeExtraction(child_ages=[4, 9], adult_ages=[34])
    )
    assert merged.child_ages == [4, 9]
    assert merged.adult_ages == [34]
    assert merged.num_children == 2


def test_updated_with_a_round_that_states_no_ages_keeps_the_carried_ones():
    carried = _profile(child_ages=[4, 9], adult_ages=[34])
    merged = carried.updated_with(IntakeExtraction(monthly_gross_income=900))
    assert merged.child_ages == [4, 9]
    assert merged.adult_ages == [34]


def test_updated_with_corrected_ages_replace_the_carried_list():
    carried = _profile(child_ages=[4, 9])
    merged = carried.updated_with(IntakeExtraction(child_ages=[5, 9]))
    assert merged.child_ages == [5, 9]


def test_updated_with_partial_ages_do_not_shrink_a_carried_count():
    # "Three kids, one is 5" said in a later round: the model sees only
    # this round's text, so it states one age and no count. A derived
    # count written over the overlay would shrink the household; the
    # carried count must survive.
    carried = _profile(num_children=3)
    merged = carried.updated_with(IntakeExtraction(child_ages=[5]))
    assert merged.num_children == 3
    assert merged.child_ages == [5]


def test_updated_with_a_bare_zero_count_does_not_erase_carried_children():
    # A 0 the model returned for a round about something else (rent,
    # income) is indistinguishable from a stated "no children": the
    # schema only types it as a nullable int. It must not wipe the
    # carried count and ages, which would switch off the EITC child
    # tier and Medicaid child coverage with no error. A stale ages list
    # holds the count up, as it did before the overlay existed.
    carried = _profile(num_children=3, child_ages=[4, 9, 12])
    merged = carried.updated_with(IntakeExtraction(num_children=0))
    assert merged.num_children == 3
    assert merged.child_ages == [4, 9, 12]


def test_updated_with_a_zero_count_on_an_unrelated_round_changes_nothing():
    carried = _profile(num_children=2, child_ages=[4, 9])
    merged = carried.updated_with(
        IntakeExtraction(num_children=0, monthly_gross_income=2_600)
    )
    assert merged.monthly_gross_income == 2_600
    assert merged.num_children == 2
    assert merged.child_ages == [4, 9]


@pytest.mark.parametrize(
    ("carried", "expected"),
    [
        # Ages cover the count, only part of it, or are absent: a bare 0
        # is no information in every one of them, not just the first.
        (dict(num_children=3, child_ages=[4, 9, 12]), 3),
        (dict(num_children=5, child_ages=[4]), 5),
        (dict(num_children=3), 3),
    ],
)
def test_updated_with_a_bare_zero_keeps_the_carried_count(carried, expected):
    # "Three kids" with no ages is the commonest carried shape (ages are
    # optional), and the validator only raises a count to the ages given,
    # so a 0 left in the overlay would still lower it: 5/[4] became 1,
    # 3/no ages became 0.
    merged = _profile(**carried).updated_with(IntakeExtraction(num_children=0))
    assert merged.num_children == expected


def test_updated_with_a_zero_count_still_applies_with_no_carried_children():
    merged = _profile(num_children=0).updated_with(
        IntakeExtraction(num_children=0)
    )
    assert merged.num_children == 0


def test_updated_with_a_bare_zero_next_to_partial_fresh_ages_keeps_the_count():
    merged = _profile(num_children=3).updated_with(
        IntakeExtraction(num_children=0, child_ages=[5])
    )
    assert merged.child_ages == [5]
    assert merged.num_children == 3


def test_the_count_field_tells_the_model_to_leave_it_null_unless_stated():
    # The code can't tell a stated 0 from a defaulted one, so the field
    # the model fills in has to say it: the prompt alone is not enough.
    description = IntakeFacts.model_fields["num_children"].description
    assert description and "stated" in description.lower()
    assert "null" in description.lower()


def test_updated_with_a_smaller_count_correction_below_carried_ages():
    carried = _profile(num_children=3, child_ages=[4, 9])
    merged = carried.updated_with(IntakeExtraction(num_children=1))
    assert merged.num_children == 1
    assert merged.child_ages is None


def test_updated_with_drops_impossible_ages_instead_of_raising():
    # The overlay path needs the same guard `to_profile` has: the
    # screen router catches any overlay failure and keeps the carried
    # profile, so one bogus age must not silently discard every other
    # fact the phase-2 round stated.
    carried = _profile(monthly_gross_income=2_000)
    merged = carried.updated_with(
        IntakeExtraction(
            monthly_gross_income=1_500,
            child_ages=[5, 200, -1],
            adult_ages=[30] * 25,
        )
    )
    assert merged.child_ages == [5]
    assert merged.adult_ages == [30] * 20  # capped at one household
    assert merged.monthly_gross_income == 1_500  # the rest of the round stands


def test_updated_with_an_all_impossible_age_list_keeps_the_carried_ones():
    # No usable age was stated this round, so the carried list — stated
    # in an earlier round that passed validation — survives.
    carried = _profile(child_ages=[4, 9])
    merged = carried.updated_with(IntakeExtraction(child_ages=[200]))
    assert merged.child_ages == [4, 9]
    assert merged.num_children == 2


@pytest.mark.parametrize("fresh", [[22], [22, 25], [19], [20]])
def test_updated_with_an_adult_only_age_list_leaves_the_children_alone(fresh):
    # "My oldest is 22" says nothing about the younger children: child
    # ages can be partial, so a list with no minor in it is not a census
    # of the household. Count and carried ages stand; the adults' ages
    # are not children's.
    carried = _profile(num_children=3, child_ages=[4, 9, 12])
    merged = carried.updated_with(IntakeExtraction(child_ages=fresh))
    assert merged.num_children == 3
    assert merged.child_ages == [4, 9, 12]


def test_updated_with_an_adult_only_list_keeps_a_partial_carried_count():
    carried = _profile(num_children=3, child_ages=[5])
    merged = carried.updated_with(IntakeExtraction(child_ages=[22]))
    assert merged.num_children == 3
    assert merged.child_ages == [5]


def test_updated_with_keeps_only_the_minors_of_a_mixed_age_list():
    carried = _profile(num_children=2, child_ages=[4, 9])
    merged = carried.updated_with(IntakeExtraction(child_ages=[6, 22]))
    assert merged.child_ages == [6]
    assert merged.num_children == 2


def test_updated_with_a_stated_count_stands_with_an_adult_only_age_list():
    # The 22 is not a child's age and is dropped; the stated count is a
    # fresh fact and wins over the carried minors' ages.
    carried = _profile(num_children=2, child_ages=[4, 9])
    merged = carried.updated_with(
        IntakeExtraction(num_children=1, child_ages=[22])
    )
    assert merged.num_children == 1
    assert merged.child_ages is None


def test_to_profile_drops_impossible_ages_instead_of_raising(monkeypatch):
    # The LLM schema carries no range or length limits (the
    # structured-output API forbids them) and the routers call
    # to_profile unguarded, so one bogus age must not turn a whole
    # screening into an unhandled ValidationError.
    facts = IntakeFacts(
        state="OH",
        household_size=2,
        monthly_gross_income=1_500,
        child_ages=[5, 200, -1],
        adult_ages=[30] * 25,
    )
    profile = _extract(monkeypatch, facts).to_profile()
    assert profile.child_ages == [5]
    assert profile.adult_ages == [30] * 20  # capped at one household


@pytest.mark.parametrize(
    ("ages", "kept"), [([22, 25], None), ([4, 22], [4]), ([19], None)]
)
def test_to_profile_keeps_only_minors_in_child_ages(monkeypatch, ages, kept):
    facts = IntakeFacts(
        state="OH",
        household_size=3,
        monthly_gross_income=2_000,
        child_ages=ages,
    )
    profile = _extract(monkeypatch, facts).to_profile()
    assert profile.child_ages == kept


def test_to_profile_a_stated_count_stands_with_an_adult_only_age_list(
    monkeypatch,
):
    facts = IntakeFacts(
        state="OH",
        household_size=4,
        monthly_gross_income=2_000,
        num_children=2,
        child_ages=[22],
    )
    assert _extract(monkeypatch, facts).to_profile().num_children == 2


def test_updated_with_minors_listed_after_a_full_cap_of_adults_are_kept():
    # The 20-entry cap must come after the minors filter: filtering
    # second dropped the two children listed after twenty adult ages.
    carried = _profile(num_children=3, child_ages=[4, 9, 12])
    merged = carried.updated_with(
        IntakeExtraction(child_ages=[30] * 20 + [5, 7])
    )
    assert merged.child_ages == [5, 7]
    assert merged.num_children == 3


def test_to_profile_minors_listed_after_a_full_cap_of_adults_are_kept(
    monkeypatch,
):
    facts = IntakeFacts(
        state="OH",
        household_size=4,
        monthly_gross_income=2_000,
        child_ages=[30] * 20 + [5, 7],
    )
    profile = _extract(monkeypatch, facts).to_profile()
    assert profile.child_ages == [5, 7]
    assert profile.num_children == 2


def test_to_profile_caps_a_list_of_minors_at_one_household(monkeypatch):
    facts = IntakeFacts(
        state="OH",
        household_size=4,
        monthly_gross_income=2_000,
        child_ages=[5] * 25,
    )
    assert _extract(monkeypatch, facts).to_profile().child_ages == [5] * 20


def test_ages_round_trip_through_the_carried_profile_json():
    p = _profile(child_ages=[4, 9], adult_ages=[34])
    again = HouseholdProfile.model_validate_json(p.model_dump_json())
    assert again == p


# --- restating the carried children as adults ------------------------
#
# "My kids are 22 and 25" after the profile carries children aged 4 and
# 9 cannot be told from "my oldest is 22": the people may be additional
# grown children, or an age may have been mistyped. So the count is kept
# (see `test_updated_with_adult_only_child_ages_leave_the_count_alone`)
# and the person is asked, using this check.


@pytest.mark.parametrize(
    ("carried", "ages", "expected"),
    [
        ({"num_children": 2, "child_ages": [4, 9]}, [22, 25], True),
        ({"num_children": 3}, [22], True),
        ({"num_children": 2, "child_ages": [4, 9]}, [19], True),
        # nothing carried to ask about
        ({"num_children": 0}, [22], False),
        # a minor is stated this round, so it is not only adults
        ({"num_children": 2, "child_ages": [4, 9]}, [4, 22], False),
        ({"num_children": 2, "child_ages": [4, 9]}, [3], False),
        # no ages stated, or none the profile would accept
        ({"num_children": 2, "child_ages": [4, 9]}, None, False),
        ({"num_children": 2, "child_ages": [4, 9]}, [], False),
        ({"num_children": 2, "child_ages": [4, 9]}, [200], False),
    ],
)
def test_restates_children_as_adults(carried, ages, expected):
    profile = _profile(**carried)
    facts = IntakeFacts(child_ages=ages)
    assert profile.restates_children_as_adults(facts) is expected


# --- what the alert is built from ------------------------------------


def test_states_no_children_only_with_carried_children():
    assert _profile(num_children=2).states_no_children(
        IntakeFacts(num_children=0)
    )
    assert not _profile(num_children=0).states_no_children(
        IntakeFacts(num_children=0)
    )
    assert not _profile(num_children=2).states_no_children(IntakeFacts())
    assert not _profile(num_children=2).states_no_children(
        IntakeFacts(num_children=1)
    )


def _check(carried: HouseholdProfile, **facts) -> dict:
    parsed = IntakeFacts(**facts)
    return carried.children_check(parsed, carried.updated_with(parsed))


def test_children_check_describes_the_children_the_report_keeps():
    carried = _profile(num_children=2, child_ages=[4, 9])
    assert _check(carried, child_ages=[22, 25]) == {
        "kept_children": 2,
        "kept_ages": [4, 9],
        "check_kind": "adults",
    }


@pytest.mark.parametrize(
    "facts",
    [
        # a stated count changes what the report uses, so the alert
        # would describe children the profile no longer holds
        {"num_children": 3, "child_ages": [22, 25, 30]},
        {"num_children": 1, "child_ages": [22]},
        {"num_children": 1, "child_ages": [22, 25]},
    ],
)
def test_children_check_is_silent_when_the_count_changed(facts):
    carried = _profile(num_children=2, child_ages=[4, 9])
    assert _check(carried, **facts) == {}


def test_children_check_still_asks_when_a_stated_count_matches():
    carried = _profile(num_children=2, child_ages=[4, 9])
    result = _check(carried, num_children=2, child_ages=[22, 25])
    assert result["kept_children"] == 2
    assert result["check_kind"] == "adults"


def test_children_check_asks_when_a_bare_zero_was_ignored():
    carried = _profile(num_children=3, child_ages=[4, 9, 12])
    assert _check(carried, num_children=0) == {
        "kept_children": 3,
        "kept_ages": [4, 9, 12],
        "check_kind": "none",
    }


def test_children_check_prefers_none_over_adults_when_both_are_stated():
    carried = _profile(num_children=2, child_ages=[4, 9])
    result = _check(carried, num_children=0, child_ages=[22, 25])
    assert result["check_kind"] == "none"


def test_children_check_is_silent_for_a_zero_with_no_carried_children():
    assert _check(_profile(num_children=0), num_children=0) == {}


def test_children_check_without_carried_ages_lists_none():
    carried = _profile(num_children=3)
    result = _check(carried, num_children=0)
    assert result["kept_ages"] == []


# --- the person asking vs the adults list across rounds --------------
#
# `adult_age` is the person asking and `adult_ages` lists the adults,
# the person asking included. A later round that restates only one of
# them must not leave the other holding a superseded age.


def _asker(**overrides) -> HouseholdProfile:
    base: dict[str, Any] = dict(
        state="OH", household_size=1, monthly_gross_income=1_000
    )
    base.update(overrides)
    return HouseholdProfile(**base)


def test_a_restated_list_that_covers_every_adult_drops_a_stale_asker():
    carried = _asker(household_size=1, adult_age=34)
    merged = carried.updated_with(
        IntakeFacts(adult_ages=[70, 72], household_size=2)
    )
    assert merged.adult_ages == [70, 72]
    assert merged.adult_age is None


def test_a_one_adult_household_restated_with_its_size_takes_the_new_age():
    # the round says the household is one person and gives one age: that
    # age is the person asking, the carried 34 is superseded
    merged = _asker(adult_age=34).updated_with(
        IntakeFacts(adult_ages=[70], household_size=1)
    )
    assert merged.adult_age == 70
    assert merged.adult_ages == [70]


def test_a_list_without_a_household_size_cannot_say_who_it_replaces():
    # "my mother (80) lives with me": the round never restates the
    # household size, so the 40 may well still be the person asking
    carried = _asker(household_size=1, adult_age=40, adult_ages=[40])
    merged = carried.updated_with(IntakeFacts(adult_ages=[80]))
    assert merged.adult_age == 40
    assert merged.adult_ages == [80]


def test_children_added_without_a_household_size_keep_the_asker():
    carried = _asker(household_size=2, adult_age=40, adult_ages=[40, 38])
    merged = carried.updated_with(
        IntakeFacts(child_ages=[4, 9], adult_ages=[42])
    )
    assert merged.adult_age == 40


def test_a_known_age_is_not_lost_when_someone_is_added():
    # the asker's 66 keeps Medicare in the results after "my mother (80)
    # lives with me" (Medicare reads only `adult_age`)
    from datetime import date

    from app.engine import evaluate

    carried = _asker(
        state="MO", household_size=1, monthly_earned_income=900, adult_age=66
    )
    merged = carried.updated_with(IntakeFacts(adult_ages=[80]))
    programs = {d.program for d in evaluate(merged, as_of=date(2026, 6, 1))}
    assert "medicare_disability" in programs


def test_a_restated_list_with_room_left_keeps_the_asker():
    # two adults, only the husband's age given this round: the 66 may
    # still be the person asking
    carried = _asker(household_size=2, adult_age=66)
    merged = carried.updated_with(IntakeFacts(adult_ages=[70]))
    assert merged.adult_age == 66
    assert merged.adult_ages == [70]


def test_a_restated_list_that_includes_the_asker_keeps_it():
    carried = _asker(household_size=2, adult_age=34)
    merged = carried.updated_with(IntakeFacts(adult_ages=[34, 70]))
    assert merged.adult_age == 34


def test_a_restated_asker_replaces_the_old_age_in_the_list():
    carried = _asker(household_size=2, adult_age=34, adult_ages=[34, 70])
    merged = carried.updated_with(IntakeFacts(adult_age=40))
    assert merged.adult_age == 40
    assert merged.adult_ages == [40, 70]


def test_a_restated_asker_replaces_the_only_adult_in_the_list():
    carried = _asker(household_size=1, adult_ages=[34])
    merged = carried.updated_with(IntakeFacts(adult_age=70))
    assert merged.adult_ages == [70]
    assert merged.adult_age == 70


def test_a_restated_asker_leaves_a_list_it_cannot_place_alone():
    # two adults, the list names someone else: no way to tell which
    # entry is the asker, so nothing is rewritten
    carried = _asker(household_size=2, adult_ages=[34, 70])
    merged = carried.updated_with(IntakeFacts(adult_age=40))
    assert merged.adult_ages == [34, 70]
    assert merged.adult_age == 40


def test_restating_both_or_neither_leaves_the_ages_as_stated():
    carried = _asker(household_size=2, adult_age=34, adult_ages=[34, 70])
    both = carried.updated_with(IntakeFacts(adult_age=41, adult_ages=[41, 72]))
    assert (both.adult_age, both.adult_ages) == (41, [41, 72])
    neither = carried.updated_with(IntakeFacts(monthly_gross_income=500))
    assert (neither.adult_age, neither.adult_ages) == (34, [34, 70])


def test_a_shrinking_household_size_alone_keeps_the_asker_and_drops_the_rest():
    # "we're two" (40 and 38), then "it's just me": the 38 is gone, and
    # nothing says it was not the 40
    carried = _asker(household_size=2, adult_age=40, adult_ages=[40, 38])
    merged = carried.updated_with(IntakeFacts(household_size=1))
    assert merged.household_size == 1
    assert merged.adult_age == 40
    assert merged.adult_ages == [40]


def test_a_shrinking_size_clears_a_list_it_cannot_cut_down():
    carried = _asker(household_size=3, adult_age=40, adult_ages=[40, 38, 36])
    merged = carried.updated_with(IntakeFacts(household_size=2))
    assert merged.adult_age == 40
    assert merged.adult_ages is None


def test_a_size_that_still_holds_every_age_leaves_the_list_alone():
    carried = _asker(household_size=3, adult_age=40, adult_ages=[40, 38])
    merged = carried.updated_with(IntakeFacts(household_size=3))
    assert merged.adult_ages == [40, 38]


def test_an_impossible_asker_age_is_dropped_not_raised():
    # the router swallows an overlay failure and keeps the carried
    # profile, which would throw away the income the round also stated
    carried = _asker(adult_age=40, monthly_gross_income=2_000)
    merged = carried.updated_with(
        IntakeFacts(adult_age=131, monthly_gross_income=1_500)
    )
    assert merged.adult_age == 40
    assert merged.monthly_gross_income == 1_500


def test_to_profile_drops_an_impossible_asker_age():
    extraction = IntakeExtraction(
        state="OH", household_size=1, monthly_gross_income=900, adult_age=131
    )
    assert extraction.to_profile().adult_age is None
