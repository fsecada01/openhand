"""The CI link check: dead links fail, network trouble only warns."""

import socket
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


def no_such_host(request):
    cause = socket.gaierror(socket.EAI_NONAME, "Name or service not known")
    raise httpx.ConnectError("no such host", request=request) from cause


def test_a_domain_that_does_not_exist_is_broken_when_others_answer():
    def handler(request):
        if request.url.host == "gone.example":
            return no_such_host(request)
        return httpx.Response(200)

    urls = [URL, "https://gone.example/rules"]
    assert check.run(urls, client_for(handler)) == 1


def test_an_unresolved_domain_only_warns_when_nothing_answers():
    assert check.run([URL], client_for(no_such_host)) == 0


def test_a_url_that_cannot_be_requested_is_broken():
    assert check.run(["htps://example.gov/rules"], httpx.Client()) == 1


def test_a_redirect_to_another_page_warns_and_names_it():
    def moved(request):
        if request.url.path == "/rules":
            return httpx.Response(301, headers={"location": "/"})
        return httpx.Response(200)

    result, detail = check.check(URL, client_for(moved))
    assert result == "warn"
    assert "https://example.gov/" in detail


def test_a_move_to_another_host_at_the_same_path_is_fine():
    def cdn(request):
        if request.url.host == "example.gov":
            to = "https://cdn.example.net/rules"
            return httpx.Response(302, headers={"location": to})
        return httpx.Response(200)

    assert check.check(URL, client_for(cdn))[0] == "ok"


def test_run_fails_only_on_a_broken_link(capsys):
    assert check.run([URL], status(503)) == 0
    assert "::warning" in capsys.readouterr().out
    assert check.run([URL], status(404)) == 1
    assert "::error" in capsys.readouterr().out
