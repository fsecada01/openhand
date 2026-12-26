"""Check the AI-written summary against what the engine decided (D6).

Wrong prose that sounds sure gets believed, so a summary is thrown
away if it names a dollar figure the engine never gave, has a heading
for a program that wasn't screened, leaves a screened program out, or
states that the person qualifies. The result cards, which the engine
writes, are shown either way.

This does not prove the rest of the prose agrees with each result's
status.
"""

import collections
import logging
import re

from app.schemas import Determination, Explanation, HouseholdProfile

logger = logging.getLogger(__name__)

_rejections: collections.Counter[str] = collections.Counter()


class Rejected(RuntimeError):
    """The summary failed a check. The message holds rule names only."""


# A heading may also be one of these, instead of a program's name.
_LABELS = {
    "next steps",
    "your next steps",
    "what to do next",
    "other help",
    "more help",
    "mutual aid",
}

_NUMBER = r"\d[\d,]*(?:\.\d+)?"
_SCALED = rf"({_NUMBER})(?:\s?(k|thousand|million)\b)?"
# Money written with a sign, a word, a range or a period. Amounts
# spelled out in words are not seen.
_FIGURES = tuple(
    re.compile(pattern, re.I)
    for pattern in (
        rf"\$\s?{_SCALED}",
        rf"\busd\s?{_SCALED}",
        rf"{_SCALED}\s+(?:dollars|usd)\b",
        rf"{_SCALED}\s+(?:a|per|each|every)\s+(?:week|month|year)\b",
        rf"\$\s?{_NUMBER}\s*(?:to|and|-|\u2013)\s*{_SCALED}",
    )
)
# "You could get $X" states a benefit, so X must be an estimated
# benefit, not just any figure such as the person's income.
_BENEFIT = re.compile(
    rf"\b(?:could|can|may|might|will|would|'ll)\s+(?:get|receive)\s+"
    rf"(?:up to\s+|about\s+|around\s+)?\$\s?{_SCALED}",
    re.I,
)
_SCALE = {"k": 1_000, "thousand": 1_000, "million": 1_000_000}
# The profile's money fields; a count or an age is not a dollar figure.
_MONEY = re.compile(r"^(monthly_|annual_|liquid_assets$)")

_WHO = (
    r"(?:you(?: and (?:your )?(?:family|household|kids|children|child))?"
    r"|your (?:family|household|kids|children|child|kid))"
)
_SURELY = (
    r"(?:\s+(?:do|does|will|definitely|also|now|absolutely|certainly|"
    r"clearly|should|surely|already|easily|both|all))*"
)
_CLAIMS = tuple(
    re.compile(pattern)
    for pattern in (
        rf"\b{_WHO}{_SURELY}\s+qualif(?:y|ies)\b",
        rf"\b{_WHO}(?:{_SURELY}\s+(?:are|is|will be)|'re|'ll be){_SURELY}"
        r"\s+(?:eligible|qualified|approved)\b",
        rf"\b{_WHO}(?:{_SURELY}\s+(?:have|has)|'ve){_SURELY}\s+"
        r"(?:qualified|been approved)\b",
        r"\byou(?:\s+will|'ll)\s+(?:get|receive)\s+(?:\w+\s+){0,3}?\$",
        r"\bguarantee",
    )
)
# "The office decides if you qualify" asserts nothing.
_CONDITIONAL = re.compile(
    r"\b(?:if|whether|whether or not|unless|you think|when|once|after|"
    r"before|until|how much)\s+$"
)
_NEGATED = re.compile(r"(?:\b(?:not|no|never|cannot)|n't)\b(?:\s+\w+){0,3}\s*$")


def _plain(text: str) -> str:
    return " ".join(text.replace("\u2019", "'").lower().split())


def _sentences(text: str) -> list[str]:
    return [
        part.rstrip(".!?")
        for part in re.split(r"(?<=[.!?])\s+", _plain(text))
        if part
    ]


def _amount(number: str, scale: str) -> float:
    value = float(number.replace(",", ""))
    return round(value * _SCALE.get(scale.lower(), 1), 2)


def _figures(text: str) -> set[float]:
    return {
        _amount(*found)
        for pattern in _FIGURES
        for found in pattern.findall(text)
    }


def _engine_text(determinations: list[Determination]) -> list[str]:
    return [
        text
        for det in determinations
        for text in (
            *det.reasons,
            *(caveat.text for caveat in det.caveats),
            det.estimated_benefit or "",
        )
    ]


def _engine_figures(determinations: list[Determination]) -> set[float]:
    return set().union(*map(_figures, _engine_text(determinations)))


def _profile_figures(profile: HouseholdProfile) -> set[float]:
    return {
        round(float(value), 2)
        for name, value in profile.model_dump().items()
        if _MONEY.match(name) and isinstance(value, int | float)
    }


def _claims_eligibility(line: str, engine: set[str]) -> bool:
    for sentence in _sentences(line):
        # The engine's own sentence, repeated, is not the model's claim.
        if sentence in engine:
            continue
        for claim in _CLAIMS:
            for match in claim.finditer(sentence):
                before = sentence[: match.start()]
                if _CONDITIONAL.search(before) or _NEGATED.search(before):
                    continue
                return True
    return False


def _heading_problems(
    explanation: Explanation, determinations: list[Determination]
) -> set[str]:
    # "SNAP" will do for "SNAP (food assistance)", unless two programs
    # share the short name.
    short = collections.Counter(
        _plain(d.program_name.split(" (")[0]) for d in determinations
    )
    names = []
    for det in determinations:
        full = _plain(det.program_name)
        base = full.split(" (")[0]
        names.append({full, base} if short[base] == 1 else {full})

    headings = {_plain(s.heading).rstrip(":") for s in explanation.sections}
    found = set()
    if headings - _LABELS - set().union(*names):
        found.add("unknown_heading")
    if any(not options & headings for options in names):
        found.add("missing_program")
    return found


def problems(
    explanation: Explanation,
    determinations: list[Determination],
    profile: HouseholdProfile,
) -> list[str]:
    """Names of the rules `explanation` breaks; empty if it may show."""
    lines = [explanation.intro, explanation.closing]
    for section in explanation.sections:
        lines.extend([section.heading, *section.points])

    found = _heading_problems(explanation, determinations)
    allowed = _engine_figures(determinations) | _profile_figures(profile)
    benefits = set().union(
        *(_figures(d.estimated_benefit or "") for d in determinations)
    )
    if any(
        _figures(line) - allowed
        or {_amount(*m) for m in _BENEFIT.findall(line)} - benefits
        for line in lines
    ):
        found.add("dollar_figure")
    engine = {
        sentence
        for text in _engine_text(determinations)
        for sentence in _sentences(text)
    }
    if any(_claims_eligibility(line, engine) for line in lines):
        found.add("eligibility_claim")
    return sorted(found)


def rejection_count() -> int:
    """Summaries rejected since this process started."""
    return _rejections["total"]


def check(
    explanation: Explanation,
    determinations: list[Determination],
    profile: HouseholdProfile,
) -> Explanation:
    """`explanation` unchanged, or `Rejected`. Logs rule names only."""
    found = problems(explanation, determinations, profile)
    if not found:
        return explanation
    _rejections["total"] += 1
    logger.warning(
        "explanation rejected: rules=%s total=%d",
        ",".join(found),
        _rejections["total"],
    )
    raise Rejected(", ".join(found))
