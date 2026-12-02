"""Tests for `app.services.agent_tools` — Phase E, Commit 1.

Runs against the test database. No network: `search_notes` is tested with
`retrieval.retrieve` replaced, because that function has its own suite and the
thing under test here is the tool's shape, not the search.

What matters, in order: the dispatcher never raises and enforces the allowlist;
every capped result says it was capped; the index rung carries no note text;
and nothing the model reads hard-codes a status meaning.
"""

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from app import db
from app.enums import STATUS_MEANINGS, Status
from app.services import agent_tools, ledger
from app.services.agent_tools import TEXT_CAP, dispatch
from app.services.retrieval import RetrievedChunk
from tests.conftest import TEST_DATABASE_URL

ALL = agent_tools.ALL_TOOLS


@pytest.fixture(scope="session", autouse=True)
def _apply_schema_once() -> None:
    from app import db_migrate

    db_migrate.reset()


@pytest.fixture(autouse=True)
def _use_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import Settings

    monkeypatch.setattr(db, "get_settings", lambda: Settings(database_url=TEST_DATABASE_URL))


@pytest.fixture(autouse=True)
def _reset_database() -> Iterator[None]:
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute(
            "TRUNCATE companies, opportunities, contacts, notes, emails, status_changes "
            "RESTART IDENTITY CASCADE"
        )
    yield


def _at(month: int, day: int) -> datetime:
    return datetime(2026, month, day, 12, tzinfo=UTC)


def _opportunity(company: str | None = None, kind: str = "pipeline", **columns) -> int:
    company_id = None
    if company:
        # Upsert: two roles at one employer share its row, as in the app.
        row = db.execute(
            "INSERT INTO companies (name) VALUES (%s) "
            "ON CONFLICT (lower(name)) DO UPDATE SET name = EXCLUDED.name RETURNING id",
            (company,),
        )
        company_id = row["id"]
    names = ["company_id", "kind", *columns]
    row = db.execute(
        f"INSERT INTO opportunities ({', '.join(names)}) "
        f"VALUES ({', '.join(['%s'] * len(names))}) RETURNING id",
        (company_id, kind, *columns.values()),
    )
    return row["id"]


def _note(opportunity_id: int | None, title: str, day: int, **parts: str) -> int:
    row = db.execute(
        "INSERT INTO notes (opportunity_id, title, ai_summary, body, transcript, occurred_at) "
        "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
        (
            opportunity_id,
            title,
            parts.get("summary"),
            parts.get("body"),
            parts.get("transcript"),
            _at(8, day),
        ),
    )
    return row["id"]


def _call(name: str, tool_input: dict, allowlist=ALL) -> dict:
    outcome = dispatch(name, tool_input, allowlist)
    assert not outcome.is_error, outcome.content
    return json.loads(outcome.content)


# ── the dispatcher ────────────────────────────────────────────────────────────


def test_a_tool_off_the_allowlist_is_refused_as_a_result() -> None:
    outcome = dispatch("get_profile", {}, allowlist=["list_opportunities"])
    assert outcome.is_error and outcome.error == "not_allowed"


def test_an_unknown_tool_is_an_error_result() -> None:
    outcome = dispatch("delete_everything", {}, allowlist=["delete_everything"])
    assert outcome.is_error and outcome.error == "unknown_tool"


def test_invalid_input_is_an_error_result_not_an_exception() -> None:
    outcome = dispatch("get_note", {"note_id": "seven", "part": "summary"}, ALL)
    assert outcome.is_error and outcome.error == "invalid_input"
    outcome = dispatch("get_note", {"note_id": 1, "part": "summary", "extra": 1}, ALL)
    assert outcome.error == "invalid_input"


def test_a_missing_row_is_an_error_result() -> None:
    outcome = dispatch("get_opportunity", {"opportunity_id": 999}, ALL)
    assert outcome.is_error and outcome.error == "tool_error"
    assert "999" in outcome.content


def test_an_exception_inside_a_tool_is_an_error_result(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args, **kwargs):
        raise RuntimeError("voyage is down")

    monkeypatch.setattr(agent_tools.retrieval, "retrieve", broken)
    outcome = dispatch("search_notes", {"query": "kafka"}, ALL)
    assert outcome.is_error and outcome.error == "exception"
    assert "voyage is down" in outcome.content


def test_definitions_show_only_the_allowlist() -> None:
    names = [d["name"] for d in agent_tools.definitions(["get_note", "list_opportunities"])]
    assert names == ["list_opportunities", "get_note"]  # registry order
    with pytest.raises(ValueError):
        agent_tools.definitions(["no_such_tool"])


# ── the schemas the model reads ───────────────────────────────────────────────


@pytest.mark.parametrize("tool", agent_tools.TOOLS.values(), ids=lambda t: t.name)
def test_each_schema_matches_its_input_model(tool: agent_tools.Tool) -> None:
    """Hand-written schema, Pydantic validation — this keeps them one shape."""
    schema = tool.input_schema
    assert set(schema["properties"]) == set(tool.input_model.model_fields)
    required = {n for n, f in tool.input_model.model_fields.items() if f.is_required()}
    assert set(schema["required"]) == required
    assert schema["additionalProperties"] is False


def test_stages_are_described_from_the_enum() -> None:
    """The 0d rename must edit one place: every stage and meaning comes from
    `enums`, none is typed into a description."""
    tool = agent_tools.TOOLS["list_opportunities"]
    assert tool.input_schema["properties"]["status"]["enum"] == [s.value for s in Status]
    for status, meaning in STATUS_MEANINGS.items():
        assert f"{status.value} = {meaning}" in tool.description


# ── list ──────────────────────────────────────────────────────────────────────


def test_list_defaults_to_open_stages_with_days_quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ledger, "today", lambda: _at(8, 16).date())
    talking = _opportunity("Acme", status="interviewing")
    _note(talking, "screen", day=4, summary="s")
    closed = _opportunity("Globex", status="not_selected")

    result = _call("list_opportunities", {})
    ids = [row["opportunity_id"] for row in result["opportunities"]]
    assert ids == [talking] and closed not in ids
    row = result["opportunities"][0]
    assert row["last_inbound"] == "2026-08-04" and row["last_outbound"] is None
    assert row["ball_in_court"] == "us"
    assert result["as_of"] == "2026-08-16"

    everything = _call("list_opportunities", {"include_closed": True})
    assert {r["opportunity_id"] for r in everything["opportunities"]} == {talking, closed}


def test_quiet_counts_from_creation_when_nobody_ever_replied() -> None:
    """Days quiet is computed by the database against its own current_date, so
    the test pins the RELATIONSHIP between filter and number, not a date."""
    never = _opportunity("Initech", status="bookmark")
    db.execute("UPDATE opportunities SET created_at = current_date - 20 WHERE id = %s", (never,))
    recent = _opportunity("Acme", status="screening")
    db.execute(
        "INSERT INTO notes (opportunity_id, title, occurred_at) "
        "VALUES (%s, 'call', current_date - 2)",
        (recent,),
    )

    rows = {r["opportunity_id"]: r for r in _call("list_opportunities", {})["opportunities"]}
    assert rows[never]["days_quiet"] == 20 and rows[never]["has_contact"] is False
    assert rows[recent]["days_quiet"] == 2

    quiet = _call("list_opportunities", {"min_days_quiet": 7})["opportunities"]
    assert [r["opportunity_id"] for r in quiet] == [never]
    contacted = _call("list_opportunities", {"has_contact": True})["opportunities"]
    assert [r["opportunity_id"] for r in contacted] == [recent]


def test_the_owners_own_mail_does_not_reset_days_quiet() -> None:
    """`017_mail_direction_fix.md` P3: the agent suggested a follow-up the owner had
    sent the day before. Quiet is the EMPLOYER's silence, so mail carrying
    Gmail's SENT label is outbound and leaves `days_quiet` where it was."""
    nudged = _opportunity("Acme", status="screening")
    db.execute(
        "INSERT INTO notes (opportunity_id, title, occurred_at) "
        "VALUES (%s, 'call', current_date - 10)",
        (nudged,),
    )
    cold = _opportunity("Globex", status="applied")
    db.execute("UPDATE opportunities SET created_at = current_date - 30 WHERE id = %s", (cold,))
    for opp, days_ago, labels in (
        (nudged, 1, ["SENT"]),  # the follow-up, after the call
        (cold, 3, ["SENT"]),  # a cold outbound nobody answered
        (cold, 20, ["INBOX"]),  # an inbound message, before it
    ):
        db.execute(
            "INSERT INTO emails (opportunity_id, subject, occurred_at, labels) "
            "VALUES (%s, 'hi', current_date - %s, %s)",
            (opp, days_ago, labels),
        )

    rows = {r["id"]: r for r in ledger.load()}
    today = ledger.today()

    assert rows[nudged]["days_quiet"] == 10
    assert rows[nudged]["last_inbound"].date() == today - timedelta(days=10)
    assert rows[nudged]["last_outbound"].date() == today - timedelta(days=1)
    # Chat's column is unchanged: it still means either direction.
    assert rows[nudged]["last_contact"] == rows[nudged]["last_outbound"]

    assert rows[cold]["days_quiet"] == 20
    assert rows[cold]["last_outbound"].date() == today - timedelta(days=3)

    quiet = {r["id"] for r in ledger.load(min_days_quiet=7)}
    assert {nudged, cold} <= quiet


def test_ball_in_court_says_whose_turn_it_is_and_filters_on_the_same_rule() -> None:
    """`them` only when the user's mail is newer than anything the employer
    said. The filter and the reported value are one SQL expression."""
    waiting = _opportunity("Acme", status="screening")  # we wrote last
    replied = _opportunity("Globex", status="screening")  # they answered
    cold = _opportunity("Initech", status="applied")  # we wrote, never answered
    silent = _opportunity("Northwind", status="bookmark")  # nobody, ever
    for opp, days_ago, labels in (
        (waiting, 5, ["INBOX"]),
        (waiting, 1, ["SENT"]),
        (replied, 5, ["SENT"]),
        (replied, 1, ["INBOX"]),
        (cold, 3, ["SENT"]),
    ):
        db.execute(
            "INSERT INTO emails (opportunity_id, subject, occurred_at, labels) "
            "VALUES (%s, 'hi', current_date - %s, %s)",
            (opp, days_ago, labels),
        )

    result = _call("list_opportunities", {})
    turn = {r["opportunity_id"]: r["ball_in_court"] for r in result["opportunities"]}
    assert turn == {waiting: "them", replied: "us", cold: "them", silent: "us"}
    since = {r["opportunity_id"]: r["days_since_outbound"] for r in result["opportunities"]}
    assert since == {waiting: 1, replied: 5, cold: 3, silent: None}

    theirs = _call("list_opportunities", {"ball_in_court": "them"})["opportunities"]
    assert {r["opportunity_id"] for r in theirs} == {waiting, cold}
    ours = _call("list_opportunities", {"ball_in_court": "us", "min_days_quiet": 0})
    assert {r["opportunity_id"] for r in ours["opportunities"]} == {replied, silent}


def test_company_narrows_by_name_substring_and_composes_with_stages() -> None:
    """Run 2 read the whole 19.6K-char pipeline list to find one employer. The
    filter is a substring because the model has the user's spelling, not ours."""
    acme_open = _opportunity("Acme Robotics", status="interviewing")
    acme_closed = _opportunity("Acme Robotics", status="not_selected")
    _opportunity("Globex", status="interviewing")

    open_only = _call("list_opportunities", {"company": "acme"})["opportunities"]
    assert [r["opportunity_id"] for r in open_only] == [acme_open]
    both = _call("list_opportunities", {"company": "ACME", "include_closed": True})
    assert {r["opportunity_id"] for r in both["opportunities"]} == {acme_open, acme_closed}


def test_company_wildcards_match_literally() -> None:
    _opportunity("Initech", status="interviewing")
    assert _call("list_opportunities", {"company": "%"})["count"] == 0
    assert _call("list_opportunities", {"company": "_nitech"})["count"] == 0


def test_reference_rows_are_never_listed() -> None:
    _opportunity(None, kind="reference")
    assert _call("list_opportunities", {"include_closed": True})["count"] == 0


# ── index ─────────────────────────────────────────────────────────────────────


def test_get_opportunity_is_an_index_with_no_note_text() -> None:
    opp = _opportunity("Acme", status="interviewing", jd_text="x" * 500)
    note = _note(opp, "screen", day=4, summary="SECRET SUMMARY", transcript="t" * 9000)

    result = _call("get_opportunity", {"opportunity_id": opp})
    assert result["company"] == "Acme" and result["jd_text_chars"] == 500
    assert result["notes"] == [
        {
            "note_id": note,
            "kind": "note",
            "title": "screen",
            "occurred_at": "2026-08-04",
            "summary_chars": len("SECRET SUMMARY"),
            "body_chars": 0,
            "transcript_chars": 9000,
        }
    ]
    assert "SECRET SUMMARY" not in json.dumps(result)


def test_get_profile_indexes_the_reference_documents() -> None:
    reference = _opportunity(None, kind="reference")
    resume = _note(reference, "resume", day=1, body="Backend engineer.")
    _note(_opportunity("Acme"), "screen", day=2, summary="s")

    docs = _call("get_profile", {})["documents"]
    assert [d["note_id"] for d in docs] == [resume]
    assert docs[0]["body_chars"] == len("Backend engineer.")
    assert "text" not in docs[0]


# ── detail ────────────────────────────────────────────────────────────────────


def test_a_long_part_is_read_in_windows_that_say_so() -> None:
    transcript = "a" * TEXT_CAP + "b" * 100
    note = _note(_opportunity("Acme"), "loop", day=5, transcript=transcript)

    first = _call("get_note", {"note_id": note, "part": "transcript"})
    assert first["truncated"] is True and first["next_offset"] == TEXT_CAP
    assert first["chars"] == len(transcript) and set(first["text"]) == {"a"}

    rest = _call("get_note", {"note_id": note, "part": "transcript", "offset": TEXT_CAP})
    assert rest["truncated"] is False and rest["next_offset"] is None
    assert rest["text"] == "b" * 100


def test_a_short_part_is_whole_and_says_so() -> None:
    note = _note(_opportunity("Acme"), "screen", day=4, summary="short")
    result = _call("get_note", {"note_id": note, "part": "summary"})
    assert result["text"] == "short" and result["truncated"] is False


def test_an_empty_part_or_a_bad_offset_is_an_error_result() -> None:
    note = _note(_opportunity("Acme"), "screen", day=4, summary="short")
    assert dispatch("get_note", {"note_id": note, "part": "transcript"}, ALL).is_error
    assert dispatch("get_note", {"note_id": note, "part": "summary", "offset": 99}, ALL).is_error


def test_get_jd_returns_text_in_windows_or_falls_back_to_the_url() -> None:
    with_text = _opportunity("Acme", jd_text="j" * (TEXT_CAP + 1), jd_url="https://acme.example/jd")
    result = _call("get_jd", {"opportunity_id": with_text})
    assert result["truncated"] is True and result["jd_url"] == "https://acme.example/jd"

    url_only = _opportunity("Globex", jd_url="https://globex.example/jd")
    assert _call("get_jd", {"opportunity_id": url_only}) == {
        "opportunity_id": url_only,
        "jd_url": "https://globex.example/jd",
        "jd_text": None,
    }


# ── mail: list_emails / get_email (026 S4) ────────────────────────────────────


def _mail(opportunity_id: int | None, day: int, subject: str, **columns) -> int:
    names = ["opportunity_id", "subject", "occurred_at", *columns]
    row = db.execute(
        f"INSERT INTO emails ({', '.join(names)}) "
        f"VALUES ({', '.join(['%s'] * len(names))}) RETURNING id",
        (opportunity_id, subject, _at(8, day), *columns.values()),
    )
    return row["id"]


def test_list_emails_is_an_index_with_direction_and_no_bodies() -> None:
    opp = _opportunity("Acme", status="bookmark")
    sent = _mail(
        opp,
        3,
        "Application: Staff Engineer",
        labels=["SENT"],
        from_addr="me@home.example",
        to_addrs=["sam.ortiz@acme.example"],
        body="Please find my application attached.",
    )
    reply = _mail(
        opp,
        5,
        "Re: Application: Staff Engineer",
        labels=["INBOX"],
        from_name="Sam Ortiz",
        from_addr="sam.ortiz@acme.example",
        body="Thanks — let's set up a call.",
    )
    _mail(_opportunity("Globex"), 6, "elsewhere")

    result = _call("list_emails", {"opportunity_id": opp})
    assert result["count"] == 2 and result["truncated"] is False
    newest, oldest = result["emails"]
    assert newest == {
        "email_id": reply,
        "date": "2026-08-05",
        "direction": "in",
        "counterpart": "Sam Ortiz",
        "subject": "Re: Application: Staff Engineer",
        "body_chars": len("Thanks — let's set up a call."),
    }
    # Mail the owner sent names its recipients, not the owner (P4).
    assert oldest["email_id"] == sent and oldest["direction"] == "out"
    assert oldest["counterpart"] == "sam.ortiz@acme.example"
    assert "application attached" not in json.dumps(result)


def test_list_emails_caps_the_index_and_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_tools, "EMAIL_INDEX_CAP", 2)
    opp = _opportunity("Acme")
    for day in (1, 2, 3):
        _mail(opp, day, f"update {day}")
    result = _call("list_emails", {"opportunity_id": opp})
    assert result["count"] == 3 and result["truncated"] is True
    assert [e["subject"] for e in result["emails"]] == ["update 3", "update 2"]

    assert dispatch("list_emails", {"opportunity_id": 999}, ALL).is_error


def test_get_email_reads_a_body_in_windows_that_say_so() -> None:
    opp = _opportunity("Acme")
    long = _mail(opp, 4, "Offer details", body="x" * (TEXT_CAP + 10), labels=["INBOX"])
    first = _call("get_email", {"email_id": long})
    assert first["truncated"] is True and first["next_offset"] == TEXT_CAP
    assert first["direction"] == "in" and first["preview_only"] is False
    rest = _call("get_email", {"email_id": long, "offset": TEXT_CAP})
    assert rest["text"] == "x" * 10 and rest["truncated"] is False


def test_get_email_falls_back_to_the_preview_and_refuses_unplaced_mail() -> None:
    opp = _opportunity("Acme")
    thin = _mail(opp, 4, "Quick question", snippet="Are you free Thursday?")
    result = _call("get_email", {"email_id": thin})
    assert result["text"] == "Are you free Thursday?" and result["preview_only"] is True

    triage = _mail(None, 4, "Unrouted", body="not pipeline mail yet", triage_status="unrouted")
    outcome = dispatch("get_email", {"email_id": triage}, ALL)
    assert outcome.is_error and "not attached" in outcome.content
    assert dispatch("get_email", {"email_id": 999}, ALL).is_error
    assert dispatch("get_email", {"email_id": thin, "offset": 500}, ALL).is_error


# ── search ────────────────────────────────────────────────────────────────────


def test_search_carries_note_ids_and_narrows_to_one_opportunity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = []

    def fake_retrieve(query_text, k, scope=None):
        seen.append((query_text, k, scope))
        return [
            RetrievedChunk(id=1, note_id=7, opportunity_id=3, content="Kafka", similarity=0.81234)
        ]

    monkeypatch.setattr(agent_tools.retrieval, "retrieve", fake_retrieve)
    result = _call("search_notes", {"query": "kafka", "opportunity_id": 3})
    assert result == {
        "results": [{"note_id": 7, "opportunity_id": 3, "similarity": 0.812, "excerpt": "Kafka"}]
    }
    assert seen[0][2].opportunity_ids == (3,)

    _call("search_notes", {"query": "kafka"})
    assert seen[1][2] is None


# ── batch: review_pipeline (026 S2) ───────────────────────────────────────────


def test_review_pipeline_returns_a_whole_stage_with_newest_summaries() -> None:
    """The point of the rung: one call says where every role in the stage
    stands, so the model does not open them one by one (agent run 9)."""
    acme = _opportunity("Acme", status="interviewing")
    _note(acme, "recruiter screen", day=1, summary="screen went well")
    _note(acme, "hiring manager", day=5, summary="HM round; panel next")
    _note(acme, "panel", day=9, summary="panel done; decision Friday", transcript="t" * 50)
    globex = _opportunity("Globex", status="interviewing")
    other_stage = _opportunity("Initech", status="screening")

    result = _call("review_pipeline", {"status": "interviewing"})
    assert result["status"] == "interviewing" and result["count"] == 2
    rows = {r["opportunity_id"]: r for r in result["opportunities"]}
    assert set(rows) == {acme, globex} and other_stage not in rows

    newest = rows[acme]["newest_notes"]
    assert [n["title"] for n in newest] == ["panel", "hiring manager", "recruiter screen"]
    # Two summaries for this stage; the third note is indexed, not summarised.
    assert newest[0]["summary"] == "panel done; decision Friday"
    assert newest[1]["summary"] == "HM round; panel next"
    assert "summary" not in newest[2]
    # Never a body or transcript on this rung.
    assert "t" * 50 not in json.dumps(result)
    assert rows[globex]["newest_notes"] == [] and rows[globex]["note_count"] == 0


def test_review_pipeline_says_whether_the_mail_is_current() -> None:
    """Quiet is only quiet if the mail is synced (026 S3). The brief is not
    refused when it is not — a person is reading — but it is told."""
    _opportunity("Acme", status="applied")
    db.execute("DELETE FROM sync_state")
    result = _call("review_pipeline", {"status": "applied"})
    assert result["mail_stale"] is True and result["mail_synced_at"] is None

    db.execute(
        "INSERT INTO sync_state (source, last_started_at, last_success_at) "
        "VALUES ('gmail', now(), now())"
    )
    try:
        result = _call("review_pipeline", {"status": "applied"})
        assert result["mail_stale"] is False and result["mail_synced_at"] is not None
    finally:
        db.execute("DELETE FROM sync_state")


def test_review_pipeline_gives_less_detail_further_down_the_pipeline() -> None:
    screening = _opportunity("Acme", status="screening")
    _note(screening, "first", day=1, summary="older")
    _note(screening, "second", day=2, summary="newer")
    applied = _opportunity("Globex", status="applied")
    _note(applied, "application", day=3, summary="sent it")

    s = _call("review_pipeline", {"status": "screening"})["opportunities"][0]["newest_notes"]
    assert s[0]["summary"] == "newer" and "summary" not in s[1]

    a = _call("review_pipeline", {"status": "applied"})["opportunities"][0]["newest_notes"]
    assert a == [
        {
            "note_id": a[0]["note_id"],
            "kind": a[0]["kind"],
            "title": "application",
            "occurred_at": "2026-08-03",
        }
    ]


def test_review_pipeline_caps_each_summary_and_says_so() -> None:
    opp = _opportunity("Acme", status="interviewing")
    long = "x" * (agent_tools.REVIEW_SUMMARY_CAP + 100)
    _note(opp, "long", day=1, summary=long)

    note = _call("review_pipeline", {"status": "interviewing"})["opportunities"][0]["newest_notes"][
        0
    ]
    assert len(note["summary"]) == agent_tools.REVIEW_SUMMARY_CAP
    assert note["summary_truncated"] is True and note["summary_chars"] == len(long)


def test_review_pipeline_shows_contacts_and_pending_suggestions_only() -> None:
    opp = _opportunity("Acme", status="screening")
    sam = db.execute(
        "INSERT INTO contacts (name, title) VALUES ('Sam Ortiz', 'Recruiter') RETURNING id"
    )
    dana = db.execute("INSERT INTO contacts (name) VALUES ('Dana Whitfield') RETURNING id")
    for contact in (sam, dana):
        db.execute(
            "INSERT INTO opportunity_contacts (opportunity_id, contact_id) VALUES (%s, %s)",
            (opp, contact["id"]),
        )
    db.execute("UPDATE opportunities SET primary_contact_id = %s WHERE id = %s", (sam["id"], opp))
    for kind, status in (("follow_up", "pending"), ("prep", "done")):
        db.execute(
            "INSERT INTO agent_suggestions "
            "(opportunity_id, kind, dedup_key, title, rationale, status) "
            "VALUES (%s, %s, %s, %s, 'r', %s)",
            (opp, kind, kind, f"{kind} title", status),
        )

    row = _call("review_pipeline", {"status": "screening"})["opportunities"][0]
    assert row["contacts"] == [
        {"contact_id": sam["id"], "name": "Sam Ortiz", "title": "Recruiter", "primary": True},
        {"contact_id": dana["id"], "name": "Dana Whitfield", "title": None},
    ]
    assert [(s["kind"], s["title"]) for s in row["pending_suggestions"]] == [
        ("follow_up", "follow_up title")
    ]


def test_entered_status_at_is_the_move_into_the_current_status_not_creation() -> None:
    """026 decision 1: a role bookmarked long ago and applied to recently is
    recently in `applied`, though `days_quiet` (from creation) is long."""
    moved = _opportunity("Acme", status="applied")
    db.execute("UPDATE opportunities SET created_at = current_date - 90 WHERE id = %s", (moved,))
    for from_status, to_status, days_ago in (
        (None, "bookmark", 90),
        ("bookmark", "applied", 10),
        ("applied", "screening", 5),
        ("screening", "applied", 2),  # back again: the NEWEST move in counts
    ):
        db.execute(
            "INSERT INTO status_changes (opportunity_id, from_status, to_status, changed_at) "
            "VALUES (%s, %s, %s, current_date - %s)",
            (moved, from_status, to_status, days_ago),
        )
    never_moved = _opportunity("Globex", status="applied")
    db.execute(
        "UPDATE opportunities SET created_at = current_date - 30 WHERE id = %s", (never_moved,)
    )

    rows = {r["id"]: r for r in ledger.load()}
    today = ledger.today()
    assert rows[moved]["days_quiet"] == 90  # unchanged: quiet is not about status
    assert rows[moved]["entered_status_at"].date() == today - timedelta(days=2)
    assert rows[never_moved]["entered_status_at"].date() == today - timedelta(days=30)
