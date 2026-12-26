"""Web-layer smoke tests (no LLM calls — engine-only endpoints)."""

import re
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import app
from tests.readback import confirm_facts


def _hidden_value(html: str, name: str) -> str | None:
    """Value of a `<input type="hidden" name="{name}" ...>` field,
    tolerant of the attribute wrapping onto its own line (see the
    Confirm/Clarify components).
    """
    m = re.search(rf'name="{name}"[^>]*value="([^"]*)"', html, re.S)
    return m.group(1) if m else None


def test_index_renders():
    with TestClient(app) as client:
        resp = client.get("/")
    assert resp.status_code == 200
    assert "OpenHand" in resp.text
    assert "hx-post" in resp.text


def test_about_page_renders():
    with TestClient(app) as client:
        resp = client.get("/about")
    assert resp.status_code == 200
    assert "never gets a vote on your results" in resp.text
    assert "no user accounts" in resp.text.lower()
    assert "anthropic" in resp.text.lower()


def test_homepage_footer_links_to_about():
    with TestClient(app) as client:
        resp = client.get("/")
    assert resp.status_code == 200
    assert 'href="/about"' in resp.text


def test_mission_page_renders():
    with TestClient(app) as client:
        resp = client.get("/mission")
    assert resp.status_code == 200
    assert "don't need to stay coupled" in resp.text
    assert "github.com/fsecada01/openhand" in resp.text


def test_homepage_footer_links_to_mission():
    with TestClient(app) as client:
        resp = client.get("/")
    assert resp.status_code == 200
    assert 'href="/mission"' in resp.text


def test_evaluate_endpoint_is_deterministic():
    payload = {
        "state": "TX",
        "household_size": 3,
        "monthly_gross_income": 2000,
        "monthly_earned_income": 2000,
        "num_children": 2,
        "filing_status": "head_of_household",
        "adult_age": 30,
    }
    with TestClient(app) as client:
        r1 = client.post("/api/v1/evaluate", json=payload)
        r2 = client.post("/api/v1/evaluate", json=payload)
    assert r1.status_code == 200
    assert r1.json() == r2.json()
    programs = {d["program"]: d["status"] for d in r1.json()}
    assert programs["snap"] == "likely_eligible"
    assert programs["medicaid_adult"] == "undetermined"


def test_evaluate_rejects_bad_profile():
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/evaluate",
            json={"state": "Texas", "household_size": 0},
        )
    assert resp.status_code == 422


def test_screen_intake_failure_renders_error_alert(monkeypatch):
    from app.routers import screen as screen_router

    def boom(narrative):
        raise RuntimeError("simulated intake failure")

    monkeypatch.setattr(screen_router.intake, "extract", boom)
    with TestClient(app) as client:
        resp = client.post("/screen", data={"narrative": "help"})
    assert resp.status_code == 200
    assert "alert-error" in resp.text
    assert "Nothing you typed was stored" in resp.text
    # Error alerts ride on HTTP 200, so this header is the only thing
    # stopping Form.jinja from disabling the form the person needs to
    # retry with (see _error_alert).
    assert resp.headers.get("X-OpenHand-Error") == "1"


def test_screen_clarify_carries_round_num(monkeypatch):
    from app.routers import screen as screen_router
    from app.schemas import IntakeExtraction

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="OH",
            missing_required=["household_size", "monthly_gross_income"],
            clarifying_question="How many people, and about how much income?",
        ),
    )
    with TestClient(app) as client:
        resp = client.post("/screen", data={"narrative": "help"})
    assert resp.status_code == 200
    assert 'name="round_num" value="2"' in resp.text


def test_screen_finalizes_at_round_limit_with_missing_facts(monkeypatch):
    from app.routers import screen as screen_router
    from app.schemas import IntakeExtraction

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="OH",
            missing_required=["household_size", "monthly_gross_income"],
            clarifying_question="How many people, and about how much income?",
        ),
    )
    with TestClient(app) as client:
        resp = client.post(
            "/screen",
            data={
                "narrative": "still don't know",
                "round_num": screen_router.MAX_TOTAL_ROUNDS,
            },
        )
    assert resp.status_code == 200
    assert "Start over" in resp.text
    assert "Clarify" not in resp.text


def test_screen_end_here_finalizes_early_with_missing_facts(monkeypatch):
    from app.routers import screen as screen_router
    from app.schemas import IntakeExtraction

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="OH",
            missing_required=["household_size", "monthly_gross_income"],
            clarifying_question="How many people, and about how much income?",
        ),
    )
    with TestClient(app) as client:
        resp = client.post(
            "/screen",
            data={
                "narrative": "",
                "prior_narrative": "help",
                "round_num": 3,
                "finalize": "1",
            },
        )
    assert resp.status_code == 200
    assert "Start over" in resp.text


def test_screen_end_here_with_complete_facts_shows_results(monkeypatch):
    from app.routers import screen as screen_router
    from app.schemas import Explanation, IntakeExtraction, SupplementalFacts

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="OH", household_size=3, monthly_gross_income=2000
        ),
    )
    monkeypatch.setattr(
        screen_router.supplemental_mod,
        "extract_supplemental",
        lambda n: SupplementalFacts(),
    )
    monkeypatch.setattr(
        screen_router.explain_mod,
        "explain",
        lambda profile, determinations: Explanation(
            intro="intro", sections=[], closing=""
        ),
    )
    monkeypatch.setattr(
        screen_router.resource_search, "search_for_gaps", lambda p, d: []
    )
    with TestClient(app) as client:
        resp = client.post(
            "/screen",
            data={
                "narrative": "",
                "prior_narrative": "help",
                "round_num": 3,
                "finalize": "1",
            },
        )
        resp = confirm_facts(client, resp.text)
    assert resp.status_code == 200
    assert "SNAP" in resp.text


def test_screen_supplemental_extraction_failure_keeps_results(monkeypatch):
    from app.routers import screen as screen_router
    from app.schemas import Explanation, IntakeExtraction

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="OH", household_size=3, monthly_gross_income=2000
        ),
    )

    def boom(narrative):
        raise RuntimeError("simulated supplemental failure")

    monkeypatch.setattr(
        screen_router.supplemental_mod, "extract_supplemental", boom
    )
    monkeypatch.setattr(
        screen_router.explain_mod,
        "explain",
        lambda profile, determinations: Explanation(
            intro="intro", sections=[], closing=""
        ),
    )
    monkeypatch.setattr(
        screen_router.resource_search, "search_for_gaps", lambda p, d: []
    )
    with TestClient(app) as client:
        resp = client.post(
            "/screen", data={"narrative": "help", "confirmed": "1"}
        )
        resp = confirm_facts(client, resp.text)
    assert resp.status_code == 200
    assert "SNAP" in resp.text


def test_screen_complete_facts_shows_confirm_before_results(monkeypatch):
    from app.routers import screen as screen_router
    from app.schemas import IntakeExtraction

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="OH", household_size=3, monthly_gross_income=2000
        ),
    )
    with TestClient(app) as client:
        resp = client.post("/screen", data={"narrative": "help"})
    assert resp.status_code == 200
    assert "did we" in resp.text.lower()
    assert 'name="confirmed" value="1"' in resp.text
    assert "SNAP" not in resp.text


def test_screen_adding_details_at_confirm_loops_back_for_more(monkeypatch):
    from app.routers import screen as screen_router
    from app.schemas import IntakeExtraction

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="OH", household_size=3, monthly_gross_income=2000
        ),
    )
    with TestClient(app) as client:
        # "Add & continue" does NOT submit confirmed=1 — the handler
        # should show Confirm again (round 3), not jump to results,
        # so a person can add more than once within the round budget.
        resp = client.post(
            "/screen",
            data={
                "narrative": "I also have $500/mo in rent",
                "prior_narrative": "help",
                "round_num": 2,
            },
        )
    assert resp.status_code == 200
    assert "did we" in resp.text.lower()
    assert 'name="round_num" value="3"' in resp.text
    assert "SNAP" not in resp.text


def test_screen_confirm_prompt_varies_across_repeated_loops(monkeypatch):
    from app.routers import screen as screen_router
    from app.schemas import IntakeExtraction

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="OH", household_size=3, monthly_gross_income=2000
        ),
    )
    with TestClient(app) as client:
        first = client.post(
            "/screen", data={"narrative": "help", "round_num": 1}
        )
        # "Add & continue" carries the confirm_round the first Confirm
        # card handed back — the second display must use a different
        # headline/body, not repeat the first verbatim.
        second = client.post(
            "/screen",
            data={
                "narrative": "one more thing",
                "prior_narrative": "help",
                "round_num": 2,
                "confirm_round": 1,
            },
        )
    assert screen_router.CONFIRM_PROMPTS[0][0] in first.text
    assert _hidden_value(first.text, "confirm_round") == "1"
    assert screen_router.CONFIRM_PROMPTS[1][0] in second.text
    assert screen_router.CONFIRM_PROMPTS[0][0] not in second.text
    assert _hidden_value(second.text, "confirm_round") == "2"


def test_screen_confirm_prompt_wraps_around(monkeypatch):
    from app.routers import screen as screen_router
    from app.schemas import IntakeExtraction

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="OH", household_size=3, monthly_gross_income=2000
        ),
    )
    wrap_at = len(screen_router.CONFIRM_PROMPTS)
    with TestClient(app) as client:
        # round_num stays well under SOFT_GATHER_ROUNDS/MAX_TOTAL_ROUNDS
        # so this still shows Confirm again rather than finalizing —
        # only confirm_round (a separate counter) reaches the wrap
        # point being tested here.
        resp = client.post(
            "/screen",
            data={
                "narrative": "one more thing",
                "prior_narrative": "help",
                "round_num": 2,
                "confirm_round": wrap_at,
            },
        )
    assert screen_router.CONFIRM_PROMPTS[0][0] in resp.text


def test_screen_confirm_finalizes_at_round_limit(monkeypatch):
    from app.routers import screen as screen_router
    from app.schemas import Explanation, IntakeExtraction, SupplementalFacts

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="OH", household_size=3, monthly_gross_income=2000
        ),
    )
    monkeypatch.setattr(
        screen_router.supplemental_mod,
        "extract_supplemental",
        lambda n: SupplementalFacts(),
    )
    monkeypatch.setattr(
        screen_router.explain_mod,
        "explain",
        lambda profile, determinations: Explanation(
            intro="intro", sections=[], closing=""
        ),
    )
    monkeypatch.setattr(
        screen_router.resource_search, "search_for_gaps", lambda p, d: []
    )
    with TestClient(app) as client:
        # Still adding details, but the round cap is hit — finalize
        # with what we have instead of looping forever.
        resp = client.post(
            "/screen",
            data={
                "narrative": "one more thing",
                "prior_narrative": "help",
                "round_num": screen_router.MAX_TOTAL_ROUNDS,
            },
        )
        resp = confirm_facts(client, resp.text)
    assert resp.status_code == 200
    assert "SNAP" in resp.text


def test_screen_missing_facts_keep_asking_past_soft_gather_ceiling(
    monkeypatch,
):
    from app.routers import screen as screen_router
    from app.schemas import IntakeExtraction

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="OH",
            missing_required=["monthly_gross_income"],
            clarifying_question="About how much income?",
        ),
    )
    with TestClient(app) as client:
        # Required facts still missing at the SOFT_GATHER_ROUNDS
        # ceiling — the soft ceiling governs the optional Confirm
        # step, not the required-facts Clarify loop, so this must
        # keep asking (up to the full MAX_TOTAL_ROUNDS budget)
        # instead of prematurely giving up with IncompleteResults.
        resp = client.post(
            "/screen",
            data={
                "narrative": "still not sure",
                "prior_narrative": "help",
                "round_num": screen_router.SOFT_GATHER_ROUNDS,
            },
        )
    assert resp.status_code == 200
    assert "one quick question" in resp.text.lower()
    assert "Start over" not in resp.text


def test_screen_soft_gather_limit_generates_results_without_confirm(
    monkeypatch,
):
    from app.routers import screen as screen_router
    from app.schemas import Explanation, IntakeExtraction, SupplementalFacts

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="OH", household_size=3, monthly_gross_income=2000
        ),
    )
    monkeypatch.setattr(
        screen_router.supplemental_mod,
        "extract_supplemental",
        lambda n: SupplementalFacts(),
    )
    monkeypatch.setattr(
        screen_router.explain_mod,
        "explain",
        lambda profile, determinations: Explanation(
            intro="intro", sections=[], closing=""
        ),
    )
    monkeypatch.setattr(
        screen_router.resource_search, "search_for_gaps", lambda p, d: []
    )
    with TestClient(app) as client:
        # No `confirmed` and no `finalize` — but the soft gather
        # ceiling (round 5) should proactively generate the report
        # instead of showing Confirm again and waiting for an
        # explicit "that's everything".
        resp = client.post(
            "/screen",
            data={
                "narrative": "one more thing",
                "prior_narrative": "help",
                "round_num": screen_router.SOFT_GATHER_ROUNDS,
            },
        )
        resp = confirm_facts(client, resp.text)
    assert resp.status_code == 200
    assert "SNAP" in resp.text
    assert "did we" not in resp.text.lower()


def test_results_offers_feedback_form_within_round_budget(monkeypatch):
    from app.routers import screen as screen_router
    from app.schemas import Explanation, IntakeExtraction, SupplementalFacts

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="OH", household_size=3, monthly_gross_income=2000
        ),
    )
    monkeypatch.setattr(
        screen_router.supplemental_mod,
        "extract_supplemental",
        lambda n: SupplementalFacts(),
    )
    monkeypatch.setattr(
        screen_router.explain_mod,
        "explain",
        lambda profile, determinations: Explanation(
            intro="intro", sections=[], closing=""
        ),
    )
    monkeypatch.setattr(
        screen_router.resource_search, "search_for_gaps", lambda p, d: []
    )
    with TestClient(app) as client:
        resp = client.post(
            "/screen",
            data={
                "narrative": "help",
                "round_num": 2,
                "confirmed": "1",
            },
        )
        resp = confirm_facts(client, resp.text)
    assert resp.status_code == 200
    assert "SNAP" in resp.text
    assert 'name="reported" value="1"' in resp.text
    assert 'name="round_num" value="3"' in resp.text
    assert "Update results" in resp.text


def test_screen_phase_two_feedback_regenerates_results(monkeypatch):
    from app.routers import screen as screen_router
    from app.schemas import Explanation, IntakeExtraction, SupplementalFacts

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="OH", household_size=3, monthly_gross_income=2000
        ),
    )
    monkeypatch.setattr(
        screen_router.supplemental_mod,
        "extract_supplemental",
        lambda n: SupplementalFacts(),
    )
    monkeypatch.setattr(
        screen_router.explain_mod,
        "explain",
        lambda profile, determinations: Explanation(
            intro="intro", sections=[], closing=""
        ),
    )
    monkeypatch.setattr(
        screen_router.resource_search, "search_for_gaps", lambda p, d: []
    )
    monkeypatch.setattr(
        screen_router.resource_search, "search_for_question", lambda q, s: None
    )
    with TestClient(app) as client:
        # `reported=1` means a report already exists — this round is
        # feedback, so it must go straight back to Results, never
        # back through Clarify/Confirm.
        resp = client.post(
            "/screen",
            data={
                "narrative": "actually my rent just went up",
                "prior_narrative": "help",
                "round_num": 3,
                "reported": "1",
            },
        )
    assert resp.status_code == 200
    assert "SNAP" in resp.text
    assert "did we" not in resp.text.lower()
    assert 'name="round_num" value="4"' in resp.text


def test_screen_phase_two_question_triggers_targeted_search(monkeypatch):
    from app.routers import screen as screen_router
    from app.schemas import (
        Explanation,
        IntakeExtraction,
        ResourceLink,
        ResourceSearch,
        SupplementalFacts,
    )

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="NY", household_size=3, monthly_gross_income=2000
        ),
    )
    monkeypatch.setattr(
        screen_router.supplemental_mod,
        "extract_supplemental",
        lambda n: SupplementalFacts(),
    )
    monkeypatch.setattr(
        screen_router.explain_mod,
        "explain",
        lambda profile, determinations: Explanation(
            intro="intro", sections=[], closing=""
        ),
    )
    monkeypatch.setattr(
        screen_router.resource_search, "search_for_gaps", lambda p, d: []
    )
    seen = {}

    def fake_search_for_question(question, state):
        seen["question"] = question
        seen["state"] = state
        return ResourceSearch(
            program_name="About your question",
            query="job placement programs in NY",
            results=[
                ResourceLink(
                    title="NY job placement help",
                    url="https://example.com/jobs",
                    snippet="...",
                )
            ],
        )

    monkeypatch.setattr(
        screen_router.resource_search,
        "search_for_question",
        fake_search_for_question,
    )
    with TestClient(app) as client:
        resp = client.post(
            "/screen",
            data={
                "narrative": (
                    "What about job searching/placement programs in NYC?"
                ),
                "prior_narrative": "help",
                "round_num": 3,
                "reported": "1",
            },
        )
    assert resp.status_code == 200
    assert seen["question"] == (
        "What about job searching/placement programs in NYC?"
    )
    assert seen["state"] == "NY"
    assert "About your question" in resp.text
    assert "NY job placement help" in resp.text


def test_screen_no_new_text_skips_question_search(monkeypatch):
    from app.routers import screen as screen_router
    from app.schemas import Explanation, IntakeExtraction, SupplementalFacts

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="OH", household_size=3, monthly_gross_income=2000
        ),
    )
    monkeypatch.setattr(
        screen_router.supplemental_mod,
        "extract_supplemental",
        lambda n: SupplementalFacts(),
    )
    monkeypatch.setattr(
        screen_router.explain_mod,
        "explain",
        lambda profile, determinations: Explanation(
            intro="intro", sections=[], closing=""
        ),
    )
    monkeypatch.setattr(
        screen_router.resource_search, "search_for_gaps", lambda p, d: []
    )

    def fail_if_called(question, state):
        raise AssertionError(
            "search_for_question must not run without new text"
        )

    monkeypatch.setattr(
        screen_router.resource_search, "search_for_question", fail_if_called
    )
    with TestClient(app) as client:
        resp = client.post(
            "/screen",
            data={
                "narrative": "",
                "prior_narrative": "help",
                "round_num": 3,
                "reported": "1",
            },
        )
    assert resp.status_code == 200
    assert "SNAP" in resp.text


def test_results_no_feedback_form_at_round_limit(monkeypatch):
    from app.routers import screen as screen_router
    from app.schemas import Explanation, IntakeExtraction, SupplementalFacts

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="OH", household_size=3, monthly_gross_income=2000
        ),
    )
    monkeypatch.setattr(
        screen_router.supplemental_mod,
        "extract_supplemental",
        lambda n: SupplementalFacts(),
    )
    monkeypatch.setattr(
        screen_router.explain_mod,
        "explain",
        lambda profile, determinations: Explanation(
            intro="intro", sections=[], closing=""
        ),
    )
    monkeypatch.setattr(
        screen_router.resource_search, "search_for_gaps", lambda p, d: []
    )
    monkeypatch.setattr(
        screen_router.resource_search, "search_for_question", lambda q, s: None
    )
    with TestClient(app) as client:
        resp = client.post(
            "/screen",
            data={
                "narrative": "help",
                "round_num": screen_router.MAX_TOTAL_ROUNDS,
                "reported": "1",
            },
        )
    assert resp.status_code == 200
    assert "SNAP" in resp.text
    assert "Update results" not in resp.text
    assert "maximum number of rounds" in resp.text.lower()


def test_screen_supplemental_facts_merge_affects_engine_result(monkeypatch):
    from app.routers import screen as screen_router
    from app.schemas import Explanation, IntakeExtraction, SupplementalFacts

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="KS", household_size=1, monthly_gross_income=800
        ),
    )
    monkeypatch.setattr(
        screen_router.supplemental_mod,
        "extract_supplemental",
        lambda n: SupplementalFacts(liquid_assets=5000),
    )
    monkeypatch.setattr(
        screen_router.explain_mod,
        "explain",
        lambda profile, determinations: Explanation(
            intro="intro", sections=[], closing=""
        ),
    )
    monkeypatch.setattr(
        screen_router.resource_search, "search_for_gaps", lambda p, d: []
    )
    with TestClient(app) as client:
        resp = client.post(
            "/screen", data={"narrative": "help", "confirmed": "1"}
        )
        resp = confirm_facts(client, resp.text)
    assert resp.status_code == 200
    assert "asset" in resp.text.lower()


def test_screen_explanation_failure_keeps_results(monkeypatch):
    from app.routers import screen as screen_router
    from app.schemas import IntakeExtraction, SupplementalFacts

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state="OH", household_size=3, monthly_gross_income=2000
        ),
    )
    monkeypatch.setattr(
        screen_router.supplemental_mod,
        "extract_supplemental",
        lambda n: SupplementalFacts(),
    )

    def boom(profile, determinations):
        raise RuntimeError("simulated explain failure")

    monkeypatch.setattr(screen_router.explain_mod, "explain", boom)
    monkeypatch.setattr(
        screen_router.resource_search, "search_for_gaps", lambda p, d: []
    )
    with TestClient(app) as client:
        resp = client.post(
            "/screen", data={"narrative": "help", "confirmed": "1"}
        )
        resp = confirm_facts(client, resp.text)
    assert resp.status_code == 200
    assert "SNAP" in resp.text
    # the fallback intro contains an apostrophe, which autoescape
    # renders as an entity — compare against the escaped form
    from markupsafe import escape

    assert (
        str(escape(screen_router.EXPLANATION_FALLBACK.intro[:30])) in resp.text
    )


def test_screen_phase_two_unchanged_profile_skips_rerun(monkeypatch):
    """A question that states no new facts must NOT re-run the
    engine/explanation/gap searches — only the question search."""
    from app.routers import screen as screen_router
    from app.schemas import (
        HouseholdProfile,
        IntakeExtraction,
        ResourceLink,
        ResourceSearch,
        SupplementalFacts,
    )

    seen = {}

    def fake_extract(narrative, **_):
        seen["extract_arg"] = narrative
        return IntakeExtraction()

    monkeypatch.setattr(screen_router.intake, "extract", fake_extract)
    monkeypatch.setattr(
        screen_router.supplemental_mod,
        "extract_supplemental",
        lambda n: SupplementalFacts(),
    )

    def fail(*args, **kwargs):
        raise AssertionError("must not run when the profile is unchanged")

    monkeypatch.setattr(screen_router.explain_mod, "explain", fail)
    monkeypatch.setattr(screen_router.resource_search, "search_for_gaps", fail)
    monkeypatch.setattr(
        screen_router.resource_search,
        "search_for_question",
        lambda q, s: ResourceSearch(
            program_name="About your question",
            query="job programs NY",
            results=[
                ResourceLink(
                    title="NY jobs help", url="https://example.com/jobs"
                )
            ],
        ),
    )

    profile = HouseholdProfile(
        state="NY", household_size=4, monthly_gross_income=12_000
    )
    with TestClient(app) as client:
        resp = client.post(
            "/screen",
            data={
                "narrative": "What about job placement programs in NYC?",
                "prior_narrative": "help",
                "round_num": 4,
                "reported": "1",
                "profile_json": profile.model_dump_json(),
            },
        )
    assert resp.status_code == 200
    # only this round's new text went to the LLM, not the whole
    # accumulated narrative
    assert seen["extract_arg"] == ("What about job placement programs in NYC?")
    assert "still stand" in resp.text
    assert "About your question" in resp.text
    assert "NY jobs help" in resp.text
    # the follow-up form keeps carrying the profile and round counter
    assert _hidden_value(resp.text, "round_num") == "5"
    carried = _hidden_value(resp.text, "profile_json")
    assert carried is not None and "&#34;state&#34;:&#34;NY&#34;" in carried


def test_screen_phase_two_new_fact_regenerates_report(monkeypatch):
    """New facts in phase-2 overlay the carried profile and re-run the
    full report — without re-extracting the prior narrative."""
    from app.routers import screen as screen_router
    from app.schemas import (
        Explanation,
        HouseholdProfile,
        IntakeExtraction,
        SupplementalFacts,
    )

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(monthly_gross_income=1_000),
    )
    monkeypatch.setattr(
        screen_router.supplemental_mod,
        "extract_supplemental",
        lambda n: SupplementalFacts(),
    )
    seen = {}

    def fake_explain(profile, determinations):
        seen["profile"] = profile
        return Explanation(intro="intro", sections=[], closing="")

    monkeypatch.setattr(screen_router.explain_mod, "explain", fake_explain)
    monkeypatch.setattr(
        screen_router.resource_search, "search_for_gaps", lambda p, d: []
    )
    monkeypatch.setattr(
        screen_router.resource_search,
        "search_for_question",
        lambda q, s: None,
    )

    profile = HouseholdProfile(
        state="NY", household_size=4, monthly_gross_income=12_000
    )
    with TestClient(app) as client:
        resp = client.post(
            "/screen",
            data={
                "narrative": "my income dropped to $1,000 a month",
                "prior_narrative": "help",
                "round_num": 4,
                "reported": "1",
                "profile_json": profile.model_dump_json(),
            },
        )
    assert resp.status_code == 200
    assert "SNAP" in resp.text
    # the new fact overrode the carried income; everything else the
    # phase-2 extraction didn't mention survived from the carried
    # profile
    assert seen["profile"].monthly_gross_income == 1_000
    assert seen["profile"].household_size == 4
    assert seen["profile"].state == "NY"


def _stub_phase_two(monkeypatch, facts):
    """Phase 2 with `facts` as the round's extraction and everything
    downstream stubbed, so only the router's own decisions show."""
    from app.routers import screen as screen_router
    from app.schemas import Explanation, IntakeExtraction, SupplementalFacts

    monkeypatch.setattr(
        screen_router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(**facts),
    )
    monkeypatch.setattr(
        screen_router.supplemental_mod,
        "extract_supplemental",
        lambda n: SupplementalFacts(),
    )
    monkeypatch.setattr(
        screen_router.explain_mod,
        "explain",
        lambda p, d: Explanation(intro="intro", sections=[], closing=""),
    )
    monkeypatch.setattr(
        screen_router.resource_search, "search_for_gaps", lambda p, d: []
    )
    monkeypatch.setattr(
        screen_router.resource_search,
        "search_for_question",
        lambda q, s: None,
    )


def _post_phase_two(profile, narrative):
    with TestClient(app) as client:
        return client.post(
            "/screen",
            data={
                "narrative": narrative,
                "prior_narrative": "help",
                "round_num": 4,
                "reported": "1",
                "profile_json": profile.model_dump_json(),
            },
        )


def _carried_children():
    from app.schemas import HouseholdProfile

    return HouseholdProfile(
        state="NY",
        household_size=4,
        monthly_gross_income=2_000,
        num_children=2,
        child_ages=[4, 9],
    )


def test_screen_phase_two_asks_when_kids_are_restated_as_adults(monkeypatch):
    """Carried children aged 4 and 9, then "my kids are 22 and 25": the
    children stay, and the person is asked what they meant."""
    _stub_phase_two(monkeypatch, {"child_ages": [22, 25]})
    resp = _post_phase_two(_carried_children(), "my kids are 22 and 25")
    assert resp.status_code == 200
    assert "Quick check on your children" in resp.text
    assert "2 children under 19 (ages 4 and 9)" in resp.text
    carried = _hidden_value(resp.text, "profile_json")
    assert carried is not None
    assert "&#34;num_children&#34;:2" in carried


def test_screen_phase_two_asks_next_to_a_regenerated_report(monkeypatch):
    _stub_phase_two(
        monkeypatch, {"child_ages": [22, 25], "monthly_gross_income": 1_000}
    )
    resp = _post_phase_two(_carried_children(), "kids are 22, 25; pay is 1000")
    assert resp.status_code == 200
    assert "What we found" in resp.text
    assert "Quick check on your children" in resp.text


@pytest.mark.parametrize(
    "facts",
    [
        {},
        {"monthly_gross_income": 1_000},
        {"child_ages": [4, 9]},
        {"child_ages": [4, 22]},
    ],
)
def test_screen_phase_two_does_not_ask_otherwise(monkeypatch, facts):
    _stub_phase_two(monkeypatch, facts)
    resp = _post_phase_two(_carried_children(), "anything")
    assert resp.status_code == 200
    assert "Quick check on your children" not in resp.text


def test_screen_phase_two_asks_when_a_bare_zero_is_ignored(monkeypatch):
    """ "No kids" cannot remove carried children, so say so instead of
    changing nothing in silence."""
    _stub_phase_two(monkeypatch, {"num_children": 0})
    resp = _post_phase_two(_carried_children(), "actually, no kids")
    assert resp.status_code == 200
    assert "Quick check on your children" in resp.text
    assert "2 children under 19 (ages 4 and 9)" in resp.text
    carried = _hidden_value(resp.text, "profile_json")
    assert carried is not None
    assert "&#34;num_children&#34;:2" in carried


@pytest.mark.parametrize(
    "facts",
    [
        {"num_children": 1, "child_ages": [22]},
        {"num_children": 3, "child_ages": [22, 25, 30]},
    ],
)
def test_screen_phase_two_does_not_describe_replaced_children(
    monkeypatch, facts
):
    """A round that states its own count changes the profile, so an
    alert naming the carried children would be false."""
    _stub_phase_two(monkeypatch, facts)
    resp = _post_phase_two(_carried_children(), "kids")
    assert resp.status_code == 200
    assert "Quick check on your children" not in resp.text


def test_screen_phase_two_alert_points_at_the_box_only_when_there_is_one(
    monkeypatch,
):
    _stub_phase_two(monkeypatch, {"child_ages": [22, 25]})
    early = _post_phase_two(_carried_children(), "kids are 22 and 25")
    assert "<textarea" in early.text
    assert "below" in early.text.split("Quick check")[1].split("</div>")[0]

    with TestClient(app) as client:
        late = client.post(
            "/screen",
            data={
                "narrative": "kids are 22 and 25",
                "prior_narrative": "help",
                "round_num": 10,
                "reported": "1",
                "profile_json": _carried_children().model_dump_json(),
            },
        )
    assert "<textarea" not in late.text
    alert = late.text.split("Quick check")[1].split("</div>")[0]
    assert "below" not in alert
    assert "start over" in alert


def test_screen_phase_two_does_not_ask_with_no_carried_children(monkeypatch):
    from app.schemas import HouseholdProfile

    _stub_phase_two(monkeypatch, {"child_ages": [22, 25]})
    profile = HouseholdProfile(
        state="NY", household_size=4, monthly_gross_income=2_000
    )
    resp = _post_phase_two(profile, "my kids are 22 and 25")
    assert resp.status_code == 200
    assert "Quick check on your children" not in resp.text


def test_pages_point_canonical_and_og_at_tech_domain():
    base = config.PUBLIC_BASE_URL
    with TestClient(app) as client:
        for path in ("/", "/about", "/mission"):
            resp = client.get(path)
            assert resp.status_code == 200
            url = f"{base}{path}"
            assert f'<link rel="canonical" href="{url}">' in resp.text
            assert f'<meta property="og:url" content="{url}">' in resp.text


def test_footer_links_to_tech_domain():
    base = config.PUBLIC_BASE_URL
    host = urlsplit(base).netloc
    with TestClient(app) as client:
        resp = client.get("/")
    # Match the footer anchor itself: the canonical <link> on "/" has
    # the same href, so an href-only check would pass without it.
    assert f'<a href="{base}/" class="link">{host}</a>' in resp.text


def test_each_page_has_its_own_description():
    with TestClient(app) as client:
        descriptions = {
            path: re.search(
                r'<meta name="description" content="([^"]+)">',
                client.get(path).text,
            ).group(1)
            for path in ("/", "/about", "/mission")
        }
    assert len(set(descriptions.values())) == 3


def test_page_titles_render_an_em_dash_not_an_entity():
    with TestClient(app) as client:
        text = client.get("/about").text
    assert '<meta property="og:title" content="About — OpenHand">' in text
    assert "&amp;mdash;" not in text


@pytest.mark.parametrize(
    "url",
    [
        "openhandnavigator.tech",
        "",
        "ftp://x.tech",
        "https://openhandnavigator.tech/?utm=1",
        "https://openhandnavigator.tech/#top",
        "https://user:pass@openhandnavigator.tech",
        "https://openhandnavigator.tech/app",
    ],
)
def test_public_base_url_must_be_absolute_http(url):
    with pytest.raises(ValueError):
        config._check_public_base_url(url)


def test_about_page_says_what_is_kept_and_what_leaves():
    with TestClient(app) as client:
        text = client.get("/about").text
    assert "server keeps nothing from your check" in text
    assert "how many checks are run each day" in text
    assert "within 30 days" in text
    assert "never your words" in text


# --- carried profile versioning (round 4) ---------------------------------


def test_carry_from_before_the_flags_defaulted_to_unstated_reads_unstated():
    """A carry written when the flags defaulted to false has false for
    both whether or not anyone answered. Reading those as answers
    would keep the firm "no" the unstated-flag fix removed."""
    from app.routers.screen import _parse_carried_profile

    legacy = (
        '{"state":"OH","household_size":1,"monthly_gross_income":3000,'
        '"has_elderly_or_disabled":false,"is_self_employed":false}'
    )
    p = _parse_carried_profile(legacy)
    assert p is not None
    assert p.has_elderly_or_disabled is None
    assert p.is_self_employed is None


def test_carry_from_before_version_3_drops_its_business_receipts():
    """`monthly_gross_income` became the all-in total with the receipts
    inside it. An older carry's total may have left the business out,
    so subtracting its receipts could undercount wages."""
    from app.routers.screen import _parse_carried_profile

    older = (
        '{"carry_version":2,"state":"OH","household_size":1,'
        '"monthly_gross_income":3000,"monthly_gross_receipts":500,'
        '"monthly_business_expenses":100}'
    )
    p = _parse_carried_profile(older)
    assert p is not None
    assert p.monthly_gross_receipts is None
    assert p.monthly_gross_income == 3000
    current = older.replace('"carry_version":2', '"carry_version":3')
    assert _parse_carried_profile(current).monthly_gross_receipts == 500


def test_version_2_carry_keeps_its_stated_false_flags():
    from app.routers.screen import _parse_carried_profile

    v2 = (
        '{"carry_version":2,"state":"OH","household_size":1,'
        '"monthly_gross_income":3000,"has_elderly_or_disabled":false}'
    )
    assert _parse_carried_profile(v2).has_elderly_or_disabled is False


def test_legacy_carry_keeps_a_stated_true():
    from app.routers.screen import _parse_carried_profile

    legacy = (
        '{"state":"OH","household_size":1,"monthly_gross_income":3000,'
        '"has_elderly_or_disabled":true,"is_self_employed":true}'
    )
    p = _parse_carried_profile(legacy)
    assert p.has_elderly_or_disabled is True
    assert p.is_self_employed is True


def test_current_carry_keeps_a_stated_false_and_an_unstated_none():
    from app.routers.screen import (
        _dump_carried_profile,
        _parse_carried_profile,
    )
    from app.schemas import HouseholdProfile

    said_no = HouseholdProfile(
        state="OH",
        household_size=1,
        monthly_gross_income=3000,
        has_elderly_or_disabled=False,
        is_self_employed=False,
    )
    back = _parse_carried_profile(_dump_carried_profile(said_no))
    assert back == said_no

    unstated = HouseholdProfile(
        state="OH", household_size=1, monthly_gross_income=3000
    )
    back = _parse_carried_profile(_dump_carried_profile(unstated))
    assert back == unstated
    assert back.has_elderly_or_disabled is None


def test_carry_that_is_not_an_object_is_ignored():
    from app.routers.screen import _parse_carried_profile

    assert _parse_carried_profile("[1, 2]") is None
    assert _parse_carried_profile("not json") is None
