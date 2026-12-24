"""Hand-verified household eval suite — the hard gate for engine
changes. If one of these fails, the engine (or its thresholds) changed
behavior and must be re-verified against published guidelines.
"""

import json
from datetime import date
from pathlib import Path

import pytest

from app.engine import evaluate
from app.schemas import HouseholdProfile

CASES = json.loads(
    (Path(__file__).parent / "eval_households.json").read_text()
)["cases"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_household(case):
    profile = HouseholdProfile(**case["profile"])
    as_of = date.fromisoformat(case["as_of"])
    results = {d.program: d for d in evaluate(profile, as_of=as_of)}

    for program, status in case["expected"].items():
        assert program in results, f"{program} missing from results"
        actual = results[program].status.value
        assert actual == status, (
            f"{program}: expected {status}, got {actual} "
            f"(reasons: {results[program].reasons})"
        )

    # `expected_caveats` maps a program to the exact "code:certainty"
    # list its determination must carry ([] means none).
    for program, wanted in case.get("expected_caveats", {}).items():
        assert program in results, f"{program}: no determination to check"
        actual = [f"{c.code}:{c.certainty}" for c in results[program].caveats]
        assert actual == wanted, f"{program} caveats: {actual} != {wanted}"

    for program in case.get("absent", []):
        assert program not in results, f"{program} should be absent"
