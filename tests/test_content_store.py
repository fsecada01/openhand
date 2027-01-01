"""The content store: YAML loaded and validated at startup (design D9).

Every content entry carries its provenance — `source_url`, `as_of`,
and a `review_by` date that must not be in the past — the same way the
threshold tables do. A file missing any of these, or overdue for
review, fails the load, which runs at app startup and therefore in CI.
"""

from datetime import date, timedelta

import pytest

SOURCE = "https://ohio.gov/jfs/snap"


def make_yaml(**overrides) -> str:
    """A valid entry, with any field set to None dropped out."""
    fields = {
        "title": "Getting SNAP in Ohio",
        "source_url": SOURCE,
        "as_of": "2026-10-01",
        "review_by": "2027-04-01",
    }
    fields.update(overrides)
    lines = [f"{k}: {v}" for k, v in fields.items() if v is not None]
    return "\n".join(lines) + "\n"


def write(tmp_path, name, text):
    (tmp_path / name).write_text(text)
    return tmp_path


def test_a_valid_file_loads(tmp_path):
    from app.content_store import load

    write(tmp_path, "snap-ohio.yaml", make_yaml())
    (entry,) = load(tmp_path)
    assert entry.slug == "snap-ohio"
    assert entry.source_url == SOURCE
    assert entry.as_of == date(2026, 10, 1)
    assert entry.review_by == date(2027, 4, 1)


@pytest.mark.parametrize("missing", ["source_url", "as_of", "review_by"])
def test_a_missing_required_field_fails(tmp_path, missing):
    from app.content_store import ContentError, load

    write(tmp_path, "entry.yaml", make_yaml(**{missing: None}))
    with pytest.raises(ContentError) as exc_info:
        load(tmp_path)
    assert missing in str(exc_info.value)


def test_a_past_review_by_fails(tmp_path):
    from app.content_store import ContentError, load

    overdue = date.today() - timedelta(days=1)
    write(tmp_path, "stale.yaml", make_yaml(review_by=overdue.isoformat()))
    with pytest.raises(ContentError) as exc_info:
        load(tmp_path)
    assert "review_by" in str(exc_info.value)


def test_a_review_by_of_today_is_still_valid(tmp_path):
    from app.content_store import load

    today = date.today()
    write(tmp_path, "due.yaml", make_yaml(review_by=today.isoformat()))
    (entry,) = load(tmp_path)
    assert entry.review_by == today


def test_a_source_url_that_is_not_https_fails(tmp_path):
    from app.content_store import ContentError, load

    write(tmp_path, "entry.yaml", make_yaml(source_url="http://example.gov"))
    with pytest.raises(ContentError):
        load(tmp_path)


def test_a_file_that_is_not_valid_yaml_fails(tmp_path):
    from app.content_store import ContentError, load

    write(tmp_path, "broken.yaml", "title: [unclosed\n")
    with pytest.raises(ContentError):
        load(tmp_path)


def test_startup_loads_and_validates_the_content_store(monkeypatch):
    from fastapi.testclient import TestClient

    from app import content_store
    from app.main import app

    def boom(*args, **kwargs):
        raise content_store.ContentError("review_by 2026-01-01 is past")

    monkeypatch.setattr(content_store, "load", boom)
    with pytest.raises(content_store.ContentError):
        with TestClient(app):
            pass


def test_the_shipped_content_store_validates():
    """What CI enforces: committed content must carry provenance and
    nothing may be overdue for review."""
    from app.content_store import CONTENT_DIR, load

    entries = load(CONTENT_DIR)
    assert entries, "the content store needs at least one entry"
    for entry in entries:
        assert entry.source_url.startswith("https://")
        assert entry.review_by >= date.today()
