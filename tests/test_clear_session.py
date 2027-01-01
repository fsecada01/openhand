"""Ticket E2-T4: "Clear this session" and idle timeout.

The server keeps nothing per person (see app.privacy), so clearing is
purely a browser-side act the server enables: `POST /clear` answers
with a `Clear-Site-Data` header and sends the browser back to `/`,
and the pages ship an idle timer (configurable, default 10 minutes)
that does the same when the person steps away — re-armed on input.
The manual "Back does not redisplay results" check in Chromium and
Firefox belongs to the ticket, not to this suite.
"""

import re

from fastapi.testclient import TestClient

from app.main import app
from tests.readback import confirm_facts

# --- POST /clear


def test_clear_redirects_home_with_clear_site_data():
    """The clearing response must carry Clear-Site-Data (so browsers
    drop cache/cookies/storage and Back cannot redisplay results) and
    send the browser to the home page."""
    with TestClient(app, follow_redirects=False) as client:
        resp = client.post("/clear")
    assert resp.status_code in (302, 303)
    assert resp.headers["location"].endswith("/")
    # The spec quotes each data type; check the kinds that matter for
    # a results page the person does not want redisplayed.
    data = resp.headers.get("Clear-Site-Data", "").lower()
    for kind in ('"cache"', '"cookies"', '"storage"'):
        assert kind in data


def test_clear_lands_on_the_home_page():
    with TestClient(app) as client:
        resp = client.post("/clear")
    assert resp.status_code == 200
    assert resp.url.path == "/"
    assert "OpenHand" in resp.text


# --- the button on results


def test_results_page_offers_a_clear_this_session_button(monkeypatch):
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
            "/screen", data={"narrative": "help", "confirmed": "1"}
        )
        resp = confirm_facts(client, resp.text)
    assert resp.status_code == 200
    assert "SNAP" in resp.text
    assert "Clear this session" in resp.text
    # The button must actually reach the clearing endpoint, as a POST
    # a browser submits (plain form or HTMX form alike).
    assert re.search(
        r'(action|hx-post)="/clear"[^>]*|<form[^>]+/clear', resp.text
    )


# --- idle timeout


def test_idle_timeout_defaults_to_ten_minutes():
    from app import config

    assert getattr(config, "IDLE_TIMEOUT", None) == 600


def test_pages_carry_the_idle_timer_config_and_reset_it_on_input():
    from app import config

    with TestClient(app) as client:
        html = client.get("/").text
    # The shipped timer reads its duration from the configured value,
    # so changing IDLE_TIMEOUT changes the page too.
    assert f'data-idle-timeout="{config.IDLE_TIMEOUT}"' in html
    # "idle timer resets on input": the shipped script must re-arm the
    # timer on user activity, not just start it once.
    assert re.search(r'addEventListener\(\s*["\']input["\']', html)
