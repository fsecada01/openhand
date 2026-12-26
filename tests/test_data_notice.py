"""The data-handling notice by the first form (E1-T7, issue #17)."""

import html
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def _text(markup: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", markup)).split())


def _notice() -> str:
    page = client.get("/").text
    found = re.search(r'<div id="data-notice".*?</div>', page, re.S)
    assert found, "no data notice on the home page"
    return found.group(0)


def test_notice_comes_before_the_submit_button():
    page = client.get("/").text
    assert page.index('id="data-notice"') < page.index('type="submit"')


def test_notice_says_who_reads_it_and_what_to_leave_out():
    said = _text(_notice())
    assert "Anthropic" in said and "Claude" in said
    assert "within 30 days" in said
    for leave_out in ("names", "Social Security numbers", "addresses"):
        assert leave_out in said


def test_text_box_is_described_by_the_notice():
    page = client.get("/").text
    box = re.search(r"<textarea[^>]*name=\"narrative\"[^>]*>", page)
    assert 'aria-describedby="data-notice"' in box.group(0)


def test_notice_links_to_the_about_section():
    assert 'href="/about#your-data"' in _notice()
    assert 'id="your-data"' in client.get("/about").text


def test_the_link_does_not_throw_away_what_was_typed():
    link = re.search(r"<a[^>]*/about#your-data[^>]*>.*?</a>", _notice(), re.S)
    assert 'target="_blank"' in link.group(0)
    assert 'rel="noopener"' in link.group(0)
    assert "new tab" in _text(link.group(0))


def test_no_page_claims_nobody_keeps_the_text():
    # The provider does keep it for a while, so "nothing is kept" has
    # to say who is keeping nothing.
    for path in ("/", "/about"):
        said = html.unescape(client.get(path).text)
        for claim in re.finditer("nothing about you", said):
            before = said[max(0, claim.start() - 30) : claim.start()]
            assert "OpenHand" in before, (path, before)


def test_the_readme_states_the_same_term_and_exception():
    readme = Path(__file__).resolve().parent.parent / "README.md"
    said = " ".join(readme.read_text(encoding="utf-8").split())
    stated = said[said.index("Anthropic says it deletes") :][:200]
    assert "within 30 days" in stated
    assert "flagged for breaking its usage rules" in stated


def test_about_and_the_notice_state_the_same_retention_terms():
    def terms(markup: str) -> str:
        said = _text(markup)
        start = said.index("Anthropic says it deletes")
        return said[start : said.index("usage rules.", start)]

    assert terms(_notice()) == terms(client.get("/about").text)
