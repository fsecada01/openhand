"""Report what the eval households exercise (E1-T8).

Runs only the hand-verified households through the engine and records,
with coverage.py, which rule branches they take. Writes Markdown.

    uv run python -m scripts.eval_coverage --out eval-coverage.md
"""

import argparse
import json
import sys
import tempfile
import tokenize
from collections import defaultdict
from datetime import date
from pathlib import Path

import coverage

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "tests" / "eval_households.json"
# Every engine module counts, imported or not, so a new one can't be left
# out by forgetting to list it.
ENGINE = ROOT / "app" / "engine"


def _problems(case: dict, results: dict) -> dict[str, list[str]]:
    """{program: what differs from the hand check}, asserting what
    tests/test_eval_households.py asserts.
    """
    found: dict = defaultdict(list)
    for program, expected in case["expected"].items():
        det = results.get(program)
        got = det.status.value if det else "nothing"
        if got != expected:
            found[program].append(f": expected {expected}, got {got}")
    for program, wanted in case.get("expected_caveats", {}).items():
        det = results.get(program)
        caveats = det.caveats if det else []
        got = [f"{c.code}:{c.certainty}" for c in caveats]
        if det is None or got != wanted:
            found[program].append(f" caveats: expected {wanted}, got {got}")
    for program in case.get("absent", []):
        if program in results:
            found[program].append(": should be absent")
    return found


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
            results = {det.program: det for det in results}
            problems = _problems(case, results)
            wrong.extend(
                f"- {case['name']}, {program}{problem}"
                for program, found in problems.items()
                for problem in found
            )
            # Only what someone wrote down was checked by hand.
            for program, expected in case["expected"].items():
                if program not in problems:
                    seen[program][expected].append(case["name"])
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
    """The line at `start`, joined with its wrapped condition up to the
    colon that opens the block, without comments.
    """
    first = source[start - 1].strip()
    if first.split(" ", 1)[0] not in ("if", "elif", "while", "for"):
        return first
    rest = [first, *source[start:]]
    feed = iter(f"{line}\n" for line in rest)
    comments: dict[int, int] = {}
    depth = 0
    for token in tokenize.generate_tokens(feed.__next__):
        row, column = token.start
        if token.type == tokenize.COMMENT:
            comments[row] = column
        elif token.type == tokenize.OP:
            if token.string in ("(", "[", "{"):
                depth += 1
            elif token.string in (")", "]", "}"):
                depth -= 1
            elif token.string == ":" and depth == 0:
                break
    lines = rest[:row]
    lines[-1] = lines[-1][: column + 1]
    text = ""
    for number, line in enumerate(lines, 1):
        line = line[: comments.get(number)].strip()
        tight = not text or text.endswith("(") or line.startswith(")")
        text += line if tight else f" {line}"
    return text


def _is_rule(path: str, function: str) -> bool:
    """False for code that runs when the rules load, which no household
    can steer: module level, and the checks on the threshold tables.
    """
    if not function:
        return False
    return not path.endswith("thresholds.py") or not (
        function.startswith("_check_") or function.endswith("__post_init__")
    )


def _missed_lines(path: str, data: dict) -> list[str]:
    source = (ROOT / path).read_text(encoding="utf-8").splitlines()
    lines = []
    never_ran: set[int] = set()
    missing: list = []
    for name, function in data["functions"].items():
        if _is_rule(path, name):
            never_ran.update(function["missing_lines"])
            missing.extend(function["missing_branches"])
    reported = set()
    for start, end in sorted(missing):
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
        "This says which parts of the rules these households run. It is "
        "not a measure of accuracy on its own: a branch can run without "
        "every value near its limit being tested, and only the statuses "
        "and caveats are asserted. A branch here is an `if` or loop "
        "decision; choices made inside a single statement or expression "
        "are not counted, however many lines it spans.",
        "",
        "Results below count only the programs each household states an "
        "answer for, and only where the engine gives that answer. Branch "
        "figures count every run of the households, "
        "including programs a household says nothing about: these are "
        "branches the households run, not branches whose outcome was "
        "checked. Checks that run when the rules load are left out.",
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
        # By function, because one file can hold several programs.
        for name, function in data["functions"].items():
            summary = function["summary"]
            if _is_rule(path, name) and summary["num_branches"]:
                taken += summary["covered_branches"]
                total += summary["num_branches"]
                out.append(
                    f"| {path} | {name} | "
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
