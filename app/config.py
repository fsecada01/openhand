"""Application settings loaded via python-decouple.

Secrets stay in `.env` (see `.env.example`). ANTHROPIC_API_KEY is
wrapped in a SecretStr so it never leaks into logs or repr output.
"""

import ipaddress
from urllib.parse import urlsplit

from decouple import config
from pydantic import SecretStr

ANTHROPIC_API_KEY: SecretStr = SecretStr(
    config("ANTHROPIC_API_KEY", default="")
)

# Intake extraction: feeds the deterministic engine directly, so
# accuracy (income-unit math, refusing to guess) matters more than
# cost — default to a stronger model.
ANTHROPIC_MODEL: str = config("ANTHROPIC_MODEL", default="claude-opus-4-8")

# Explanation pass: constrained rewording of an already-decided
# result, with a fallback if it fails — a lighter, cheaper model than
# intake is fine here. Haiku 4.5 rejects `thinking: adaptive` but does
# support manual extended thinking (`type: "enabled"` + budget_tokens)
# if this pass ever needs it; it doesn't today, since it's rewording,
# not reasoning, so Haiku is a safe default either way.
ANTHROPIC_EXPLAIN_MODEL: str = config(
    "ANTHROPIC_EXPLAIN_MODEL", default="claude-haiku-4-5"
)

DATABASE_URL: str = config("DATABASE_URL", default="sqlite:///./openhand.db")

# The project's primary public address. openhandnavigator.org,
# www.openhandnavigator.tech and openhand.francissecada.com redirect
# here (see compose.deploy.yml),
# and canonical links, Open Graph tags and the footer always point
# here, so search engines and shared links treat the .tech domain as
# the real one.
PUBLIC_BASE_URL: str = config(
    "PUBLIC_BASE_URL", default="https://openhandnavigator.tech"
).rstrip("/")


def _check_public_base_url(url: str) -> str:
    """Fail at startup on a value like `openhandnavigator.tech`: with
    no scheme, every canonical link would be relative and the footer
    link would have no text."""
    parts = urlsplit(url)
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or parts.username
        or parts.password
    ):
        raise ValueError(
            "PUBLIC_BASE_URL must be a bare http(s) origin like "
            f"https://example.org, got {url!r}"
        )
    return url


_check_public_base_url(PUBLIC_BASE_URL)

# Optional: powers the "other resources to check" fallback search for
# programs the federal screen didn't match well. Feature is simply
# skipped (see app.services.resource_search) when unset.
TAVILY_API_KEY: SecretStr = SecretStr(config("TAVILY_API_KEY", default=""))

RATE_LIMIT_SCREEN: str = config("RATE_LIMIT_SCREEN", default="10/minute")

# Seconds of inactivity before a page clears itself (E2-T4): the pages
# that can hold a conversation ship the timer (see Layout.jinja), which
# asks "still there?" when it expires and posts to /clear only if
# nobody answers within a grace period — an answer with a
# Clear-Site-Data header that sends the browser home. Re-armed on input,
# scrolling, or pointer movement, and paused while the tab is hidden, so
# reading a long report or stepping into another app doesn't cost the
# person their results.
IDLE_TIMEOUT: int = config("IDLE_TIMEOUT", default=600, cast=int)

# Addresses allowed to set X-Forwarded-For, handed to uvicorn's
# ProxyHeadersMiddleware in app.main so the rate limiter keys on each
# real visitor instead of the reverse proxy's address. Set this to the
# reverse proxy's address only, never "*": with "*", any visitor can
# spoof X-Forwarded-For and reset their own rate-limit bucket. The
# listed proxy must also set X-Forwarded-For itself rather than
# forwarding client-supplied entries (Traefik's default trusts only
# loopback peers), or a visitor could influence the key just as much
# as with "*". The default matches uvicorn's own default for this
# setting.
FORWARDED_ALLOW_IPS: str = config("FORWARDED_ALLOW_IPS", default="127.0.0.1")


# A reverse proxy is one host or a small network. Anything wider is, for
# this purpose, "trust everyone": two /1s, or an IPv4-mapped /96, cover
# every IPv4 visitor without being the "*" or "/0" the guard looks for.
_MIN_PREFIX_V4 = 8
_MIN_PREFIX_V6 = 32
_IPV4_MAPPED = ipaddress.ip_network("::ffff:0:0/96")


def _too_broad(network: ipaddress.IPv4Network | ipaddress.IPv6Network) -> bool:
    """Whether a trusted network is wide enough to cover most visitors."""
    if network.version == 4:
        return network.prefixlen < _MIN_PREFIX_V4
    if network.supernet_of(_IPV4_MAPPED):
        return True  # holds every IPv4 address in its mapped form
    if network.subnet_of(_IPV4_MAPPED):
        return network.prefixlen - _IPV4_MAPPED.prefixlen < _MIN_PREFIX_V4
    return network.prefixlen < _MIN_PREFIX_V6


def _check_forwarded_allow_ips(value: str) -> str:
    """Fail at startup on a trust list that is wrong in either direction.

    Trusts everyone: "*", an all-address network ("0.0.0.0/0", "::/0")
    or any network wider than a proxy could be (see `_too_broad`).
    uvicorn honours these, so any visitor could spoof X-Forwarded-For
    and reset their own rate-limit bucket.

    Trusts nobody: an empty entry, a hostname or anything else that is
    not an IP address or network, and a network with host bits set
    ("10.0.0.5/24"). uvicorn parses each entry strictly, accepts these
    silently and never matches them, so every visitor would fall back
    into the proxy's single shared bucket with no log line to say why.
    """
    for raw in value.split(","):
        entry = raw.strip()
        problem = None
        if entry == "*":
            problem = 'never "*"'
        elif not entry:
            problem = "no empty entries"
        else:
            try:
                # strict, like uvicorn: what it cannot parse, it ignores
                network = ipaddress.ip_network(entry)
            except ValueError:
                problem = (
                    f"{entry!r} is not an IP address or network "
                    "(a network's host bits must be zero)"
                )
            else:
                if _too_broad(network):
                    problem = f"{entry!r} trusts too many addresses"
        if problem:
            raise ValueError(
                "FORWARDED_ALLOW_IPS must list the reverse proxy's "
                f"IP address(es) or network(s) explicitly: {problem}"
            )
    return value


_check_forwarded_allow_ips(FORWARDED_ALLOW_IPS)

# Controls verbosity of app.* loggers (see app.logging_config). INFO
# surfaces one line per external API call (Anthropic/Tavily) with
# timing and outcome — no narrative content — for traceability.
LOG_LEVEL: str = config("LOG_LEVEL", default="INFO")
