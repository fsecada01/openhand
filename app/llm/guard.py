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
_PERIOD = (
    r"(?:\s+(?:a|per|each|every)\s+(?:week|month|year)"
    r"|\s*/\s*(?:week|month|mo|year|yr)"
    r"|\s+(?:weekly|monthly|yearly|annually))\b"
)
# The far end of a range has to look like money, or "$900 and 2 kids"
# would name a figure.
_RANGE_END = (
    r"(?!20[23]\d\b)(?!\d[\d,]*(?:\.\d+)?\s?(?:%|percent\b|hours?\b))"
    r"(\d[\d,]{2,}(?:\.\d+)?|\d[\d,]*(?:\.\d+)?(?=\s?(?:k|thousand|million)\b))"
    r"(?:\s?(k|thousand|million)\b)?"
)
_FIGURES = tuple(
    re.compile(pattern, re.I)
    for pattern in (
        rf"\$\s?{_SCALED}",
        rf"\busd\s?{_SCALED}",
        rf"{_SCALED}\s+(?:dollars|usd)\b",
        rf"{_SCALED}{_PERIOD}",
        rf"\$\s?{_NUMBER}\s*(?:to|and|-|\u2013)\s*{_RANGE_END}",
    )
)
# "You could get $X" states a benefit, so X must be an estimated
# benefit, not just any figure such as the person's income.
_YOU = r"(?:you|your\s+(?:family|household))"
_HEDGE = (
    r"(?:(?:up to|about|around|as much as|nearly|roughly|at least|"
    r"a maximum of)\s+)?(?:an?\s+)?(?:(?:extra|additional)\s+)?"
)
_BENEFITS = tuple(
    re.compile(pattern)
    for pattern in (
        r"(?:\b(?:could|can|may|might|will|would|'ll)\s+"
        rf"(?:(?:get|receive)|(?:give|pay|send)\s+{_YOU}"
        rf"|(?:offer|provide)(?:\s+{_YOU})?)\s+"
        rf"|\b(?:gives|pays|sends)\s+{_YOU}\s+"
        r"|\b(?:benefit|credit|help|aid|assistance)\s+(?:of|worth)\s+"
        r"|\b(?:could|can|may|might|will|would)\s+be\s+worth\s+"
        r"|\b(?:benefit|credit|help|aid|assistance)\s+"
        r"(?:could|can|may|might|will|would)\s+be\s+(?:worth\s+)?"
        r"|\byour\s+(?:\w+\s+)?(?:benefit|credit)\s+is\s+)"
        rf"{_HEDGE}\$\s?{_SCALED}",
        rf"\$\s?{_SCALED}\s+(?:in|of)\s+(?:(?:food|cash|monthly|extra)\s+)?"
        r"(?:benefits|help|aid|assistance)\b",
    )
)
# The amount an `estimated_benefit` leads with (what follows may be a
# maximum), and the two amounts a result with two readings gives.
_LEAD = re.compile(r"^(?:about|up to) \$[\d,]+")
_READING = re.compile(r"(?:credit is|it is) (about \$[\d,]+)")
_SCALE = {"k": 1_000, "thousand": 1_000, "million": 1_000_000}
# The profile's money fields; a count or an age is not a dollar figure.
_MONEY = re.compile(r"^(monthly_|annual_|liquid_assets$)")

_RELATIVE = (
    r"(?:family|household|kids?|child(?:ren)?|son|daughter|baby|spouse|"
    r"partner|husband|wife|mother|father|mom|dad|parents?|grandchild(?:ren)?)"
)
_WHO = rf"(?:you(?: and (?:your )?{_RELATIVE})?|your {_RELATIVE})"
_SURELY = (
    r"(?:\s+(?:do|does|will|definitely|also|now|absolutely|certainly|"
    r"clearly|should|surely|already|easily|both|all|automatically|fully|"
    r"totally|completely))*"
)
# "You qualify", and the same said with "should" or "would".
_CLAIMS = tuple(
    re.compile(pattern)
    for pattern in (
        rf"\b{_WHO}(?:'d|'ll|(?:'re|\s+are|\s+is)\s+going\s+to)?{_SURELY}"
        r"(?:\s+would)?\s+qualif(?:y|ies)\b",
        rf"\b{_WHO}(?:{_SURELY}\s+(?:are|is|will be|should be|would be)"
        rf"|'re|'ll be|'d be){_SURELY}\s+(?:eligible|qualified|approved)\b",
        rf"\b{_WHO}(?:{_SURELY}\s+(?:have|has)|'ve){_SURELY}\s+"
        r"(?:qualified|been approved)\b",
    )
)
_PAYMENT = re.compile(
    r"\byou(?:\s+will|'ll)\s+(?:get|receive)\s+(?:\w+\s+){0,3}?\$"
)
_GUARANTEE = re.compile(r"\bguarantee")
# "You are eligible if your income is under the limit" sets a condition.
_IF_AFTER = re.compile(r"(?:\s+for(?:\s+\w+){1,4}?|\s+for)?(?:\s+only)?\s+if\b")
# "If approved, you will get ..." promises nothing yet.
_ON_APPROVAL = re.compile(
    r"\b(?:if|once|when|after)\b.*\b(?:approv\w*|qualif\w*|eligible|"
    r"accept\w*)\b"
)
# A promise is denied by anything earlier in its clause: "not a
# decision or a guarantee". A spaced dash, "so", "because" and "but"
# start another clause.
_DENIED = re.compile(
    r"(?:\bnot\b(?!\s+(?:only|just|merely))|n't\b|\bnever\b|\bcannot\b|"
    r"\bno\b(?!\s+(?:doubt|question|worr))|\bnone\b|\bnobody\b|"
    r"\bnothing\b)"
    r"(?:(?!\s[-\u2013]\s|\bso\b|\bbecause\b|\bbut\b)[^,;:\u2014])*$"
)
# "The office decides if you qualify" asserts nothing, and neither does
# "see if you or your children qualify".
_CONDITIONAL = re.compile(
    r"\b(?:if(?:\s+it\s+(?:turns out|appears|seems)(?:\s+that)?)?|whether|"
    r"whether or not|unless|you think|when|once|after|before|until|"
    r"decides? that|"
    # "How much food help you qualify for."
    r"(?:how much|what|which)(?:(?:\s+(?!you\b)\w+){0,2}?\s+"
    r"(?:programs?|benefits?|help|money|aid|assistance|credit|coverage|"
    r"support))?)\s+"
    r"(?:(?:you|your\s+\w+)\s+(?:and|or)\s+)?$"
)
_RELATIVE_CLAUSE = re.compile(
    r"\b(?:the|any|other|all)\s+(?:help|programs?|benefits?|aid|support)\s+"
    r"(?:that\s+)?(?:you may or may not know\s+)?$"
)
# What may stand between a negation and the claim it denies, as in "we
# can't be sure you qualify". Any other word means the negation is
# about something else: "you don't pay rent so you qualify".
_BRIDGE = (
    r"(?:think|mean|means|say|saying|guarantee|guaranteed|promise|confirm|"
    r"decide|determine|tell|know|show|prove|assume|be|sure|certain|clear|"
    r"yet|to|can|that|you|necessarily|look|seem|appear|like|as|if)"
)
# A negation that denies what follows. "No doubt you qualify" and "not
# only do you qualify" deny nothing.
_NEGATED = re.compile(
    rf"(?:(?:\bnot\b|n't\b|\bnever\b|\bcannot\b|\bno one\b|\bnobody\b|"
    rf"\bnothing\b|\bunlikely\b)(?:\s+(?:{_BRIDGE}|it|is|will)){{0,4}}"
    r"|\bno)\s*$"
    # "Not a final decision that you qualify."
    r"|(?:n't|\bnot)\s+(?:a|an)\s+(?:\w+\s+){0,4}that\s*$"
    # "We can't say for sure that you qualify."
    r"|(?:n't|\bnot|\bcannot)\s+(?:say|know|tell|promise)\b[^,;:]*\bthat\s*$"
)
# "Do you qualify?" asks.
_ASKING = re.compile(r"\b(?:do|does|will|would|can|could|might)\s+$")


def _plain(text: str) -> str:
    return " ".join(text.replace("\u2019", "'").lower().split())


def _split(text: str) -> list[str]:
    """Sentences, each keeping its final mark."""
    return [p for p in re.split(r"(?<=[.!?])\s+", _plain(text)) if p]


def _sentences(text: str) -> list[str]:
    return [part.rstrip(".!?") for part in _split(text)]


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


def _stated_benefits(line: str) -> set[float]:
    """Figures `line` says someone could be paid."""
    return {
        _amount(*found)
        for pattern in _BENEFITS
        for found in pattern.findall(_plain(line))
    }


def _estimates(determinations: list[Determination]) -> set[float]:
    """The benefit amounts the engine estimated for this person,
    including the second one a result with two readings gives.
    """
    texts = []
    for det in determinations:
        if det.estimated_benefit:
            texts.extend(_LEAD.findall(det.estimated_benefit))
            for reason in det.reasons:
                texts.extend(_READING.findall(reason))
    return set().union(*map(_figures, texts))


def _is_claim(part: str, match: re.Match) -> bool:
    """False if the words around `match` in `part` take the claim back."""
    before = part[: match.start()]
    if match.re is _GUARANTEE:
        return not _DENIED.search(before)
    if _CONDITIONAL.search(before) or _NEGATED.search(before):
        return False
    if _RELATIVE_CLAUSE.search(before):
        return False
    if part.endswith("?") and _ASKING.search(before):
        return False
    after = part[match.end() :]
    if match.re is _PAYMENT:
        return not (_ON_APPROVAL.search(before) or _ON_APPROVAL.search(after))
    return not _IF_AFTER.match(after)


def _claims_eligibility(line: str, engine: set[str]) -> bool:
    for part in _split(line):
        # The engine's own sentence, repeated, is not the model's claim.
        if part.rstrip(".!?") in engine:
            continue
        for claim in (*_CLAIMS, _PAYMENT, _GUARANTEE):
            if any(_is_claim(part, m) for m in claim.finditer(part)):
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
        options = {full, base} if short[base] == 1 else {full}
        # "EITC" for "Earned Income Tax Credit (EITC)".
        acronym = re.search(r"\(([A-Z]{3,})\)", det.program_name)
        if acronym:
            options.add(acronym[1].lower())
        names.append(options)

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
    if any(
        _figures(line) - allowed
        or _stated_benefits(line) - _estimates(determinations)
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
