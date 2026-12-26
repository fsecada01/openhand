"""The eval-suite coverage report (E1-T8, issue #18)."""

import ast
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CASES = json.loads(
    (ROOT / "tests" / "eval_households.json").read_text(encoding="utf-8")
)["cases"]


def _run(out: Path, *extra: str) -> str:
    # A fresh interpreter, so branches other tests ran don't count.
    subprocess.run(
        [sys.executable, "-m", "scripts.eval_coverage", "--out", out, *extra],
        cwd=ROOT,
        check=True,
    )
    return out.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def report(tmp_path_factory) -> str:
    return _run(tmp_path_factory.mktemp("cov") / "report.md")


def _section(report: str, title: str) -> str:
    return report.split(f"## {title}\n", 1)[1].split("\n## ", 1)[0]


def test_every_program_is_listed_with_its_households(report):
    programs = {p for case in CASES for p in case["expected"]}
    table = _section(report, "Results exercised")
    for program in programs:
        assert f"| {program} |" in table
    assert f"{len(CASES)} households" in report


def test_only_asserted_results_are_counted(report):
    wanted = Counter(p for case in CASES for p in case["expected"])
    counted: Counter = Counter()
    for line in _section(report, "Results exercised").splitlines():
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) == 3 and cells[2].isdigit():
            counted[cells[0]] += int(cells[2])
    assert counted == wanted


def test_every_rule_module_reports_its_branches(report):
    table = _section(report, "Rule branches")
    modules = sorted((ROOT / "app" / "engine").glob("*.py"))
    for path in modules:
        if path.name == "__init__.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(
            isinstance(node, ast.If | ast.For | ast.While)
            for node in ast.walk(tree)
        ):
            assert f"| app/engine/{path.name} |" in table


@pytest.mark.parametrize(
    "function", ["screen_adult", "screen_children", "screen_pregnant"]
)
def test_programs_sharing_a_file_are_reported_apart(report, function):
    row = f"| app/engine/medicaid.py | {function} |"
    assert row in _section(report, "Rule branches")


def test_untaken_branches_are_named_by_line_once(tmp_path):
    one = tmp_path / "one.json"
    one.write_text(json.dumps({"cases": CASES[:1]}), encoding="utf-8")
    text = _run(tmp_path / "one.md", "--cases", str(one))
    missed = _section(text, "Branches no household takes")
    assert "app/engine/" in missed
    assert "never reached" in missed
    for part in missed.split("\n### ")[1:]:
        lines = re.findall(r"^- line (\d+), never reached", part, re.M)
        assert len(lines) == len(set(lines))
        went = re.findall(r"^- line (\d+), never went", part, re.M)
        assert not set(lines) & set(went)


def test_it_admits_unchecked_runs_count_toward_branches(report):
    assert "including programs a household says nothing about" in report


def test_it_says_what_the_numbers_do_not_show(report):
    assert "not a measure of accuracy on its own" in report


def test_fewer_households_means_fewer_branches(tmp_path, report):
    one = tmp_path / "one.json"
    one.write_text(json.dumps({"cases": CASES[:1]}), encoding="utf-8")
    small = _run(tmp_path / "small.md", "--cases", str(one))

    def taken(text: str) -> int:
        total = text.split("| **All** | |", 1)[1].split("|")[0]
        return int(total.split("of")[0])

    assert 0 < taken(small) < taken(report)


def test_a_result_the_engine_gets_wrong_is_not_counted_as_checked(tmp_path):
    case = json.loads(json.dumps(CASES[0]))
    program = next(iter(case["expected"]))
    right = case["expected"][program]
    wrong = "likely_ineligible"
    if right == wrong:
        wrong = "likely_eligible"
    case["expected"][program] = wrong
    case["expected"]["no_such_program"] = "likely_eligible"
    cases = tmp_path / "wrong.json"
    cases.write_text(json.dumps({"cases": [case]}), encoding="utf-8")
    text = _run(tmp_path / "wrong.md", "--cases", str(cases))
    off = _section(text, "Results that disagree with the hand check")
    assert f"expected {wrong}, got {right}" in off
    assert "no_such_program: expected likely_eligible, got nothing" in off
    assert f"| {program} |" not in _section(text, "Results exercised")


def test_agreeing_households_have_no_disagreement_section(report):
    assert "disagree with the hand check" not in report


def test_a_wrapped_condition_is_shown_whole(tmp_path):
    none = tmp_path / "none.json"
    none.write_text(json.dumps({"cases": CASES[:1]}), encoding="utf-8")
    text = _run(tmp_path / "none.md", "--cases", str(none))
    missed = _section(text, "Branches no household takes")
    assert not re.search(
        r"`(if|elif|while|for) \($|`(if|elif) \(`", missed, re.M
    )
