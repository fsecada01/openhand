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
import logging

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError

logger = logging.getLogger(__name__)

# `screening_summary` only ever existed on unmerged PR 74 builds.
LEGACY_TABLES = ("screening", "screening_summary")


def _quoted(engine: Engine, table: str) -> str:
    # Table names only ever come from LEGACY_TABLES; refuse anything
    # else before it reaches raw SQL, and quote it anyway.
    if table not in LEGACY_TABLES:
        raise ValueError(f"not a legacy table: {table!r}")
    return engine.dialect.identifier_preparer.quote(table)


def _counts(conn, engine: Engine) -> dict[str, int]:
    insp = inspect(conn)
    return {
        table: conn.execute(
            text(f"SELECT COUNT(*) FROM {_quoted(engine, table)}")
        ).scalar_one()
        for table in LEGACY_TABLES
        if insp.has_table(table)
    }


def legacy_row_counts(engine: Engine) -> dict[str, int]:
    with engine.connect() as conn:
        return _counts(conn, engine)


def drop_legacy_tables(engine: Engine) -> dict[str, int]:
    """Drop every legacy table. Returns the rows each one held.

    Counts and drops in one transaction, so the counts are the rows
    that were deleted.
    """
    with engine.begin() as conn:
        counts = _counts(conn, engine)
        for table in counts:
            conn.execute(text(f"DROP TABLE {_quoted(engine, table)}"))
    # Also when nothing was dropped: a rerun after a busy flush finds no
    # tables, and this is what finishes the earlier delete.
    if not flush_wal(engine):
        logger.warning(
            "SQLite could not finish checkpointing its write-ahead log, "
            "so rows from dropped tables may still be readable in the "
            "database file. Run this again once the app is idle, or "
            "restart the app, to finish the delete."
        )
    return counts


def flush_wal(engine: Engine) -> bool:
    """Move the write-ahead log into the database file and empty it.

    The app runs SQLite in WAL mode (app.db). There a DROP TABLE lands
    in the `-wal` file first, and the pages that held the old rows
    only reach `openhand.db` at a checkpoint. A running app keeps a
    connection open, and that stops SQLite checkpointing when this
    command's own connection closes, so without this the old rows
    would stay readable in the main file until the app restarts.

    Returns False if SQLite reports the checkpoint as busy (a reader
    held it up), True otherwise, including for databases that aren't
    SQLite or aren't in WAL mode, where there is nothing to flush.
    A lock that outlasts SQLite's busy timeout counts as busy too.
    """
    if engine.dialect.name != "sqlite":
        return True
    try:
        with engine.connect() as conn:
            busy, _log, _moved = conn.exec_driver_sql(
                "PRAGMA wal_checkpoint(TRUNCATE)"
            ).one()
    except OperationalError:
        return False
    return not busy


def main(argv: list[str] | None = None) -> None:
    from app.db import engine

    # Show warnings (the log calls above) plainly on stderr.
    logging.basicConfig(format="%(levelname)s: %(message)s")

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)

    print(f"Database: {engine.url.render_as_string(hide_password=True)}")
    if not args.apply:
        counts = legacy_row_counts(engine)
        if not counts:
            print("No old screening tables. Nothing to delete.")
            return
        for table, rows in counts.items():
            print(f"Table '{table}' holds {rows} old screening rows.")
        print("Run again with --apply to delete them.")
        return
    dropped = drop_legacy_tables(engine)
    if not dropped:
        print("No old screening tables. Nothing deleted.")
    for table, rows in dropped.items():
        print(f"Deleted table '{table}' and its {rows} rows.")


if __name__ == "__main__":
    main()
