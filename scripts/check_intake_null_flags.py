"""Manual live check: does the intake LLM leave unstated flags null?

SNAP's two-reading logic (PR #84) only works if the intake model
returns `None` for `has_elderly_or_disabled` and `is_self_employed`
when the person never mentions them, `True` when they say so, and
`False` when they explicitly say no. This script runs a small set of
synthetic stories through the real intake and supplemental passes and
prints a pass/fail table.

It makes REAL Anthropic API calls (3 per story run: the intake pass
plus the two supplemental passes, exactly as the screen router makes
them), so it is deliberately kept out of the pytest suite: tests must
never hit live APIs. Run it by hand:

    uv run python scripts/check_intake_null_flags.py [--runs N]

Needs ANTHROPIC_API_KEY in `.env` or the environment. Exits 1 if any
field comes back wrong or any API call fails, 2 if no usable key is set.
The stories are synthetic and contain no real names or identifiers.
"""

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Make `app` importable when run as `python scripts/...`.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

ELDERLY = "has_elderly_or_disabled"  # IntakeFacts (intake pass)
SELF_EMP = "is_self_employed"  # SupplementalFacts (supplemental pass)
SSDI = "receives_ssdi"  # IntakeFacts (intake pass); SSDI never sets ELDERLY


@dataclass(frozen=True)
class Story:
    id: str
    group: str  # A = never mentioned, B = stated yes, C = stated no
    text: str
    expected: dict[str, bool | None]


STORIES = [
    Story(
        "A1",
        "A",
        "I'm a single mom in Ohio with two kids, ages 4 and 7. I lost my "
        "job last month and rent is due in a week. Unemployment brings "
        "in about $1,100 a month and I don't know what else to try.",
        {ELDERLY: None, SELF_EMP: None},
    ),
    Story(
        "A2",
        "A",
        "There are four of us in Georgia. Together we bring home about "
        "$2,400 a month before taxes and the electric bill is two months "
        "behind. The kids are 5 and 8.",
        {ELDERLY: None, SELF_EMP: None},
    ),
    Story(
        "A3",
        "A",
        "My partner and I live in Phoenix, Arizona. Both our work hours "
        "got cut, so together we make about $1,800 a month. Rent is "
        "$1,100 and we are behind on it.",
        {ELDERLY: None, SELF_EMP: None},
    ),
    Story(
        "B1",
        "B",
        "My husband is 67 and I'm 58. We live in Texas, just the two of "
        "us, on about $2,000 a month between us. Groceries and "
        "prescriptions are eating us alive.",
        {ELDERLY: True, SELF_EMP: None},
    ),
    Story(
        "B2",
        "B",
        "I live alone in Oregon and I get SSDI, about $1,300 a month, "
        "which is all I have. The heating bill is more than I can pay.",
        # SSDI is extracted into `receives_ssdi`; the combined flag
        # stays null by design (app/schemas.py `snap_elderly_or_disabled`
        # adds the SSDI rule for SNAP), so a model that follows the
        # "extract ONLY stated facts" rule passes here.
        {ELDERLY: None, SELF_EMP: None, SSDI: True},
    ),
    Story(
        "B3",
        "B",
        "I run a small landscaping business in Tennessee. Me, my wife "
        "and our daughter live on about $3,000 a month, and winter is "
        "slow so we're behind on bills.",
        {ELDERLY: None, SELF_EMP: True},
    ),
    Story(
        "C1",
        "C",
        "I'm a dad in Michigan with two kids and my wife. Nobody in our "
        "household is over 60 or disabled. We bring in about $2,900 a "
        "month and still can't cover groceries.",
        {ELDERLY: False, SELF_EMP: None},
    ),
    Story(
        "C2",
        "C",
        "I'm in Florida with my son. I'm not self-employed, I work at a "
        "warehouse and make about $2,300 a month. Money is tight "
        "after a car repair.",
        {ELDERLY: None, SELF_EMP: False},
    ),
    Story(
        "C3",
        "C",
        "Three of us live in Colorado: me, my wife and our baby. I'm not "
        "self-employed, I work for an employer, and nobody here is "
        "elderly or disabled. We make about $3,100 a month and need "
        "help with rent.",
        {ELDERLY: False, SELF_EMP: False},
    ),
]


@dataclass
class Spy:
    """Wraps the real client to count API calls and failures.

    The supplemental pass swallows API errors and returns empty
    (all-null) facts, which would read as a false pass on the "never
    mentioned" stories. Counting errors here keeps that from hiding.
    """

    real: Any
    calls: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def messages(self):
        return self

    def parse(self, **kwargs):
        self.calls += 1
        try:
            return self.real.messages.parse(**kwargs)
        except Exception as exc:
            self.errors.append(type(exc).__name__)
            raise


def _label(value: bool | None | str) -> str:
    if isinstance(value, str):
        return value
    return "null" if value is None else str(value).lower()


def run_story(story: Story, spy_factory) -> tuple[dict, list[str], list[str]]:
    """Run intake + supplemental once.

    Returns (values, api_errors, missing_required), where `values`
    covers every key in `story.expected` (intake facts first, then
    supplemental) and `missing_required` is intake's own
    REQUIRED_FIELDS bookkeeping — a null flag only counts when the
    rest of the extraction landed (see the Spy docstring).
    """
    from app.llm import intake, supplemental

    spy = spy_factory()
    intake.get_client = lambda: spy
    supplemental.get_client = lambda: spy

    facts = intake.extract(story.text)
    extra = supplemental.extract_supplemental(story.text)
    values = {}
    for name in story.expected:
        source = facts if hasattr(facts, name) else extra
        values[name] = getattr(source, name)
    return values, spy.errors, list(facts.missing_required)


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--runs", type=int, default=2, help="runs per story")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be at least 1 (0 or fewer checks nothing)")

    import anthropic

    from app import config
    from app.llm import client as llm_client

    try:
        real = llm_client.get_client()
    except llm_client.LLMNotConfiguredError as exc:
        print(f"No LLM key available: {exc}")
        return 2

    print(f"model: {config.ANTHROPIC_MODEL}  runs/story: {args.runs}")
    rows = []
    api_failures = 0
    exit_code = 0
    stopped = False
    for story in STORIES:
        for run in range(1, args.runs + 1):
            try:
                values, errors, missing = run_story(story, lambda: Spy(real))
            except anthropic.AuthenticationError:
                print(
                    "The API key was rejected (401); stopping and printing "
                    "what was checked so far."
                )
                exit_code = 2
                stopped = True
                break
            except anthropic.APIError as exc:
                # 429/500/529, connection drops, a bad ANTHROPIC_MODEL,
                # etc.: record the run as an API error and keep going so
                # one failure neither hides the rows already collected
                # nor looks like a model-field failure (exit 1). Only API
                # errors are caught: a coding error (a renamed schema
                # field, say) should crash loudly, not read as an outage.
                api_failures += 1
                for name, expected in story.expected.items():
                    rows.append(
                        (
                            story,
                            run,
                            name,
                            expected,
                            "—",
                            [type(exc).__name__],
                            [],
                        )
                    )
                continue
            api_failures += len(errors)
            for name, expected in story.expected.items():
                rows.append(
                    (story, run, name, expected, values[name], errors, missing)
                )
        if stopped:
            break

    print()
    header = f"{'story':<6}{'grp':<4}{'run':<4}{'field':<26}"
    print(header + f"{'expected':<10}{'got':<8}result")
    failed = 0
    for story, run, name, expected, got, errors, missing in rows:
        # A null flag only counts when the rest of the extraction
        # landed: if intake came back with required fields missing, the
        # story was not actually understood (Spy docstring).
        ok = got is expected and not errors and not missing
        failed += not ok
        note = ""
        if errors:
            note += " (API error: " + ",".join(errors) + ")"
        if missing:
            note += " (intake incomplete: missing " + ",".join(missing) + ")"
        print(
            f"{story.id:<6}{story.group:<4}{run:<4}{name:<26}"
            f"{_label(expected):<10}{_label(got):<8}"
            f"{'PASS' if ok else 'FAIL'}{note}"
        )

    print(
        f"\n{len(rows) - failed}/{len(rows)} field checks passed, "
        f"{api_failures} API errors"
    )
    if exit_code:
        return exit_code
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
