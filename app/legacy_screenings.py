"""Replace rows of the old `screening` table with coarse summaries.

Before ticket #7, every screening saved its full household profile
(health facts, ages, exact amounts, the matched diagnosis) and the
engine's reasons text in a `screening` table. New screenings save only
a `ScreeningSummary`. This module turns each old row into a summary
built the same way, then drops the old table, so no saved record keeps
more than a new screening would.

    python -m app.legacy_screenings           # report only
    python -m app.legacy_screenings --apply   # convert and drop

Nothing changes without --apply. Back up the database first.
"""

import argparse
import json
from datetime import UTC, date, datetime

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel

from app.models import ScreeningSummary
from app.privacy import STORED_PROGRAMS, household_facts
from app.schemas import HouseholdProfile

LEGACY_TABLE = "screening"


def count_legacy_rows(engine: Engine) -> int:
    if not inspect(engine).has_table(LEGACY_TABLE):
        return 0
    with engine.connect() as conn:
        return conn.execute(
            text(f"SELECT COUNT(*) FROM {LEGACY_TABLE}")
        ).scalar_one()


def _created_on(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str) and value:
        return datetime.fromisoformat(value).date()
    return datetime.now(UTC).date()


def _summary(row) -> ScreeningSummary | None:
    profile = (
        row.profile
        if isinstance(row.profile, dict)
        else json.loads(row.profile)
    )
    determinations = (
        row.determinations
        if isinstance(row.determinations, list)
        else json.loads(row.determinations or "[]")
    )
    try:
        facts = household_facts(HouseholdProfile(**profile))
    except Exception:
        # A row the current schema can't read is dropped, not kept.
        return None
    return ScreeningSummary(
        created_on=_created_on(row.created_at),
        engine_version=row.engine_version or "",
        facts=facts,
        outcomes={
            d["program"]: d["status"]
            for d in determinations
            if d.get("program") in STORED_PROGRAMS
        },
    )


def convert(engine: Engine) -> tuple[int, int]:
    """Convert every legacy row, drop the table. Returns (kept, skipped)."""
    if not inspect(engine).has_table(LEGACY_TABLE):
        return 0, 0
    SQLModel.metadata.create_all(engine, tables=[ScreeningSummary.__table__])
    kept = skipped = 0
    with Session(engine) as session:
        rows = session.execute(
            text(
                "SELECT profile, determinations, engine_version, created_at "
                f"FROM {LEGACY_TABLE}"
            )
        ).all()
        for row in rows:
            summary = _summary(row)
            if summary is None:
                skipped += 1
                continue
            session.add(summary)
            kept += 1
        session.execute(text(f"DROP TABLE {LEGACY_TABLE}"))
        session.commit()
    return kept, skipped


def main(argv: list[str] | None = None) -> None:
    from app.db import engine

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)

    count = count_legacy_rows(engine)
    if not args.apply:
        print(f"{count} old screening rows hold full profiles.")
        if count:
            print("Back up the database, then run again with --apply.")
        return
    kept, skipped = convert(engine)
    print(
        f"Converted {kept} rows to summaries, dropped {skipped} unreadable "
        f"rows, and removed the old '{LEGACY_TABLE}' table."
    )


if __name__ == "__main__":
    main()
