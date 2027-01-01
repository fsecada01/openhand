"""Classify a follow-up question into a fixed kind of help.

The follow-up box is free text, so it can hold a name, an address or
a diagnosis. Claude already reads that text (it is the same text the
intake reads); the web-search provider must not. So the question is
reduced to one value of the closed `Need` enum, and
`app.services.resource_search` builds the search from that value's
fixed wording and the state alone. No word the person typed can reach
the search provider, whatever the model returns.
"""

import logging
from enum import StrEnum

from pydantic import BaseModel, Field

from app import config
from app.llm.client import get_client
from app.llm.scrub import scrub
from app.logging_utils import log_api_call

logger = logging.getLogger(__name__)


class Need(StrEnum):
    food = "food"
    housing = "housing"
    utilities = "utilities"
    health_care = "health_care"
    child_care = "child_care"
    cash_assistance = "cash_assistance"
    employment = "employment"
    unemployment = "unemployment"
    education = "education"
    transportation = "transportation"
    legal_aid = "legal_aid"
    disability_services = "disability_services"
    veterans = "veterans"
    tax_help = "tax_help"


# The only wording a follow-up search can carry, besides the state.
NEED_LABELS: dict[Need, str] = {
    Need.food: "food assistance",
    Need.housing: "housing and rent assistance",
    Need.utilities: "help paying utility bills",
    Need.health_care: "health care and health coverage",
    Need.child_care: "child care assistance",
    Need.cash_assistance: "cash assistance",
    Need.employment: "job training and job placement",
    Need.unemployment: "unemployment benefits",
    Need.education: "education and adult learning",
    Need.transportation: "transportation assistance",
    Need.legal_aid: "free legal aid",
    Need.disability_services: "disability services",
    Need.veterans: "veterans services",
    Need.tax_help: "free tax filing help",
}

SYSTEM = """\
Classify a person's follow-up question by the one kind of help it asks
for. Pick the closest category. If it asks for no particular kind of
help, or none of the categories fits, return null.
"""


class NeedClassificationError(RuntimeError):
    """The model answered without a usable classification."""


class NeedClassification(BaseModel):
    need: Need | None = Field(
        default=None,
        description="The one kind of help the question asks for, or null.",
    )


def classify(question: str) -> Need | None:
    question = question.strip()
    if not question:
        return None
    client = get_client()
    with log_api_call(
        logger, "anthropic.need_category", model=config.ANTHROPIC_EXPLAIN_MODEL
    ):
        response = client.messages.parse(
            model=config.ANTHROPIC_EXPLAIN_MODEL,
            max_tokens=512,
            system=SYSTEM,
            messages=[{"role": "user", "content": scrub(question)}],
            output_format=NeedClassification,
        )
    parsed = response.parsed_output
    if parsed is None:
        # Truncated or invalid structured output: a broken call, not
        # "no need found", so say so instead of returning None.
        raise NeedClassificationError(
            f"no parsed output (stop_reason={response.stop_reason})"
        )
    return parsed.need
