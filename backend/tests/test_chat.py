"""Tests for `app.services.chat` — Phase C, Commit 3.

Runs against the test database. No network: the one streaming test injects the
same `httpx2.MockTransport` the brief tests use.

The assertions worth having here are the three properties the design turns on —
scope is a union, the prefix is byte-stable, and a failed turn leaves the
question rather than a hollow answer.
"""

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import psycopg
import pytest

from app import db
from app.services import chat
from tests.conftest import TEST_DATABASE_URL
from tests.test_stream import _sse_wire


@pytest.fixture(scope="session", autouse=True)
def _apply_schema_once() -> None:
    from app import db_migrate

    db_migrate.reset()


@pytest.fixture(autouse=True)
def _use_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import Settings

    monkeypatch.setattr(db, "get_settings", lambda: Settings(database_url=TEST_DATABASE_URL))
    monkeypatch.setattr(chat, "get_settings", lambda: Settings(database_url=TEST_DATABASE_URL))


@pytest.fixture(autouse=True)
def _reset_database() -> Iterator[None]:
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute(
            "TRUNCATE companies, opportunities, contacts, notes, emails, status_changes, "
            "chat_threads, chat_messages, sync_state RESTART IDENTITY CASCADE"
        )
    yield


def _company(name: str) -> int:
    row = db.execute("INSERT INTO companies (name) VALUES (%s) RETURNING id", (name,))
    assert row is not None
    return row["id"]


def _opportunity(company: str | None = None, kind: str = "pipeline") -> int:
    company_id = _company(company) if company else None
    row = db.execute(
        "INSERT INTO opportunities (company_id, kind) VALUES (%s, %s) RETURNING id",
        (company_id, kind),
    )
    assert row is not None
    return row["id"]


def _note(opportunity_id: int | None, title: str, day: int = 1, transcript: str = "t") -> int:
    row = db.execute(
        "INSERT INTO notes (opportunity_id, title, ai_summary, transcript, occurred_at) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (opportunity_id, title, "s", transcript, datetime(2026, 8, day, tzinfo=UTC)),
    )
    assert row is not None
    return row["id"]


# ── scope ─────────────────────────────────────────────────────────────────────


def test_empty_scope_is_the_whole_corpus() -> None:
    a = _opportunity("Acme")
    b = _opportunity("Globex")
    _note(a, "acme call")
    _note(b, "globex call")

    resolved = chat.resolve(chat.ChatScope())
    assert {n.title for n in resolved.notes} == {"acme call", "globex call"}


def test_scope_is_a_union_not_an_intersection() -> None:
    """ "This opportunity, PLUS that unattached note" is the natural reading.

    An intersection would return nothing here — silently, which is the whole
    reason this is asserted rather than assumed.
    """
    opp = _opportunity("Acme")
    _note(opp, "attached")
    loose = _note(None, "unattached")

    resolved = chat.resolve(chat.ChatScope(opportunity_ids=(opp,), note_ids=(loose,)))
    assert {n.title for n in resolved.notes} == {"attached", "unattached"}


def test_a_note_reachable_twice_appears_once() -> None:
    """Named directly AND via its opportunity. Two copies of one conversation
    read like two conversations, not like one emphasised."""
    opp = _opportunity("Acme")
    note = _note(opp, "only once")

    resolved = chat.resolve(chat.ChatScope(opportunity_ids=(opp,), note_ids=(note,)))
    assert [n.title for n in resolved.notes] == ["only once"]


def test_a_deleted_scope_target_is_reported_not_raised() -> None:
    """A scope naming a since-deleted row is a true record of what was asked.
    Failing the thread over it would lose the conversation to protect a foreign
    key."""
    opp = _opportunity("Acme")
    _note(opp, "kept")

    resolved = chat.resolve(chat.ChatScope(opportunity_ids=(opp, 9999), note_ids=(8888,)))
    assert [n.title for n in resolved.notes] == ["kept"]
    assert resolved.missing_opportunity_ids == [9999]
    assert resolved.missing_note_ids == [8888]


def test_scoping_is_the_cheap_alternative_to_the_corpus() -> None:
    """Scope is the user telling us what to load. That is NOT retrieval, and it
    means item 6 has to beat scoping too — not just corpus-stuffing."""
    a = _opportunity("Acme")
    b = _opportunity("Globex")
    _note(a, "small", transcript="x" * 100)
    _note(b, "large", transcript="y" * 10_000)

    everything = chat.estimate(chat.ChatScope())
    scoped = chat.estimate(chat.ChatScope(opportunity_ids=(a,)))

    assert scoped.estimated_tokens < everything.estimated_tokens
    assert scoped.estimated_first_turn_usd < everything.estimated_first_turn_usd


def test_reference_documents_are_not_corpus() -> None:
    """The profile is the STABLE half of the prompt and is loaded on its own.
    Pulling it in as corpus too would duplicate it inside the cached prefix."""
    reference = _opportunity(None, kind="reference")
    _note(reference, "resume")
    opp = _opportunity("Acme")
    _note(opp, "screen")

    resolved = chat.resolve(chat.ChatScope())
    assert [n.title for n in resolved.notes] == ["screen"]

    context, _ = chat.build_context(chat.ChatScope())
    assert "resume" in context  # present exactly once, via the profile block
    assert context.count("[note ") == 2


# ── the cached prefix ─────────────────────────────────────────────────────────


def test_the_prefix_is_byte_identical_across_turns() -> None:
    """THE property caching depends on, asserted directly rather than inferred
    from a cache-hit number after the fact.

    Scope is fixed at thread creation precisely so this holds: a thread that
    widened its own context would rebuild the prefix every turn and never read
    the cache once.
    """
    opp = _opportunity("Acme")
    _note(opp, "call")
    scope = chat.ChatScope(opportunity_ids=(opp,))

    first, _ = chat.build_context(scope)
    second, _ = chat.build_context(scope)
    assert first == second


# ── the pipeline ledger ───────────────────────────────────────────────────────
#
# `requirements/011_pipeline_ledger.md`.


def _at(month: int, day: int) -> datetime:
    return datetime(2026, month, day, 12, tzinfo=UTC)


def _set(opportunity_id: int, **columns: object) -> None:
    assignments = ", ".join(f"{name} = %({name})s" for name in columns)
    db.execute(
        f"UPDATE opportunities SET {assignments} WHERE id = %(id)s",
        {**columns, "id": opportunity_id},
    )


def _ledger_row(context: str, opportunity_id: int) -> list[str]:
    for line in context.splitlines():
        if line.startswith(f"| {opportunity_id} |"):
            return [cell.strip() for cell in line.strip("|").split("|")]
    raise AssertionError(f"no ledger row for opp {opportunity_id}")


def test_the_ledger_carries_status_and_days_since_contact() -> None:
    """THE defect this fixes: corpus chat used to send no status at all."""
    opp = _opportunity("Acme")
    _set(opp, status="interviewing", excitement=4, salary="$200k | base")
    _note(opp, "screen", day=4)

    context, _ = chat.build_context(chat.ChatScope(), today=_at(8, 16).date())
    row = _ledger_row(context, opp)

    assert row[1:5] == ["Acme", "(not recorded)", "interviewing", "4"]
    assert row[6] == "$200k / base"  # a pipe in free text must not shift columns
    assert row[8:11] == ["2026-08-04", "12", "1"]
    assert "Pipeline ledger — as of 2026-08-16" in context


def test_status_changes_are_not_contact_but_emails_are() -> None:
    opp = _opportunity("Acme")
    _note(opp, "screen", day=1)
    db.execute(
        "INSERT INTO status_changes (opportunity_id, from_status, to_status, changed_at) "
        "VALUES (%s, 'screening', 'interviewing', %s)",
        (opp, _at(8, 15)),
    )
    db.execute(
        "INSERT INTO emails (opportunity_id, subject, occurred_at) VALUES (%s, 'hi', %s)",
        (opp, _at(8, 10)),
    )

    context, _ = chat.build_context(chat.ChatScope(), today=_at(8, 16).date())
    assert _ledger_row(context, opp)[8:10] == ["2026-08-10", "6"]


def test_dismissed_notes_are_not_contact() -> None:
    opp = _opportunity("Acme")
    _note(opp, "real", day=1)
    dismissed = _note(opp, "noise", day=14)
    db.execute("UPDATE notes SET dismissed_at = now() WHERE id = %s", (dismissed,))

    context, _ = chat.build_context(chat.ChatScope(), today=_at(8, 16).date())
    assert _ledger_row(context, opp)[8:11] == ["2026-08-01", "15", "1"]


def test_no_contact_is_its_own_state_not_infinitely_stale() -> None:
    opp = _opportunity("Acme")
    _set(opp, created_at=_at(8, 11))

    context, _ = chat.build_context(chat.ChatScope(), today=_at(8, 16).date())
    row = _ledger_row(context, opp)
    assert row[7:10] == ["—", "none recorded (created 2026-08-11)", "—"]


def test_the_ledger_excludes_reference_opportunities() -> None:
    reference = _opportunity(None, kind="reference")
    _note(reference, "resume")

    context, _ = chat.build_context(chat.ChatScope())
    assert f"| {reference} |" not in context
    assert "(no pipeline opportunities in scope)" in context


def test_a_scoped_ledger_matches_the_scoped_notes() -> None:
    """Scoped by opportunity, plus the OWNER of a directly scoped note — so the
    ledger and the conversations can never disagree about what is in view."""
    named = _opportunity("Acme")
    via_note = _opportunity("Globex")
    outside = _opportunity("Initech")
    note = _note(via_note, "globex call")

    context, _ = chat.build_context(chat.ChatScope(opportunity_ids=(named,), note_ids=(note,)))
    assert _ledger_row(context, named)
    assert _ledger_row(context, via_note)
    assert f"| {outside} |" not in context


def test_note_headers_name_their_ledger_row() -> None:
    """`[note N]` stays first — citations and the groundedness check key on it."""
    opp = _opportunity("Acme")
    note = _note(opp, "screen", day=4)

    context, _ = chat.build_context(chat.ChatScope())
    assert f"### [note {note}] screen — 2026-08-04 · opp {opp}" in context


# ── the byte-identity pin ─────────────────────────────────────────────────────
#
# Phase D's three arms all call `build_context`, so it must not change while D
# is deferred (`012_phase_e_plan.md` §0). The tests above check what the context
# MEANS; this one checks every byte, against a golden file generated from the
# code before Phase E touched anything near it. A refactor that keeps the
# behaviour and moves a space fails here, which is the point: D's comparison is
# against rows already on disk, and those were produced from these bytes.
#
# Regenerate ONLY for a deliberate change, and say so in the commit:
#     UPDATE_GOLDEN=1 uv run pytest tests/test_chat.py -k golden

GOLDEN = Path(__file__).parent / "fixtures" / "build_context_golden.txt"


def _golden_corpus() -> tuple[int, int]:
    """Every ledger state the renderer distinguishes, in one deterministic set."""
    reference = _opportunity(None, kind="reference")
    db.execute(
        "INSERT INTO notes (opportunity_id, title, body, occurred_at) VALUES (%s, %s, %s, %s)",
        (reference, "resume", "Backend engineer. Python, Postgres.", _at(7, 1)),
    )

    talking = _opportunity("Acme")
    _set(
        talking,
        status="interviewing",
        excitement=4,
        salary="$200k | base",
        job_title="Staff Engineer",
        work_mode="remote",
        created_at=_at(7, 20),
    )
    _note(talking, "screen", day=4, transcript="Them: Tell me about Kafka.\n\nMe: Sure.")
    dismissed = _note(talking, "noise", day=14)
    db.execute("UPDATE notes SET dismissed_at = %s WHERE id = %s", (_at(8, 15), dismissed))

    emailed = _opportunity("Globex")
    _set(emailed, status="screening", created_at=_at(7, 25))
    _note(emailed, "recruiter call", day=2)
    db.execute(
        "INSERT INTO emails (opportunity_id, subject, occurred_at) VALUES (%s, 'next steps', %s)",
        (emailed, _at(8, 10)),
    )
    db.execute(
        "INSERT INTO status_changes (opportunity_id, from_status, to_status, changed_at) "
        "VALUES (%s, 'applied', 'screening', %s)",
        (emailed, _at(8, 15)),
    )

    silent = _opportunity("Initech")
    _set(silent, status="bookmark", created_at=_at(8, 11))

    _note(None, "unattached coffee chat", day=9)
    return talking, emailed


def test_build_context_is_byte_identical_to_the_golden_file() -> None:
    talking, emailed = _golden_corpus()
    today = _at(8, 16).date()
    whole, _ = chat.build_context(chat.ChatScope(), today=today)
    scoped, _ = chat.build_context(chat.ChatScope(opportunity_ids=(talking,)), today=today)
    summaries, _ = chat.build_context(chat.ChatScope(), transcripts=False, today=today)
    actual = f"{whole}\n\n=== scoped ===\n\n{scoped}\n\n=== summaries ===\n\n{summaries}"

    if os.environ.get("UPDATE_GOLDEN"):
        GOLDEN.write_text(actual)
    assert actual == GOLDEN.read_text()


# ── threads, and what a turn records ─────────────────────────────────────────


def _mock_client(texts: list[str], seen: list | None = None) -> httpx2.Client:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if seen is not None:
            seen.append(json.loads(request.content))
        return httpx2.Response(
            200, content=_sse_wire(texts), headers={"content-type": "text/event-stream"}
        )

    return httpx2.Client(transport=httpx2.MockTransport(handler))


def test_a_turn_records_both_sides_with_its_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    from app import anthropic_client
    from app.config import Settings

    monkeypatch.setattr(anthropic_client, "get_settings", lambda: Settings())

    opp = _opportunity("Acme")
    _note(opp, "call")
    thread = chat.create_thread("t", chat.ChatScope(opportunity_ids=(opp,)))

    list(chat.ask(thread["id"], "what did they say?", http_client=_mock_client(["an ", "answer"])))

    messages = chat.list_messages(thread["id"])
    assert [(m["role"], m["content"]) for m in messages] == [
        ("user", "what did they say?"),
        ("assistant", "an answer"),
    ]
    # Measured, from the API's own numbers — the reason these columns exist.
    assert messages[1]["input_tokens"] == 57_000
    assert messages[1]["cache_read_tokens"] == 9_000
    assert messages[1]["model"] == "claude-opus-5"


def test_history_is_replayed_after_the_breakpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prior turns go behind the cached prefix, which is what lets a multi-turn
    conversation read the cache instead of rebuilding it."""
    from app import anthropic_client
    from app.config import Settings

    monkeypatch.setattr(anthropic_client, "get_settings", lambda: Settings())

    opp = _opportunity("Acme")
    _note(opp, "call")
    thread = chat.create_thread("t", chat.ChatScope(opportunity_ids=(opp,)))

    list(chat.ask(thread["id"], "first", http_client=_mock_client(["one"])))
    sent: list[dict] = []
    list(chat.ask(thread["id"], "second", http_client=_mock_client(["two"], seen=sent)))

    assert [m["content"] for m in sent[0]["messages"]] == ["first", "one", "second"]
    assert sent[0]["system"][1]["cache_control"] == {"type": "ephemeral"}


def test_a_failed_turn_keeps_the_question_and_records_no_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed turn should read as a question awaiting an answer, not as an
    answer that said nothing."""
    from app import anthropic_client

    opp = _opportunity("Acme")
    _note(opp, "call")
    thread = chat.create_thread("t", chat.ChatScope(opportunity_ids=(opp,)))

    def explode(**_kwargs):
        raise RuntimeError("upstream went away")
        yield  # pragma: no cover

    monkeypatch.setattr(anthropic_client, "stream_text", explode)
    with pytest.raises(RuntimeError):
        list(chat.ask(thread["id"], "a question"))

    messages = chat.list_messages(thread["id"])
    assert [m["role"] for m in messages] == ["user"]


def test_asking_an_unknown_thread_raises() -> None:
    with pytest.raises(LookupError):
        list(chat.ask(9999, "hello"))


def test_retrieval_mode_swaps_transcripts_for_excerpts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both arms reachable from one thread.

    Phase C measured the trade rather than assuming it: retrieval halves
    time-to-first-token and COSTS more, because a per-question context forfeits
    the cached prefix. Which side matters depends on the question, so the choice
    is per question rather than a config value.
    """
    from app import anthropic_client
    from app.config import Settings
    from app.services import retrieval as retrieval_service

    monkeypatch.setattr(anthropic_client, "get_settings", lambda: Settings())

    opp = _opportunity("Acme")
    note = _note(opp, "call", transcript="THE FULL TRANSCRIPT TEXT")
    thread = chat.create_thread("t", chat.ChatScope(opportunity_ids=(opp,)))

    monkeypatch.setattr(
        retrieval_service,
        "retrieve",
        lambda *a, **k: [
            retrieval_service.RetrievedChunk(1, note, opp, "THE RETRIEVED EXCERPT", 0.9)
        ],
    )

    sent: list[dict] = []
    list(chat.ask(thread["id"], "q", retrieve=True, http_client=_mock_client(["a"], seen=sent)))

    prefix = sent[0]["system"][1]["text"]
    assert "THE RETRIEVED EXCERPT" in prefix
    assert "THE FULL TRANSCRIPT TEXT" not in prefix, "transcripts give way to excerpts"
    assert "call" in prefix, "summaries still ride along — retrieval's job is transcripts"
