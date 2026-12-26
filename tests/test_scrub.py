"""The scrubber in front of the Claude calls (E1-T6, issue #16)."""

import time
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
        # other ways of typing them
        "123 - 45 - 6789",
        "123/45/6789",
        "123\u00a045\u00a06789",
        "123\u201145\u20116789",
        "(614)-555-0134",
        "614 - 555 - 0134",
        "(614) 5550134",
        "614/555-0134",
        "4111.1111.1111.1111",
        "3056 930902 5904",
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
        "My paychecks were 1200 1350 1100 1250",
        "weeks of 4000 4100 4200 4300",
        "1500 1600 1700 2 weeks apart",
        "worked 2021 2022 2023 1500 1 job",
        "pay was 900 950 1100 this month",
        "bills: 800 75 1200",
        "somewhere in 800.00 - 1200",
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
    started = time.perf_counter()
    for text in ("a" * 20_000, "1 " * 10_000, "a." * 10_000 + "@"):
        scrub(text)
    # Far above the usual time, far below what backtracking costs.
    assert time.perf_counter() - started < 2


def test_a_card_followed_by_its_security_code_is_still_removed():
    cleaned = scrub("card 4111 1111 1111 1111 123 thanks")
    assert "4111" not in cleaned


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


# --- from proctor's review


@pytest.mark.parametrize(
    "text",
    [
        "since 2024 4111 1111 1111 1111 ok",
        "room 4012 4111 1111 1111 1111 ok",
        "card 4111  1111  1111  1111 ok",
        "card 4111 - 1111 - 1111 - 1111 ok",
        "card 4111\u00a01111\u00a01111\u00a01111 ok",
        "card 4111\u20131111\u20131111\u20131111 ok",
        "card 5555 5555 5555 4444 ok",
        "card 2221 0000 0000 0009 ok",
        "card 6011 1111 1111 1117 ok",
        "card 3530 1113 3330 0000 ok",
    ],
)
def test_a_card_is_found_however_it_is_typed(text):
    cleaned = scrub(text)
    assert "1111 1111" not in cleaned
    assert not any(c.isdigit() for c in cleaned.split("[")[1])
    assert "[number removed] ok" in cleaned


@pytest.mark.parametrize(
    "text",
    [
        "I made 850 920 1150 the last three weeks",
        "rent went 800-950 1200 this year",
        "bills were 900 75 1250",
        "I worked 2017 2018 2019 2020",
        "I worked 2018 2019 2020 2021 2022",
    ],
)
def test_more_everyday_numbers_survive(text):
    assert scrub(text) == text


@pytest.mark.parametrize(
    "secret",
    ["614-555-0100", "(614) 555 0150", "614 - 555 - 0100"],
)
def test_a_formatted_phone_ending_in_round_digits_still_goes(secret):
    assert scrub(f"call {secret} now") == "call [phone removed] now"


@pytest.mark.parametrize(
    "address",
    ["mary.o'brien@example.com", "mary.o\u2019brien@example.com", "a%b@x.org"],
)
def test_the_whole_email_address_goes(address):
    assert scrub(f"mail {address} now") == "mail [email removed] now"


def test_long_runs_of_grouped_digits_stay_quick():
    started = time.perf_counter()
    for text in ("4111 " * 4_000, "1 - " * 5_000, "1.1 " * 5_000):
        scrub(text)
    assert time.perf_counter() - started < 2


@pytest.mark.parametrize(
    "secret",
    [
        "614 555-0100",
        "614 555-0150",
        "614-555 0100",
        "614 - 555 0100",
        "123 45-6700",
        "123-45 6700",
        "4111 1111-1111 1111",
        "4111-1111 1111 1111",
        "4111/1111/1111/1111",
    ],
)
def test_mixed_separators_do_not_hide_a_number(secret):
    cleaned = scrub(f"mine is {secret} ok")
    assert cleaned in (
        "mine is [phone removed] ok",
        "mine is [number removed] ok",
    )


@pytest.mark.parametrize(
    "text",
    [
        "pay was 4000 4100 4200 4500",
        "pay was 3000 3100 3200 3300",
        "pay was 4000 4100 4200 4500 4600",
        "pay was 4050 4150 4250 4350",
        "somewhere 800 - 950 1200 a month",
    ],
)
def test_round_pay_lists_and_ranges_survive(text):
    assert scrub(text) == text


def test_a_quote_before_an_address_is_kept():
    assert scrub("mail 'jo@x.com' now") == "mail '[email removed]' now"


@pytest.mark.parametrize(
    "text",
    [
        "I make 40hrs@18.50 a week",
        "rent@1.200 a month",
        "My checks were 1200 850 1175 lately",
        "week 1 900 950 1100 and then less",
        "Checks: 1 210 875 1150",
        "I put in 600 1200000 as the total",
    ],
)
def test_pay_figures_are_not_taken_for_an_email_or_phone(text):
    assert scrub(text) == text


@pytest.mark.parametrize(
    "secret",
    [
        "614 5550134",
        "614-5550134",
        "614.5550134",
        "614555-0134",
        "614555\u20130134",
        "1 614 555 0134",
        "+1 614 555 0134",
        "1(614) 555-0134",
        "1-614-555-0134",
        "614-5550100",
    ],
)
def test_a_phone_with_one_break_or_a_country_code_is_removed(secret):
    cleaned = scrub(f"Call me on {secret} please")
    assert "[phone removed]" in cleaned
    assert "555" not in cleaned
