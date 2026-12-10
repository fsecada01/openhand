"""What OpenHand keeps, logs or sends about a screening.

OpenHand keeps nothing from a screening. It writes no story, household
fact, health fact or result to the database, so none outlives the
request (a test checks every table). The one exception is a count of
how many checks ran each day, a bare number (see `app.check_count`).
What reaches the web-search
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
    logger.error("%s: %s", message, describe_exception(exc))


def describe_exception(exc: BaseException) -> str:
    """Each exception in the cause/context chain, type and stack only.

    The chain is where the useful detail lives for wrapped errors (an
    API error over a socket failure, say); its messages are dropped
    like the top one's, since any of them could quote user input.
    """
    parts: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        stack = "".join(traceback.format_tb(current.__traceback__))
        parts.append(
            f"{type(current).__name__} (message withheld)\n{stack.rstrip()}"
        )
        current = current.__cause__ or current.__context__
    return "\n-- caused by --\n".join(parts)
