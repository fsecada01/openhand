"""Persistence models.

Privacy-first: a screening saves only a `ScreeningSummary` (see
`app.privacy`), never the story, the household profile, names,
contact details or health information.
"""

from datetime import date

from sqlalchemy_mixins.activerecord import ActiveRecordMixin
from sqlmodel import JSON, Column, Field, SQLModel


class DisabilityCondition(SQLModel, table=True):
    """Reference lookup of SSA-recognized disabling conditions.

    Seed data only, ingested once at startup (see `app.seed_data`) —
    never user data. Used by `app.services.disability_lookup` to
    annotate the Medicare-pathway wording with whether a self-reported
    diagnosis matches SSA's own published listings; it never decides
    eligibility itself.
    """

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True)
    category: str  # "mental_health" | "physical" | "other"
    aliases: str = Field(default="")  # comma-separated lookup keywords
    ssa_reference: str = Field(default="")


class ScreeningSummary(SQLModel, ActiveRecordMixin, table=True):
    """The only record a screening leaves behind (see `app.privacy`).

    No story, reasons text, ages, exact amounts or health facts: the
    day (not the time), the engine version, the coarse household facts
    that `HouseholdProfile`'s `persist` flags allow, and the outcome of
    each screen whose result says nothing about health.
    """

    __tablename__ = "screening_summary"

    id: int | None = Field(default=None, primary_key=True)
    created_on: date
    engine_version: str = Field(default="")
    facts: dict = Field(sa_column=Column(JSON))
    outcomes: dict = Field(sa_column=Column(JSON))
