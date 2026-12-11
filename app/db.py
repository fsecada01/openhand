"""Database engine / session plumbing."""

import logging
from collections.abc import Iterator

from sqlalchemy import event
from sqlmodel import Session, SQLModel, create_engine, select

from app import config
from app.privacy import log_failure

logger = logging.getLogger(__name__)

# Whether the WAL fallback has been reported, so a database that can't
# do WAL logs once, not once per pooled connection.
_wal_warned = False

connect_args = (
    {"check_same_thread": False}
    if config.DATABASE_URL.startswith("sqlite")
    else {}
)
engine = create_engine(config.DATABASE_URL, connect_args=connect_args)

if config.DATABASE_URL.startswith("sqlite"):

    @event.listens_for(engine, "connect")
    def _sqlite_wal(dbapi_connection, _connection_record):
        # Write-ahead logging: a reader (like a screening request's own
        # open session) never blocks the tally write in app.check_count,
        # so two checks finishing together can't lose an increment to
        # "database is locked". Two writers still wait on each other's
        # lock, but for milliseconds — well inside SQLite's busy timeout
        # (5s, pysqlite's default) — and the tally write runs after the
        # response (see the routers).
        #
        # An optimization, not a requirement: on a read-only or
        # non-writable database directory the pragma can fail, and a
        # failed connect would take every query — even read-only ones —
        # down with it. On a filesystem that can't do WAL it doesn't
        # fail at all: it answers with the mode it kept. Either way,
        # say so once and carry on without WAL.
        #
        # The mode is stored in the database file, so it outlives this
        # code, and `openhand.db-wal` / `-shm` sit beside the file on
        # the volume (README, "Docker").
        global _wal_warned
        try:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            mode = cursor.fetchone()[0]
            cursor.close()
        except Exception:
            if not _wal_warned:
                _wal_warned = True
                log_failure(
                    logger, "WAL pragma failed; continuing in default mode"
                )
        else:
            if str(mode).lower() != "wal" and not _wal_warned:
                _wal_warned = True
                logger.warning(
                    "SQLite stayed in %r mode; continuing without WAL", mode
                )


def init_db() -> None:
    """Create tables and seed reference data."""
    from app import models  # noqa: F401  (register tables)

    SQLModel.metadata.create_all(engine)
    _seed_disability_conditions()


def _seed_disability_conditions() -> None:
    from app.models import DisabilityCondition
    from app.seed_data import DISABILITY_CONDITIONS

    with Session(engine) as session:
        if session.exec(select(DisabilityCondition)).first():
            return
        for name, category, aliases, ssa_reference in DISABILITY_CONDITIONS:
            session.add(
                DisabilityCondition(
                    name=name,
                    category=category,
                    aliases=aliases,
                    ssa_reference=ssa_reference,
                )
            )
        session.commit()


def get_session() -> Iterator[Session]:
    with Session(engine) as session:
        yield session
