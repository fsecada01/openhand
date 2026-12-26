"""Report what the eval households exercise (E1-T8).

Runs only the hand-verified households through the engine and records,
with coverage.py, which rule branches they take. Writes Markdown.

    uv run python -m scripts.eval_coverage --out eval-coverage.md
"""

import argparse
import json
import sys
import tempfile
from collections import defaultdict
from datetime import date
from pathlib import Path

import coverage

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "tests" / "eval_households.json"
# Tables of figures and result bookkeeping hold no program rules.
RULE_FILES = ["snap.py", "medicaid.py", "medicare.py", "eitc.py", "runner.py"]


def _run(cases: list[dict], measured: coverage.Coverage) -> dict:
    """{program: {status: [household names]}}, measuring as it goes."""
    measured.start()
    try:
        # Imported here so the measurement is already running.
        from app.engine import evaluate
        from app.schemas import HouseholdProfile

        seen: dict = defaultdict(lambda: defaultdict(list))
        for case in cases:
            results = evaluate(
                HouseholdProfile(**case["profile"]),
                as_of=date.fromisoformat(case["as_of"]),
            )
            for det in results:
                seen[det.program][det.status.value].append(case["name"])
        return seen
    finally:
        measured.stop()


def _branches(measured: coverage.Coverage) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "coverage.json"
        measured.json_report(outfile=str(out))
        files = json.loads(out.read_text(encoding="utf-8"))["files"]
    return {Path(name).as_posix(): data for name, data in files.items()}


def _missed_lines(path: str, data: dict) -> list[str]:
    source = (ROOT / path).read_text(encoding="utf-8").splitlines()
    lines = []
    for start, end in sorted(data["missing_branches"]):
        where = f"to line {end}" if end > 0 else "out of the function"
        lines.append(
            f"- line {start}, never went {where}: `{source[start - 1].strip()}`"
        )
    return lines


def report(cases: list[dict]) -> str:
    measured = coverage.Coverage(
        branch=True,
        data_file=None,
        config_file=False,
        include=[str(ROOT / "app" / "engine" / name) for name in RULE_FILES],
    )
    seen = _run(cases, measured)
    files = _branches(measured)

    out = [
        "# What the eval households exercise",
        "",
        f"{len(cases)} households, each with results checked by hand "
        "against published rules.",
        "",
        "This says which parts of the rules have a checked example. It is "
        "not a measure of accuracy on its own: a branch can run without "
        "every value near its limit being tested, and only the statuses "
        "and caveats are asserted. A branch here is an `if` or loop "
        "decision; choices made inside one line are not counted.",
        "",
        "## Results exercised",
        "",
        "| Program | Status | Households |",
        "|---|---|---|",
    ]
    for program in sorted(seen):
        for status, names in sorted(seen[program].items()):
            out.append(f"| {program} | {status} | {len(names)} |")

    out += ["", "## Rule branches", "", "| File | Taken |", "|---|---|"]
    taken = total = 0
    for path, data in sorted(files.items()):
        summary = data["summary"]
        taken += summary["covered_branches"]
        total += summary["num_branches"]
        out.append(
            f"| {path} | {summary['covered_branches']} of "
            f"{summary['num_branches']} |"
        )
    out.append(f"| **All** | {taken} of {total} |")

    out += ["", "## Branches no household takes"]
    for path, data in sorted(files.items()):
        missed = _missed_lines(path, data)
        if missed:
            out += ["", f"### {path}", "", *missed]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=CASES)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    cases = json.loads(args.cases.read_text(encoding="utf-8"))["cases"]
    text = report(cases)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
