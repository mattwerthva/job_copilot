"""Tests for `app.services.sweep` — the pipeline sweep, 026 S5.

Candidate selection is a rule over the ledger, so it is tested as one: each
stage's rule either side of its threshold, the `entered_status_at` case, the
order and bound, and the "already looked at" exclusion that keeps the bound a
queue. The run itself uses the scripted model from `test_agent.py`: the real
SDK parses each canned turn, and nothing reaches the network.
"""

import json
from collections.abc import Iterator
from datetime import timedelta

import httpx2
import psycopg
import pytest

from app import db
from app.config import Settings
from app.enums import Status, TaskKind
from app.services import agent_tools, gmail_sync, sweep, tasks
from tests.conftest import TEST_DATABASE_URL
from tests.test_agent import _call as _tool_call
from tests.test_agent import _model, _text, _turn

SETTINGS = Settings(database_url=TEST_DATABASE_URL)


@pytest.fixture(scope="session", autouse=True)
def _apply_schema_once() -> None:
    from app import db_migrate

    db_migrate.reset()


@pytest.fixture(autouse=True)
def _use_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db, "get_settings", lambda: SETTINGS)


@pytest.fixture(autouse=True)
def _reset_database() -> Iterator[None]:
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute(
            "TRUNCATE companies, opportunities, contacts, notes, emails, status_changes, "
            "agent_suggestions, agent_runs, agent_steps, tasks RESTART IDENTITY CASCADE"
        )
        conn.execute("DELETE FROM sync_state WHERE source = 'gmail'")
    yield


# ── building a pipeline, relative to today ────────────────────────────────────


def _opportunity(company: str, status: str, created_days_ago: int = 0) -> int:
    co = db.execute(
        "INSERT INTO companies (name) VALUES (%s) "
        "ON CONFLICT (lower(name)) DO UPDATE SET name = EXCLUDED.name RETURNING id",
        (company,),
    )
    row = db.execute(
        "INSERT INTO opportunities (company_id, job_title, status, created_at) "
        "VALUES (%s, 'Engineer', %s, now() - make_interval(days => %s)) RETURNING id",
        (co["id"], status, created_days_ago),
    )
    return row["id"]


def _note(opp: int, days_ago: int, summary: str = "a conversation") -> int:
    row = db.execute(
        "INSERT INTO notes (opportunity_id, title, ai_summary, occurred_at, created_at) "
        "VALUES (%s, 'call', %s, now() - make_interval(days => %s), "
        "now() - make_interval(days => %s)) RETURNING id",
        (opp, summary, days_ago, days_ago),
    )
    return row["id"]


def _mail(opp: int, days_ago: int, *, sent: bool) -> int:
    row = db.execute(
        "INSERT INTO emails (opportunity_id, subject, labels, occurred_at, created_at) "
        "VALUES (%s, 'hello', %s, now() - make_interval(days => %s), "
        "now() - make_interval(days => %s)) RETURNING id",
        (opp, ["SENT"] if sent else ["INBOX"], days_ago, days_ago),
    )
    return row["id"]


def _moved(opp: int, to_status: str, days_ago: int) -> None:
    db.execute(
        "INSERT INTO status_changes (opportunity_id, to_status, changed_at) "
        "VALUES (%s, %s, now() - make_interval(days => %s))",
        (opp, to_status, days_ago),
    )


def _mail_synced(hours_ago: float = 0) -> None:
    db.execute(
        "INSERT INTO sync_state (source, last_started_at, last_success_at) "
        "VALUES ('gmail', now() - %(h)s * interval '1 hour', "
        "now() - %(h)s * interval '1 hour')",
        {"h": hours_ago},
    )


def _picked() -> dict[int, str]:
    return {row["id"]: row["reason"] for row in sweep.candidates(SETTINGS)}


# ── which opportunities: the rules, per stage ─────────────────────────────────


def test_an_active_role_is_judged_by_whose_turn_it_is() -> None:
    # Ball theirs: the owner wrote last. Judged by days since that message.
    waited = _opportunity("Acme", "interviewing")
    _note(waited, days_ago=20)
    _mail(waited, days_ago=10, sent=True)
    just_wrote = _opportunity("Globex", "screening")
    _note(just_wrote, days_ago=20)
    _mail(just_wrote, days_ago=3, sent=True)
    # Ball ours: they spoke last. Judged by days since they did.
    quiet = _opportunity("Initech", "interviewing")
    _note(quiet, days_ago=8)
    recent = _opportunity("Northwind", "screening")
    _note(recent, days_ago=2)

    picked = _picked()
    assert set(picked) == {waited, quiet}
    assert picked[waited].startswith("you wrote last, 10 days ago")
    assert picked[quiet].startswith("8 days since anything from them")


def test_applied_counts_from_entering_applied_not_from_creation() -> None:
    """026 decision 1: bookmarked 90 days ago, applied to 2 days ago, is two
    days into `applied` — though `days_quiet` (from creation) reads 90."""
    just_applied = _opportunity("Acme", "applied", created_days_ago=90)
    _moved(just_applied, "bookmark", 90)
    _moved(just_applied, "applied", 2)
    long_applied = _opportunity("Globex", "applied", created_days_ago=30)
    answered = _opportunity("Initech", "applied", created_days_ago=60)
    _mail(answered, days_ago=5, sent=False)

    picked = _picked()
    assert set(picked) == {long_applied}
    assert picked[long_applied] == "30 days in applied with nothing from them"


def test_a_bookmark_is_a_candidate_only_with_something_to_read() -> None:
    with_mail = _opportunity("Acme", "bookmark")
    _mail(with_mail, days_ago=1, sent=True)
    _opportunity("Globex", "bookmark", created_days_ago=200)
    assert set(_picked()) == {with_mail}


def test_closed_and_on_hold_roles_are_never_candidates() -> None:
    for company, status in (
        ("Acme", "not_selected"),
        ("Globex", "on_hold"),
        ("Initech", "archived"),
    ):
        opp = _opportunity(company, status, created_days_ago=100)
        _mail(opp, days_ago=60, sent=True)
    assert _picked() == {}


def test_active_stages_come_first_and_the_longest_waiting_first_within_one() -> None:
    applied = _opportunity("Acme", "applied", created_days_ago=40)
    screening = _opportunity("Globex", "screening")
    _note(screening, days_ago=30)
    interviewing_long = _opportunity("Initech", "interviewing")
    _note(interviewing_long, days_ago=20)
    interviewing_short = _opportunity("Northwind", "interviewing")
    _note(interviewing_short, days_ago=9)
    bookmark = _opportunity("Contoso", "bookmark")
    _note(bookmark, days_ago=1)

    assert [row["id"] for row in sweep.candidates(SETTINGS)] == [
        interviewing_long,
        interviewing_short,
        screening,
        bookmark,
        applied,
    ]


# ── which opportunities: not the same ones every night ────────────────────────


def _examined(opp_ids: list[int], *, status: str = "done", days_ago: int = 0) -> None:
    db.execute(
        "INSERT INTO tasks (kind, status, payload, created_at) "
        "VALUES ('agent_sweep', %s, %s, now() - make_interval(days => %s))",
        (status, json.dumps({"opportunity_ids": opp_ids}), days_ago),
    )


def test_a_role_with_a_pending_suggestion_is_waiting_on_a_person_not_the_agent() -> None:
    opp = _opportunity("Acme", "applied", created_days_ago=40)
    db.execute(
        "INSERT INTO agent_suggestions (opportunity_id, kind, dedup_key, title, rationale) "
        "VALUES (%s, 'follow_up', 'follow_up', 't', 'r')",
        (opp,),
    )
    assert _picked() == {}


def test_a_role_already_examined_waits_for_news_or_the_recheck_window() -> None:
    opp = _opportunity("Acme", "bookmark")
    _note(opp, days_ago=10)
    _examined([opp], days_ago=1)
    assert _picked() == {}, "examined yesterday, nothing new since"

    # The owner's own move is news: a sent application is what makes a
    # bookmark worth reading again.
    _mail(opp, days_ago=0, sent=True)
    assert set(_picked()) == {opp}


def test_an_examined_role_is_read_again_after_the_recheck_window() -> None:
    opp = _opportunity("Acme", "applied", created_days_ago=60)
    _examined([opp], days_ago=SETTINGS.sweep_active_days + 1)
    assert set(_picked()) == {opp}


def test_a_failed_sweep_did_not_examine_anything() -> None:
    opp = _opportunity("Acme", "applied", created_days_ago=60)
    _examined([opp], status="failed")
    assert set(_picked()) == {opp}


# ── the run ───────────────────────────────────────────────────────────────────


def _never_called(seen: list) -> httpx2.Client:
    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        raise AssertionError("no model call was expected")

    return httpx2.Client(transport=httpx2.MockTransport(handler))


def _sweep_task():
    tasks.enqueue(TaskKind.AGENT_SWEEP, max_attempts=1)
    (task,) = tasks.claim(TaskKind.AGENT_SWEEP, 1, timedelta(minutes=15))
    return task


def _run_row(run_id: int) -> dict:
    return db.query_one("SELECT * FROM agent_runs WHERE id = %s", (run_id,))


@pytest.mark.parametrize("hours_ago", [None, 1.0])
def test_stale_mail_is_a_recorded_refusal_with_no_model_call(hours_ago) -> None:
    _opportunity("Acme", "applied", created_days_ago=60)
    if hours_ago is not None:
        _mail_synced(hours_ago)  # 1 h > 3 × the 15 min interval
    calls: list = []
    task = _sweep_task()

    run_id = sweep.run(task, settings=SETTINGS, http_client=_never_called(calls))

    row = _run_row(run_id)
    assert calls == []
    assert row["status"] == "not_run" and row["iterations"] == 0
    assert row["task_id"] == task.id
    assert "never synced" in row["error"] if hours_ago is None else "1.0 h ago" in row["error"]


def test_nothing_due_is_a_recorded_run_too() -> None:
    _mail_synced()
    calls: list = []
    run_id = sweep.run(None, settings=SETTINGS, http_client=_never_called(calls))
    row = _run_row(run_id)
    assert calls == [] and row["status"] == "not_run"
    assert row["error"] == "no opportunity is due a review"


def test_a_sweep_reads_its_candidates_in_one_batch_and_answers() -> None:
    _mail_synced()
    quiet = _opportunity("Acme", "applied", created_days_ago=40)
    _opportunity("Globex", "applied", created_days_ago=1)  # not due
    task = _sweep_task()
    seen: list[dict] = []
    turns = [
        _turn(
            [_tool_call("review_pipeline", {"opportunity_ids": [quiet]}, "toolu_1")],
            "tool_use",
        ),
        _turn([_text(f"{quiet}: nothing filed.")], "end_turn"),
    ]

    run_id = sweep.run(task, settings=SETTINGS, http_client=_model(turns, seen))

    row = _run_row(run_id)
    assert row["status"] == "completed" and row["task_id"] == task.id
    assert tuple(row["allowlist"]) == sweep.SWEEP_TOOLS
    assert f"opportunity_ids [{quiet}]" in row["prompt"]
    assert "40 days in applied with nothing from them" in row["prompt"]
    assert [t["name"] for t in seen[0]["tools"]] == list(sweep.SWEEP_TOOLS)
    result = json.loads(seen[1]["messages"][-1]["content"][0]["content"])
    assert [r["opportunity_id"] for r in result["opportunities"]] == [quiet]
    stored = db.query_one("SELECT payload FROM tasks WHERE id = %s", (task.id,))
    assert stored["payload"] == {"opportunity_ids": [quiet]}


def test_the_bound_caps_what_one_run_examines() -> None:
    _mail_synced()
    for i, company in enumerate(("Acme", "Globex", "Initech")):
        _opportunity(company, "applied", created_days_ago=30 + i)
    settings = Settings(database_url=TEST_DATABASE_URL, sweep_max_opportunities=2)
    task = _sweep_task()
    seen: list[dict] = []

    sweep.run(task, settings=settings, http_client=_model([_turn([_text("ok")], "end_turn")], seen))

    stored = db.query_one("SELECT payload FROM tasks WHERE id = %s", (task.id,))
    assert len(stored["payload"]["opportunity_ids"]) == 2


def test_an_error_run_fails_the_task() -> None:
    _mail_synced()
    _opportunity("Acme", "applied", created_days_ago=40)
    seen: list[dict] = []
    with pytest.raises(sweep.SweepFailed, match="unexpected stop_reason"):
        sweep.run(
            None, settings=SETTINGS, http_client=_model([_turn([_text("x")], "tool_use")], seen)
        )


# ── review_pipeline by id ─────────────────────────────────────────────────────


def test_review_pipeline_by_id_gives_each_row_its_own_stages_detail() -> None:
    interviewing = _opportunity("Acme", "interviewing")
    _note(interviewing, days_ago=3, summary="older")
    _note(interviewing, days_ago=1, summary="newer")
    applied = _opportunity("Globex", "applied")
    _note(applied, days_ago=1, summary="application sent")
    _opportunity("Initech", "interviewing")  # not named, not returned

    outcome = agent_tools.dispatch(
        "review_pipeline", {"opportunity_ids": [applied, interviewing]}, agent_tools.ALL_TOOLS
    )
    result = json.loads(outcome.content)
    assert result["status"] is None and result["count"] == 2
    rows = {r["opportunity_id"]: r for r in result["opportunities"]}
    assert rows[interviewing]["status"] == Status.INTERVIEWING.value
    assert [n.get("summary") for n in rows[interviewing]["newest_notes"]] == ["newer", "older"]
    assert "summary" not in rows[applied]["newest_notes"][0]


@pytest.mark.parametrize(
    "tool_input", [{}, {"status": "applied", "opportunity_ids": [1]}, {"opportunity_ids": []}]
)
def test_review_pipeline_takes_exactly_one_scope(tool_input: dict) -> None:
    outcome = agent_tools.dispatch("review_pipeline", tool_input, agent_tools.ALL_TOOLS)
    assert outcome.is_error and outcome.error == "invalid_input"


# ── the trigger (S6) ──────────────────────────────────────────────────────────


def test_no_sweep_requested_yet_is_an_empty_status_with_the_budget() -> None:
    s = sweep.status(SETTINGS)
    assert s.task_id is None and s.task_status is None and s.run_id is None
    assert (s.started_today, s.daily_limit) == (0, SETTINGS.sweep_daily_limit)


def test_a_request_queues_one_single_attempt_task() -> None:
    s = sweep.request(SETTINGS)
    assert s.task_status == "pending" and s.run_id is None
    row = db.query_one("SELECT kind, max_attempts FROM tasks WHERE id = %s", (s.task_id,))
    assert row == {"kind": "agent_sweep", "max_attempts": 1}


def test_a_second_request_while_one_is_live_is_the_same_task() -> None:
    first = sweep.request(SETTINGS)
    assert sweep.request(SETTINGS).task_id == first.task_id
    (task,) = tasks.claim(TaskKind.AGENT_SWEEP, 1, timedelta(minutes=15))
    running = sweep.request(SETTINGS)
    assert running.task_id == first.task_id and running.task_status == "running"
    assert db.query_one("SELECT count(*) AS n FROM tasks")["n"] == 1


def test_status_names_the_run_a_finished_task_started() -> None:
    _mail_synced()  # then nothing is due: a not_run, no model call
    task = _sweep_task()
    run_id = sweep.run(task, settings=SETTINGS, http_client=_never_called([]))
    tasks.complete(task)
    s = sweep.status(SETTINGS)
    assert (s.task_id, s.task_status, s.run_id) == (task.id, "done", run_id)
    assert s.started_today == 1


def test_a_request_past_the_daily_limit_is_refused_not_queued() -> None:
    settings = Settings(database_url=TEST_DATABASE_URL, sweep_daily_limit=1)
    task = _sweep_task()
    tasks.complete(task)
    with pytest.raises(sweep.SweepLimitReached, match="1 of 1"):
        sweep.request(settings)
    assert db.query_one("SELECT count(*) AS n FROM tasks")["n"] == 1


def _sweep_route(monkeypatch: pytest.MonkeyPatch, settings: Settings, key: str = "sk-ant-test"):
    from fastapi.testclient import TestClient

    from app.main import app
    from app.routers import agent as agent_router

    keyed = settings.model_copy(update={"anthropic_api_key": key})
    monkeypatch.setattr(agent_router, "get_settings", lambda: keyed)
    monkeypatch.setattr(sweep, "get_settings", lambda: keyed)
    return TestClient(app)


def test_the_route_queues_and_reports(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _sweep_route(monkeypatch, SETTINGS)
    assert client.get("/api/agent/sweep").json()["task_status"] is None
    body = client.post("/api/agent/sweep").json()
    assert body["task_status"] == "pending" and body["daily_limit"] == SETTINGS.sweep_daily_limit
    assert client.get("/api/agent/sweep").json()["task_id"] == body["task_id"]


def test_the_route_refuses_without_a_key_or_past_the_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _sweep_route(monkeypatch, SETTINGS, key="").post("/api/agent/sweep").status_code == 503
    assert db.query_one("SELECT count(*) AS n FROM tasks")["n"] == 0

    limited = Settings(database_url=TEST_DATABASE_URL, sweep_daily_limit=0)
    response = _sweep_route(monkeypatch, limited).post("/api/agent/sweep")
    assert response.status_code == 429 and "sweep_daily_limit" in response.json()["detail"]


# ── held while mail syncs (S6, the wake-up race) ──────────────────────────────


def _connected(monkeypatch: pytest.MonkeyPatch, connected: bool = True) -> None:
    monkeypatch.setattr(gmail_sync, "is_connected", lambda settings=None: connected)


def test_a_sweep_is_held_while_a_mail_sync_is_owed(monkeypatch: pytest.MonkeyPatch) -> None:
    _connected(monkeypatch)
    _mail_synced(hours_ago=1)  # started an hour ago: past the 15-min interval → owed
    assert sweep.held_for_mail(SETTINGS)
    db.execute("DELETE FROM sync_state WHERE source = 'gmail'")
    assert sweep.held_for_mail(SETTINGS)  # never synced is owed too


def test_a_sweep_is_held_while_a_mail_sync_is_live(monkeypatch: pytest.MonkeyPatch) -> None:
    _connected(monkeypatch)
    _mail_synced()  # just synced: not owed
    assert not sweep.held_for_mail(SETTINGS)
    tasks.enqueue(TaskKind.SYNC_GMAIL)
    assert sweep.held_for_mail(SETTINGS)
    (sync,) = tasks.claim(TaskKind.SYNC_GMAIL, 1, timedelta(minutes=5))
    assert sweep.held_for_mail(SETTINGS)  # running
    tasks.complete(sync)
    assert not sweep.held_for_mail(SETTINGS)


def test_a_failed_sync_releases_the_sweep_to_record_its_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Held is not hidden: once no sync is live or due, a sweep starts, finds
    the mail stale and records `not_run` — decision 2's visible refusal."""
    _connected(monkeypatch)
    db.execute(  # started 10 min ago (not owed), last success 2 h ago (stale)
        "INSERT INTO sync_state (source, last_started_at, last_success_at) "
        "VALUES ('gmail', now() - interval '10 minutes', now() - interval '2 hours')"
    )
    tasks.enqueue(TaskKind.SYNC_GMAIL, max_attempts=1)
    (sync,) = tasks.claim(TaskKind.SYNC_GMAIL, 1, timedelta(minutes=5))
    tasks.fail(sync, "HttpError: 503")
    assert not sweep.held_for_mail(SETTINGS)
    assert gmail_sync.status(SETTINGS).stale


def test_nothing_is_held_when_gmail_is_not_connected(monkeypatch: pytest.MonkeyPatch) -> None:
    _connected(monkeypatch, False)
    assert not sweep.held_for_mail(SETTINGS)  # no sync_state at all: owed, but never coming


def test_the_worker_claims_no_sweep_while_held(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.worker import build_handlers

    _connected(monkeypatch)
    settings = Settings(database_url=TEST_DATABASE_URL, anthropic_api_key="sk-ant-test")
    limit = build_handlers(settings)[TaskKind.AGENT_SWEEP].claim_limit
    assert limit is not None
    sweep.request(settings)
    tasks.enqueue(TaskKind.SYNC_GMAIL)
    _mail_synced()
    assert limit() == 0
    (sync,) = tasks.claim(TaskKind.SYNC_GMAIL, 1, timedelta(minutes=5))
    tasks.complete(sync)
    assert limit() == settings.sweep_daily_limit
