"""The note on "no" and "can't tell" cards (E1-T3, issue #13)."""

import re
from datetime import date

import pytest
from markupsafe import escape

from app.engine.runner import evaluate
from app.schemas import Determination, HouseholdProfile, Status
from app.ui import catalog

NOT_ELIGIBLE = (
    Status.likely_ineligible,
    Status.undetermined,
)


def _results() -> list[Determination]:
    """Every status, from every screen: comfortable and tight budgets,
    a disability, and a date with no current tables."""
    out = []
    for income, as_of in (
        (20_000, date(2026, 12, 1)),
        (900, date(2026, 12, 1)),
        (900, date(2031, 1, 1)),
    ):
        profile = HouseholdProfile(
            state="TX",
            household_size=3,
            monthly_gross_income=income,
            num_children=1,
            is_pregnant=True,
            has_elderly_or_disabled=True,
        )
        out.extend(evaluate(profile, as_of=as_of))
    return out


def _note(det: Determination) -> str | None:
    html = str(catalog.render("DeterminationCard", d=det))
    found = re.search(r"<div[^>]*data-apply-anyway.*?</div>", html, re.S)
    return " ".join(found.group(0).split()) if found else None


def test_every_card_that_says_no_or_cant_tell_has_the_note():
    results = _results()
    assert {d.status for d in results} >= set(NOT_ELIGIBLE)
    for det in results:
        note = _note(det)
        if det.status in NOT_ELIGIBLE:
            assert note is not None, (det.program, det.status)
            assert f'href="{escape(det.apply_url)}"' in note
        else:
            assert note is None, (det.program, det.status)


@pytest.mark.parametrize("status", NOT_ELIGIBLE)
def test_the_note_asks_for_the_truth_and_names_the_program(status):
    for det in _results():
        if det.status != status or det.program == "eitc":
            continue
        note = _note(det)
        assert "give true answers" in note
        assert f"for {escape(det.program_name)}" in note


def test_the_tax_credit_note_does_not_say_to_claim_it_anyway():
    notes = [
        _note(d)
        for d in _results()
        if d.program == "eitc" and d.status in NOT_ELIGIBLE
    ]
    assert notes
    for note in notes:
        assert "apply even if" not in note
        assert "only if you meet the IRS rules" in note
