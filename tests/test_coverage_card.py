"""The "what we checked" section on each result card (E1-T2, issue #12)."""

import re
from datetime import date

from markupsafe import escape

from app.engine.runner import evaluate
from app.schemas import HouseholdProfile
from app.ui import catalog

AS_OF = date(2026, 12, 1)
SUMMARY = "What we checked and didn't check"


def _everything():
    """One household that gets a card from all six screens."""
    profile = HouseholdProfile(
        state="OH",
        household_size=3,
        monthly_gross_income=1_500,
        num_children=1,
        is_pregnant=True,
        has_elderly_or_disabled=True,
    )
    results = evaluate(profile, as_of=AS_OF)
    assert len(results) == 6
    return results


def _card(det) -> str:
    return str(catalog.render("DeterminationCard", d=det))


def _screen_part(html: str) -> str:
    return re.search(r"<details.*?</details>", html, re.S).group(0)


def _print_part(html: str) -> str:
    return html.split("data-coverage-print", 1)[1]


def test_every_program_card_has_the_section():
    for det in _everything():
        section = _screen_part(_card(det))
        assert SUMMARY in section, det.program
        for item in [*det.modeled, *det.not_modeled]:
            assert str(escape(item)) in section, (det.program, item)


def test_the_section_is_collapsed_until_opened():
    opening = re.search(r"<details[^>]*>", _card(_everything()[0])).group(0)
    assert " open" not in opening


def test_the_printed_page_includes_the_lists():
    for det in _everything():
        printed = _print_part(_card(det))
        for item in [*det.modeled, *det.not_modeled]:
            assert str(escape(item)) in printed, (det.program, item)


def test_the_print_copy_shows_only_on_paper():
    layout = str(catalog.render("Home"))
    assert re.search(r"\.print-only\s*\{\s*display:\s*none", layout)
    on_paper = layout.split("@media print", 1)[1]
    assert re.search(r"\.print-only\s*\{\s*display:\s*block", on_paper)


def test_screen_readers_can_tell_the_sections_apart():
    for det in _everything():
        section = _screen_part(_card(det))
        name = escape(det.program_name)
        assert f"for {name}</span>" in section
        assert f'aria-label="We checked for {name}"' in section
        assert f'aria-label="We did not check for {name}"' in section


def test_results_can_be_appended_twice_without_clashing():
    # A follow-up round appends a second set of cards to the same page.
    for det in _everything():
        assert not re.search(r"\sid=", _card(det)), det.program


def test_a_result_that_checked_nothing_says_so():
    stale = evaluate(
        HouseholdProfile(
            state="OH", household_size=1, monthly_gross_income=900
        ),
        as_of=date(2031, 1, 1),
    )[0]
    assert stale.modeled == []
    assert "Nothing" in _screen_part(_card(stale))
