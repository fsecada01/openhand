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

    for program in case.get("absent", []):
        assert program not in results, f"{program} should be absent"

    # E0-T3: SNAP says so about the work-requirement time limit on a
    # separate caveat, and the status above must not move to carry it.
    if "snap_caveat" in case:
        snap = results["snap"]
        assert "caveat" in snap.model_fields, "no caveat on SNAP"
        expected = case["snap_caveat"]
        assert (snap.caveat is not None) is expected, (
            f"snap caveat: expected {'one' if expected else 'none'}, "
            f"got {snap.caveat}"
        )
