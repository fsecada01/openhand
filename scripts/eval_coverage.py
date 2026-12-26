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
# Every engine module counts, imported or not, so a new one can't be left
# out by forgetting to list it.
ENGINE = ROOT / "app" / "engine"


def _run(
    cases: list[dict], measured: coverage.Coverage
) -> tuple[dict, list[str]]:
    """{program: {status: [household names]}} for the results that match
    the hand check, and a line for each that doesn't.
    """
    measured.start()
    try:
        # Imported here so the measurement is already running.
        from app.engine import evaluate
        from app.schemas import HouseholdProfile

        seen: dict = defaultdict(lambda: defaultdict(list))
        wrong = []
        for case in cases:
            results = evaluate(
                HouseholdProfile(**case["profile"]),
                as_of=date.fromisoformat(case["as_of"]),
            )
            actual = {det.program: det.status.value for det in results}
            # Only what someone wrote down was checked by hand.
            for program, expected in case["expected"].items():
                got = actual.get(program)
                if got == expected:
                    seen[program][got].append(case["name"])
                else:
                    wrong.append(
                        f"- {case['name']}, {program}: expected {expected}, "
                        f"got {got or 'nothing'}"
                    )
        return seen, wrong
    finally:
        measured.stop()


def _branches(measured: coverage.Coverage) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "coverage.json"
        measured.json_report(outfile=str(out))
        files = json.loads(out.read_text(encoding="utf-8"))["files"]
    return {Path(name).as_posix(): data for name, data in files.items()}


def _statement(source: list[str], start: int) -> str:
    """The line at `start`, joined with its wrapped condition."""
    text = source[start - 1].strip()
    if text.split(" ", 1)[0] not in ("if", "elif", "while", "for"):
        return text
    for line in source[start:]:
        if text.endswith(":"):
            break
        joint = "" if text.endswith("(") or line.strip()[:1] == ")" else " "
        text += joint + line.strip()
    return text


def _missed_lines(path: str, data: dict) -> list[str]:
    source = (ROOT / path).read_text(encoding="utf-8").splitlines()
    lines = []
    never_ran = set(data["missing_lines"])
    reported = set()
    for start, end in sorted(data["missing_branches"]):
        if start in never_ran:
            if start not in reported:
                reported.add(start)
                lines.append(
                    f"- line {start}, never reached: "
                    f"`{_statement(source, start)}`"
                )
            continue
        where = f"to line {end}" if end > 0 else "out of the function"
        lines.append(
            f"- line {start}, never went {where}: `{_statement(source, start)}`"
        )
    return lines


def report(cases: list[dict]) -> str:
    measured = coverage.Coverage(
        branch=True,
        data_file=None,
        config_file=False,
        source=[str(ENGINE)],
        omit=["*/__init__.py"],
    )
    seen, wrong = _run(cases, measured)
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
        "decision; choices made inside a single statement or expression "
        "are not counted, however many lines it spans.",
        "",
        "Results below count only the programs each household states an "
        "answer for, and only where the engine gives that answer. Branch "
        "figures count every run of the households, "
        "including programs a household says nothing about.",
    ]
    if wrong:
        out += ["", "## Results that disagree with the hand check", "", *wrong]
    out += [
        "",
        "## Results exercised",
        "",
        "| Program | Status | Households |",
        "|---|---|---|",
    ]
    for program in sorted(seen):
        for status, names in sorted(seen[program].items()):
            out.append(f"| {program} | {status} | {len(names)} |")

    out += ["", "## Rule branches", ""]
    out += ["| File | Function | Taken |", "|---|---|---|"]
    taken = total = 0
    for path, data in sorted(files.items()):
        taken += data["summary"]["covered_branches"]
        total += data["summary"]["num_branches"]
        # By function, because one file can hold several programs.
        for name, function in data["functions"].items():
            summary = function["summary"]
            if summary["num_branches"]:
                out.append(
                    f"| {path} | {name or '(top level)'} | "
                    f"{summary['covered_branches']} of "
                    f"{summary['num_branches']} |"
                )
    out.append(f"| **All** | | {taken} of {total} |")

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
