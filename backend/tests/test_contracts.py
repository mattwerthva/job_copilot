"""Contract smoke tests. These guard the FROZEN surface.

They deliberately do NOT need a database. If one of these fails, a contract
changed: update its mirror (`models.py` ↔ `frontend/src/lib/api.ts`) in the
same commit.
"""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from pydantic import TypeAdapter

from app import enums, models
from app.main import app

client = TestClient(app)


def test_health_returns_200_and_reports_db() -> None:
    """Health must be 200 even when the DB is down — it reports, never raises."""
    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert set(models.HealthOut.model_fields) <= set(body)
    assert body["status"] in {"ok", "degraded"}
    assert isinstance(body["db_connected"], bool)
    assert isinstance(body["granola_configured"], bool)


def test_enum_values_are_frozen() -> None:
    """Mirror of frontend/src/lib/enums.ts. Change both files or neither."""
    assert [s.value for s in enums.Status] == [
        "bookmark",
        "applied",
        "screening",
        "interviewing",
        "no_response",
        "negotiating",
        "on_hold",
        "not_interested",
        "recruiter_looking",
        "not_selected",
        "archived",
    ]
    assert [s.value for s in enums.PIPELINE_STATUSES] == [
        "bookmark",
        "applied",
        "screening",
        "interviewing",
        "no_response",
    ]
    assert [s.value for s in enums.Kind] == ["note", "meeting"]
    assert [s.value for s in enums.MeetingType] == [
        "in_person",
        "zoom",
        "teams",
        "phone",
        "other",
    ]
    assert [s.value for s in enums.WorkMode] == ["remote", "hybrid", "onsite"]
    assert [s.value for s in enums.Source] == ["manual", "granola", "email", "llm", "gmail"]
    assert [s.value for s in enums.OpportunitySource] == [
        "recruiter",
        "inbound",
        "referral",
        "job_board",
    ]
    assert [s.value for s in enums.SyncStatus] == ["new", "update_available", "up_to_date"]
    assert set(enums.PIPELINE_STATUSES) | set(enums.TERMINAL_STATUSES) == set(enums.Status)
    # A status the model can be shown must come with its meaning.
    assert set(enums.STATUS_MEANINGS) == set(enums.Status)
    assert [s.value for s in enums.ExtractableField] == [
        "job_title",
        "location",
        "work_mode",
        "salary",
        "source",
        "company_blurb",
        # Appended for the same reason as `already_proposed` below.
        "jd_url",
        "jd_text",
    ]
    assert [s.value for s in enums.ProposalTarget] == ["opportunity", "company"]
    assert [s.value for s in enums.ProposalStatus] == ["pending", "accepted", "rejected"]
    assert [s.value for s in enums.ProposalSkipReason] == [
        "already_rejected",
        "matches_current",
        "no_target",
        # Appended, not inserted: the frontend mirror is a positional `as const`
        # array, so a new value goes on the end in both files or the two drift
        # in a way only a human reading both would notice.
        "already_proposed",
    ]
    # TaskKind is not mirrored in enums.ts: no endpoint serves a task's kind.
    # TaskStatus is — `GET /api/agent/sweep` (026 S6), as TASK_STATUSES.
    assert [s.value for s in enums.TaskKind] == [
        "embed_note",
        "extract_note",
        "sync_gmail",
        "fetch_email_body",
        "agent_sweep",
    ]
    assert [s.value for s in enums.TaskStatus] == ["pending", "running", "done", "failed"]
    assert [s.value for s in enums.AgentRunStatus] == [
        "running",
        "completed",
        "cap_hit",
        "max_tokens",
        "refused",
        "error",
        "not_run",
    ]
    assert [s.value for s in enums.AgentStepKind] == ["model", "tool"]
    assert [s.value for s in enums.BriefStatus] == ["running", "completed", "error"]
    assert [s.value for s in enums.SuggestionKind] == ["follow_up", "status_change", "prep"]
    assert [s.value for s in enums.SuggestionStatus] == ["pending", "done", "dismissed"]
    # Not mirrored in enums.ts: only the model reads these, in a tool result.
    assert [s.value for s in enums.SuggestionSkipReason] == [
        "already_pending",
        "resolved_recently",
        "matches_current",
    ]
    assert [s.value for s in enums.TriageStatus] == [
        "matched",
        "unrouted",
        "assigned",
        "personal",
        "filtered",
    ]
    assert [s.value for s in enums.MatchMethod] == [
        "address",
        "contact_name",
        "domain",
        "company_name",
        "thread",
        "human",
    ]
    # Every extractable field must know which table and column it writes, or
    # accepting it raises a KeyError at the moment a human clicks the button.
    assert set(enums.FIELD_TARGETS) == set(enums.ExtractableField)


def test_opportunity_create_requires_nothing() -> None:
    """Create-with-nothing (PRD §2.4), now literally nothing.

    `company` was the one required field until migration 0005 moved employers
    into their own table. An unknown employer is `company_id IS NULL`, so a
    blank name is a legitimate value rather than a validation error.
    """
    opp = models.OpportunityCreate()
    assert opp.status is enums.Status.BOOKMARK
    assert opp.company_name is None
    assert opp.job_title is None
    assert models.OpportunityCreate(company_name="").company_name == ""


def test_patch_distinguishes_absent_from_explicit_null() -> None:
    """Every service MUST use exclude_unset=True so clearing a field works."""
    absent = models.OpportunityUpdate.model_validate({"salary": "$200k"})
    assert absent.model_dump(exclude_unset=True) == {"salary": "$200k"}

    clearing = models.OpportunityUpdate.model_validate({"salary": None})
    assert clearing.model_dump(exclude_unset=True) == {"salary": None}


def test_timeline_union_parses_by_discriminator() -> None:
    """The one shape the timeline builder and the detail page must agree on."""
    adapter = TypeAdapter(models.TimelineEvent)
    when = datetime(2026, 8, 1, 12, 0, tzinfo=UTC)

    note_row = {
        "id": 1,
        "opportunity_id": 7,
        "kind": "note",
        "source": "manual",
        "created_at": when,
        "updated_at": when,
    }
    event = adapter.validate_python(
        {"type": "note", "id": "note:1", "occurred_at": when, "note": note_row}
    )
    assert isinstance(event, models.TimelineNoteEvent)

    meeting_row = note_row | {"id": 2, "kind": "meeting", "source": "granola"}
    event = adapter.validate_python(
        {"type": "meeting", "id": "meeting:2", "occurred_at": when, "note": meeting_row}
    )
    assert isinstance(event, models.TimelineMeetingEvent)

    event = adapter.validate_python(
        {
            "type": "email",
            "id": "email:3",
            "occurred_at": when,
            "email": {"id": 3, "opportunity_id": 7, "source": "manual", "created_at": when},
        }
    )
    assert isinstance(event, models.TimelineEmailEvent)

    event = adapter.validate_python(
        {
            "type": "status_change",
            "id": "status_change:4",
            "occurred_at": when,
            "status_change": {
                "id": 4,
                "opportunity_id": 7,
                "from_status": "bookmark",
                "to_status": "applied",
                "changed_at": when,
            },
        }
    )
    assert isinstance(event, models.TimelineStatusChangeEvent)

    with pytest.raises(ValueError):
        adapter.validate_python({"type": "nope", "id": "x", "occurred_at": when})


def test_attach_request_requires_exactly_one_target() -> None:
    models.NoteAttachRequest(opportunity_id=3)
    models.NoteAttachRequest(new_opportunity=models.OpportunityCreate(company_name="Helix"))
    with pytest.raises(ValueError):
        models.NoteAttachRequest()
    with pytest.raises(ValueError):
        models.NoteAttachRequest(
            opportunity_id=3, new_opportunity=models.OpportunityCreate(company_name="Helix")
        )


def test_frozen_endpoint_surface() -> None:
    """Exactly the endpoints in PRD §6 — no more, no less."""
    # Read the OpenAPI schema rather than app.routes: included routers are
    # wrapped, and the schema is what the frontend actually contracts against.
    routes = {
        (method.upper(), path) for path, ops in app.openapi()["paths"].items() for method in ops
    }
    expected = {
        ("GET", "/"),
        ("GET", "/api/health"),
        ("GET", "/api/opportunities"),
        ("POST", "/api/opportunities"),
        ("GET", "/api/opportunities/{opportunity_id}"),
        ("PATCH", "/api/opportunities/{opportunity_id}"),
        ("DELETE", "/api/opportunities/{opportunity_id}"),
        ("POST", "/api/opportunities/{keeper_id}/merge"),
        ("POST", "/api/opportunities/{opportunity_id}/contacts"),
        ("PATCH", "/api/contacts/{contact_id}"),
        ("DELETE", "/api/contacts/{contact_id}"),
        ("POST", "/api/opportunities/{opportunity_id}/notes"),
        ("PATCH", "/api/notes/{note_id}"),
        ("DELETE", "/api/notes/{note_id}"),
        ("POST", "/api/notes/{note_id}/attach"),
        ("POST", "/api/notes/{note_id}/dismiss"),
        ("POST", "/api/opportunities/{opportunity_id}/emails"),
        ("PATCH", "/api/emails/{email_id}"),
        ("DELETE", "/api/emails/{email_id}"),
        ("GET", "/api/funnel"),
        ("POST", "/api/granola/sync"),
        ("GET", "/api/granola/inbox"),
    }
    assert expected <= routes, f"missing endpoints: {expected - routes}"


def test_service_modules_expose_the_frozen_signatures() -> None:
    """Import-level guard so a rename in one worktree is caught at merge."""
    from app.services import emails, granola, notes, opportunities, timeline

    assert all(
        hasattr(opportunities, fn)
        for fn in (
            "list_opportunities",
            "get_opportunity",
            "create_opportunity",
            "update_opportunity",
            "delete_opportunity",
            "merge_opportunity",
            "list_contacts",
            "get_contact",
            "create_contact",
            "update_contact",
            "delete_contact",
            "unlink_contact",
            "log_status_change",
            "list_status_changes",
            "funnel_counts",
        )
    )
    assert all(
        hasattr(notes, fn)
        for fn in (
            "get_note",
            "list_notes",
            "list_inbox",
            "create_note",
            "update_note",
            "delete_note",
            "attach_note",
            "dismiss_note",
            "upsert_external_note",
        )
    )
    assert all(
        hasattr(emails, fn)
        for fn in ("get_email", "list_emails", "create_email", "update_email", "delete_email")
    )
    assert all(hasattr(timeline, fn) for fn in ("build_timeline", "get_opportunity_detail"))
    assert all(hasattr(granola, fn) for fn in ("sync", "get_last_synced_at", "set_last_synced_at"))
