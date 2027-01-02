"""What a screening leaves behind, and what reaches the search provider.

Tickets #6 and #7: a screening saves nothing at all, and no word the
person typed reaches Tavily.
"""

import logging
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app import privacy
from app.llm import need_category
from app.schemas import (
    Determination,
    Explanation,
    HouseholdProfile,
    IntakeExtraction,
    Status,
    SupplementalFacts,
)
from app.services import resource_search
from tests.readback import confirm_facts

STORY = (
    "My name is Jane Q. Doe, jane.doe@example.com, 555-867-5309, "
    "SSN 123-45-6789, 42 Elm Street Springfield. I'm 34 and pregnant, "
    "I have multiple sclerosis, I've been on SSDI for 30 months and I "
    "spend $412 a month on medication."
)

# Identifying values from STORY that must never reach the search service.
PERSONAL_VALUES = [
    "Jane",
    "Doe",
    "jane.doe",
    "867",
    "5309",
    "123-45-6789",
    "Elm",
    "Springfield",
    "sclerosis",
]


def _sensitive_profile() -> HouseholdProfile:
    return HouseholdProfile(
        state="OH",
        household_size=2,
        monthly_gross_income=2345.67,
        monthly_earned_income=1750,
        is_pregnant=True,
        has_disability=True,
        has_elderly_or_disabled=True,
        adult_age=34,
        receives_ssdi=True,
        months_on_ssdi=30,
        disability_diagnosis_match="Multiple sclerosis",
        monthly_medical_expenses=412,
        monthly_housing_cost=1100,
        liquid_assets=640,
    )


# --- #7: a screening writes nothing to the database


def _row_counts(engine) -> dict[str, int]:
    with engine.connect() as conn:
        return {
            table: conn.execute(
                text(f'SELECT COUNT(*) FROM "{table}"')
            ).scalar_one()
            for table in inspect(engine).get_table_names()
        }


def _stub_llm(monkeypatch, router):
    profile = _sensitive_profile()
    monkeypatch.setattr(
        router.intake,
        "extract",
        lambda n, **_: IntakeExtraction(
            state=profile.state,
            household_size=profile.household_size,
            monthly_gross_income=profile.monthly_gross_income,
            monthly_earned_income=profile.monthly_earned_income,
            is_pregnant=True,
            adult_age=34,
            receives_ssdi=True,
            months_on_ssdi=30,
            has_elderly_or_disabled=True,
        ),
    )
    monkeypatch.setattr(
        router.supplemental_mod,
        "extract_supplemental",
        lambda n: SupplementalFacts(
            has_disability=True,
            monthly_medical_expenses=412,
            monthly_housing_cost=1100,
            liquid_assets=640,
        ),
    )
    monkeypatch.setattr(
        router.explain_mod,
        "explain",
        lambda profile, determinations: Explanation(
            intro="intro", sections=[], closing=""
        ),
    )
    monkeypatch.setattr(
        router.resource_search, "search_for_gaps", lambda p, d: []
    )


@pytest.mark.parametrize("path", ["/api/v1/screen", "/screen"])
def test_a_screening_writes_nothing_but_the_tally(
    monkeypatch, tmp_engine, path
):
    """End to end with the LLM passes stubbed: every table is unchanged
    except the daily tally, which moves by exactly one."""
    from app.main import app
    from app.routers import api_v1
    from app.routers import screen as screen_router

    _stub_llm(monkeypatch, api_v1 if path.startswith("/api") else screen_router)

    with TestClient(app) as client:
        before = _row_counts(tmp_engine)
        if path.startswith("/api"):
            resp = client.post(path, json={"narrative": STORY})
            assert resp.json()["complete"] is True
        else:
            resp = client.post(
                path,
                data={"narrative": STORY, "round_num": 2, "confirmed": "1"},
            )
            resp = confirm_facts(client, resp.text)
        after = _row_counts(tmp_engine)

    assert resp.status_code == 200
    assert before["disabilitycondition"] > 0, "expected the seeded database"
    assert "SNAP" in resp.text
    # Every table but the tally is untouched; the tally is one check
    # higher, as one number on one row.
    assert after.pop(TALLY_TABLE) == before.pop(TALLY_TABLE) + 1
    assert after == before
    # ... and the one row holds a count of one, not some other number.
    with tmp_engine.connect() as conn:
        counts = (
            conn.exec_driver_sql(f"SELECT count FROM {TALLY_TABLE}")
            .scalars()
            .all()
        )
    assert counts == [1]


# Tables of seeded reference data, never anything from a screening.
REFERENCE_TABLES = {"disabilitycondition"}
# The one table a screening touches: a number per day, see
# app.check_count. tests/test_check_count.py pins its columns.
TALLY_TABLE = "daily_check_count"


def test_only_reference_tables_and_the_tally_exist():
    from sqlmodel import SQLModel

    import app.models  # noqa: F401  (register tables)

    extra = set(SQLModel.metadata.tables) - REFERENCE_TABLES - {TALLY_TABLE}
    assert not extra, (
        f"New tables {sorted(extra)}: a screening must not be saved. If "
        "this is seeded reference data, add it to REFERENCE_TABLES."
    )


# --- #E2-T6: htmx snapshots the page into browser storage; that must
# be off, or a snapshot would keep what the person typed.


def test_no_template_asks_htmx_to_change_browser_history():
    """htmx only writes a history snapshot for a request that changes
    browser history — hx-push-url, hx-history, or hx-boost. No template
    in this app uses those attributes, so no swap it makes can write a
    snapshot; that is the privacy property the historyCacheSize = 0
    setting below backs up, and this test keeps it true if a template
    ever gains one of those attributes."""
    templates = sorted(
        (Path(__file__).resolve().parent.parent / "app").rglob("*.jinja")
    )
    assert templates, "no templates found under app/"
    for template in templates:
        assert not re.search(
            r"hx-(push-url|history|boost)\b", template.read_text()
        ), (
            f"{template.name} uses an htmx history attribute; a snapshot "
            "of the page could be written to browser storage"
        )


@pytest.mark.parametrize("path", ["/", "/about", "/mission"])
def test_htmx_history_snapshots_are_disabled(path):
    """The ticket-mandated backstop for the property above: the page
    must set historyCacheSize to 0 on the loaded htmx.config, so no
    snapshot is written from here on, and purge any snapshots an
    earlier deploy could have left in browser storage. This is a
    static check of the rendered markup; a runtime check would need a
    real browser (none in the test stack)."""
    from app.main import app

    with TestClient(app) as client:
        page = client.get(path).text
    # Match executable code, not prose: strip HTML comments and JS
    # comments first, so a commented-out mitigation fails this test
    # (the (?<!:) guard spares the "//" of "https://" in URLs).
    code = re.sub(r"<!--.*?-->", "", page, flags=re.S)
    code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
    code = re.sub(r"(?<!:)//[^\n]*", "", code)
    found = re.findall(
        r"htmx\.config\.historyCacheSize\s*=\s*(\d+)\s*;", code
    )
    assert found, (
        f"no htmx historyCacheSize setting on {path}: snapshots would "
        "be saved in browser storage"
    )
    assert all(value == "0" for value in found), (
        f"historyCacheSize is set to {found} on {path}; every setting "
        "of it must be 0"
    )
    # The setting only takes effect on htmx's own config object once
    # the library has loaded, so require the htmx script tag itself —
    # synchronous, since async, defer, or type="module" would let the
    # inline block run before htmx exists — and the setting after it.
    tag = re.search(
        r"<script\b[^>]*src=\"[^\"]*htmx\.org[^\"]*\"[^>]*>", code
    )
    assert tag, f"no htmx script tag on {path}"
    assert not re.search(
        r"(?i)\basync\b|\bdefer\b|type\s*=\s*[\"']module", tag.group(0)
    ), (
        f"the htmx script tag on {path} must be synchronous, or the "
        "historyCacheSize setting can run before htmx has loaded"
    )
    config_at = code.find("htmx.config.historyCacheSize")
    assert config_at > tag.end(), (
        f"htmx.config.historyCacheSize must be set after the htmx "
        f"script loads on {path}, not before it"
    )
    # htmx keeps its history snapshots under the "htmx-history-cache"
    # key — in localStorage for htmx 2.x, in sessionStorage for 1.x —
    # so the purge must clear both stores, or snapshots saved before
    # the setting would survive page load.
    assert re.search(
        r"localStorage\.removeItem\(\s*[\"']htmx-history-cache[\"']\s*\)",
        code,
    ), (
        f"no purge of the htmx history cache in localStorage on {path}: "
        "snapshots saved there before the setting would survive"
    )
    assert re.search(
        r"sessionStorage\.removeItem\(\s*[\"']htmx-history-cache[\"']\s*\)",
        code,
    ), (
        f"no purge of the htmx history cache in sessionStorage on {path}: "
        "snapshots saved there before the setting would survive"
    )


# --- #6: Tavily only ever sees program names, a fixed need, the state


class RecordingTavily:
    def __init__(self):
        self.queries: list[str] = []

    def search(self, query, max_results, search_depth):
        self.queries.append(query)
        return {"results": [{"title": "t", "url": "https://x", "content": ""}]}


def _allowed_queries(state: str, program_names: list[str]) -> set[str]:
    allowed = {
        resource_search._need_query(need, state) for need in need_category.Need
    }
    for name in program_names:
        allowed.add(resource_search._formal_query(name, state))
        allowed.add(resource_search._community_query(name, state))
    allowed.add(resource_search._community_query("veterans", state))
    allowed.add(
        f"VA disability, pension, and other veterans benefits in {state}"
    )
    return allowed


def test_every_tavily_query_comes_from_fixed_wording(monkeypatch):
    fake = RecordingTavily()
    monkeypatch.setattr(resource_search, "_get_client", lambda: fake)
    monkeypatch.setattr(
        need_category, "classify", lambda q: need_category.Need.health_care
    )

    determinations = [
        Determination(
            program="snap",
            program_name="SNAP",
            status=Status.undetermined,
            reasons=["Jane's income is $2,345"],
            apply_url="https://example.com",
            data_vintage="2026",
            source_url="https://example.com",
        )
    ]
    profile = _sensitive_profile().model_copy(update={"is_veteran": True})
    resource_search.search_for_gaps(profile, determinations)
    resource_search.search_for_question(STORY, profile.state)

    assert fake.queries, "expected searches to run"
    allowed = _allowed_queries(profile.state, ["SNAP"])
    assert [q for q in fake.queries if q not in allowed] == []
    for query in fake.queries:
        for value in PERSONAL_VALUES:
            assert value.lower() not in query.lower()


# --- Logs never carry an exception's message


def test_log_failure_withholds_the_exception_message(caplog):
    logger = logging.getLogger("test.privacy")
    try:
        raise ValueError(f"input_value='{STORY}'")
    except ValueError:
        with caplog.at_level(logging.ERROR):
            privacy.log_failure(logger, "intake failed")

    assert "intake failed: ValueError (message withheld)" in caplog.text
    assert "Jane" not in caplog.text
    assert "sclerosis" not in caplog.text


def test_log_failure_withholds_messages_down_the_cause_chain(caplog):
    logger = logging.getLogger("test.privacy")
    # Kept in variables: the logged stack shows source lines, and the
    # point is that the messages themselves never appear.
    inner_message = STORY[:40]
    outer_message = STORY[40:80]
    try:
        try:
            raise KeyError(inner_message)
        except KeyError as inner:
            raise RuntimeError(outer_message) from inner
    except RuntimeError:
        with caplog.at_level(logging.ERROR):
            privacy.log_failure(logger, "intake failed")

    assert "RuntimeError (message withheld)" in caplog.text
    assert "KeyError (message withheld)" in caplog.text
    assert "caused by" in caplog.text
    assert "Jane" not in caplog.text
    assert "jane.doe" not in caplog.text
    assert "867" not in caplog.text


@pytest.fixture
def restore_logging():
    names = ("", *__import__("app.logging_config").logging_config.QUIET_LOGGERS)
    saved = {
        name: (
            logging.getLogger(name).level,
            logging.getLogger(name).handlers[:],
        )
        for name in names
    }
    yield
    for name, (level, handlers) in saved.items():
        logging.getLogger(name).setLevel(level)
        logging.getLogger(name).handlers = handlers


def test_client_libraries_stay_quiet_even_at_debug(
    monkeypatch, restore_logging
):
    from app import config
    from app.logging_config import QUIET_LOGGERS, configure_logging

    monkeypatch.setattr(config, "LOG_LEVEL", "DEBUG")
    configure_logging()

    assert logging.getLogger().level == logging.DEBUG
    for name in QUIET_LOGGERS:
        assert logging.getLogger(name).getEffectiveLevel() == logging.WARNING


def test_unhandled_route_errors_are_logged_without_their_message(caplog):
    from fastapi import APIRouter

    from app.main import app

    router = APIRouter()

    @router.get("/_test_boom")
    def boom():
        raise ValueError(f"input_value='{STORY}'")

    app.include_router(router)
    try:
        with caplog.at_level(logging.ERROR):
            with TestClient(app, raise_server_exceptions=False) as client:
                resp = client.get("/_test_boom")
    finally:
        app.router.routes = [
            r
            for r in app.router.routes
            if getattr(r, "path", "") != "/_test_boom"
        ]

    assert resp.status_code == 500
    assert "unhandled error on /_test_boom" in caplog.text
    assert "Jane" not in caplog.text
    assert "sclerosis" not in caplog.text


# --- The need classifier


def test_every_need_has_a_fixed_label():
    assert set(need_category.NEED_LABELS) == set(need_category.Need)


def test_classifier_raises_on_a_truncated_answer(monkeypatch):
    class Response:
        parsed_output = None
        stop_reason = "max_tokens"

    class Messages:
        def parse(self, **kwargs):
            return Response()

    class Client:
        messages = Messages()

    monkeypatch.setattr(need_category, "get_client", lambda: Client())
    with pytest.raises(
        need_category.NeedClassificationError, match="max_tokens"
    ):
        need_category.classify("help with rent")


def test_question_search_is_quiet_without_an_anthropic_key(monkeypatch, caplog):
    from app.llm.client import LLMNotConfiguredError

    monkeypatch.setattr(
        resource_search, "_get_client", lambda: RecordingTavily()
    )

    def not_configured(q):
        raise LLMNotConfiguredError("no key")

    monkeypatch.setattr(need_category, "classify", not_configured)
    with caplog.at_level(logging.ERROR):
        assert resource_search.search_for_question("rent help", "OH") is None
    assert "need classification failed" not in caplog.text
