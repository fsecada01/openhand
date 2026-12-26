"""Remove obvious identifiers from typed text before it goes to Claude.

Best-effort only. It catches SSN-shaped numbers, email addresses, US
phone numbers, card numbers and runs of nine or more digits. It does
not catch names, street addresses, dates of birth, phone numbers
written without an area code, or anything spelled out in words, so it
is a backstop and never a promise to the person typing.

A false match would change the facts the screener reads, so dollar
amounts, years, ZIP codes and lists of amounts are left alone. Grouped
digits count as a card only if they are grouped and start like a card and
pass the card checksum.

Some numbers are read as amounts and left in, even if they were meant as
something else: three groups split by spaces (or a rising range and a
space) that end in 00 or 50, and card-sized groups that all do. The other
way round, pay figures that don't end that way can be taken for a phone,
Social Security or card number and removed.
"""

import re
from collections.abc import Callable

_SPACE = r"[ \t\u00a0\u2007\u202f]"
# A dash of any kind, spaced or not, or spaces alone.
_SPACED_DASH = rf"{_SPACE}{{0,2}}[-\u2010-\u2015\u2212]{_SPACE}{{0,2}}"
_DASH = rf"(?:{_SPACED_DASH}|{_SPACE}{{1,2}})"
_ANY = rf"(?:{_DASH}|[./])"
# Not part of a longer number, and not a dollar amount.
_START = r"(?<![\d$])"
_END = r"(?!\d)"


# A country code is set apart from the number, unless "(" follows it.
_PHONE_START = rf"{_START}(?:\+?1(?:{_ANY}|(?=\()))?"


# How amounts end, and the two ways a list of them looks like a number:
# "900 950 1100" and "800-950 1200".
_ROUND = ("00", "50")
_SPACED_AMOUNTS = re.compile(rf"\d+{_SPACE}+\d+{_SPACE}+\d\d(?:00|50)")
_RANGE_THEN_AMOUNT = re.compile(
    rf"(\d+){_SPACED_DASH}(\d+){_SPACE}+\d\d(?:00|50)"
)


def _unless_amounts(label: str) -> Callable[[re.Match[str]], str]:
    """A replacement with `label` that leaves lists of amounts alone."""

    def replace(match: re.Match[str]) -> str:
        # A country code in front doesn't change what the rest is.
        number = match.groupdict().get("rest") or match[0]
        if _SPACED_AMOUNTS.fullmatch(number):
            return match[0]
        spread = _RANGE_THEN_AMOUNT.fullmatch(number)
        if spread and int(spread[1]) < int(spread[2]):
            return match[0]
        return label

    return replace


# Two amounts side by side, which a phone typed with one break can
# look like.
_SPACED_PAIR = re.compile(rf"\d+{_SPACE}+\d+(?:00|50)")


def _phone_in_two(match: re.Match[str]) -> str:
    if _SPACED_PAIR.fullmatch(match["rest"]):
        return match[0]
    return "[phone removed]"


# How each kind of card is grouped, and how its number begins.
_SIXTEEN = re.compile(
    r"4|5[1-5]|222[1-9]|22[3-9]|2[3-6]|27[01]|2720|35(?:2[89]|[3-8])"
    r"|6011|65|64[4-9]|62"
)
_LONGER = re.compile(r"4|6")
_CARD_LAYOUTS = {
    (4, 4, 4, 4): _SIXTEEN,
    (4, 4, 4, 4, 1): _LONGER,
    (4, 4, 4, 4, 2): _LONGER,
    (4, 4, 4, 4, 3): _LONGER,
    (4, 6, 4): re.compile(r"30[0-5]|3[689]"),
    (4, 6, 5): re.compile(r"3[47]"),
}
# Digit groups joined the ways people join them.
_GROUPED = re.compile(rf"\d+(?:{_ANY}\d+)*")


def _is_card(groups: list[str]) -> bool:
    """Laid out and begun like a card, and passing its checksum (Luhn)."""
    begins = _CARD_LAYOUTS.get(tuple(len(group) for group in groups))
    if not begins or all(group.endswith(_ROUND) for group in groups):
        return False
    digits = "".join(groups)
    values = [int(c) for c in digits]
    total = sum(values[-1::-2]) + sum(
        sum(divmod(2 * d, 10)) for d in values[-2::-2]
    )
    return bool(begins.match(digits)) and total % 10 == 0


def _separator(gap: str) -> str:
    """One card number keeps to dots, to slashes, or to spaces and dashes."""
    mark = gap.strip(" \t\u00a0\u2007\u202f")
    return mark if mark in (".", "/") else "-"


def _cards(match: re.Match[str]) -> str:
    """`match` with every card number inside it replaced.

    Every group is tried as a card's first, so a year or a room number
    typed just before one can't hide it.
    """
    run = match[0]
    groups = list(re.finditer(r"\d+", run))
    skip = 1 if match.string.endswith("$", 0, match.start()) else 0
    spans: list[list[int]] = []
    for first in range(skip, len(groups)):
        for last in range(first + 2, min(first + 5, len(groups))):
            window = groups[first : last + 1]
            marks = {
                _separator(run[a.end() : b.start()])
                for a, b in zip(window, window[1:], strict=False)
            }
            if len(marks) == 1 and _is_card([g[0] for g in window]):
                start, end = window[0].start(), window[-1].end()
                if spans and start <= spans[-1][1]:
                    spans[-1][1] = max(spans[-1][1], end)
                else:
                    spans.append([start, end])
    for start, end in reversed(spans):
        run = run[:start] + "[number removed]" + run[end:]
    return run


_RULES = [
    # Lengths are bounded so a long message can't slow the match down.
    (
        # The last label is letters, so "40hrs@18.50" is pay.
        r"[\w.+%-][\w.+%'\u2019-]{0,63}@[\w-]{1,63}(?:\.[\w-]{1,63})*"
        r"\.[^\W\d_]{2,63}",
        "[email removed]",
    ),
    (
        rf"{_START}\d{{3}}(?:{_DASH}\d{{2}}{_DASH}|([./])\d{{2}}\1)\d{{4}}{_END}",
        _unless_amounts("[number removed]"),
    ),
    (
        rf"{_PHONE_START}"
        rf"(?P<rest>(?:\(\d{{3}}\){_ANY}?\d{{3}}{_ANY}?"
        rf"|\d{{3}}{_ANY}\d{{3}}{_ANY})\d{{4}}){_END}",
        _unless_amounts("[phone removed]"),
    ),
    (
        # One break only: 614 5550134, or 614555-0134.
        rf"{_PHONE_START}(?P<rest>\d{{3}}{_ANY}\d{{7}}"
        rf"|\d{{6}}[-.\u2010-\u2015\u2212]\d{{4}}){_END}",
        _phone_in_two,
    ),
    (_GROUPED.pattern, _cards),
    (rf"{_START}(?<!\$ )\d{{9,}}", "[number removed]"),
]
_COMPILED = [(re.compile(pattern), label) for pattern, label in _RULES]


def scrub(text: str) -> str:
    """`text` with anything that looks like an identifier replaced."""
    for pattern, label in _COMPILED:
        text = pattern.sub(label, text)
    return text
