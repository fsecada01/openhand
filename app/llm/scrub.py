"""Remove obvious identifiers from typed text before it goes to Claude.

Best-effort only. It catches SSN-shaped numbers, email addresses, US
phone numbers, card numbers and runs of nine or more digits. It does
not catch names, street addresses, dates of birth, phone numbers
written without an area code, or anything spelled out in words, so it
is a backstop and never a promise to the person typing.

A false match would change the facts the screener reads, so dollar
amounts, years and ZIP codes are left alone.
"""

import re

_SEP = r"[-. \u2013\u2014]"
# Not part of a longer number, and not a dollar amount.
_START = r"(?<![\d$])"
_END = r"(?!\d)"

_RULES = [
    # Lengths are bounded so a long message can't slow the match down.
    (
        r"[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63})+",
        "[email removed]",
    ),
    (rf"{_START}\d{{3}}{_SEP}\d{{2}}{_SEP}\d{{4}}{_END}", "[number removed]"),
    (
        rf"{_START}(?:\+?1{_SEP}?)?(?:\(\d{{3}}\)\s?|\d{{3}}{_SEP})"
        rf"\d{{3}}{_SEP}\d{{4}}{_END}",
        "[phone removed]",
    ),
    # Card numbers in groups. A run of years is not one.
    (
        rf"{_START}(?!(?:(?:19|20)\d\d[- ]){{3}})"
        rf"\d{{4}}(?:[- ]\d{{4}}){{2}}[- ]\d{{1,4}}{_END}",
        "[number removed]",
    ),
    (rf"{_START}\d{{4}}[- ]\d{{6}}[- ]\d{{5}}{_END}", "[number removed]"),
    (rf"{_START}(?<!\$ )\d{{9,}}", "[number removed]"),
]
_COMPILED = [(re.compile(pattern), label) for pattern, label in _RULES]


def scrub(text: str) -> str:
    """`text` with anything that looks like an identifier replaced."""
    for pattern, label in _COMPILED:
        text = pattern.sub(label, text)
    return text
