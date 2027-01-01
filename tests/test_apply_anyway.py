"""The note on "no" and "can't tell" cards (E1-T3, issue #13)."""

import re
from datetime import date

from markupsafe import escape

from app.engine.runner import evaluate
from app.schemas import Caveat, Determination, HouseholdProfile, Status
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


def _cards(program: str | None = None):
    """(determination, note) for every "no" or "can't tell" card."""
    found = [
        (d, _note(d))
        for d in _results()
        if d.status in NOT_ELIGIBLE and program in (None, d.program)
    ]
    assert found
    return found


def test_every_card_that_says_no_or_cant_tell_has_the_note():
    results = _results()
    assert {d.status for d in results} >= set(NOT_ELIGIBLE)
    for det in results:
        assert (_note(det) is not None) == (det.status in NOT_ELIGIBLE), (
            det.program,
            det.status,
        )


def test_the_apply_link_is_on_the_card_once():
    for det, _ in _cards():
        html = str(catalog.render("DeterminationCard", d=det))
        assert html.count(f'href="{escape(det.apply_url)}"') == 1


def test_the_ordinary_note_says_to_apply_and_tell_the_truth():
    for det, note in _cards():
        if det.program in ("eitc", "medicare_disability"):
            continue
        assert "You can apply even if" in note
        assert "give true answers" in note
        assert "How to apply" in note


def test_the_medicare_note_does_not_say_to_apply():
    # Its own reasons say sign-up is automatic, or that disability
    # benefits come first.
    for _, note in _cards("medicare_disability"):
        assert "You can apply" not in note
        assert "How to apply" not in note
        assert "https://www.ssa.gov/benefits/disability/" in note
        assert "give true answers" in note


def test_the_tax_credit_note_says_where_to_get_help():
    for _, note in _cards("eitc"):
        assert "apply even if" not in note
        assert "only if you meet the IRS rules" in note
        assert "800-906-9887" in note
        assert "free-tax-return-preparation" in note


def test_a_result_withheld_for_immigration_does_not_say_apply():
    """#5 withholds SNAP and Medicaid and sends the person to legal help
    first; this note must not tell them the opposite."""
    det = next(d for d, _ in _cards("snap"))
    withheld = det.model_copy(
        update={
            "status": Status.undetermined,
            "caveats": [
                Caveat(
                    code="immigration_category",
                    certainty="may_apply",
                    text="Immigration status can change this.",
                )
            ],
        }
    )
    note = _note(withheld)
    assert "You can apply" not in note
    assert "How to apply" not in note
    assert "free legal" in note
    assert "give true answers" in note
