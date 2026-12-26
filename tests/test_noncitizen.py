"""A household member who is not a U.S. citizen (E0-T5, issue #5).

The fact is coarse and optional. It is never saved, logged, or sent to
the search service, and it only ever withholds a result.
"""

import html
import json
import logging
import re
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app.engine import evaluate
from app.llm import explain, supplemental
from app.main import app
from app.routers import screen as screen_router
from app.schemas import (
    Explanation,
    ExplanationSection,
    HouseholdProfile,
    IntakeExtraction,
    SupplementalFacts,
    SupplementalHousingFacts,
)
from app.services import resource_search

FIELD = "household_has_noncitizen_member"
AS_OF = date(2026, 12, 1)
COVERED = {
    "snap",
    "medicaid_adult",
    "medicaid_chip_children",
    "medicaid_pregnant",
}
WORDS = ("citizen", "immigra", "noncitizen")


def _profile(answer: str | None = None, **extra) -> HouseholdProfile:
    facts = {
        "state": "OH",
        "household_size": 3,
        "monthly_gross_income": 1200,
        "num_children": 2,
        "is_pregnant": True,
        **extra,
    }
    if answer is not None:
        facts[FIELD] = answer
    return HouseholdProfile(**facts)


def _results(profile: HouseholdProfile) -> dict:
    return {d.program: d for d in evaluate(profile, as_of=AS_OF)}


# --- the rules


@pytest.mark.parametrize(
    "answer,certainty",
    [("yes", "applies"), ("prefer_not_to_say", "may_apply")],
)
def test_snap_and_medicaid_give_no_result(answer, certainty):
    results = _results(_profile(answer))
    assert COVERED <= set(results)
    for program in COVERED:
        det = results[program]
        assert det.status.value == "undetermined", program
        assert det.estimated_benefit is None
        assert det.modeled == []
        first = det.caveats[0]
        assert first.code == "immigration_category"
        assert first.certainty == certainty
        assert "may still qualify" in first.text
        assert "legal aid" in first.text
        assert first.help_url == "https://www.lawhelp.org/"
        # No leftover sentence saying the income is within a limit.
        assert not any("limit" in reason for reason in det.reasons)


@pytest.mark.parametrize("answer", [None, "no"])
def test_no_or_unanswered_changes_nothing(answer):
    assert _results(_profile(answer)) == _results(_profile())


def test_other_programs_are_untouched():
    asked, plain = _results(_profile("yes")), _results(_profile())
    for program in set(plain) - COVERED:
        assert asked[program] == plain[program]


def test_an_over_income_household_is_not_told_no_either():
    det = _results(_profile("yes", monthly_gross_income=9000))["snap"]
    assert det.status.value == "undetermined"


def test_out_of_date_tables_still_say_so():
    results = evaluate(_profile("yes"), as_of=date(2031, 1, 1))
    snap = next(d for d in results if d.program == "snap")
    assert snap.data_stale
    assert any("outside that range" in r for r in snap.reasons)


# --- intake


def test_the_model_is_told_never_to_infer_it():
    field = SupplementalHousingFacts.model_fields[FIELD]
    assert field.default is None
    said = f"{field.description} {supplemental.SYSTEM}".lower()
    assert "never infer" in said
    assert "name, language" in said
    assert "everyone" in said  # what it takes to answer "no"


def test_a_stated_fact_reaches_the_profile_and_survives_later_rounds():
    extraction = IntakeExtraction(
        state="OH", household_size=3, monthly_gross_income=1200
    )
    profile = extraction.to_profile(SupplementalFacts(**{FIELD: "yes"}))
    assert profile.household_has_noncitizen_member == "yes"
    later = profile.updated_with(IntakeExtraction(), SupplementalFacts())
    assert later.household_has_noncitizen_member == "yes"


# --- the page


class _Tavily:
    def __init__(self):
        self.queries: list[str] = []

    def search(self, query, max_results, search_depth):
        self.queries.append(query)
        return {"results": []}


def _stub(monkeypatch, stated: str | None = None):
    tavily = _Tavily()
    facts = {FIELD: stated} if stated else {}
    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="OH", household_size=3, monthly_gross_income=1200
        ),
    )
    monkeypatch.setattr(
        screen_router.supplemental_mod,
        "extract_supplemental",
        lambda n: SupplementalFacts(**facts),
    )
    monkeypatch.setattr(
        screen_router.explain_mod,
        "explain",
        lambda profile, determinations: Explanation(
            intro="intro", sections=[], closing=""
        ),
    )
    monkeypatch.setattr(resource_search, "_get_client", lambda: tavily)
    return tavily


def _post(**data) -> str:
    with TestClient(app) as client:
        resp = client.post("/screen", data={"narrative": "help", **data})
        # Once #14 is in, a read-back comes before the report.
        if 'id="read-back"' in resp.text:
            from tests.readback import confirm_facts

            resp = confirm_facts(client, resp.text)
    assert resp.status_code == 200
    return resp.text


def _radios(page: str) -> dict[str, bool]:
    return {
        re.search(r'value="(\w+)"', tag).group(1): " checked" in tag
        for tag in re.findall(r"<input[^>]*name=\"noncitizen\"[^>]*>", page)
        if 'type="radio"' in tag
    }


def _carried(page: str) -> dict:
    found = re.search(r'name="profile_json" value="([^"]*)"', page)
    return json.loads(html.unescape(found.group(1)))


def test_the_question_is_optional_and_nothing_is_preselected(monkeypatch):
    _stub(monkeypatch)
    page = _post()
    assert "Is anyone in your household not a U.S. citizen?" in page
    assert _radios(page) == {
        "no": False,
        "yes": False,
        "prefer_not_to_say": False,
    }
    assert "required" not in re.search(
        r"<fieldset.*?</fieldset>", page, re.S
    ).group(0)


def test_an_answer_is_kept_when_more_is_added(monkeypatch):
    _stub(monkeypatch)
    page = _post(noncitizen="yes")
    assert _radios(page)["yes"]


def test_an_answer_is_kept_through_a_clarifying_question(monkeypatch):
    _stub(monkeypatch)
    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            missing_required=["state"], clarifying_question="Which state?"
        ),
    )
    page = _post(noncitizen="yes")
    assert _radios(page)["yes"]


def test_the_question_is_also_on_a_clarifying_question(monkeypatch):
    """ "End here" from there can produce a report, so ask there too."""
    _stub(monkeypatch)
    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            missing_required=["state"], clarifying_question="Which state?"
        ),
    )
    page = _post()
    assert _radios(page) == {
        "no": False,
        "yes": False,
        "prefer_not_to_say": False,
    }


def _next_steps(page: str) -> str:
    return page.split("Your next steps", 1)[1].split("Program details", 1)[0]


@pytest.mark.parametrize("answer", ["yes", "prefer_not_to_say"])
def test_next_steps_do_not_invite_applying_for_a_withheld_result(
    monkeypatch, answer
):
    _stub(monkeypatch)
    steps = _next_steps(_post(noncitizen=answer, confirmed="1"))
    assert "Check SNAP" not in " ".join(steps.split())
    assert "Names and birthdates" not in steps
    assert 'href="https://www.lawhelp.org/"' in steps


def test_the_follow_up_form_carries_the_answer_on_its_own(monkeypatch):
    """So it survives a carried profile that fails to load."""
    _stub(monkeypatch)
    page = _post(noncitizen="yes", confirmed="1")
    assert 'name="noncitizen" value="yes"' in page

    again = _post(reported="1", profile_json="junk", noncitizen="yes")
    assert 'data-caveat="immigration_category"' in again


def test_the_medicaid_caveat_still_points_to_other_coverage():
    det = _results(_profile("yes"))["medicaid_adult"]
    assert "healthcare.gov" in det.caveats[0].text


def test_the_answer_changes_the_report_and_is_carried(monkeypatch):
    _stub(monkeypatch)
    page = _post(noncitizen="yes", confirmed="1")
    assert 'data-caveat="immigration_category"' in page
    assert 'href="https://www.lawhelp.org/"' in page
    assert _carried(page)[FIELD] == "yes"

    again = _post(
        reported="1",
        profile_json=json.dumps(_carried(page)),
        round_num=4,
    )
    assert _carried(again)[FIELD] == "yes"


def test_a_no_on_the_form_does_not_overrule_the_story(monkeypatch):
    _stub(monkeypatch, stated="yes")
    page = _post(noncitizen="no", confirmed="1")
    assert _carried(page)[FIELD] == "yes"


def test_an_unknown_form_value_is_ignored(monkeypatch):
    _stub(monkeypatch)
    page = _post(noncitizen="maybe", confirmed="1")
    assert _carried(page)[FIELD] is None
    assert 'data-caveat="immigration_category"' not in page


# --- where the answer must not go


def test_it_is_not_saved_logged_or_searched(monkeypatch, tmp_engine, caplog):
    tavily = _stub(monkeypatch)

    def rows() -> dict[str, list]:
        with tmp_engine.connect() as conn:
            return {
                table: conn.execute(text(f'SELECT * FROM "{table}"')).all()
                for table in inspect(tmp_engine).get_table_names()
            }

    caplog.set_level(logging.DEBUG)
    with TestClient(app) as client:
        resp = client.post(
            "/screen",
            data={"narrative": "help", "noncitizen": "yes", "confirmed": "1"},
        )
        # Once #14 is in, a read-back comes before the report.
        if 'id="read-back"' in resp.text:
            from tests.readback import confirm_facts

            confirm_facts(client, resp.text)
    saved = json.dumps(rows(), default=str).lower()
    assert tavily.queries, "expected gap searches for the withheld results"
    searched = " ".join(tavily.queries).lower()
    logged = caplog.text.lower()
    for word in WORDS:
        assert word not in searched
        assert word not in logged
        assert word not in saved


@pytest.mark.parametrize("answer", ["yes", "prefer_not_to_say"])
def test_the_summary_model_is_not_sent_the_answer(monkeypatch, answer):
    sent: list[str] = []
    profile = _profile(answer)
    determinations = evaluate(profile, as_of=AS_OF)
    summary = Explanation(
        intro="Hi.",
        sections=[
            ExplanationSection(heading=d.program_name, points=["See below."])
            for d in determinations
            if d.program not in COVERED
        ],
        closing="Bye.",
    )

    class _Messages:
        def parse(self, **kwargs):
            sent.append(kwargs["messages"][0]["content"])
            return type("R", (), {"parsed_output": summary})()

    monkeypatch.setattr(
        explain, "get_client", lambda: type("C", (), {"messages": _Messages()})
    )
    explain.explain(profile, determinations)
    assert FIELD not in sent[0]
    assert "immigration_category" not in sent[0]
    for word in WORDS:
        assert word not in sent[0].lower()
    assert '"eitc"' in sent[0], "the other programs are still explained"
