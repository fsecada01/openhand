"""FastAPI application entry point."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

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
