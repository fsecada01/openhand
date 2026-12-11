"""Persistence models.

Reference data, plus one tally. A screening saves no story, profile,
results or record of who ran it. All it leaves behind is one added to
that day's count (see `DailyCheckCount`).
"""

from datetime import date

from sqlmodel import Field, SQLModel


class DailyCheckCount(SQLModel, table=True):
    """How many checks were run on a day (UTC). A number, nothing else.

    No time of day, no address, no session, no content: it says how
    many checks ran, never who ran one. (On a quiet day a count of 1 does
    mean one check ran that day.) One row per day, never deleted.
    `app.check_count` is the only writer; `tests/test_check_count.py`
    pins these two columns.
    """

    __tablename__ = "daily_check_count"

    day: date = Field(primary_key=True)
    count: int = Field(default=0)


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
