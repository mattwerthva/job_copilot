"""Pydantic request/response shapes — FROZEN CONTRACT.

Mirrored by hand in `frontend/src/lib/api.ts`. If you change a shape here,
change it there in the same commit and tell the other agents.

Conventions every implementer must follow
-----------------------------------------
* `XxxCreate`  — POST body. Required fields are genuinely required.
* `XxxUpdate`  — PATCH body. EVERY field is optional. Services MUST read it with
                 `payload.model_dump(exclude_unset=True)` so that "field absent"
                 (leave alone) is distinguishable from "field: null" (clear it).
                 Never use `exclude_none` — that would make clearing impossible.
* `XxxOut`     — response. One field per DB column, same names, same order.
                 Built with `XxxOut(**row)` straight off a psycopg dict row.
* Timestamps are timezone-aware `datetime`; JSON is ISO-8601 with an offset.
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.enums import (
    DEFAULT_OPPORTUNITY_KIND,
    AgentRunStatus,
    AgentStepKind,
    BriefStatus,
    DropReason,
    ExtractableField,
    Kind,
    MatchMethod,
    MeetingType,
    OpportunityKind,
    OpportunitySource,
    ProposalSkipReason,
    ProposalStatus,
    ProposalTarget,
    Source,
    Status,
    SuggestionKind,
    SuggestionStatus,
    SyncStatus,
    TaskKind,
    TaskStatus,
    TimelineEventType,
    TriageStatus,
    WorkMode,
)

# ═══════════════════════════════════════════════════════════════════════════
# Health
# ═══════════════════════════════════════════════════════════════════════════


class HealthOut(BaseModel):
    """`GET /api/health` — stack + db + granola-config status (PRD §6)."""

    status: Literal["ok", "degraded"]
    app_name: str
    environment: str
    db_connected: bool
    db: str  # "connected" or "unavailable: <reason>"
    granola_configured: bool  # a grn_ key is present in backend/.env
    anthropic_configured: bool  # an sk-ant- key is present in backend/.env


# ═══════════════════════════════════════════════════════════════════════════
# Contacts
# ═══════════════════════════════════════════════════════════════════════════


class ContactCreate(BaseModel):
    """`POST /api/opportunities/{id}/contacts`. Only `name` is required."""

    name: str = Field(min_length=1)
    title: str | None = None  # free text: recruiter / hiring_manager / engineer
    email: str | None = None
    phone: str | None = None
    company: str | None = None  # recruiting firm may differ from hiring company
    notes: str | None = None
    #: Convenience flag — when true the service also sets
    #: `opportunities.primary_contact_id` to the new contact. Not a DB column.
    is_primary: bool = False


class ContactUpdate(BaseModel):
    """`PATCH /api/contacts/{id}` — partial; read with `exclude_unset=True`.

    Contacts are now shared people (many-to-many with opportunities), so
    "make primary" is opportunity-scoped and lives on the opportunity, not here:
    set it via `PATCH /api/opportunities/{id}` with `primary_contact_id`.
    """

    name: str | None = None
    title: str | None = None
    email: str | None = None
    phone: str | None = None
    company: str | None = None
    notes: str | None = None


class ContactOut(BaseModel):
    """One `contacts` row — a person, reusable across opportunities."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    title: str | None = None
    email: str | None = None
    phone: str | None = None
    company: str | None = None
    notes: str | None = None


class LinkedContactOut(ContactOut):
    """A contact as listed on one opportunity: the person plus how many
    opportunities they are linked to. A contact is shared, so editing one edits
    it on every one of them; the count lets the page say so before it happens.
    """

    opportunity_count: int


# ═══════════════════════════════════════════════════════════════════════════
# Companies
# ═══════════════════════════════════════════════════════════════════════════


class CompanyCreate(BaseModel):
    """`POST /api/companies`. Only `name` is required."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1)
    url: str | None = None
    blurb: str | None = None


class CompanyUpdate(BaseModel):
    """`PATCH /api/companies/{id}` — partial; read with `exclude_unset=True`.

    Renaming here is the point of the table: one row changes and every role at
    that employer follows. Contrast `OpportunityUpdate.company_name`, which
    REPOINTS one role at a different company. Two different intents, two
    different endpoints — the UI must not conflate them.
    """

    name: str | None = Field(default=None, min_length=1)
    url: str | None = None
    blurb: str | None = None


class CompanyOut(BaseModel):
    """One `companies` row — an employer, shared by every role at it."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    url: str | None = None
    blurb: str | None = None


class CompanyListItem(CompanyOut):
    """`GET /api/companies` element — adds the blast radius of a rename.

    The typeahead shows "rename X (3 roles)" so the consequence is visible
    before the click, not discovered afterwards.
    """

    opportunity_count: int = 0


# ═══════════════════════════════════════════════════════════════════════════
# Opportunities
# ═══════════════════════════════════════════════════════════════════════════


class OpportunityCreate(BaseModel):
    """`POST /api/opportunities`.

    Create-with-nothing (PRD §2.4): NOTHING is required. `company` used to be the
    one mandatory field, but an unknown employer is now `company_id IS NULL`
    rather than the string "TBD" (migration 0005), and a recruiter ping with only
    a name attached is a legitimate row. Everything else is enriched later via
    PATCH. Creating a row also writes the first `status_changes` entry
    (from_status=NULL → to_status=status).
    """

    # Stripped before validation, so a whitespace-only company name resolves to
    # "no company" rather than creating a blank employer.
    model_config = ConfigDict(str_strip_whitespace=True)

    job_title: str | None = None
    jd_url: str | None = None
    jd_text: str | None = None
    jd_blurb: str | None = None
    salary: str | None = None  # free text: "$180k base", "TBD", a range
    location: str | None = None
    work_mode: WorkMode | None = None
    excitement: int | None = Field(default=None, ge=1, le=5)
    status: Status = Status.BOOKMARK
    #: `reference` rows hold material that is not a role (resume, skills,
    #: talking points). Excluded from the grid and funnel; see OpportunityKind.
    kind: OpportunityKind = DEFAULT_OPPORTUNITY_KIND
    source: OpportunitySource | None = None
    notes: str | None = None
    #: Convenience field — NOT a column. When given, the service resolves the
    #: employer by name (case-insensitive: reuse an existing company, else create
    #: one) and stores its id. Absent or blank means "employer unknown" —
    #: `company_id` stays NULL and the UI renders "TBD". See
    #: find_or_create_company.
    company_name: str | None = None
    #: Convenience field — NOT a column. When given, the service resolves a POC by
    #: name (case-insensitive: reuse an existing contact, else create one) and
    #: links it as this opportunity's primary contact. Optional on purpose: the
    #: Add-Opportunity UI requires it, but programmatic/AI ingest may defer it
    #: (PRD §2.4 "create with nothing, enrich over time"). See find_or_create_contact.
    poc_name: str | None = None


class OpportunityUpdate(BaseModel):
    """`PATCH /api/opportunities/{id}` — partial inline edits.

    Read with `exclude_unset=True`. If `status` is present AND differs from the
    stored value, the service MUST append a `status_changes` row in the same
    transaction (PRD §6). Passing an unchanged status logs nothing.
    """

    #: REPOINT this role at an employer, resolved by name (reuse or create).
    #: Explicit `null` clears it back to "unknown employer" — which creates and
    #: deletes nothing, because "TBD" is not a company. To RENAME an employer in
    #: place (every role follows), PATCH the company instead.
    company_name: str | None = None
    job_title: str | None = None
    jd_url: str | None = None
    jd_text: str | None = None
    jd_blurb: str | None = None
    salary: str | None = None
    location: str | None = None
    work_mode: WorkMode | None = None
    excitement: int | None = Field(default=None, ge=1, le=5)
    status: Status | None = None
    kind: OpportunityKind | None = None
    source: OpportunitySource | None = None
    primary_contact_id: int | None = None
    notes: str | None = None


class OpportunityOut(BaseModel):
    """One `opportunities` row — every column, same names, plus the joined
    employer. `company_id` is the column; `company` is the resolved row."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: OpportunityKind = DEFAULT_OPPORTUNITY_KIND
    company_id: int | None = None
    #: The resolved employer, joined in — `None` means unknown, rendered "TBD"
    #: by the frontend. Mirrors how `primary_contact` resolves
    #: `primary_contact_id`; the company's url and blurb ride along so the detail
    #: page needs no second request.
    company: CompanyOut | None = None
    job_title: str | None = None
    jd_url: str | None = None
    jd_text: str | None = None
    jd_blurb: str | None = None
    salary: str | None = None
    location: str | None = None
    work_mode: WorkMode | None = None
    excitement: int | None = None
    status: Status
    source: OpportunitySource | None = None
    primary_contact_id: int | None = None
    notes: str | None = None
    created_at: datetime
    updated_at: datetime


class OpportunityListItem(OpportunityOut):
    """`GET /api/opportunities` element — the grid row.

    Adds the resolved primary contact (the grid shows a name, not an id) and
    cheap activity counts. No timeline: that's detail-page only.
    """

    primary_contact: ContactOut | None = None
    note_count: int = 0
    email_count: int = 0


# ═══════════════════════════════════════════════════════════════════════════
# Job descriptions
# ═══════════════════════════════════════════════════════════════════════════


class JdFetchResult(BaseModel):
    """`POST /api/opportunities/{id}/jd/fetch` — the outcome of a best-effort read.

    A failure is DATA, not an exception: most job boards block automated readers
    or render the posting client-side, so `ok=False` is a normal, expected
    outcome that the UI shows next to the paste box rather than an error state.

    Nothing here is stored by the fetch itself. The text comes back for the human
    to look at and accept, because the dangerous failure is not an error — it is
    a page of navigation links quietly filed as a job description.
    """

    ok: bool
    #: The extracted text, when `ok`. Shown for approval, not yet saved.
    text: str | None = None
    #: Placeholder first-paragraph blurb derived from `text`. See jdtext.
    blurb: str | None = None
    chars: int = 0
    #: Human-readable reason, when not `ok`. Written to be read by the user.
    error: str | None = None
    #: Set alongside `ok=True` when the page looks like a sign-in wall rather
    #: than a posting. A hint for the human reading the preview, not a verdict —
    #: the text is often still usable.
    warning: str | None = None


class JdSuggestion(BaseModel):
    """A synced note that looks like it holds this role's job description.

    A PROPOSAL, never applied automatically. Matching on "JD" in a title is a
    title convention, and this project has been bitten by treating conventions
    as data (folder array position, `{company} - {POC}` parsing). The human
    accepts it; the app does not assume it.
    """

    note_id: int
    title: str | None = None
    occurred_at: datetime | None = None
    chars: int = 0


# ═══════════════════════════════════════════════════════════════════════════
# Notes & meetings (single-table inheritance)
# ═══════════════════════════════════════════════════════════════════════════


class Attendee(BaseModel):
    """One entry in `notes.attendees` (JSONB array). Both fields optional —
    Granola invites sometimes carry only an email."""

    name: str | None = None
    email: str | None = None


class NoteCreate(BaseModel):
    """`POST /api/opportunities/{id}/notes` — a manual note OR meeting.

    `kind='note'` → meeting-only fields must stay None.
    `kind='meeting'` → meeting_type / attendees / transcript may be set.
    The route supplies `opportunity_id` from the path; ingest writers pass
    opportunity_id=None to land the row in the unassigned inbox.
    """

    kind: Kind = Kind.NOTE
    contact_id: int | None = None
    title: str | None = None
    body: str | None = None
    ai_summary: str | None = None
    occurred_at: datetime | None = None

    # meeting-only
    meeting_type: MeetingType | None = None
    attendees: list[Attendee] | None = None
    transcript: str | None = None

    # provenance — manual writers leave these at the defaults
    source: Source = Source.MANUAL
    external_id: str | None = None
    source_updated_at: datetime | None = None

    # Ingest-only cache of where the source filed this note (migration 0003).
    # The id is the identity; the name is a display label refreshed each sync.
    external_folder_id: str | None = None
    external_folder_name: str | None = None
    web_url: str | None = None


class NoteUpdate(BaseModel):
    """`PATCH /api/notes/{id}` — edit, attach or detach.

    Setting `opportunity_id` attaches the note; setting it to null detaches it
    back to the inbox (PRD §6). Read with `exclude_unset=True`.
    """

    opportunity_id: int | None = None
    kind: Kind | None = None
    contact_id: int | None = None
    title: str | None = None
    body: str | None = None
    ai_summary: str | None = None
    occurred_at: datetime | None = None
    meeting_type: MeetingType | None = None
    attendees: list[Attendee] | None = None
    transcript: str | None = None
    dismissed_at: datetime | None = None


class NoteOut(BaseModel):
    """One `notes` row — covers both notes and meetings."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    opportunity_id: int | None = None  # None = unassigned inbox item
    kind: Kind
    contact_id: int | None = None
    title: str | None = None
    body: str | None = None
    ai_summary: str | None = None
    occurred_at: datetime | None = None
    meeting_type: MeetingType | None = None
    attendees: list[Attendee] | None = None
    transcript: str | None = None
    source: Source
    external_id: str | None = None
    source_updated_at: datetime | None = None
    # Where the source filed it — the leaf folder only (migration 0003).
    # For Granola these look like "{company} - {POC}", so they're a HINT about
    # which opportunity the note belongs to, never an automatic attachment.
    external_folder_id: str | None = None
    external_folder_name: str | None = None
    web_url: str | None = None
    dismissed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class FolderMatch(BaseModel):
    """An opportunity previously filed under this note's Granola folder.

    A PROPOSAL. An exact folder-id match is high confidence, but attaching is
    expensive to undo, so the human still clicks (PRD §7C). Revisit auto-attach
    once this has been right fifty times in a row.
    """

    opportunity_id: int
    label: str
    status: Status


class FolderPrefill(BaseModel):
    """Fields parsed from the folder name, to prefill a create-new form.

    Never written directly — a folder name is a hand-maintained convention, and
    this project has twice been wrong by treating one as data. See
    `app/foldername.py` for the rule and the measurement behind it.
    """

    company_name: str | None = None
    job_title: str | None = None
    poc_name: str | None = None


class InboxItem(NoteOut):
    """`GET /api/granola/inbox` element — an unassigned Granola note plus the
    badge the Sync screen renders (PRD §7C)."""

    sync_status: SyncStatus = SyncStatus.UP_TO_DATE
    #: Opportunities already filed under this note's folder. A LIST, not one
    #: value: folder → opportunity is not 1:1 (migration 0006). Empty is normal.
    folder_matches: list[FolderMatch] = Field(default_factory=list)
    #: Company / role / POC read off the folder name, for the create-new form.
    folder_prefill: FolderPrefill | None = None


class NoteAttachRequest(BaseModel):
    """`POST /api/notes/{id}/attach`.

    Exactly ONE of the two must be provided:
      * `opportunity_id`  → attach to an existing opportunity.
      * `new_opportunity` → create an opportunity first, then attach to it
                            ("Create new opportunity from this", PRD §7C).
    """

    opportunity_id: int | None = None
    new_opportunity: OpportunityCreate | None = None

    @model_validator(mode="after")
    def exactly_one(self) -> "NoteAttachRequest":
        if (self.opportunity_id is None) == (self.new_opportunity is None):
            raise ValueError("provide exactly one of opportunity_id or new_opportunity")
        return self


class NoteAttachResult(BaseModel):
    """Response for attach — the updated note plus the opportunity it landed on
    (the frontend needs the id to navigate, especially for create-new)."""

    note: NoteOut
    opportunity: OpportunityOut
    created_opportunity: bool = False


# ═══════════════════════════════════════════════════════════════════════════
# Emails (manual for MVP)
# ═══════════════════════════════════════════════════════════════════════════


class EmailCreate(BaseModel):
    """`POST /api/opportunities/{id}/emails` — manually logged email."""

    contact_id: int | None = None
    from_addr: str | None = None
    subject: str | None = None
    body: str | None = None
    notes: str | None = None  # Matt's annotation ABOUT the email
    occurred_at: datetime | None = None
    source: Source = Source.MANUAL
    external_id: str | None = None


class EmailUpdate(BaseModel):
    """`PATCH /api/emails/{id}` — partial; read with `exclude_unset=True`."""

    opportunity_id: int | None = None
    contact_id: int | None = None
    from_addr: str | None = None
    subject: str | None = None
    body: str | None = None
    notes: str | None = None
    occurred_at: datetime | None = None


class EmailOut(BaseModel):
    """One `emails` row."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    opportunity_id: int | None = None
    contact_id: int | None = None
    from_addr: str | None = None
    subject: str | None = None
    body: str | None = None
    notes: str | None = None
    occurred_at: datetime | None = None
    source: Source
    external_id: str | None = None
    created_at: datetime
    # ── Gmail sync (ingest I3, migration 0016). Manual rows leave these empty.
    thread_id: str | None = None
    from_name: str | None = None
    #: To and Cc, as sent.
    to_addrs: list[str] = Field(default_factory=list)
    #: Gmail's preview line: all a thin record has until its body is fetched.
    snippet: str | None = None
    is_bulk: bool = False
    triage_status: TriageStatus = TriageStatus.ASSIGNED
    match_method: MatchMethod | None = None
    body_fetched_at: datetime | None = None


class EmailAssign(BaseModel):
    """`POST /api/emails/{id}/assign` — a person attaches a message. The rest of
    its Gmail thread moves with it, except messages a person placed.

    Exactly ONE of the two, as for a Granola note (`NoteAttachRequest`):
      * `opportunity_id`  → attach to an existing opportunity.
      * `new_opportunity` → create one from this message first ("Attach new"),
        which is also how a role you are passing on is recorded: created with
        status `not_interested`, so the recruiter's next message about it is
        matched there instead of waiting in triage.
    """

    opportunity_id: int | None = None
    new_opportunity: OpportunityCreate | None = None

    @model_validator(mode="after")
    def exactly_one(self) -> "EmailAssign":
        if (self.opportunity_id is None) == (self.new_opportunity is None):
            raise ValueError("provide exactly one of opportunity_id or new_opportunity")
        return self


class EmailAssignResult(BaseModel):
    email: EmailOut
    #: Other messages in the thread that moved with it.
    thread_moved: int
    created_opportunity: bool = False
    #: Contacts of the opportunity given the sender's address by a name match.
    contacts_learned: int = 0


class IgnoreSender(BaseModel):
    """`POST /api/ignored-senders` — never admit mail from this address again."""

    address: str


class IgnoreSenderResult(BaseModel):
    address: str
    #: Unrouted messages from the sender, turned into tombstones now.
    tombstoned: int


class GmailSyncStatus(BaseModel):
    """`GET /api/gmail/sync` — the `sync_state` row, and what is waiting."""

    connected: bool
    #: The last successful sync is older than 3× the sync interval, or there
    #: has never been one: a reply may have arrived that is not stored, so
    #: silence in the mail is not evidence of silence (026 S3).
    stale: bool
    last_started_at: datetime | None = None
    last_success_at: datetime | None = None
    last_error: str | None = None
    #: What the last successful sync did (`gmail_sync.SyncSummary`).
    last_summary: dict = Field(default_factory=dict)
    unrouted: int = 0


# ═══════════════════════════════════════════════════════════════════════════
# Status changes
# ═══════════════════════════════════════════════════════════════════════════


class StatusChangeOut(BaseModel):
    """One `status_changes` row. Append-only; written by the opportunity service."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    opportunity_id: int
    from_status: Status | None = None  # None on the first set (row creation)
    to_status: Status
    changed_at: datetime


# ═══════════════════════════════════════════════════════════════════════════
# THE ACTIVITY TIMELINE — discriminated union (PRD §4, §7B)
# ═══════════════════════════════════════════════════════════════════════════
#
# Not a table: an API-computed merge of `notes` + `emails` + `status_changes`
# for one opportunity. Built by `services/timeline.py` and rendered by the detail page, so the
# shape is defined ONCE, here.
#
# Every variant has the same three envelope fields, then exactly one payload
# field named after the variant:
#
#   type          TimelineEventType — the discriminator the UI switches on
#   id            str  — globally unique across sources: "<type>:<row id>",
#                        e.g. "note:12", "meeting:12", "email:3", "status_change:7"
#   occurred_at   datetime — the EFFECTIVE date used for ordering (see below)
#
# Effective-date rule (must be identical in SQL and in tests):
#   note / meeting  → COALESCE(notes.occurred_at,  notes.created_at)
#   email           → COALESCE(emails.occurred_at, emails.created_at)
#   status_change   → status_changes.changed_at
#
# Ordering: NEWEST FIRST (occurred_at DESC). Ties break by `type` then row id
# DESC, so the order is deterministic for tests.
#
# note vs meeting: both rows come from `notes`; the variant is chosen by
# `notes.kind`. Both carry the full `NoteOut` payload so the renderer has
# transcript/attendees available without a second fetch.


class TimelineNoteEvent(BaseModel):
    type: Literal[TimelineEventType.NOTE] = TimelineEventType.NOTE
    id: str
    occurred_at: datetime
    note: NoteOut


class TimelineMeetingEvent(BaseModel):
    type: Literal[TimelineEventType.MEETING] = TimelineEventType.MEETING
    id: str
    occurred_at: datetime
    note: NoteOut


class TimelineEmailEvent(BaseModel):
    type: Literal[TimelineEventType.EMAIL] = TimelineEventType.EMAIL
    id: str
    occurred_at: datetime
    email: EmailOut


class TimelineStatusChangeEvent(BaseModel):
    type: Literal[TimelineEventType.STATUS_CHANGE] = TimelineEventType.STATUS_CHANGE
    id: str
    occurred_at: datetime
    status_change: StatusChangeOut


#: The union itself. `discriminator="type"` makes FastAPI emit a proper
#: oneOf+discriminator in the OpenAPI schema and makes parsing O(1).
TimelineEvent = Annotated[
    TimelineNoteEvent | TimelineMeetingEvent | TimelineEmailEvent | TimelineStatusChangeEvent,
    Field(discriminator="type"),
]


class OpportunityDetail(OpportunityOut):
    """`GET /api/opportunities/{id}` — THE tracker page payload (PRD §7B).

    One request returns everything the detail page needs: the opportunity's own
    columns, its contacts (primary resolved separately for convenience), and the
    fully merged activity timeline, newest first.
    """

    contacts: list[LinkedContactOut] = Field(default_factory=list)
    primary_contact: ContactOut | None = None
    timeline: list[TimelineEvent] = Field(default_factory=list)


class OpportunityMergeRequest(BaseModel):
    """`POST /api/opportunities/{keeper_id}/merge` — fold `duplicate_id` into the
    keeper (`requirements/018_opportunity_merge.md` §3). `dry_run` runs the same
    merge and rolls it back, for the armed preview."""

    duplicate_id: int
    dry_run: bool = False


class MergeCounts(BaseModel):
    """Rows moved from the duplicate to the keeper, per child table."""

    notes: int = 0
    emails: int = 0
    chunks: int = 0
    #: Links the keeper GAINED. A contact already on both is not counted.
    contacts: int = 0
    status_changes: int = 0
    field_proposals: int = 0
    agent_suggestions: int = 0
    briefs: int = 0


class OpportunityMergeResult(BaseModel):
    dry_run: bool
    #: After the merge — on a dry run, as it WOULD be.
    keeper: OpportunityOut
    #: As it was before the merge. Gone unless `dry_run`.
    duplicate: OpportunityOut
    moved: MergeCounts
    #: Keeper columns that were empty and took the duplicate's value
    #: (`notes` listed when the duplicate's was appended).
    filled_fields: list[str] = Field(default_factory=list)
    #: The duplicate's pending suggestions that repeated one already pending on
    #: the keeper — dismissed, since one pending row per (opportunity, dedup_key) is
    #: a unique index.
    suggestions_dismissed: int = 0


# ═══════════════════════════════════════════════════════════════════════════
# Funnel
# ═══════════════════════════════════════════════════════════════════════════


class FunnelBucket(BaseModel):
    status: Status
    count: int


class FunnelOut(BaseModel):
    """`GET /api/funnel` — counts per status (PRD §5, §7A).

    `pipeline` is zero-filled and ordered exactly like `enums.PIPELINE_STATUSES`,
    so the funnel bar can render it without sorting. `other` is zero-filled and
    ordered like `enums.TERMINAL_STATUSES`; the UI collapses it into one
    "other" segment whose value is `other_total`.
    """

    pipeline: list[FunnelBucket]
    other: list[FunnelBucket]
    pipeline_total: int
    other_total: int
    total: int


# ═══════════════════════════════════════════════════════════════════════════
# Granola sync (read-only)
# ═══════════════════════════════════════════════════════════════════════════


class GranolaSyncItem(BaseModel):
    """One pulled Granola document and what the sync did with it."""

    note_id: int  # the `notes` row (existing or just inserted)
    external_id: str  # Granola document id — the dedup key
    title: str | None = None
    occurred_at: datetime | None = None
    source_updated_at: datetime | None = None
    sync_status: SyncStatus
    opportunity_id: int | None = None  # non-null if already attached


class GranolaSyncResult(BaseModel):
    """`POST /api/granola/sync` response.

    `skipped_reason` is set (and `items` empty) when the sync could not run —
    e.g. no `grn_` key configured. That is a 200, not an error: the Sync screen
    shows the reason inline.
    """

    ran_at: datetime
    cursor_from: datetime | None = None  # last_synced_at used for this pull
    cursor_to: datetime | None = None  # new last_synced_at written afterwards
    fetched: int = 0
    new_count: int = 0
    update_available_count: int = 0
    up_to_date_count: int = 0
    items: list[GranolaSyncItem] = Field(default_factory=list)
    skipped_reason: str | None = None


# ═══════════════════════════════════════════════════════════════════════════
# LLM extraction (Phase B) — the model proposes, it never writes
# ═══════════════════════════════════════════════════════════════════════════

# TWO MODELS, and the split is load-bearing:
#
#   NoteExtraction   — the schema the MODEL is constrained to. Only what the
#                      model can know. Every field added here becomes a field
#                      the model is ASKED TO FILL IN, so a `model` or
#                      `prompt_version` field would be asking it to report its
#                      own name and guess our versioning.
#   ExtractionResult — what the SERVICE returns: verified survivors, what was
#                      dropped and why, plus the bookkeeping we stamp ourselves.
#
# BEWARE — DOCSTRINGS BELOW ARE PROMPT TEXT. `messages.parse()` derives the
# JSON Schema from these classes, and Pydantic puts each class docstring and
# `Field(description=...)` into the schema, which is sent to the model on every
# call. So the docstrings on the two schema classes are written FOR THE MODEL
# and are billed as input tokens; internal reasoning goes in comments like this
# one, which stay out of the schema. The result classes below never reach the
# model and are free to talk to us.


class ExtractedField(BaseModel):
    """A single field value read out of the conversation, with its evidence."""

    field: ExtractableField = Field(
        description="Which field this value belongs to.",
    )
    value: str = Field(
        description=(
            "The value exactly as it should be stored. For work_mode use one of "
            "remote/hybrid/onsite. For source use one of "
            "recruiter/inbound/referral/job_board. For jd_url and jd_text, the "
            "text copied verbatim from the note."
        ),
    )
    evidence: str = Field(
        description=(
            "A short span copied VERBATIM from the note that states this value. "
            "Copy the words exactly as they appear — do not paraphrase, correct, "
            "or summarise. If no span in the note states the value, omit the "
            "field entirely rather than inventing evidence for it. For jd_url "
            "and jd_text the evidence is the value itself, however long."
        ),
    )


class NoteExtraction(BaseModel):
    """Field values stated in this conversation. Omit anything not stated."""

    fields: list[ExtractedField] = Field(
        default_factory=list,
        description=(
            "One entry per field the conversation actually states. Return an "
            "empty list if it states none. Never repeat a field."
        ),
    )


# `DroppedField` and `ExtractionResult` are OURS — never handed to the model,
# so no token cost and no need to write their docstrings for it.


class DroppedField(BaseModel):
    """A field the model proposed that did not survive verification.

    Kept rather than silently discarded: the counts are how we tell "the prompt
    is working" from "the evidence check is being pedantic", and they are what
    Commit 3's bulk summary prints.
    """

    field: ExtractableField
    value: str
    evidence: str
    reason: DropReason


class ExtractionResult(BaseModel):
    """What `services.extract.extract_from_note` returns. Proposals, not writes.

    `model` and `prompt_version` are not bookkeeping — they are what makes a bad
    prompt revision auditable after the fact ("every wrong salary came from
    v2"), and what turns deleting a bad batch into a one-line DELETE.
    """

    note_id: int
    fields: list[ExtractedField] = Field(default_factory=list)
    dropped: list[DroppedField] = Field(default_factory=list)
    model: str = ""
    prompt_version: int = 0
    #: Token usage for the call — the input to Commit 3's cost math. None when
    #: the result came from a fixture rather than a live call.
    input_tokens: int | None = None
    output_tokens: int | None = None


# ═══════════════════════════════════════════════════════════════════════════
# Field proposals — the human gate (Phase B, Commit 2)
# ═══════════════════════════════════════════════════════════════════════════


class ProposalOut(BaseModel):
    """One `field_proposals` row, plus the two note columns the panel shows.

    `current_value` is the AUDIT SNAPSHOT taken when the model was asked — it is
    deliberately not what the review UI renders as "before". That comes live
    from the opportunity payload the detail page already holds, so the diff and
    the field editor above it cannot disagree on screen. This column is here so
    a proposal that looks strange three weeks later can say what it was
    proposed against.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    note_id: int
    opportunity_id: int
    #: Which table an accept writes to. `company` means `target_id` is a
    #: `companies.id`, not an `opportunities.id` — see `enums.FIELD_TARGETS`.
    target: ProposalTarget
    target_id: int
    field: ExtractableField
    current_value: str | None = None
    proposed_value: str
    evidence: str
    status: ProposalStatus
    model: str
    prompt_version: int
    #: Set when the agent filed it (`propose_field_change`, migration 0015);
    #: NULL for Phase B extraction. The only difference between the two.
    agent_run_id: int | None = None
    created_at: datetime
    decided_at: datetime | None = None
    #: Joined from `notes`, so the panel can say WHICH conversation said this
    #: without a second request. Yield tracks the note's stage in the process,
    #: so the date is the closest thing to a stage label until one exists
    #: (`strategy.md` §7).
    note_title: str | None = None
    note_occurred_at: datetime | None = None


class SkippedProposal(BaseModel):
    """A verified field that never became a pending row, and why.

    Distinct from `DroppedField`, and the distinction is the review budget: a
    DROP is the model failing our evidence check, a SKIP is the check passing on
    a value that is not worth a human's attention. Both counted, neither silent.
    """

    field: ExtractableField
    value: str
    reason: ProposalSkipReason


class ProposalCreateResult(BaseModel):
    """What `services.proposals.create_from_extraction` did with one extraction."""

    note_id: int
    #: New pending rows, ready to review.
    created: list[ProposalOut] = Field(default_factory=list)
    #: Pending rows a newer prompt version replaced. Nobody had decided on them,
    #: so the newer prompt's opinion wins and nothing is lost.
    replaced: int = 0
    skipped: list[SkippedProposal] = Field(default_factory=list)


class NoteExtractRun(ProposalCreateResult):
    """`POST /api/notes/{id}/extract` — one live call, and what it became.

    The two funnels are reported separately on purpose. `dropped` is Commit 1's
    evidence check refusing a value the model could not quote; `skipped` is
    Commit 2 declining to ask a question that is already settled. Reading them
    as one number would hide which half of the pipeline is doing the work —
    which is precisely the reading Commit 3's bulk summary needs.
    """

    model: str = ""
    prompt_version: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    dropped: list[DroppedField] = Field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════════════
# Generic
# ═══════════════════════════════════════════════════════════════════════════


class DeleteResult(BaseModel):
    """Uniform response for every DELETE endpoint."""

    deleted: bool
    id: int


# ═══════════════════════════════════════════════════════════════════════════
# Assembled context — Phase C, Commit 1
# ═══════════════════════════════════════════════════════════════════════════
#
# `services/brief.py` turns one opportunity into everything a model needs to
# answer questions about it. Measured 2026-09-02: the LARGEST opportunity in the
# corpus assembles to 48,051 real tokens against a 1M-token window, and the
# median to 5,260 — so this is deliberately a JOIN and not a search
# (`007_phase_c_plan.md` §0). Nothing here is truncated in normal operation.


class AssembledNote(BaseModel):
    """One conversation, as the model will see it.

    `transcript_dropped` is NOT cosmetic. An answer built on a silently
    shortened context looks exactly like a correct answer, so the oversize
    guard reports every transcript it removed and the caller prints them.

    `typed_notes` is what the human TYPED — pasted job descriptions, links,
    notes to self. It is a distinct source from `summary`, which is the model's
    rewrite of it, and from `transcript`, which is what was said aloud. Kept
    separate rather than concatenated because a reader that cannot tell them
    apart cannot weigh them: a pasted JD is the employer's own words about the
    role, and a transcript line is somebody's recollection of them.

    It is `notes.body` in the database. Renamed HERE — and only here — because
    this model is the prompt's vocabulary rather than the schema's: `body` says
    where the bytes live, `typed_notes` says what they are, and the renderer
    already uses `body` for the list of sections it is building.
    """

    id: int
    #: Rendered into the note header so corpus chat can join a note to its
    #: pipeline-ledger row instead of guessing the employer from the title.
    opportunity_id: int | None = None
    title: str
    occurred_at: datetime | None
    meeting_type: MeetingType | None
    summary: str
    transcript: str
    typed_notes: str = ""
    transcript_dropped: bool = False


class AssembledContext(BaseModel):
    """Everything known about ONE opportunity, ordered oldest-first.

    Oldest-first on purpose, and it is the only ordering that reads correctly:
    an opportunity's facts arrive in layers (lead → recruiter screen → hiring
    manager → tech round), each layer restating less than the last, so a brief
    written newest-first describes the ending before the story. It is also the
    free approximation of the note-stage field `strategy.md` §7 parks.

    `profile` is the user's own reference documents (`kind='reference'`). It is
    a SEPARATE field rather than more notes because it is the half of every
    interesting question that is not about the company — "what's the gap", "is
    this a fit" — and because it is byte-identical across every call, which is
    what makes it cacheable (see `render`).
    """

    #: Carries the resolved employer on `.company` already, so there is no
    #: second company field here — one source of truth for the blurb.
    opportunity: OpportunityOut
    contacts: list[ContactOut] = Field(default_factory=list)
    status_changes: list[StatusChangeOut] = Field(default_factory=list)
    notes: list[AssembledNote] = Field(default_factory=list)
    emails: list[EmailOut] = Field(default_factory=list)
    profile: list[AssembledNote] = Field(default_factory=list)

    #: Note ids whose transcript the oversize guard removed. Empty in normal
    #: operation — see `AssembledNote.transcript_dropped`.
    dropped_transcripts: list[int] = Field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════════════
# Chat — Phase C, Commit 3
# ═══════════════════════════════════════════════════════════════════════════


class ChatThreadCreate(BaseModel):
    """A new conversation, and the scope it is allowed to look at.

    EMPTY ON BOTH MEANS THE WHOLE CORPUS (~494K tokens). The two lists are a
    UNION — "this opportunity, plus that unattached note" — not an intersection,
    which would silently return almost nothing.

    Scope is fixed at creation and never widened: a cached prefix survives only
    while the bytes ahead of the breakpoint are identical, so a thread that grew
    its own context would rebuild the prefix every turn and never read the cache
    once. See migration `0008`.
    """

    title: str | None = None
    scope_opportunity_ids: list[int] = Field(default_factory=list)
    scope_note_ids: list[int] = Field(default_factory=list)


class ChatThreadOut(BaseModel):
    id: int
    title: str | None = None
    scope_opportunity_ids: list[int] = Field(default_factory=list)
    scope_note_ids: list[int] = Field(default_factory=list)
    message_count: int = 0
    created_at: datetime
    updated_at: datetime


class ChatMessageOut(BaseModel):
    """One turn. The token columns are the point, not bookkeeping.

    `input_tokens` is the UNCACHED REMAINDER, not the prompt size — the total is
    input + cache_read + cache_creation. All three are stored because summing
    them at read time is possible and un-summing them is not, and because
    `cache_read_tokens` is the falsifiable half of the caching claim.
    """

    id: int
    thread_id: int
    role: str
    content: str
    model: str | None = None
    prompt_version: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_creation_tokens: int | None = None
    created_at: datetime


class ChatAskRequest(BaseModel):
    question: str = Field(min_length=1)
    #: Answer from RETRIEVED transcript excerpts instead of the whole scope.
    #:
    #: Both arms reachable from one thread on purpose: Phase C measured them on
    #: a fixed question set, and the numbers say retrieval halves time-to-first
    #: token while COSTING more (it gives up the cached prefix). Which of those
    #: matters depends on the question being asked, so the choice belongs to
    #: whoever is asking rather than to a config value.
    retrieve: bool = False


class ChatEstimateOut(BaseModel):
    """What a thread will cost BEFORE the first question is sent.

    Shown in the UI on purpose: a global thread is ~494K tokens and about $2.47
    on its first turn, and discovering that on a bill rather than in the
    interface is how a cost decision gets made by accident.
    """

    notes: int
    chars: int
    estimated_tokens: int
    estimated_first_turn_usd: float
    missing_opportunity_ids: list[int] = Field(default_factory=list)
    missing_note_ids: list[int] = Field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════════════
# Tasks — Phase E, Commit 0c
# ═══════════════════════════════════════════════════════════════════════════
#
# NOT SERVED. No endpoint returns these yet, so there is no `api.ts` mirror —
# the contract rule covers what crosses the wire, and this does not. When a
# task view arrives, it gets an `*Out` model and its mirror in the same commit.


class Task(BaseModel):
    """One row of `tasks`, as `services.tasks.claim` hands it to the worker."""

    id: int
    kind: TaskKind
    #: The subject: a note, an email, or neither (`sync_gmail`). Migration 0016.
    note_id: int | None
    email_id: int | None = None
    payload: dict = Field(default_factory=dict)
    status: TaskStatus
    attempts: int
    max_attempts: int
    last_error: str | None = None
    #: Due time while pending; the LEASE while running.
    run_after: datetime
    created_at: datetime
    updated_at: datetime


# ── Agent runs (Phase E, Commit 1) ───────────────────────────────────────────


class AgentRunRequest(BaseModel):
    """`POST /api/agent/runs` — start one tool-loop run, streamed back as SSE.

    `allowlist` is the run's authority: the tools the model is shown, and the
    only ones the dispatcher will run. Omitted = every tool, the two write
    tools included (they only file rows for a person to decide on). An unknown
    name is a 422 before anything is spent.
    """

    prompt: str = Field(min_length=1)
    allowlist: list[str] | None = None


class AgentRunOut(BaseModel):
    """One `agent_runs` row — a list entry in the run history (Phase E, 1c).

    Token counts are summed over every model call in the run. `input_tokens`
    is the UNCACHED remainder; the prompt actually read is that plus both
    cache columns.
    """

    id: int
    task_id: int | None = None
    prompt: str
    allowlist: list[str]
    model: str
    max_iterations: int
    status: AgentRunStatus
    iterations: int
    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int
    cache_creation_input_tokens: int
    final_text: str | None = None
    error: str | None = None
    started_at: datetime
    finished_at: datetime | None = None


class AgentStepOut(BaseModel):
    """One `agent_steps` row. Model steps fill the model columns, tool steps
    the tool columns; the other half is null."""

    seq: int
    iteration: int
    kind: AgentStepKind
    duration_ms: int
    stop_reason: str | None = None
    text: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_input_tokens: int | None = None
    cache_creation_input_tokens: int | None = None
    tool_name: str | None = None
    tool_use_id: str | None = None
    tool_input: dict | None = None
    #: In full — what the model saw. The reason the trace stores it.
    result: str | None = None
    result_chars: int | None = None
    is_error: bool | None = None
    error: str | None = None


class AgentRunDetail(AgentRunOut):
    """`GET /api/agent/runs/{id}` — a run and every step, in order."""

    steps: list[AgentStepOut]


class SweepStatus(BaseModel):
    """`GET` / `POST /api/agent/sweep` — the newest sweep task and today's
    budget (026 S6). The task is the trigger's half; its run, once the worker
    has started one, is in run history under `run_id`.

    `task_status` is null when no sweep has ever been requested. A `pending`
    task the worker has not claimed reads the same whether the worker is slow
    or not running at all — the page says "waiting for the worker" either way.
    """

    task_id: int | None = None
    task_status: TaskStatus | None = None
    #: Why the task failed (`SweepFailed`, or a crash); null otherwise.
    task_error: str | None = None
    requested_at: datetime | None = None
    updated_at: datetime | None = None
    run_id: int | None = None
    #: Paid attempts today, in flight included (`tasks.started_today`).
    started_today: int
    daily_limit: int


# ═══════════════════════════════════════════════════════════════════════════
# Stored prep briefs (migration 0013)
# ═══════════════════════════════════════════════════════════════════════════


class BriefChanges(BaseModel):
    """What has moved on the opportunity since a brief was written.

    Computed at read time against the brief's fingerprints, so "stale" is a
    measured claim rather than a guess from timestamps. All zero means the brief
    was built from exactly what the tracker holds now (profile aside).
    """

    notes_added: int = 0
    notes_changed: int = 0
    notes_removed: int = 0
    emails_added: int = 0

    @property
    def total(self) -> int:
        return self.notes_added + self.notes_changed + self.notes_removed + self.emails_added


class BriefOut(BaseModel):
    """One `briefs` row, text included — `GET /api/opportunities/{id}/briefs`.

    Text rides along because a brief is a few thousand characters and an
    opportunity has a handful: one request beats a list-then-fetch pair.
    `input_tokens` is the UNCACHED remainder; the prompt read is that plus both
    cache columns.
    """

    id: int
    opportunity_id: int
    status: BriefStatus
    text: str
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_input_tokens: int | None = None
    cache_creation_input_tokens: int | None = None
    notes_read: int
    emails_read: int
    dropped_transcripts: list[int]
    estimated_tokens: int
    error: str | None = None
    created_at: datetime
    finished_at: datetime | None = None
    changes_since: BriefChanges


# ═══════════════════════════════════════════════════════════════════════════
# Agent suggestions (Phase E Commit 2, migration 0015)
# ═══════════════════════════════════════════════════════════════════════════


class SuggestionEvidence(BaseModel):
    """One verbatim quote and the note OR email it is in — checked before it is
    stored. Email evidence is 026 S4: a bookmark's application is usually in
    mail, not in a conversation. Rows filed before it carry `note_id` only."""

    note_id: int | None = None
    email_id: int | None = None
    quote: str

    @model_validator(mode="after")
    def _one_source(self) -> "SuggestionEvidence":
        if (self.note_id is None) == (self.email_id is None):
            raise ValueError("each evidence item cites exactly one of note_id or email_id")
        return self


class SuggestionOut(BaseModel):
    """One `agent_suggestions` row, plus the opportunity's name for a list that
    spans the pipeline."""

    id: int
    opportunity_id: int
    agent_run_id: int | None = None
    kind: SuggestionKind
    title: str
    rationale: str
    evidence: list[SuggestionEvidence]
    payload: dict
    status: SuggestionStatus
    created_at: datetime
    resolved_at: datetime | None = None
    company: str | None = None
    job_title: str | None = None
    opportunity_status: Status
