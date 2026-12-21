"""Reverse-proxy trust tests (E0-T8, design D11/F8).

Behind Traefik the app saw one single private address for every
request, so all visitors shared one 10/minute bucket — and once the
proxy is trusted, uvicorn's access log would print every visitor's
real address. These tests pin both halves of the fix: rate-limit per
real visitor (never per proxy address), and never log a client
address.
"""

import io
import logging
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config
from app.llm.client import LLMNotConfiguredError
from app.logging_config import QUIET_LOGGERS, configure_logging
from app.main import app
from app.routers import api_v1

REPO_ROOT = Path(__file__).resolve().parents[1]

# Documentation ranges only (RFC 5737 / RFC 2606) — these tests never
# use a real address, and the app never hard-codes one either.
VISITOR_A = "203.0.113.10"
VISITOR_B = "203.0.113.11"
UNTRUSTED_PEER = "198.51.100.7"
# A left-most X-Forwarded-For entry a visitor could inject in front of
# their own address (documentation range).
SPOOFED_ENTRY = "203.0.113.99"

# The trust setting the app ships with: uvicorn's own loopback-only
# default.
TRUSTED_PROXY = "127.0.0.1"


def _shipped_trust_default():
    """Return the test proxy address, pinning the trust setting the app
    ships with instead of adapting to whatever FORWARDED_ALLOW_IPS the
    environment happens to set. An environment that sets its own list
    FAILS these tests: they verify the shipped default, and a run that
    silently skipped them would report green without checking it."""
    trusted = config.FORWARDED_ALLOW_IPS
    if [host.strip() for host in trusted.split(",") if host.strip()] != [
        TRUSTED_PROXY
    ]:
        pytest.fail(
            "these tests verify the shipped default FORWARDED_ALLOW_IPS "
            f"(loopback only); this environment sets {trusted!r}. Unset "
            "it to run them."
        )
    return TRUSTED_PROXY


def test_the_shipped_trust_default_check_fails_on_another_list(monkeypatch):
    monkeypatch.setattr(config, "FORWARDED_ALLOW_IPS", "10.0.0.1")
    with pytest.raises(pytest.fail.Exception, match="10.0.0.1"):
        _shipped_trust_default()


def test_the_shipped_trust_default_check_passes_on_loopback(monkeypatch):
    monkeypatch.setattr(config, "FORWARDED_ALLOW_IPS", "127.0.0.1")
    assert _shipped_trust_default() == TRUSTED_PROXY


# RATE_LIMIT_SCREEN defaults to 10/minute. 25 attempts exhaust any
# limit up to 24 even if one fixed-window boundary is crossed
# mid-test; the loop stops at the first 429, so a typical run is
# ~11 requests per bucket.
MAX_ATTEMPTS = 25


def _screen_statuses(client, forwarded_for, attempts):
    """POST /api/v1/screen up to `attempts` times, stopping at the
    first 429, and return the list of statuses. Each request claims
    `forwarded_for` — one value, or one per attempt from a list — as
    its visitor's address via X-Forwarded-For.

    Intake is stubbed to raise LLMNotConfiguredError, so every
    request the limiter lets through answers 503; only the 429s
    matter here.
    """
    values = (
        forwarded_for
        if isinstance(forwarded_for, list)
        else [forwarded_for] * attempts
    )
    statuses = []
    for value in values[:attempts]:
        resp = client.post(
            "/api/v1/screen",
            json={"narrative": "help"},
            headers={"X-Forwarded-For": value},
        )
        statuses.append(resp.status_code)
        if resp.status_code == 429:
            break
    return statuses


def test_only_the_trusted_proxy_s_forwarded_for_splits_rate_limit_buckets(
    tmp_engine, monkeypatch
):
    """Acceptance criteria 1 and 2.

    The app must run wrapped in uvicorn's ProxyHeadersMiddleware,
    trusting exactly the addresses in FORWARDED_ALLOW_IPS (uvicorn's
    own default when unset), so requests arriving from the trusted
    proxy are keyed on the visitor's X-Forwarded-For instead of the
    proxy's address — and everyone else's X-Forwarded-For is ignored,
    or the limit is a suggestion any visitor can reset.
    """

    def unconfigured_intake(narrative, **_):
        raise LLMNotConfiguredError("no ANTHROPIC_API_KEY in tests")

    monkeypatch.setattr(api_v1.intake, "extract", unconfigured_intake)

    # The test proxy presents itself as the address the app ships
    # with (uvicorn's loopback-only default), pinned so the test
    # always verifies the same setting.
    proxy = _shipped_trust_default()

    # Criterion 1: two visitors behind the trusted proxy get separate
    # buckets — exhausting one must not rate-limit the next.
    with TestClient(app, client=(proxy, 5555)) as client:
        statuses = _screen_statuses(client, VISITOR_A, MAX_ATTEMPTS)
        assert 429 in statuses, (
            "the rate limit never engaged in this environment; check "
            "RATE_LIMIT_SCREEN"
        )
        next_visitor = client.post(
            "/api/v1/screen",
            json={"narrative": "help"},
            headers={"X-Forwarded-For": VISITOR_B},
        )
        assert next_visitor.status_code != 429, (
            "a second visitor behind the trusted proxy landed in the "
            "first visitor's bucket: requests from a trusted proxy "
            "must be keyed on X-Forwarded-For (the app needs uvicorn's "
            "ProxyHeadersMiddleware), not on the proxy's own address"
        )

    # Criterion 2: an untrusted peer must not be able to change its
    # bucket by varying X-Forwarded-For.
    with TestClient(app, client=(UNTRUSTED_PEER, 5555)) as client:
        statuses = _screen_statuses(
            client,
            [f"203.0.113.{20 + i}" for i in range(MAX_ATTEMPTS)],
            MAX_ATTEMPTS,
        )
        assert 429 in statuses, (
            "an untrusted peer rotated X-Forwarded-For on every "
            "request and never hit the limit: only the trusted proxy's "
            "header may decide the bucket"
        )


def test_multi_entry_forwarded_for_keys_on_the_visitor_not_the_spoofed_entry(
    tmp_engine, monkeypatch
):
    """A trusted proxy may receive a multi-entry X-Forwarded-For
    ("spoofed entry, real client") — the case the README's safety
    paragraph depends on. uvicorn must pick the right-most untrusted
    entry (the visitor), not the left-most entry a visitor controls,
    or the visitor can move their own bucket. That selection rule has
    changed across uvicorn releases, so pin it here rather than let an
    upgrade flip it under a green suite.

    The all-trusted case is covered too: when every entry is a trusted
    address the request must still be rate-limited normally instead of
    failing open or crashing.
    """

    def unconfigured_intake(narrative, **_):
        raise LLMNotConfiguredError("no ANTHROPIC_API_KEY in tests")

    monkeypatch.setattr(api_v1.intake, "extract", unconfigured_intake)

    proxy = _shipped_trust_default()

    # A spoofed entry in front of the visitor's address must not become
    # the bucket key.
    with TestClient(app, client=(proxy, 5555)) as client:
        statuses = _screen_statuses(
            client, f"{SPOOFED_ENTRY}, {VISITOR_A}", MAX_ATTEMPTS
        )
        assert 429 in statuses, (
            "the rate limit never engaged in this environment; check "
            "RATE_LIMIT_SCREEN"
        )
        spoofed = client.post(
            "/api/v1/screen",
            json={"narrative": "help"},
            headers={"X-Forwarded-For": SPOOFED_ENTRY},
        )
        assert spoofed.status_code != 429, (
            "the bucket keyed on the spoofed left-most X-Forwarded-For "
            "entry: from a trusted peer uvicorn must key on the "
            "right-most untrusted entry (the visitor), so the exhausted "
            "bucket belongs to VISITOR_A, not to the spoofed entry"
        )

    # Every entry trusted: uvicorn has no untrusted entry to pick, and
    # must fall back without crashing and keep rate-limiting normally.
    with TestClient(app, client=(proxy, 5555)) as client:
        statuses = _screen_statuses(
            client, f"{TRUSTED_PROXY}, {TRUSTED_PROXY}", MAX_ATTEMPTS
        )
        assert 429 in statuses, (
            "an all-trusted X-Forwarded-For stopped being rate-limited: "
            "uvicorn must fall back to a trusted entry, not fail open"
        )


def test_uvicorn_access_output_contains_no_client_address():
    """Acceptance criterion 3.

    Once the proxy is trusted, uvicorn's default access line prints
    every visitor's real address. Log a record shaped exactly like
    uvicorn's and check what the handlers `configure_logging`
    installs actually emit — a fix that drops or rewrites the record
    (or silences the logger) all pass by emitting no address.
    """
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    saved_streams = []
    # configure_logging() quiets these loggers; put each back after, and
    # start uvicorn.access from NOTSET so the test fails when the line
    # in configure_logging that silences it goes away (it is usually
    # already at WARNING by the time this runs).
    touched = [logging.getLogger(n) for n in (*QUIET_LOGGERS, "uvicorn.access")]
    saved_levels = [(lg, lg.level) for lg in touched]
    logging.getLogger("uvicorn.access").setLevel(logging.NOTSET)
    try:
        configure_logging()
        # The record below is INFO: make sure the app-wide level is
        # not the only thing keeping it out of the captured output.
        root.setLevel(logging.INFO)
        stream = io.StringIO()
        for handler in root.handlers:
            if hasattr(handler, "stream"):
                saved_streams.append((handler, handler.stream))
                handler.stream = stream
        # uvicorn/protocols/http/h11_impl.py logs exactly this shape,
        # client address first:
        # '%s - "%s %s HTTP/%s" %d'
        logging.getLogger("uvicorn.access").info(
            '%s - "%s %s HTTP/%s" %d',
            "203.0.113.9:54321",
            "POST",
            "/api/v1/screen",
            "1.1",
            200,
        )
        output = stream.getvalue()
    finally:
        for handler, original in saved_streams:
            handler.stream = original
        for lg, level in saved_levels:
            lg.setLevel(level)
        root.handlers = saved_handlers
        root.setLevel(saved_level)
    assert "203.0.113.9" not in output, (
        "the uvicorn.access logger emitted a client address; the app "
        "must not log visitor addresses"
    )


def test_readme_documents_forwarded_allow_ips():
    """Acceptance criterion 4: the README tells the deployer to set
    FORWARDED_ALLOW_IPS to the reverse proxy's address only — never
    `*`, which would let any client spoof X-Forwarded-For and move
    their own rate-limit bucket."""
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "FORWARDED_ALLOW_IPS" in readme
    lines = readme.splitlines()
    mentioned = [
        i for i, line in enumerate(lines) if "FORWARDED_ALLOW_IPS" in line
    ]
    window = "\n".join(
        line
        for i, line in enumerate(lines)
        if any(abs(i - m) <= 5 for m in mentioned)
    ).lower()
    assert "proxy" in window, (
        "the README should say FORWARDED_ALLOW_IPS is the reverse "
        "proxy's address"
    )
    assert "never" in window or "must not" in window or "do not" in window
    assert re.search(r"[`\"']\*[`\"']", window), (
        "the README must warn against setting FORWARDED_ALLOW_IPS to *"
    )


@pytest.mark.parametrize(
    "value",
    [
        "*",
        "127.0.0.1, *",
        "0.0.0.0/0",
        "::/0",
        "10.0.0.1, 0.0.0.0/0",
        "traefik",
        "",
        "   ",
        "127.0.0.1,",
        "127.0.0.1, not-an-address",
        # uvicorn parses entries strictly: a network with host bits set
        # fails to parse there and trusts nobody.
        "10.0.0.5/24",
        "127.0.0.1, 172.16.0.1/12",
        # Each of these is, or together makes, a trust-everyone list.
        "0.0.0.0/1",
        "0.0.0.0/1, 128.0.0.0/1",
        "::/1",
        "::/32",
        "::ffff:0.0.0.0/96",
        "::ffff:0.0.0.0/100",
    ],
)
def test_forwarded_allow_ips_rejects_trust_everyone_and_unusable_values(value):
    """The startup guard must refuse every value that trusts every
    visitor (`*` or an all-address network such as 0.0.0.0/0) and every
    value uvicorn would silently treat as trusting nobody (hostnames,
    blanks, unparseable entries), which would put every visitor back in
    one shared bucket with no log line."""
    with pytest.raises(ValueError, match="FORWARDED_ALLOW_IPS"):
        config._check_forwarded_allow_ips(value)


@pytest.mark.parametrize(
    "value",
    [
        "127.0.0.1",
        "10.0.0.1, 10.0.0.2",
        "172.16.0.0/12",
        "10.0.0.0/8",
        "10.0.0.5/32",
        "::1",
        "fd12:3456:789a::/48",
        "::ffff:10.0.0.0/104",
    ],
)
def test_forwarded_allow_ips_accepts_explicit_proxy_addresses(value):
    assert config._check_forwarded_allow_ips(value) == value
