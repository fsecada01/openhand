"""The CI link check: dead links fail, network trouble only warns."""

from datetime import date

import httpx
import pytest

from app.engine import evaluate
from app.schemas import HouseholdProfile
from scripts import check_source_urls as check

URL = "https://example.gov/rules"


def client_for(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def status(code: int) -> httpx.Client:
    return client_for(lambda request: httpx.Response(code))


@pytest.mark.parametrize(
    "as_of", [date(2024, 1, 1), date(2026, 6, 1), date(2026, 10, 15)]
)
def test_every_source_a_result_can_cite_is_checked(as_of):
    checked = set(check.source_urls())
    profile = HouseholdProfile(
        state="OH",
        household_size=3,
        monthly_gross_income=1_500,
        num_children=2,
        is_pregnant=True,
        receives_ssdi=True,
    )
    cited = {d.source_url for d in evaluate(profile, as_of=as_of)}
    assert cited <= checked


@pytest.mark.parametrize("code", [200, 204])
def test_a_page_that_answers_is_fine(code):
    assert check.check(URL, status(code)) == ("ok", f"HTTP {code}")


@pytest.mark.parametrize("code", [404, 410])
def test_a_missing_page_is_broken(code):
    assert check.check(URL, status(code)) == ("broken", f"HTTP {code}")


@pytest.mark.parametrize("code", [403, 429, 500, 503])
def test_a_refusal_or_server_error_only_warns(code):
    assert check.check(URL, status(code)) == ("warn", f"HTTP {code}")


def test_a_network_failure_only_warns():
    def unreachable(request):
        raise httpx.ConnectError("no route", request=request)

    result, detail = check.check(URL, client_for(unreachable))
    assert result == "warn"
    assert "ConnectError" in detail


def test_a_redirect_is_followed_to_its_end():
    def moved(request):
        if request.url.path == "/rules":
            return httpx.Response(301, headers={"location": "/gone"})
        return httpx.Response(404)

    assert check.check(URL, client_for(moved))[0] == "broken"


def test_run_fails_only_on_a_broken_link(capsys):
    assert check.run([URL], status(503)) == 0
    assert "::warning" in capsys.readouterr().out
    assert check.run([URL], status(404)) == 1
    assert "::error" in capsys.readouterr().out
