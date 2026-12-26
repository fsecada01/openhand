"""Check that the sources the engine cites still exist.

A dead link (HTTP 404 or 410) fails. Anything else that is not a
success only warns: government sites often refuse automated requests,
and a network fault says nothing about the source.

    uv run python -m scripts.check_source_urls
"""

from collections.abc import Iterable

import httpx

from app.engine import medicaid, medicare
from app.engine import thresholds as t

GONE = {404, 410}
USER_AGENT = "openhand-source-check"
TIMEOUT_SECONDS = 20


def source_urls() -> list[str]:
    """Every `source_url` a determination or a threshold table names."""
    tables = [
        *t.THRESHOLD_SETS,
        *t.SNAP_YEARS.values(),
        *t.EITC_YEARS.values(),
    ]
    urls = {table.source_url for table in tables}
    urls |= {medicaid.SOURCE_URL, medicare.SOURCE_URL}
    return sorted(urls)


def check(url: str, client: httpx.Client) -> tuple[str, str]:
    """("ok" | "warn" | "broken", what happened) for one URL."""
    try:
        with client.stream("GET", url, follow_redirects=True) as response:
            code = response.status_code
    except httpx.HTTPError as exc:
        return "warn", f"{type(exc).__name__}: {exc}"
    detail = f"HTTP {code}"
    if code in GONE:
        return "broken", detail
    return ("ok" if 200 <= code < 300 else "warn"), detail


def run(urls: Iterable[str], client: httpx.Client) -> int:
    """Report each URL; 1 if any is gone, else 0."""
    annotations = {"warn": "::warning::", "broken": "::error::", "ok": ""}
    failed = False
    for url in urls:
        result, detail = check(url, client)
        failed |= result == "broken"
        print(f"{annotations[result]}{result}: {url} ({detail})")
    return int(failed)


def main() -> int:
    headers = {"User-Agent": USER_AGENT}
    with httpx.Client(headers=headers, timeout=TIMEOUT_SECONDS) as client:
        return run(source_urls(), client)


if __name__ == "__main__":
    raise SystemExit(main())
