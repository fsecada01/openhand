"""The read-back step between Confirm and Results (E1-T4, E3-T1).

Intake is mocked. A correction builds the profile from the form, with
no intake model in the path.
"""

import html
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import check_count, household_form
from app.main import app
from app.routers import screen as screen_router
from app.schemas import (
    Explanation,
    HouseholdProfile,
    IntakeExtraction,
    SupplementalFacts,
)
from tests.readback import confirm_facts, read_back_fields

CASES = json.loads(
    (Path(__file__).parent / "eval_households.json").read_text(encoding="utf-8")
)["cases"]

# Profile fields a person does not type into this form.
NOT_ON_THE_FORM = {
    "disability_diagnosis_match",  # derived from the story, not stated
    "household_has_noncitizen_member",  # asked on Confirm (#5)
}


class _Seen:
    def __init__(self):
        self.intake = 0
        self.profiles: list[HouseholdProfile] = []
        self.counted = 0


@pytest.fixture
def seen(monkeypatch):
    seen = _Seen()

    def extract(narrative, **_):
        seen.intake += 1
        return IntakeExtraction(
            state="OH",
            household_size=3,
            monthly_gross_income=24000,
            num_children=2,
        )

    def explain(profile, determinations):
        seen.profiles.append(profile)
        return Explanation(intro="intro", sections=[], closing="")

    def count(engine=None):
        seen.counted += 1

    monkeypatch.setattr(screen_router.intake, "extract", extract)
    monkeypatch.setattr(
        screen_router.supplemental_mod,
        "extract_supplemental",
        lambda n: SupplementalFacts(),
    )
    monkeypatch.setattr(screen_router.explain_mod, "explain", explain)
    monkeypatch.setattr(
        screen_router.resource_search, "search_for_gaps", lambda p, d: []
    )
    monkeypatch.setattr(check_count, "record_check", count)
    return seen


@pytest.fixture
def client(seen):
    with TestClient(app) as client:
        yield client


def _read_back(client, **data) -> str:
    resp = client.post(
        "/screen", data={"narrative": "help", "confirmed": "1", **data}
    )
    assert resp.status_code == 200
    return resp.text


def _text(markup: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", markup)).split())


# --- the step itself


@pytest.mark.parametrize(
    "data",
    [{}, {"confirmed": "", "finalize": "1"}, {"confirmed": "", "round_num": 9}],
)
def test_it_comes_before_results_and_is_never_skipped(client, seen, data):
    page = _read_back(client, **data)
    assert 'id="read-back"' in page
    assert "How to apply" not in page
    assert not seen.profiles and not seen.counted


def test_it_says_what_was_understood_with_units(client):
    said = _text(_read_back(client))
    assert "Household of 3 in OH." in said
    assert "$24,000 per month before taxes" in said
    assert "2 children under 19, ages not stated" in said
    assert "per month" in said and "years" in said


def test_each_program_says_who_it_counts_and_cites_it(client):
    page = _read_back(client)
    for source in (
        "ecfr.gov/current/title-7/section-273.1",
        "ecfr.gov/current/title-42/section-435.603",
        "irs.gov/credits-deductions",
        "ssa.gov/benefits/disability",
    ):
        assert source in page
    assert "buy and prepare food together" in _text(page)


def test_looks_right_gives_results_and_counts_one_check(client, seen):
    page = _read_back(client, round_num=3)
    resp = confirm_facts(client, page)
    assert "How to apply" in resp.text
    assert seen.counted == 1
    assert seen.intake == 1
    # The read-back spends no round of the conversation's budget.
    assert 'name="round_num" value="4"' in resp.text


# --- corrections


def test_wrong_income_unit_is_corrected(client, seen):
    page = _read_back(client)
    confirm_facts(client, page, monthly_gross_income="2000")
    assert seen.profiles[-1].monthly_gross_income == 2000
    assert seen.intake == 1, "a correction must not go back to the model"


def test_wrong_household_size_is_corrected(client, seen):
    confirm_facts(client, _read_back(client), household_size="5")
    assert seen.profiles[-1].household_size == 5


def test_missing_ages_can_be_added(client, seen):
    confirm_facts(client, _read_back(client), child_ages="4, 9")
    assert seen.profiles[-1].child_ages == [4, 9]


@pytest.mark.parametrize(
    "changes,field",
    [
        ({"child_ages": "four"}, "child_ages"),
        ({"household_size": "0"}, "household_size"),
        ({"monthly_gross_income": ""}, "monthly_gross_income"),
        ({"monthly_gross_income": "1e999"}, "monthly_gross_income"),
        ({"monthly_earned_income": "30000"}, "monthly_earned_income"),
        ({"num_children": "1", "child_ages": "4, 9"}, "num_children"),
        ({"num_children": "7"}, "num_children"),
        ({"state": "Ohio"}, "state"),
    ],
)
def test_a_bad_value_is_explained_and_nothing_runs(
    client, seen, changes, field
):
    resp = confirm_facts(client, _read_back(client), **changes)
    assert resp.status_code == 200
    assert resp.headers["HX-Retarget"] == "#read-back"
    assert resp.headers["HX-Reswap"] == "outerHTML"
    assert 'role="alert"' in resp.text
    control = re.search(
        rf"<(?:input|select)[^>]*name=\"{field}\"[^>]*>", resp.text
    )
    assert 'aria-invalid="true"' in control.group(0)
    assert f'aria-describedby="err-{field}' in control.group(0)
    for name, typed in changes.items():
        if name != "state":
            assert read_back_fields(resp.text)[name] == typed
    assert not seen.profiles and not seen.counted


def test_a_lost_profile_asks_to_start_over(client, seen):
    resp = client.post("/screen/facts", data={"profile_json": "junk"})
    assert resp.headers["X-OpenHand-Error"] == "1"
    assert not seen.profiles


# --- the component


def test_every_control_has_a_label(client):
    page = _read_back(client).split('id="read-back"', 1)[1]
    controls = re.findall(r"<(?:input|select)\b[^>]*>", page)
    for control in controls:
        if 'type="hidden"' in control:
            continue
        found = re.search(r'\bid="([^"]+)"', control)
        assert found, control
        assert f'for="{found.group(1)}"' in page, control


def test_every_profile_fact_is_on_the_form_or_accounted_for():
    on_form = {f.name for f in household_form.FIELDS}
    missing = set(HouseholdProfile.model_fields) - on_form - NOT_ON_THE_FORM
    assert not missing, f"not on the form: {sorted(missing)}"


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_an_unchanged_form_gives_back_the_same_profile(case):
    profile = HouseholdProfile(**case["profile"])
    values = household_form.values(profile)
    # A browser sends no key for an unticked box.
    sent = {k: v for k, v in values.items() if v is not False}
    built, errors = household_form.build(profile, sent)
    assert not errors
    assert built == profile


# --- from review


def _built(base: dict, **changes):
    profile = HouseholdProfile(
        **{
            "state": "OH",
            "household_size": 1,
            "monthly_gross_income": 2000,
            **base,
        }
    )
    values = household_form.values(profile)
    sent = {k: v for k, v in values.items() if v is not False}
    return household_form.build(profile, {**sent, **changes})


def test_correcting_your_age_leaves_no_second_adult():
    built, errors = _built(
        {"adult_age": 34, "adult_ages": [34]}, adult_age="66"
    )
    assert not errors
    assert built.adult_ages == [66]


def test_a_smaller_household_drops_the_extra_adult_ages():
    built, errors = _built(
        {"household_size": 2, "adult_age": 34, "adult_ages": [34, 36]},
        household_size="1",
    )
    assert not errors
    assert built.adult_ages == [34]


def test_an_adult_list_without_your_age_is_questioned():
    _, errors = _built({"adult_age": 34, "adult_ages": [34]}, adult_ages="50")
    assert "34" in errors["adult_ages"]


def test_new_receipts_ask_whether_the_total_holds_them():
    built, errors = _built(
        {"monthly_earned_income": 2000}, monthly_gross_receipts="500"
    )
    assert built is None
    assert "total" in errors["monthly_gross_receipts"]


@pytest.mark.parametrize(
    "changes",
    [
        {"monthly_gross_receipts": "500", "receipts_checked": "500"},
        {"monthly_gross_receipts": "500", "monthly_gross_income": "2500"},
        {"monthly_gross_receipts": "500", "business_structure": "s_corp"},
    ],
)
def test_receipts_are_accepted_once_that_is_settled(changes):
    _, errors = _built({}, **changes)
    assert not errors


def test_pressing_again_confirms_the_receipts(client, seen):
    first = confirm_facts(
        client, _read_back(client), monthly_gross_receipts="500"
    )
    assert 'name="receipts_checked" value="500"' in first.text
    confirm_facts(client, first.text)
    assert seen.profiles[-1].monthly_gross_receipts == 500


def test_the_error_summary_takes_focus(client):
    """It can be far above the button that was pressed."""
    resp = confirm_facts(client, _read_back(client), household_size="0")
    alert = re.search(r'<div[^>]*role="alert"[^>]*>', resp.text).group(0)
    assert "autofocus" in alert and 'tabindex="-1"' in alert


def test_an_adult_age_is_not_taken_as_a_childs():
    _, errors = _built(
        {"num_children": 2, "household_size": 3}, child_ages="4, 22"
    )
    assert "under 19" in errors["child_ages"]


@pytest.mark.parametrize(
    "ages,line",
    [
        ([4, 9, 12], "3 children under 19, ages 4, 9 and 12."),
        ([5], "3 children under 19, age 5 (others not stated)."),
        (None, "3 children under 19, ages not stated."),
    ],
)
def test_the_children_line_reads_properly(ages, line):
    profile = HouseholdProfile(
        state="OH",
        household_size=4,
        monthly_gross_income=1,
        num_children=3,
        child_ages=ages,
    )
    assert line in household_form.summary(profile)


def test_the_pregnancy_rule_says_the_screener_does_not_add_babies(client):
    assert "does not add expected babies" in _text(_read_back(client))


def test_the_card_shows_the_corrected_figures(client):
    page = _read_back(client)
    resp = confirm_facts(client, page, monthly_gross_income="2000")
    fresh = re.search(
        r'<ul id="read-back-summary"[^>]*hx-swap-oob="true".*?</ul>',
        resp.text,
        re.S,
    ).group(0)
    assert "$2,000 per month" in fresh and "24,000" not in fresh


def test_the_read_back_card_is_left_off_a_printout(client):
    card = re.search(r'<div id="read-back"[^>]*>', _read_back(client))
    assert "print-hide" in card.group(0)


@pytest.mark.parametrize(
    "base,changes",
    [
        # receipts added and the total raised to hold them
        (
            {"monthly_earned_income": 2000},
            {
                "monthly_gross_receipts": "500",
                "monthly_gross_income": "2500",
            },
        ),
        # same, with some money that is not from work
        (
            {"monthly_earned_income": 1500},
            {
                "monthly_gross_receipts": "500",
                "monthly_gross_income": "2500",
            },
        ),
        # a unit corrected: every dollar was from work before
        (
            {"monthly_gross_income": 500, "monthly_earned_income": 500},
            {"monthly_gross_income": "2000"},
        ),
    ],
)
def test_a_new_total_asks_about_money_from_work(base, changes):
    built, errors = _built(base, **changes)
    assert built is None
    assert errors == {"monthly_earned_income": household_form.EARNED_QUESTION}


@pytest.mark.parametrize(
    "extra",
    [{"monthly_earned_income": "2500"}, {"earned_checked": "2500"}],
)
def test_the_work_money_question_can_be_answered(extra):
    _, errors = _built(
        {"monthly_earned_income": 2000},
        monthly_gross_income="2500",
        **extra,
    )
    assert not errors


def test_an_answered_question_is_not_asked_again(client, seen):
    first = confirm_facts(
        client, _read_back(client), monthly_gross_receipts="500"
    )
    second = confirm_facts(client, first.text, household_size="0")
    assert 'name="receipts_checked" value="500"' in second.text
    confirm_facts(client, second.text, household_size="3")
    assert seen.profiles[-1].monthly_gross_receipts == 500


@pytest.mark.parametrize(
    "base,changes",
    [
        (
            {"adult_age": 34},
            {"household_size": "2", "adult_ages": "40, 38"},
        ),
        (
            {"adult_age": 34, "adult_ages": [34]},
            {"adult_ages": "50"},
        ),
    ],
)
def test_your_age_is_never_dropped_or_swapped_unasked(base, changes):
    built, errors = _built(base, **changes)
    assert built is None
    assert "34" in errors["adult_ages"]


@pytest.mark.parametrize(
    "changes",
    [{"adult_age": "66"}, {"adult_ages": "34, 70"}, {"has_disability": "on"}],
)
def test_a_stale_no_for_elderly_or_disabled_is_questioned(changes):
    built, errors = _built(
        {"household_size": 2, "has_elderly_or_disabled": False}, **changes
    )
    assert built is None
    assert "has_elderly_or_disabled" in errors


@pytest.mark.parametrize(
    "base,changes",
    [
        ({"adult_age": 34}, {"adult_ages": "34, 70"}),
        (
            {"household_size": 2, "num_children": 1},
            {"adult_ages": "34, 70"},
        ),
        (
            {"household_size": 3, "adult_ages": [34, 36, 40]},
            {"num_children": "2"},
        ),
    ],
)
def test_no_more_adult_ages_than_there_is_room_for(base, changes):
    built, errors = _built(base, **changes)
    assert built is None
    assert "room" in errors["adult_ages"]


def test_a_converted_amount_is_shown_in_cents_and_kept_exact():
    exact = 26000 / 12
    profile = HouseholdProfile(
        state="OH", household_size=1, monthly_gross_income=exact
    )
    shown = household_form.values(profile)
    assert shown["monthly_gross_income"] == "2166.67"
    sent = {k: v for k, v in shown.items() if v is not False}
    built, errors = household_form.build(profile, sent)
    assert not errors
    assert built.monthly_gross_income == exact


@pytest.mark.parametrize(
    "base,changes",
    [
        (
            {"business_structure": "s_corp", "monthly_gross_receipts": 800},
            {"business_structure": "sole_proprietor"},
        ),
        (
            {"is_self_employed": False, "monthly_gross_receipts": 800},
            {"is_self_employed": "yes"},
        ),
    ],
)
def test_receipts_that_start_to_count_are_asked_about(base, changes):
    _, errors = _built(base, **changes)
    assert errors == {
        "monthly_gross_receipts": household_form.RECEIPTS_QUESTION
    }


@pytest.mark.parametrize(
    "base,changes",
    [
        ({"adult_ages": [34, 70]}, {"household_size": "1"}),
        (
            {"adult_age": 34, "adult_ages": [34, 36, 70]},
            {"household_size": "2"},
        ),
    ],
)
def test_a_smaller_household_never_drops_ages_unasked(base, changes):
    built, errors = _built({"household_size": 3, **base}, **changes)
    assert built is None
    assert "room" in errors["adult_ages"]


@pytest.mark.parametrize(
    "base,changes",
    [
        ({"adult_age": 66}, {"adult_age": "36"}),
        ({"has_disability": True}, {"has_disability": ""}),
    ],
)
def test_a_stale_yes_for_elderly_or_disabled_is_asked_about(base, changes):
    base = {"has_elderly_or_disabled": True, **base}
    built, errors = _built(base, **changes)
    assert built is None
    assert errors == {
        "has_elderly_or_disabled": household_form.ELDERLY_QUESTION
    }
    built, errors = _built(base, elderly_checked="yes", **changes)
    assert not errors and built.has_elderly_or_disabled is True


def test_a_new_disability_with_no_can_be_confirmed():
    base = {"has_elderly_or_disabled": False}
    _, errors = _built(base, has_disability="on")
    assert errors == {
        "has_elderly_or_disabled": household_form.DISABILITY_QUESTION
    }
    built, errors = _built(base, has_disability="on", disability_checked="no")
    assert not errors and built.has_elderly_or_disabled is False


def test_a_cleared_age_still_in_the_list_is_asked_about():
    base = {"household_size": 2, "adult_age": 34, "adult_ages": [34, 36]}
    _, errors = _built(base, adult_age="")
    assert errors == {"adult_ages": household_form.CLEARED_AGE_QUESTION}
    _, errors = _built(base, adult_age="", adult_ages="36")
    assert not errors
    _, errors = _built(base, adult_age="", ages_checked="34, 36")
    assert not errors


def test_equal_figures_are_not_called_unequal():
    built, errors = _built(
        {"monthly_gross_income": 26000 / 12}, monthly_earned_income="2166.67"
    )
    assert not errors
    assert built.monthly_earned_income == built.monthly_gross_income


def test_a_home_of_only_children_is_questioned_if_you_are_grown():
    _, errors = _built(
        {"household_size": 3, "num_children": 2, "adult_age": 34},
        household_size="2",
    )
    assert "adult" in errors["num_children"]


def test_the_snap_rule_counts_children_in_another_adults_care(client):
    assert "in the care of an adult" in _text(_read_back(client))


# What intake carries when it filled both age fields.
BOTH_AGES = {"adult_age": 65, "adult_ages": [65]}


def test_a_corrected_age_is_judged_as_it_will_be_screened():
    base = {**BOTH_AGES, "has_elderly_or_disabled": True}
    _, errors = _built(base, adult_age="35")
    assert errors == {
        "has_elderly_or_disabled": household_form.ELDERLY_QUESTION
    }


def test_a_corrected_age_clears_the_clash_with_no():
    base = {**BOTH_AGES, "has_elderly_or_disabled": False}
    built, errors = _built(base, adult_age="35")
    assert not errors
    assert built.adult_ages == [35]


@pytest.mark.parametrize("flag", ["receives_ssdi", "has_als_or_esrd"])
def test_unticking_the_reason_for_a_yes_is_asked_about(flag):
    base = {flag: True, "has_elderly_or_disabled": True}
    _, errors = _built(base, **{flag: ""})
    assert errors == {
        "has_elderly_or_disabled": household_form.ELDERLY_QUESTION
    }


@pytest.mark.parametrize("typed", ["2000,00", "1,5", "20,00.50"])
def test_a_comma_that_is_not_between_thousands_is_refused(typed):
    _, errors = _built({}, monthly_gross_income=typed)
    assert "monthly_gross_income" in errors


@pytest.mark.parametrize("typed", ["2,500", "$2,500.00", "$ 2,500"])
def test_thousands_commas_are_read(typed):
    built, errors = _built({}, monthly_gross_income=typed)
    assert not errors
    assert built.monthly_gross_income == 2500


@pytest.mark.parametrize("name", ["child_ages", "adult_ages"])
def test_a_phone_can_type_a_list_of_ages(client, name):
    page = _read_back(client)
    control = re.search(rf'<input[^>]*name="{name}"[^>]*>', page).group(0)
    assert 'inputmode="text"' in control
