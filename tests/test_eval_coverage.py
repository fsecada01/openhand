"""The eval-suite coverage report (E1-T8, issue #18)."""

import json
import subprocess
import sys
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


@pytest.mark.parametrize("module", ["snap", "medicaid", "medicare", "eitc"])
def test_every_rule_module_reports_its_branches(report, module):
    assert f"| app/engine/{module}.py |" in _section(report, "Rule branches")


def test_untaken_branches_are_named_by_line(report):
    missed = _section(report, "Branches no household takes")
    assert "app/engine/" in missed
    assert "line " in missed


def test_it_says_what_the_numbers_do_not_show(report):
    assert "not a measure of accuracy on its own" in report


def test_fewer_households_means_fewer_branches(tmp_path, report):
    one = tmp_path / "one.json"
    one.write_text(json.dumps({"cases": CASES[:1]}), encoding="utf-8")
    small = _run(tmp_path / "small.md", "--cases", str(one))

    def taken(text: str) -> int:
        total = text.split("| **All** |", 1)[1].split("|")[0]
        return int(total.split("of")[0])

    assert 0 < taken(small) < taken(report)
