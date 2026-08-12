"""The merged activity timeline + the opportunity-detail payload.  OWNER: WP1.2.

FROZEN SIGNATURES (WP0.2) — fill the bodies, do not change names/args/returns.

This module exists so the composition of three domains lives in ONE place with
no import cycle: it imports `opportunities`, `notes` and `emails`; none of them
import it. The router for `GET /api/opportunities/{id}` calls
`get_opportunity_detail` from here.

Note on `emails`: WP1.3 owns `services/emails.py` and builds it concurrently
with this WP, so this module does NOT call its functions (they may still be
`NotImplementedError` stubs while this lands). Instead it reads the `emails`
table directly with its own SQL below — the table shape is the frozen
contract (`schema.sql`), which is safe to depend on.
"""

from app.db import query
from app.enums import Kind, TimelineEventType
from app.models import (
    EmailOut,
    OpportunityDetail,
    TimelineEmailEvent,
    TimelineEvent,
    TimelineMeetingEvent,
    TimelineNoteEvent,
    TimelineStatusChangeEvent,
)
from app.services import notes as notes_service
from app.services import opportunities as opportunities_service

_EMAILS_SQL = """
    SELECT * FROM emails
    WHERE opportunity_id = %s
    ORDER BY COALESCE(occurred_at, created_at) DESC, id DESC
"""


def _list_emails_for_timeline(opportunity_id: int) -> list[EmailOut]:
    """Read `emails` directly (see module docstring) — may legitimately be empty."""
    rows = query(_EMAILS_SQL, (opportunity_id,))
    return [EmailOut(**row) for row in rows]


def build_timeline(opportunity_id: int) -> list[TimelineEvent]:
    """Merge `notes` + `emails` + `status_changes` into one ordered feed.

    Returns the discriminated union defined in `models.py` (`TimelineEvent`).

    Mapping — one variant per source row:
      notes,  kind='note'    → TimelineNoteEvent          id="note:<row id>"
      notes,  kind='meeting' → TimelineMeetingEvent       id="meeting:<row id>"
      emails                 → TimelineEmailEvent         id="email:<row id>"
      status_changes         → TimelineStatusChangeEvent  id="status_change:<row id>"

    Effective date (`occurred_at` on the envelope), which is also the sort key:
      note / meeting → COALESCE(notes.occurred_at,  notes.created_at)
      email          → COALESCE(emails.occurred_at, emails.created_at)
      status_change  → status_changes.changed_at

    Ordering: NEWEST FIRST. Ties break by `type` then row id DESC so the output
    is deterministic (tests assert on it).

    Excludes dismissed notes. Only rows whose `opportunity_id` matches are
    included — unassigned inbox items never appear in a timeline.
    """
    # `list_notes(opportunity_id=...)` already excludes dismissed rows and
    # unassigned (opportunity_id IS NULL) rows by construction.
    note_rows = notes_service.list_notes(opportunity_id, include_dismissed=False)
    status_rows = opportunities_service.list_status_changes(opportunity_id)
    email_rows = _list_emails_for_timeline(opportunity_id)

    # (sort_key, event) pairs; sort_key sorts ASCENDING to the desired order:
    #   -occurred_at.timestamp()  → newest occurred_at first
    #   type value (str, asc)     → deterministic tie-break by discriminator
    #   -row id                   → newest row first within a tie
    keyed: list[tuple[tuple[float, str, int], TimelineEvent]] = []

    for note in note_rows:
        occurred_at = note.occurred_at or note.created_at
        if note.kind == Kind.MEETING:
            event: TimelineEvent = TimelineMeetingEvent(
                id=f"meeting:{note.id}", occurred_at=occurred_at, note=note
            )
            type_value = TimelineEventType.MEETING.value
        else:
            event = TimelineNoteEvent(id=f"note:{note.id}", occurred_at=occurred_at, note=note)
            type_value = TimelineEventType.NOTE.value
        keyed.append(((-occurred_at.timestamp(), type_value, -note.id), event))

    for email in email_rows:
        occurred_at = email.occurred_at or email.created_at
        event = TimelineEmailEvent(id=f"email:{email.id}", occurred_at=occurred_at, email=email)
        keyed.append(((-occurred_at.timestamp(), TimelineEventType.EMAIL.value, -email.id), event))

    for status_change in status_rows:
        event = TimelineStatusChangeEvent(
            id=f"status_change:{status_change.id}",
            occurred_at=status_change.changed_at,
            status_change=status_change,
        )
        keyed.append(
            (
                (
                    -status_change.changed_at.timestamp(),
                    TimelineEventType.STATUS_CHANGE.value,
                    -status_change.id,
                ),
                event,
            )
        )

    keyed.sort(key=lambda pair: pair[0])
    return [event for _, event in keyed]


def get_opportunity_detail(opportunity_id: int) -> OpportunityDetail | None:
    """The whole tracker page in one response (`GET /api/opportunities/{id}`).

    Composes `opportunities.get_opportunity` + `opportunities.list_contacts` +
    `build_timeline`, and resolves `primary_contact` from
    `opportunity.primary_contact_id`. Returns None if the id is unknown so the
    router can 404.
    """
    opportunity = opportunities_service.get_opportunity(opportunity_id)
    if opportunity is None:
        return None

    contacts = opportunities_service.list_contacts(opportunity_id)
    primary_contact = None
    if opportunity.primary_contact_id is not None:
        primary_contact = opportunities_service.get_contact(opportunity.primary_contact_id)

    timeline = build_timeline(opportunity_id)

    return OpportunityDetail(
        **opportunity.model_dump(),
        contacts=contacts,
        primary_contact=primary_contact,
        timeline=timeline,
    )
