"""SNAP work-requirement time limit caveat (E0-T3, issue #3).

The 2025 act (P.L. 119-21, FNS implementation memo "OBBB Implementation
SNAP ABAWD Exceptions Revised") made adults 18-64 subject to a 3-month
limit in any 36 months unless they work or train about 20 hours a week
or fit an exception. The only dependent-child exception left is a child
under 14, and the veteran, homeless and former-foster-youth exceptions
are gone. The caveat never changes the status; it is a warning on a
result that would otherwise read as a plain "likely eligible".
"""

from datetime import date
from typing import Any

import pytest

from app.engine import evaluate, snap
from app.engine import thresholds as t
from app.llm import explain
from app.schemas import Caveat, Determination, HouseholdProfile, Status
from app.ui import catalog

AS_OF = date(2026, 6, 1)


def _profile(**overrides) -> HouseholdProfile:
    base: dict[str, Any] = dict(
        state="OH",
        household_size=1,
        monthly_gross_income=1_000,
        monthly_earned_income=1_000,
        adult_age=34,
    )
    base.update(overrides)
    return HouseholdProfile(**base)


def _certainty(profile: HouseholdProfile) -> str | None:
    caveat = snap.time_limit_caveat(profile)
    return caveat.certainty if caveat else None


# --- who it applies to -----------------------------------------------


def test_an_adult_with_no_children_gets_the_firm_caveat():
    caveat = snap.time_limit_caveat(_profile())
    assert caveat is not None
    assert caveat.code == "snap_time_limit"
    assert caveat.certainty == "applies"
    assert "3 months" in caveat.text
    assert "18 to 64" in caveat.text


@pytest.mark.parametrize(
    ("age", "expected"),
    [(18, "applies"), (34, "applies"), (64, "applies"), (65, None)],
)
def test_the_age_range_is_18_through_64(age, expected):
    assert _certainty(_profile(adult_age=age)) == expected


def test_every_adult_aged_65_or_over_means_no_caveat():
    profile = _profile(household_size=2, adult_ages=[70, 68], adult_age=None)
    assert _certainty(profile) is None


def test_a_second_adult_of_unknown_age_keeps_it_possible():
    profile = _profile(household_size=2, adult_ages=[70], adult_age=None)
    assert _certainty(profile) == "may_apply"


def test_an_unknown_age_says_it_may_apply_instead_of_staying_silent():
    assert _certainty(_profile(adult_age=None)) == "may_apply"


def test_one_known_working_age_adult_is_enough_for_the_firm_caveat():
    profile = _profile(household_size=2, adult_ages=[40], adult_age=None)
    assert _certainty(profile) == "applies"


@pytest.mark.parametrize(
    ("adult_ages", "adult_age", "household_size"),
    [
        ([70], 68, 2),  # asker's age filed in both fields
        ([90], 70, 2),  # the asker's age is only in adult_age
        ([], 70, 1),  # an empty list must not hide the stated age
    ],
)
def test_an_age_stated_in_either_field_counts_toward_all_65_plus(
    adult_ages, adult_age, household_size
):
    profile = _profile(
        household_size=household_size,
        adult_ages=adult_ages,
        adult_age=adult_age,
    )
    assert _certainty(profile) is None


def test_the_same_age_in_both_fields_is_one_adult_not_two():
    # 34 is the asker in adult_age and again in adult_ages: with a
    # household of 2, the other adult's age is still unknown.
    profile = _profile(household_size=2, adult_ages=[34], adult_age=34)
    assert _certainty(profile) == "applies"
    profile = _profile(household_size=3, adult_ages=[70], adult_age=70)
    assert _certainty(profile) == "may_apply"


def test_a_working_age_adult_in_either_field_gives_the_firm_caveat():
    profile = _profile(household_size=2, adult_ages=[70, 71], adult_age=30)
    assert _certainty(profile) == "applies"


# --- dependent children ----------------------------------------------


@pytest.mark.parametrize(
    ("ages", "expected"),
    [([5], None), ([13], None), ([14], "applies"), ([17], "applies")],
)
def test_only_a_child_under_14_is_an_exception(ages, expected):
    profile = _profile(household_size=2, num_children=1, child_ages=ages)
    assert _certainty(profile) == expected


def test_children_of_unknown_age_say_it_may_apply():
    profile = _profile(household_size=2, num_children=1)
    assert _certainty(profile) == "may_apply"


def test_a_household_of_only_children_has_no_caveat():
    # Everyone's 16 and 17: no member can be subject to the time limit,
    # and there is no unstated adult age to keep it open.
    profile = _profile(
        household_size=2,
        num_children=2,
        child_ages=[16, 17],
        adult_age=None,
    )
    assert _certainty(profile) is None


def test_partly_known_children_cannot_rule_out_one_under_14():
    # three children, only a 15-year-old's age stated
    profile = _profile(household_size=4, num_children=3, child_ages=[15])
    assert _certainty(profile) == "may_apply"


@pytest.mark.parametrize(
    ("household_size", "num_children", "child_ages"),
    [
        (3, 2, [16, 21]),  # a 21 is not one of the two minors
        (2, 1, [20]),  # the one minor's age is still unstated
    ],
)
def test_an_age_of_19_or_more_does_not_settle_the_children(
    household_size, num_children, child_ages
):
    profile = _profile(
        household_size=household_size,
        num_children=num_children,
        child_ages=child_ages,
    )
    assert _certainty(profile) == "may_apply"


def test_a_stated_child_under_14_settles_it_even_with_others_unknown():
    profile = _profile(household_size=4, num_children=3, child_ages=[10])
    assert _certainty(profile) is None


# --- exceptions the caveat must respect ------------------------------


@pytest.mark.parametrize(
    "fact",
    [{"is_pregnant": True}, {"has_disability": True}, {"receives_ssdi": True}],
)
def test_a_pregnancy_or_disability_fact_means_no_caveat(fact):
    assert _certainty(_profile(**fact)) is None


def test_a_veteran_is_still_covered_and_told_so():
    caveat = snap.time_limit_caveat(_profile(is_veteran=True))
    assert caveat is not None
    assert caveat.certainty == "applies"
    assert "veteran" in caveat.text.lower()


def test_no_veteran_sentence_for_everyone_else():
    caveat = snap.time_limit_caveat(_profile())
    assert caveat is not None
    assert "veteran" not in caveat.text.lower()


def test_an_elderly_or_disabled_flag_alone_only_softens_it():
    # "60 or older" is still inside 18-64, so the flag is not an
    # exception by itself; it cannot be read as one either.
    profile = _profile(has_elderly_or_disabled=True)
    assert _certainty(profile) == "may_apply"


def test_the_native_american_exception_is_named():
    caveat = snap.time_limit_caveat(_profile())
    assert caveat is not None
    assert "Native American" in caveat.text


# --- where it is attached --------------------------------------------


def _snap(profile: HouseholdProfile) -> Determination:
    return next(
        d for d in evaluate(profile, as_of=AS_OF) if d.program == "snap"
    )


def test_a_likely_eligible_result_carries_the_caveat_unchanged():
    det = _snap(_profile())
    assert det.status == Status.likely_eligible
    assert [(c.code, c.certainty) for c in det.caveats] == [
        ("snap_time_limit", "applies")
    ]


def test_the_status_is_the_same_with_and_without_the_caveat():
    with_caveat = _snap(_profile())
    without = _snap(_profile(has_disability=True, has_elderly_or_disabled=True))
    assert with_caveat.status == without.status == Status.likely_eligible


def test_a_possibly_eligible_result_carries_it_too():
    # Over the gross limit, but a household with an elderly or
    # disabled member skips that test, and the flag was never asked.
    profile = _profile(monthly_gross_income=2_400, monthly_earned_income=2_400)
    det = _snap(profile)
    assert det.status == Status.possibly_eligible
    assert [c.code for c in det.caveats] == ["snap_time_limit"]


def test_a_firm_ineligible_result_carries_no_caveat():
    profile = _profile(
        monthly_gross_income=9_000,
        monthly_earned_income=9_000,
        has_elderly_or_disabled=False,
    )
    det = _snap(profile)
    assert det.status == Status.likely_ineligible
    assert det.caveats == []


def test_alaska_and_hawaii_stay_undetermined_with_no_caveat():
    det = _snap(_profile(state="AK"))
    assert det.status == Status.undetermined
    assert det.caveats == []


def test_other_programs_carry_no_caveats():
    for det in evaluate(_profile(), as_of=AS_OF):
        if det.program != "snap":
            assert det.caveats == []


def test_the_active_year_screen_attaches_it_directly():
    det = snap.screen(_profile(), t.SNAP_YEARS[t.SNAP_ACTIVE_YEAR])
    assert [c.code for c in det.caveats] == ["snap_time_limit"]


# --- how it reaches the person ---------------------------------------


def test_the_card_shows_the_caveat_text():
    det = _snap(_profile())
    html = catalog.render("DeterminationCard", d=det)
    assert det.caveats[0].text in html.replace("&#39;", "'")
    assert "data-caveat" in html


def test_a_card_without_caveats_has_no_caveat_block():
    det = _snap(_profile(has_disability=True))
    assert "data-caveat" not in catalog.render("DeterminationCard", d=det)


def test_caveats_travel_in_the_api_payload():
    payload = _snap(_profile()).model_dump(mode="json")
    assert payload["caveats"][0]["code"] == "snap_time_limit"
    assert payload["caveats"][0]["certainty"] == "applies"


def test_the_explanation_prompt_keeps_caveats_in():
    prompt = " ".join(explain.SYSTEM.lower().split())
    assert "never drop, soften, or contradict a caveat" in prompt
    assert "keep its certainty" in prompt


def test_a_caveat_rejects_an_unknown_certainty():
    with pytest.raises(ValueError):
        Caveat(code="x", certainty="sure", text="t")  # type: ignore[arg-type]


# --- a correction in a later round -----------------------------------


def test_a_later_round_that_corrects_the_ages_drops_the_stale_caveat():
    # round 1 "I'm 34"; round 2 "we're 70 and 72": nobody is 18 to 64
    from app.schemas import IntakeFacts

    carried = _profile(household_size=1, adult_age=34)
    assert _certainty(carried) == "applies"
    merged = carried.updated_with(
        IntakeFacts(adult_ages=[70, 72], household_size=2)
    )
    assert _certainty(merged) is None


def test_adding_a_person_without_a_household_size_keeps_the_caveat():
    # a 40-year-old, then "my mother (80) lives with me": the household
    # still has someone aged 18 to 64
    from app.schemas import IntakeFacts

    carried = _profile(household_size=1, adult_age=40, adult_ages=[40])
    merged = carried.updated_with(IntakeFacts(adult_ages=[80]))
    assert _certainty(merged) == "applies"
