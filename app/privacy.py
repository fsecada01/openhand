"""What OpenHand keeps, logs or sends about a screening.

OpenHand keeps nothing. A screening writes nothing to the database,
so no story, household fact, health fact or result outlives the
request (a test checks every table). What reaches the web-search
provider is decided in `app.services.resource_search` and
`app.llm.need_category`: never the person's words.

What is left is logging. `log_failure` logs an exception's type and
stack without its message, because messages (validation errors above
all) can echo what the person typed. `app.logging_config` holds the
client libraries that log request bodies at WARNING.
"""

import logging
import sys
import traceback


def log_failure(logger: logging.Logger, message: str) -> None:
    """Log the active exception without its message.

    Call from an `except` block in place of `logger.exception`.
    """
    exc = sys.exc_info()[1]
    if exc is None:
        logger.error(message)
        return
    stack = "".join(traceback.format_tb(exc.__traceback__))
    logger.error(
        "%s: %s (message withheld)\n%s",
        message,
        type(exc).__name__,
        stack.rstrip(),
    )
