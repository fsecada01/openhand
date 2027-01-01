"""FastAPI application entry point."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, RedirectResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app import config
from app.db import init_db
from app.logging_config import configure_logging
from app.privacy import log_failure
from app.routers import api_v1, screen

configure_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="OpenHand",
    description="Needs-based benefits & mutual aid navigator (POC)",
    version="0.1.0",
    lifespan=lifespan,
)

# Behind the reverse proxy every request reaches the app from the
# proxy's own address, so the rate limiter (keyed on
# request.client.host) would see one client for all visitors and all
# of them would share a single bucket. ProxyHeadersMiddleware rewrites
# the request's client from X-Forwarded-For — but only when the request
# comes from an address in FORWARDED_ALLOW_IPS (never "*"), so an
# untrusted peer cannot reset its own bucket by rotating the header
# (see the README's reverse-proxy section). uvicorn installs the same
# middleware from the same FORWARDED_ALLOW_IPS env var when it serves
# the app; wrapping it here as well keeps the behaviour (and its tests)
# independent of how the server is launched, at the cost of a harmless
# second pass over the headers.
app.add_middleware(
    ProxyHeadersMiddleware, trusted_hosts=config.FORWARDED_ALLOW_IPS
)

app.state.limiter = screen.limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


@app.middleware("http")
async def withhold_unhandled_errors(request: Request, call_next):
    """Log an error that escaped a route without its message.

    Otherwise the server logs it in full ("Exception in ASGI
    application"), and a validation error's message can quote what
    the person typed.
    """
    try:
        return await call_next(request)
    except Exception:
        log_failure(logger, f"unhandled error on {request.url.path}")
        return PlainTextResponse("Internal Server Error", status_code=500)


app.include_router(screen.router)
app.include_router(api_v1.router)


@app.get("/healthz")
async def healthz():
    """Liveness check for the container/orchestrator — no DB or LLM."""
    return {"status": "ok"}


@app.post("/clear")
async def clear():
    """Throw away this browser's copy of the session and go home.

    OpenHand keeps nothing per person server-side (see app.privacy), so
    clearing is purely a browser-side act this endpoint enables:
    `Clear-Site-Data` tells the browser to drop its cache, cookies and
    storage for this origin, and 303 sends the browser to `/` (303, not
    302, so the home page is always fetched with a GET after a POST).
    What actually stops Back from redisplaying a report is client-side:
    the report lives only in the page's live DOM (HTMX fragments in
    #flow), never in the cache Clear-Site-Data clears, and that header
    does not evict the back/forward cache — so Layout.jinja wipes #flow
    from a pagehide handler as it navigates here (and Safari, which
    ignores Clear-Site-Data entirely, relies on that wipe alone).
    """
    return RedirectResponse(
        url="/",
        status_code=303,
        headers={"Clear-Site-Data": '"cache", "cookies", "storage"'},
    )
