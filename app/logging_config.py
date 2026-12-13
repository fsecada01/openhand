"""Root logging setup — call once at process startup.

Every line is formatted with the current request id (see
`app.logging_utils`) so the handful of log lines one /screen call
produces (intake, supplemental, explain, resource search) can be
traced back to a single request.
"""

import logging

from app import config
from app.logging_utils import RequestIdFilter

# Client libraries that log request or response bodies at DEBUG (the
# Anthropic SDK logs the full request, story included). Held at
# WARNING whatever LOG_LEVEL says, so debugging the app never writes a
# person's words to the logs.
QUIET_LOGGERS = ("anthropic", "httpx", "httpcore", "tavily", "urllib3")


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.addFilter(RequestIdFilter())
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s %(levelname)s [%(request_id)s] %(name)s: %(message)s"
        )
    )
    root = logging.getLogger()
    root.setLevel(config.LOG_LEVEL)
    root.handlers = [handler]
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    # uvicorn's access line prints the client address first — behind a
    # trusted proxy (see app.main) that is every visitor's real
    # address, and the app must not log client addresses. Held at
    # WARNING whatever LOG_LEVEL says, so no access line is ever
    # written.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
