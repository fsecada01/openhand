"""The scrubber in front of the Claude calls (E1-T6, issue #16)."""

from unittest.mock import MagicMock

import pytest

from app.llm import intake, need_category, supplemental
from app.llm.scrub import scrub
from app.schemas import IntakeFacts


@pytest.mark.parametrize(
    "secret",
    [
        # SSN-shaped
        "123-45-6789",
        "123 45 6789",
        "123.45.6789",
        "123\u201345\u20136789",
        "123456789",
        # email
        "jo.smith+help@example.co.uk",
        "JO_SMITH@EXAMPLE.ORG",
        # phone
        "(614) 555-0134",
        "(614)555-0134",
        "614-555-0134",
        "614.555.0134",
        "614 555 0134",
        "+1 614 555 0134",
        "1-800-555-0134",
        "6145550134",
        # long digit runs: card and account numbers
        "4111111111111111",
        "4111 1111 1111 1111",
        "4111-1111-1111-1111",
        "3782 822463 10005",
        "000123456789012",
    ],
)
def test_identifiers_are_removed(secret):
    cleaned = scrub(f"Hi, mine is {secret} and I need food help.")
    assert secret not in cleaned
    assert cleaned.startswith("Hi, mine is [")
    assert cleaned.endswith("] and I need food help.")


@pytest.mark.parametrize(
    "text",
    [
        "I make $2,000 a month and pay $900 rent.",
        "About $1,234,567.89 was the company's revenue.",
        "I make $120000000 a year.",
        "between 800-1200 a month, sometimes 1500-2000",
        "Laid off in 2024, was working 2019 2020 2021 2022.",
        "from 2023-2026",
        "ZIP 43215, or maybe 43215-1234",
        "My kids are 4, 9 and 12. I am 67.",
        "since 03/14/2025",
        "I get 943.00 from SSI and 1,580.50 from SSDI",
        "I work 40 hours at 18.50 an hour",
        "call 211",
    ],
)
def test_everyday_numbers_survive(text):
    assert scrub(text) == text


def test_several_identifiers_in_one_message():
    cleaned = scrub("SSN 123-45-6789, phone 614-555-0134, a@b.com, rent $900.")
    assert cleaned == (
        "SSN [number removed], phone [phone removed], [email removed], "
        "rent $900."
    )


def test_a_very_long_message_is_handled_quickly():
    for text in ("a" * 20_000, "1 " * 10_000, "a." * 10_000 + "@"):
        scrub(text)


NARRATIVE = "I'm in Ohio, SSN 123-45-6789, email a@b.com, rent $900."


def _sent(client: MagicMock) -> list[str]:
    calls = client.messages.parse.call_args_list
    assert calls
    return [c.kwargs["messages"][0]["content"] for c in calls]


def _assert_scrubbed(client: MagicMock) -> None:
    for content in _sent(client):
        assert "123-45-6789" not in content
        assert "a@b.com" not in content
        assert "rent $900" in content


def test_intake_sends_scrubbed_text(monkeypatch):
    client = MagicMock()
    client.messages.parse.return_value.parsed_output = IntakeFacts()
    monkeypatch.setattr(intake, "get_client", lambda: client)
    intake.extract(NARRATIVE)
    _assert_scrubbed(client)


def test_both_supplemental_passes_send_scrubbed_text(monkeypatch):
    client = MagicMock()

    def parse(**kwargs):
        response = MagicMock()
        response.parsed_output = kwargs["output_format"]()
        return response

    client.messages.parse.side_effect = parse
    monkeypatch.setattr(supplemental, "get_client", lambda: client)
    supplemental.extract_supplemental(NARRATIVE)
    assert len(_sent(client)) == 2
    _assert_scrubbed(client)


def test_the_follow_up_question_is_scrubbed_too(monkeypatch):
    client = MagicMock()
    client.messages.parse.return_value.parsed_output = (
        need_category.NeedClassification()
    )
    monkeypatch.setattr(need_category, "get_client", lambda: client)
    need_category.classify(NARRATIVE)
    _assert_scrubbed(client)
