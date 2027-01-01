"""The content store: YAML documents with provenance, loaded at startup.

Every content file carries the provenance a determination or threshold
table carries in code — `source_url`, `as_of`, and a `review_by` date
that must not be in the past (design D9). The load runs at app startup
and therefore in CI: a file that is not valid YAML, is missing
provenance, cites a non-https source, or is overdue for review fails
the run.

Files live in `app/content/` (inside the package, so the Docker image,
which copies only `app/`, ships them). One file per entry; the slug is
the file stem.
"""

from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml

from app.engine.runner import us_today

CONTENT_DIR = Path(__file__).resolve().parent / "content"

REQUIRED_FIELDS = ("source_url", "as_of", "review_by")


class ContentError(Exception):
    """A content file failed to parse or did not validate."""


@dataclass(frozen=True)
class ContentEntry:
    """One validated content file."""

    slug: str
    title: str
    source_url: str
    as_of: date
    review_by: date


def _parse_date(path: Path, field: str, value: object) -> date:
    """YAML hands ISO dates over as `date`; accept that or a string.

    An exact type check, not `isinstance`: a YAML value with a time
    part parses as `datetime.datetime`, a subclass of `date`, and
    comparing it to `date.today()` would raise TypeError.
    """
    if type(value) is date:
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise ContentError(
        f"{path.name}: {field} must be a YYYY-MM-DD date, got {value!r}"
    )


def _load_file(path: Path) -> ContentEntry:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError, ValueError) as exc:
        # ValueError covers a bad UTF-8 read and an impossible date
        # such as 2027-02-30, which yaml.safe_load raises raw.
        raise ContentError(f"{path.name}: not valid YAML ({exc})") from exc
    if not isinstance(data, dict):
        raise ContentError(f"{path.name}: expected a mapping of fields")
    missing = [name for name in REQUIRED_FIELDS if data.get(name) is None]
    if missing:
        raise ContentError(
            f"{path.name}: missing required field(s): {', '.join(missing)}"
        )
    source_url = str(data["source_url"])
    if not source_url.startswith("https://"):
        raise ContentError(
            f"{path.name}: source_url must be https://, got {source_url!r}"
        )
    review_by = _parse_date(path, "review_by", data["review_by"])
    if review_by < us_today():
        raise ContentError(
            f"{path.name}: review_by {review_by.isoformat()} is in the past"
        )
    as_of = _parse_date(path, "as_of", data["as_of"])
    if as_of > review_by:
        raise ContentError(
            f"{path.name}: as_of {as_of.isoformat()} is after review_by "
            f"{review_by.isoformat()}"
        )
    if as_of > us_today():
        raise ContentError(
            f"{path.name}: as_of {as_of.isoformat()} is in the future"
        )
    title = data.get("title")
    return ContentEntry(
        slug=path.stem,
        title="" if title is None else str(title),
        source_url=source_url,
        as_of=as_of,
        review_by=review_by,
    )


def load(directory: str | Path = CONTENT_DIR) -> list[ContentEntry]:
    """Parse and validate every content file in `directory`."""
    root = Path(directory)
    paths = sorted(root.glob("*.yaml")) + sorted(root.glob("*.yml"))
    if not root.is_dir():
        raise ContentError(f"content directory is missing: {root}")
    if not paths:
        raise ContentError(f"content directory has no entries: {root}")
    return [_load_file(path) for path in paths]
