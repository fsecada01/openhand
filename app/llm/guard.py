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
_FIGURES = (
    re.compile(rf"\$\s?({_NUMBER})(?:\s?(k|thousand|million)\b)?", re.I),
    re.compile(rf"({_NUMBER})(?:\s?(k|thousand|million))?\s+dollars\b", re.I),
)
_SCALE = {"k": 1_000, "thousand": 1_000, "million": 1_000_000}

_SURELY = r"(?:\s+(?:do|will|definitely|also|now|absolutely|certainly))*"
_CLAIMS = tuple(
    re.compile(pattern)
    for pattern in (
        rf"\byou{_SURELY}\s+qualify\b",
        rf"\byou(?:\s+are|\s+will be|'re|'ll be){_SURELY}\s+"
        r"(?:eligible|qualified|approved)\b",
        rf"\byou(?:\s+have|'ve){_SURELY}\s+(?:qualified|been approved)\b",
        r"\byou(?:\s+will|'ll)\s+(?:get|receive)\s+(?:\w+\s+){0,3}?\$",
        r"(?<!not )(?<!no )\bguarantee",
    )
)
# "The office decides if you qualify" asserts nothing.
_CONDITIONAL = re.compile(
    r"\b(?:if|whether|whether or not|unless|you think)\s+$"
)


def _plain(text: str) -> str:
    return " ".join(text.replace("\u2019", "'").lower().split())


def _figures(text: str) -> set[float]:
    found = set()
    for pattern in _FIGURES:
        for number, scale in pattern.findall(text):
            value = float(number.replace(",", ""))
            found.add(round(value * _SCALE.get(scale.lower(), 1), 2))
    return found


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


def _allowed_figures(
    determinations: list[Determination], profile: HouseholdProfile
) -> set[float]:
    allowed = set()
    for text in _engine_text(determinations):
        allowed |= _figures(text)
    for value in profile.model_dump().values():
        if isinstance(value, int | float) and not isinstance(value, bool):
            allowed.add(round(float(value), 2))
    return allowed


def _claims_eligibility(line: str, engine: str) -> bool:
    for sentence in re.split(r"(?<=[.!?])\s+", _plain(line)):
        # The engine's own sentence, repeated, is not the model's claim.
        if sentence and sentence in engine:
            continue
        for claim in _CLAIMS:
            for match in claim.finditer(sentence):
                if not _CONDITIONAL.search(sentence[: match.start()]):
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
    allowed = _allowed_figures(determinations, profile)
    if any(_figures(line) - allowed for line in lines):
        found.add("dollar_figure")
    engine = " ".join(_plain(text) for text in _engine_text(determinations))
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
