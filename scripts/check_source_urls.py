"""Check that the sources and apply links the engine gives still exist.

A dead link fails: HTTP 404 or 410, a URL that cannot be requested,
or a domain that does not exist while other sources answer. Anything
else that is not a plain success only warns, including a redirect to
another path (a move to another host at the same path is fine) or a
.pdf link that no longer serves a PDF: government sites often refuse
automated requests, and a network fault says nothing about the source.

    uv run python -m scripts.check_source_urls
"""

import socket
from collections.abc import Iterable

import httpx

from app import content_store
from app.engine import eitc, medicaid, medicare, snap
from app.engine import thresholds as t

GONE = {404, 410}
USER_AGENT = "openhand-source-check"
TIMEOUT_SECONDS = 20
NO_SUCH_HOST = {
    socket.EAI_NONAME,
    getattr(socket, "EAI_NODATA", socket.EAI_NONAME),
}


def source_urls() -> list[str]:
    """Every `source_url` a determination, a threshold table, or a
    content entry names, and every apply link a result card shows."""
    tables = [
        *t.THRESHOLD_SETS,
        *t.SNAP_YEARS.values(),
        *t.EITC_YEARS.values(),
    ]
    urls = {table.source_url for table in tables}
    urls |= {medicaid.SOURCE_URL, medicare.SOURCE_URL}
    urls |= {m.APPLY_URL for m in (snap, medicaid, medicare, eitc)}
    urls |= {
        e.source_url for e in content_store.load(content_store.CONTENT_DIR)
    }
    return sorted(urls)


def _no_such_host(exc: BaseException | None) -> bool:
    while exc is not None:
        if isinstance(exc, socket.gaierror):
            return exc.errno in NO_SUCH_HOST
        exc = exc.__cause__ or exc.__context__
    return False


def check(url: str, client: httpx.Client) -> tuple[str, str]:
    """("ok" | "warn" | "broken" | "unresolved", what happened).

    "unresolved" is a domain that did not resolve; `run` decides what
    that means from whether anything else answered.
    """
    try:
        with client.stream("GET", url, follow_redirects=True) as response:
            code = response.status_code
            destination = response.url
            start = b""
            if code == 200 and httpx.URL(url).path.lower().endswith(".pdf"):
                start = next(response.iter_bytes(5), b"")
    except (httpx.UnsupportedProtocol, httpx.InvalidURL) as exc:
        return "broken", f"{type(exc).__name__}: {exc}"
    except httpx.HTTPError as exc:
        result = "unresolved" if _no_such_host(exc) else "warn"
        return result, f"{type(exc).__name__}: {exc}"
    except Exception as exc:  # one odd source must not hide the others
        return "warn", f"{type(exc).__name__}: {exc}"
    detail = f"HTTP {code}"
    if code in GONE:
        return "broken", detail
    if not 200 <= code < 300:
        return "warn", detail
    if destination.path != httpx.URL(url).path:
        return "warn", f"{detail}, redirected to {destination}"
    if start and not start.startswith(b"%PDF-"):
        return "warn", f"{detail}, but it is not a PDF"
    return "ok", detail


def run(urls: Iterable[str], client: httpx.Client) -> int:
    """Report each URL; 1 if any is gone, else 0."""
    annotations = {"warn": "::warning::", "broken": "::error::", "ok": ""}
    checked = [(url, *check(url, client)) for url in urls]
    online = any(detail.startswith("HTTP ") for _, _, detail in checked)
    failed = False
    for url, result, detail in checked:
        if result == "unresolved":
            result = "broken" if online else "warn"
        failed |= result == "broken"
        print(f"{annotations[result]}{result}: {url} ({detail})")
    return int(failed)


def main() -> int:
    headers = {"User-Agent": USER_AGENT}
    with httpx.Client(headers=headers, timeout=TIMEOUT_SECONDS) as client:
        return run(source_urls(), client)


if __name__ == "__main__":
    raise SystemExit(main())
