"""Remove obvious identifiers from typed text before it goes to Claude.

Best-effort only. It catches SSN-shaped numbers, email addresses, US
phone numbers, card numbers and runs of nine or more digits. It does
not catch names, street addresses, dates of birth, phone numbers
written without an area code, or anything spelled out in words, so it
is a backstop and never a promise to the person typing.

A false match would change the facts the screener reads, so dollar
amounts, years, ZIP codes and lists of amounts are left alone. Grouped
digits count as a card only if they pass the card checksum, and a
number split by spaces alone that ends in 00 is read as amounts.
"""

import re

_SPACE = r"[ \t\u00a0\u2007\u202f]"
# A dash of any kind, spaced or not, or spaces alone.
_DASH = (
    rf"(?:{_SPACE}{{0,2}}[-\u2010-\u2015\u2212]{_SPACE}{{0,2}}|{_SPACE}{{1,2}})"
)
_ANY = rf"(?:{_DASH}|[./])"
# Not part of a longer number, and not a dollar amount.
_START = r"(?<![\d$])"
_END = r"(?!\d)"


def _round_amounts(first: int, middle: int) -> str:
    """Excludes "900 950 1100": spaces only, ending in 00."""
    return rf"(?!\d{{{first}}}{_SPACE}+\d{{{middle}}}{_SPACE}+\d\d00{_END})"


def _card(match: re.Match[str]) -> str:
    """The label if the digits pass the card checksum (Luhn)."""
    digits = [int(c) for c in match[0] if c.isdigit()]
    total = sum(digits[-1::-2]) + sum(
        sum(divmod(2 * d, 10)) for d in digits[-2::-2]
    )
    if digits[0] in range(2, 7) and total % 10 == 0:
        return "[number removed]"
    return match[0]


_RULES = [
    # Lengths are bounded so a long message can't slow the match down.
    (
        r"[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63})+",
        "[email removed]",
    ),
    (
        rf"{_START}{_round_amounts(3, 2)}"
        rf"\d{{3}}(?:{_DASH}\d{{2}}{_DASH}|([./])\d{{2}}\1)\d{{4}}{_END}",
        "[number removed]",
    ),
    (
        rf"{_START}{_round_amounts(3, 3)}(?:\+?1{_ANY}?)?"
        rf"(?:\(\d{{3}}\){_ANY}?\d{{3}}{_ANY}?|\d{{3}}{_ANY}\d{{3}}{_ANY})"
        rf"\d{{4}}{_END}",
        "[phone removed]",
    ),
    # Cards in groups, longest first so a trailing security code can't
    # spoil the checksum of the card before it.
    (rf"{_START}\d{{4}}([- .])(?:\d{{4}}\1){{3}}\d{{1,3}}{_END}", _card),
    (rf"{_START}\d{{4}}([- .])(?:\d{{4}}\1){{2}}\d{{4}}{_END}", _card),
    (rf"{_START}\d{{4}}([- .])\d{{6}}\1\d{{4,5}}{_END}", _card),
    (rf"{_START}(?<!\$ )\d{{9,}}", "[number removed]"),
]
_COMPILED = [(re.compile(pattern), label) for pattern, label in _RULES]


def scrub(text: str) -> str:
    """`text` with anything that looks like an identifier replaced."""
    for pattern, label in _COMPILED:
        text = pattern.sub(label, text)
    return text
