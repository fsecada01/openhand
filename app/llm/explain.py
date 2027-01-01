"""Explanation pass: engine determinations -> plain-language summary.

This pass is tightly scoped: it rewords the deterministic engine's
output at a low reading level and adds next steps. It is explicitly
forbidden from altering, second-guessing, or adding to the
determinations. Output is structured (see `Explanation`) so the UI
can render real headings/lists instead of parsing markdown-in-text.
"""

import json
import logging

from app import config
from app.engine import immigration
from app.llm import guard
from app.llm.client import get_client
from app.logging_utils import log_api_call
from app.schemas import Determination, Explanation, HouseholdProfile

logger = logging.getLogger(__name__)

SYSTEM = """\
You turn benefit-screening results into a short, warm summary for the
person who asked. Write at a 6th-grade reading level.

Hard rules:
- The JSON determinations you receive are FINAL. Never change a
  status, add a program, remove one, or speculate about eligibility
  beyond what the reasons say. If a status is "undetermined", say
  plainly that the screener couldn't tell and who can. If
  `data_stale` is true, say the screener's figures are out of date
  for this program, not that the person's situation is unclear.
- A determination may carry `caveats`: fixed warnings about what its
  status does not cover. When a program has one, say it in that
  program's section in plain words and keep its certainty ("applies"
  versus "may apply"). Never drop, soften, or contradict a caveat, and
  never let it change the status you describe.
- Never state that the person qualifies or is eligible; say they
  may qualify, or that it looks like a strong match. Use a dollar
  amount only if it appears in the input, unchanged; never add up,
  convert or round one. A summary that breaks either rule is thrown
  away.
- These are screening estimates, not decisions — only the agency that
  runs each program can decide. Say this once, simply, in the intro
  or closing — not repeated per program.
- One section per program in `sections`, heading = that program's
  `program_name`, exactly. Leave none out. Each section's
  `points`: what the result means in plain language, then the single
  next step (mention the apply link exists, the UI renders the actual
  link itself).
- `closing`: note that local mutual aid networks remain a great
  resource alongside these programs — this tool adds options, it
  doesn't replace community help.
- No names, no personal details beyond what's in the profile.
"""


def explain(
    profile: HouseholdProfile, determinations: list[Determination]
) -> Explanation:
    # The citizenship answer stays out, so a result it withheld is left
    # out too: its caveat would say what the answer was. The card says
    # what the person needs to hear.
    shown = [
        d
        for d in determinations
        if all(c.code != immigration.CODE for c in d.caveats)
    ]
    payload = {
        "household": profile.model_dump(
            mode="json", exclude={"household_has_noncitizen_member"}
        ),
        # The coverage lists are for the person to read as the engine
        # wrote them; the model has nothing to add to them.
        "determinations": [
            d.model_dump(mode="json", exclude={"modeled", "not_modeled"})
            for d in shown
        ],
    }
    client = get_client()
    with log_api_call(
        logger, "anthropic.explain", model=config.ANTHROPIC_EXPLAIN_MODEL
    ):
        response = client.messages.parse(
            model=config.ANTHROPIC_EXPLAIN_MODEL,
            max_tokens=4096,
            system=SYSTEM,
            messages=[
                {
                    "role": "user",
                    "content": "Screening results to explain:\n"
                    + json.dumps(payload, indent=2),
                }
            ],
            output_format=Explanation,
        )
    # Raises rather than returning prose that contradicts the engine;
    # both callers already fall back to the result cards alone.
    # Checked against what the model was shown: it was never told of a
    # withheld result, so it cannot be faulted for leaving it out.
    return guard.check(response.parsed_output, shown, profile)
