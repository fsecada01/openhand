"""Delete the screening records older versions of OpenHand saved.

Before PR 74, every screening saved its full household profile (health
facts, ages, exact amounts, the matched diagnosis) and the engine's
reasons text in a `screening` table. OpenHand now saves nothing, so
those tables have no use and only hold data no one should keep.

    python -m app.legacy_screenings           # report only
    python -m app.legacy_screenings --apply   # delete the tables

Nothing changes without --apply. The delete can't be undone, so back
up the database first if you want a copy.
"""

import argparse

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

# `screening_summary` only ever existed on unmerged PR 74 builds.
LEGACY_TABLES = ("screening", "screening_summary")


def legacy_row_counts(engine: Engine) -> dict[str, int]:
    present = [t for t in LEGACY_TABLES if inspect(engine).has_table(t)]
    with engine.connect() as conn:
        return {
            table: conn.execute(
                text(f"SELECT COUNT(*) FROM {table}")
            ).scalar_one()
            for table in present
        }


def drop_legacy_tables(engine: Engine) -> dict[str, int]:
    """Drop every legacy table. Returns the rows each one held."""
    counts = legacy_row_counts(engine)
    with engine.begin() as conn:
        for table in counts:
            conn.execute(text(f"DROP TABLE {table}"))
    return counts


def main(argv: list[str] | None = None) -> None:
    from app.db import engine

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)

    if not args.apply:
        counts = legacy_row_counts(engine)
        if not counts:
            print("No old screening tables. Nothing to delete.")
            return
        for table, rows in counts.items():
            print(f"Table '{table}' holds {rows} old screening rows.")
        print("Run again with --apply to delete them.")
        return
    for table, rows in drop_legacy_tables(engine).items():
        print(f"Deleted table '{table}' and its {rows} rows.")


if __name__ == "__main__":
    main()
