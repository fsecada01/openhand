"""A running count of how many checks were run each day.

OpenHand keeps nothing from a check, but the people who run it need to
know whether anyone uses it. This keeps one number per day (UTC): how
many checks produced a report. No time of day, address, session or
content, so it can't say who ran a check or what they wrote, and a
single row can't be linked back to a person.

A check is counted once, when its first report is produced. Follow-up
questions that refresh that report, clarifying rounds and checks that
end without a report are not counted. One person running two checks
counts twice: this is a count of checks, not of people.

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

# One statement, so two checks finishing at the same moment can't lose
# an increment. Valid on SQLite 3.24+ and PostgreSQL.
_BUMP = text(
    "INSERT INTO daily_check_count (day, count) VALUES (:day, 1) "
    "ON CONFLICT (day) DO UPDATE SET count = daily_check_count.count + 1"
).bindparams(bindparam("day", type_=Date))


def today() -> date:
    return datetime.now(UTC).date()


def record_check(engine: Engine | None = None) -> None:
    """Add one to today's count. Never raises: counting must not cost
    anyone their results."""
    if engine is None:
        from app import db

        engine = db.engine
    try:
        with engine.begin() as conn:
            conn.execute(_BUMP, {"day": today()})
    except Exception:
        log_failure(logger, "check count failed")


def daily_counts(engine: Engine, days: int) -> list[tuple[date, int]]:
    """(day, checks) for the last `days` UTC days, today included."""
    since = today() - timedelta(days=days - 1)
    if not inspect(engine).has_table(DailyCheckCount.__tablename__):
        return []
    with Session(engine) as session:
        rows = session.exec(
            select(DailyCheckCount)
            .where(DailyCheckCount.day >= since)
            .order_by(DailyCheckCount.day)
        ).all()
    return [(row.day, row.count) for row in rows]


def first_day(engine: Engine) -> date | None:
    """The first day with a count: earlier days were never counted."""
    if not inspect(engine).has_table(DailyCheckCount.__tablename__):
        return None
    with Session(engine) as session:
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
    if args.days < 1:
        parser.error("--days must be at least 1")

    print(f"Database: {engine.url.render_as_string(hide_password=True)}")
    if _missing_sqlite_file(engine):
        print("Database file not found. Nothing to count.")
        return

    rows = daily_counts(engine, args.days)
    started = first_day(engine)
    if started is None:
        print("No checks counted yet.")
        return

    since = today() - timedelta(days=args.days - 1)
    print(
        f"Checks run, {since} to {today()} (UTC): "
        f"{sum(count for _, count in rows)}"
    )
    for day, count in rows:
        print(f"  {day}  {count}")
    if started > since:
        print(f"Counting began on {started}; earlier days were not counted.")
    print("This counts checks, not people.")


if __name__ == "__main__":
    main()
