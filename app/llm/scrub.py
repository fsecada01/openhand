"""Remove obvious identifiers from typed text before it goes to Claude.

Best-effort only. It catches SSN-shaped numbers, email addresses, US
phone numbers, card numbers and runs of nine or more digits. It does
not catch names, street addresses, dates of birth, phone numbers
written without an area code, or anything spelled out in words, so it
is a backstop and never a promise to the person typing.

A false match would change the facts the screener reads, so dollar
amounts, years, ZIP codes and lists of amounts are left alone. Grouped
digits count as a card only if they start like a card and pass the card
checksum. A number with a space between groups that ends in 00 or 50 is
read as amounts; other lists of amounts shaped like a phone or Social
Security number can still be removed.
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
    """Excludes "900 950 1100" and "800-950 1200": a space between some
    of the groups, and a last one that ends in 00 or 50."""
    last = rf"\d\d(?:00|50){_END}"
    return (
        rf"(?!\d{{{first}}}{_SPACE}+\d{{{middle}}}{_DASH}{last})"
        rf"(?!\d{{{first}}}{_DASH}\d{{{middle}}}{_SPACE}+{last})"
    )


# How the groups of a card number are laid out, and how cards begin.
_CARD_GROUPS = {
    (4, 4, 4, 4),
    (4, 4, 4, 4, 1),
    (4, 4, 4, 4, 2),
    (4, 4, 4, 4, 3),
    (4, 6, 4),
    (4, 6, 5),
}
_CARD_PREFIX = re.compile(
    r"4|5[1-5]|222[1-9]|22[3-9]|2[3-6]|27[01]|2720|3[47]|30[0-5]|3[689]"
    r"|35(?:2[89]|[3-8])|6011|65|64[4-9]|62"
)
# Digit groups joined the ways people join them.
_GROUP_GAP = rf"(?:{_DASH}|\.)"
_GROUPED = re.compile(rf"\d+(?:{_GROUP_GAP}\d+)*")


def _is_card(digits: str) -> bool:
    """A card's first digits and the card checksum (Luhn)."""
    values = [int(c) for c in digits]
    total = sum(values[-1::-2]) + sum(
        sum(divmod(2 * d, 10)) for d in values[-2::-2]
    )
    return bool(_CARD_PREFIX.match(digits)) and total % 10 == 0


def _separator(gap: str) -> str:
    """Spaces, dots or dashes: one card number sticks to one of them."""
    mark = gap.strip(" \t\u00a0\u2007\u202f")
    return mark if mark in ("", ".") else "-"


def _cards(match: re.Match[str]) -> str:
    """`match` with every card number inside it replaced.

    Every group is tried as a card's first, so a year or a room number
    typed just before one can't hide it.
    """
    run = match[0]
    groups = list(re.finditer(r"\d+", run))
    skip = 1 if match.string[: match.start()].endswith("$") else 0
    spans: list[list[int]] = []
    for first in range(skip, len(groups)):
        for last in range(first + 2, min(first + 5, len(groups))):
            window = groups[first : last + 1]
            marks = {
                _separator(run[a.end() : b.start()])
                for a, b in zip(window, window[1:], strict=False)
            }
            if (
                len(marks) == 1
                and tuple(len(g[0]) for g in window) in _CARD_GROUPS
                and _is_card("".join(g[0] for g in window))
            ):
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
        r"[\w.+%'\u2019-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63})+",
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
    (_GROUPED.pattern, _cards),
    (rf"{_START}(?<!\$ )\d{{9,}}", "[number removed]"),
]
_COMPILED = [(re.compile(pattern), label) for pattern, label in _RULES]


def scrub(text: str) -> str:
    """`text` with anything that looks like an identifier replaced."""
    for pattern, label in _COMPILED:
        text = pattern.sub(label, text)
    return text
