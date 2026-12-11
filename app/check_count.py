"""A running count of how many checks were run each day.

OpenHand keeps nothing from a check, but the people who run it need to
know whether anyone uses it. This keeps one number per day (UTC): how
many checks produced a report. No time of day, address, session or
content, so it says how many, never who or what they wrote. It is a
count, not a shield: on a quiet day a count of 1 means one check ran
that day, and someone who already knew when a person used the site
could match the two. The rows are never deleted: one per day, kept
as long as the database is.

A check is counted when its first report is produced, whether it came
from the web form or from `/api/v1/screen` (a script or an eval run
against a live server counts like anyone else). Follow-up
questions that refresh that report, clarifying rounds and checks that
end without a report are not counted. A form submitted twice produces
two reports and counts twice, and one person running two checks counts
twice: this is a count of checks, not of people.

    python -m app.check_count             # the last 30 days
    python -m app.check_count --days 7
"""

import argparse
import logging
import os
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import Date, bindparam, inspect, text
from sqlalchemy.engine import Engine
from sqlmodel import Session, func, select

from app.models import DailyCheckCount
from app.privacy import log_failure

logger = logging.getLogger(__name__)

# Ten years. Past this a date subtraction can overflow.
MAX_DAYS = 3650

# The table name comes from the model, never from input. One statement,
# so two checks finishing at the same moment can't lose an increment.
# `ON CONFLICT ... DO UPDATE` is valid on SQLite 3.24+ and PostgreSQL,
# the two backends OpenHand supports; another one would need its own
# upsert, and every write would then log "check count failed".
_TABLE = DailyCheckCount.__tablename__
_BUMP = text(
    f"INSERT INTO {_TABLE} (day, count) VALUES (:day, 1) "
    f"ON CONFLICT (day) DO UPDATE SET count = {_TABLE}.count + 1"
).bindparams(bindparam("day", type_=Date))


def today() -> date:
    return datetime.now(UTC).date()


def record_check(engine: Engine | None = None) -> None:
    """Add one to today's count. Never raises: counting must not cost
    anyone their results."""
    try:
        if engine is None:
            from app import db

            engine = db.engine
        with engine.begin() as conn:
            conn.execute(_BUMP, {"day": today()})
    except Exception:
        log_failure(logger, "check count failed")


def daily_counts(
    engine: Engine, days: int, end: date | None = None
) -> list[tuple[date, int]]:
    """(day, checks) for the `days` UTC days up to `end` (default
    today), `end` included."""
    end = end or today()
    since = end - timedelta(days=days - 1)
    if not inspect(engine).has_table(DailyCheckCount.__tablename__):
        return []
    with Session(engine) as session:
        rows = session.exec(
            select(DailyCheckCount)
            .where(DailyCheckCount.day >= since)
            .where(DailyCheckCount.day <= end)
            .order_by(DailyCheckCount.day)
        ).all()
    return [(row.day, row.count) for row in rows]


def first_day(engine: Engine) -> date | None:
    """The first day with a count: earlier days were never counted."""
    if not inspect(engine).has_table(DailyCheckCount.__tablename__):
        return None
    with Session(engine) as session:
        # No cast: `func.min` already returns the column's type (a
        # `date`), and SQLite's `CAST(... AS DATE)` has numeric affinity,
        # which turns '2026-11-10' into the integer 2026.
        return session.exec(select(func.min(DailyCheckCount.day))).one()


def _missing_sqlite_file(engine: Engine) -> bool:
    # Connecting to a missing SQLite path would create an empty file.
    url = engine.url
    return (
        url.get_backend_name() == "sqlite"
        and bool(url.database)
        and url.database != ":memory:"
        and not os.path.exists(url.database)
    )


def main(argv: list[str] | None = None) -> None:
    from app.db import engine

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args(argv)
    if not 1 <= args.days <= MAX_DAYS:
        parser.error(f"--days must be between 1 and {MAX_DAYS}")

    print(f"Database: {engine.url.render_as_string(hide_password=True)}")
    if _missing_sqlite_file(engine):
        print("Database file not found. Nothing to count.")
        return
    if not inspect(engine).has_table(DailyCheckCount.__tablename__):
        # Not the same as "no checks yet": nothing can be counted until
        # the app has started once on a version that has the tally.
        print(
            f"No {DailyCheckCount.__tablename__} table in this database. "
            "Has the app been started since the counter was deployed?"
        )
        return

    started = first_day(engine)
    if started is None:
        print("No checks counted yet.")
        return

    # One reading of the clock, so the total, the headline and the
    # lines under it describe the same window even across midnight UTC.
    end = today()
    counts = dict(daily_counts(engine, args.days, end))
    since = end - timedelta(days=args.days - 1)
    # The headline covers only days that could have been counted, so a
    # tally deployed 3 days ago doesn't read like a month of data.
    first = max(since, started)
    print(f"Checks run, {first} to {end} (UTC): {sum(counts.values())}")
    if started > since:
        print(f"First check counted on {started}; earlier days have no count.")
    # Every day from the first one counted, so a day with no checks
    # shows as 0 and isn't mistaken for missing data.
    day = first
    while day <= end:
        print(f"  {day}  {counts.get(day, 0)}")
        day += timedelta(days=1)
    print("This counts checks, not people.")


if __name__ == "__main__":
    main()
