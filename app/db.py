"""Database engine / session plumbing."""

from collections.abc import Iterator

from sqlalchemy import event
from sqlmodel import Session, SQLModel, create_engine, select

from app import config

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
        # (5s, pysqlite's default) — and the write runs off the event
        # loop (see the routers).
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()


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
