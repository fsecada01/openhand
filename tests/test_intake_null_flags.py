"""Shape tests for the tri-state intake flags (issue #86).

`has_elderly_or_disabled` and `is_self_employed` mean "not stated" when
None and "stated no" when False (PR #84). These tests pin that a None
from the model stays None, and a False stays False, all the way into
the engine profile, and that the schemas and prompts still tell the
model to leave unstated facts null.

The LLM boundary is mocked, as always. What the real model returns is
checked by hand with scripts/check_intake_null_flags.py, which makes
live calls and is deliberately not part of this suite.
"""

from types import SimpleNamespace
from typing import Any

import pytest

from app.llm import intake, supplemental
from app.schemas import (
    IntakeFacts,
    SupplementalFacts,
    SupplementalSelfEmploymentFacts,
)

BASE = {"state": "OH", "household_size": 3, "monthly_gross_income": 2000}


def _client_returning(by_schema):
    """Fake client whose `messages.parse` answers per output schema."""

    def parse(**kwargs: Any):
        return SimpleNamespace(parsed_output=by_schema[kwargs["output_format"]])

    return SimpleNamespace(messages=SimpleNamespace(parse=parse))


def _profile(monkeypatch, elderly, self_employed):
    """Run both mocked passes the way the router does -> profile."""
    facts = IntakeFacts(**BASE, has_elderly_or_disabled=elderly)
    se = SupplementalSelfEmploymentFacts(is_self_employed=self_employed)
    monkeypatch.setattr(
        intake, "get_client", lambda: _client_returning({IntakeFacts: facts})
    )
    monkeypatch.setattr(
        supplemental,
        "get_client",
        lambda: _client_returning(
            {
                supplemental.SupplementalHousingFacts: (
                    supplemental.SupplementalHousingFacts()
                ),
                SupplementalSelfEmploymentFacts: se,
            }
        ),
    )
    extraction = intake.extract("story")
    extra = supplemental.extract_supplemental("story")
    return extraction.to_profile(extra)


@pytest.mark.parametrize("value", [None, True, False])
def test_elderly_flag_survives_extract_and_to_profile(monkeypatch, value):
    profile = _profile(monkeypatch, value, None)
    assert profile.has_elderly_or_disabled is value


@pytest.mark.parametrize("value", [None, True, False])
def test_self_employed_flag_survives_supplemental_and_to_profile(
    monkeypatch, value
):
    profile = _profile(monkeypatch, None, value)
    assert profile.is_self_employed is value


def test_unstated_flags_stay_none_together(monkeypatch):
    profile = _profile(monkeypatch, None, None)
    assert profile.has_elderly_or_disabled is None
    assert profile.is_self_employed is None


def test_stated_no_flags_stay_false_together(monkeypatch):
    profile = _profile(monkeypatch, False, False)
    assert profile.has_elderly_or_disabled is False
    assert profile.is_self_employed is False


def test_to_profile_without_supplemental_leaves_self_employed_none():
    extraction = intake.IntakeExtraction(**BASE)
    assert extraction.to_profile().is_self_employed is None
    assert extraction.to_profile().has_elderly_or_disabled is None


def test_supplemental_failure_degrades_to_unstated(monkeypatch):
    """An API error must read as "not stated", never as a stated no."""

    def boom(**_kwargs: Any):
        raise RuntimeError("overloaded")

    client = SimpleNamespace(messages=SimpleNamespace(parse=boom))
    monkeypatch.setattr(supplemental, "get_client", lambda: client)
    assert supplemental.extract_supplemental("story").is_self_employed is None


@pytest.mark.parametrize(
    ("model", "field"),
    [
        (IntakeFacts, "has_elderly_or_disabled"),
        (SupplementalFacts, "is_self_employed"),
        (SupplementalSelfEmploymentFacts, "is_self_employed"),
    ],
)
def test_flag_schema_is_optional_bool_defaulting_to_none(model, field):
    info = model.model_fields[field]
    assert info.annotation == (bool | None)
    assert info.default is None
    # The generated JSON schema (what the model sees) must allow null.
    types = [
        option.get("type")
        for option in model.model_json_schema()["properties"][field]["anyOf"]
    ]
    assert "null" in types
    # A model that omits the field entirely gets None, not False.
    assert getattr(model(), field) is None


def test_intake_prompt_forbids_guessing_unstated_facts():
    assert "Extract ONLY facts the person actually stated" in intake.SYSTEM
    assert "Never guess" in intake.SYSTEM


def test_supplemental_prompt_says_leave_unmentioned_fields_null():
    assert "Leave a field null if" in supplemental.SYSTEM
    assert "wasn't mentioned" in supplemental.SYSTEM
