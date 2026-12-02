"""Shared closed sets — the single Python source of truth.

FROZEN CONTRACT. Mirrored by hand in `frontend/src/lib/enums.ts`.
**If you change anything here, change the TS file in the same commit.**

Why app-layer enums stored as TEXT instead of Postgres ENUM types: adding or
renaming a status becomes a one-file code change instead of a DDL migration
(PRD §4). The DB stores plain TEXT; validation lives in Pydantic.
"""

from enum import StrEnum


class Status(StrEnum):
    """`opportunities.status` — the pipeline stage (PRD §5)."""

    # --- pipeline (funnel columns, in this order) ---
    BOOKMARK = "bookmark"
    APPLIED = "applied"
    SCREENING = "screening"
    INTERVIEWING = "interviewing"
    NO_RESPONSE = "no_response"

    # --- terminal / parked (collapsed into the funnel's "other" bucket) ---
    NEGOTIATING = "negotiating"
    ON_HOLD = "on_hold"
    NOT_INTERESTED = "not_interested"
    RECRUITER_LOOKING = "recruiter_looking"
    NOT_SELECTED = "not_selected"
    ARCHIVED = "archived"


#: Funnel columns, left → right. Order is meaningful — the UI renders it as-is.
PIPELINE_STATUSES: tuple[Status, ...] = (
    Status.BOOKMARK,
    Status.APPLIED,
    Status.SCREENING,
    Status.INTERVIEWING,
    Status.NO_RESPONSE,
)

#: Terminal / parked. Hidden from the grid unless `include_terminal=true`,
#: and collapsed into a single "other" bucket in the funnel bar.
TERMINAL_STATUSES: tuple[Status, ...] = (
    Status.NEGOTIATING,
    Status.ON_HOLD,
    Status.NOT_INTERESTED,
    Status.RECRUITER_LOOKING,
    Status.NOT_SELECTED,
    Status.ARCHIVED,
)

#: What each status MEANS, for a model reading it. Status words are prompt text
#: in an agent app, and a word alone misleads: before Commit 0d (migration
#: 0014) the submitted stage was called `applying`, which reads as "still
#: drafting". Every tool description and prompt that explains a stage renders
#: it from here — none hard-codes a status word with a meaning.
#:
#: Python only, deliberately not mirrored in `enums.ts`: no API response
#: carries it. `test_contracts.py` requires an entry for every member.
STATUS_MEANINGS: dict[Status, str] = {
    Status.BOOKMARK: "saved to consider; no application sent yet",
    Status.APPLIED: "application submitted, no human contact yet",
    Status.SCREENING: "a person at the company or a recruiter has been in touch; no interview yet",
    Status.INTERVIEWING: "in interview rounds",
    Status.NO_RESPONSE: "went quiet after applying or interviewing; stalled, not finished",
    Status.NEGOTIATING: "an offer is being negotiated",
    Status.ON_HOLD: "paused, by either side",
    Status.NOT_INTERESTED: "the candidate decided not to pursue it",
    Status.RECRUITER_LOOKING: (
        "a recruiter is searching on the candidate's behalf; not yet a specific role"
    ),
    Status.NOT_SELECTED: "the company declined",
    Status.ARCHIVED: "closed for any other reason",
}

DEFAULT_STATUS: Status = Status.BOOKMARK


def is_terminal(status: Status | str) -> bool:
    """True for terminal/parked statuses (hidden from the default grid view)."""
    return Status(status) in TERMINAL_STATUSES


class OpportunityKind(StrEnum):
    """`opportunities.kind` — single-table inheritance discriminator.

    Same pattern as `Kind` on notes (PRD §2.5): one table, a discriminator, and
    the parts that don't apply simply go unused.

    * PIPELINE  — a real role being tracked through the funnel. The default.
    * REFERENCE — a container for material that is NOT a job opportunity but
                  belongs in the same timeline machinery: Matt's resume
                  variants, skills-and-gaps, tech-project talking points.
                  Ingested through Granola like everything else, so it needs a
                  home with notes attached.

    Why not a `background_data` *status*: status answers "how far along is
    this?", which is meaningless for a resume. Overloading it would force every
    future reader of `status` to remember that one value isn't really a status —
    and `status` on a REFERENCE row is simply ignored, exactly as the
    meeting-only columns are ignored when `notes.kind = 'note'`.

    Reference rows are excluded from the grid and the funnel by default, but
    NOT from the attach picker: filing a new profile note under a reference
    opportunity is the whole point.
    """

    PIPELINE = "pipeline"
    REFERENCE = "reference"


DEFAULT_OPPORTUNITY_KIND: OpportunityKind = OpportunityKind.PIPELINE


class Kind(StrEnum):
    """`notes.kind` — single-table inheritance discriminator (PRD §2.5).

    A meeting IS a note with extra columns. `kind='note'` → meeting-only columns
    (meeting_type, attendees, transcript) are NULL.
    """

    NOTE = "note"
    MEETING = "meeting"


class MeetingType(StrEnum):
    """`notes.meeting_type` — only set when `kind='meeting'`."""

    IN_PERSON = "in_person"
    ZOOM = "zoom"
    TEAMS = "teams"
    PHONE = "phone"
    OTHER = "other"


class WorkMode(StrEnum):
    """`opportunities.work_mode`."""

    REMOTE = "remote"
    HYBRID = "hybrid"
    ONSITE = "onsite"


class Source(StrEnum):
    """PROVENANCE — which writer created the row (`notes.source`, `emails.source`).

    This is the "N writers, one service layer" column from PRD §2.3: manual form,
    Granola ingester, future email sync, future LLM extractor all write the same
    tables and stamp who they were. Buys dedup, safe re-ingest, and debugging.

    Valid per table:
      * notes.source  → manual | granola | email | llm
      * emails.source → manual | gmail

    NOT to be confused with `OpportunitySource` (how the *lead* arrived).
    """

    MANUAL = "manual"
    GRANOLA = "granola"
    EMAIL = "email"
    LLM = "llm"
    GMAIL = "gmail"


class OpportunitySource(StrEnum):
    """`opportunities.source` — how the lead arrived (PRD §4).

    Distinct from `Source` (provenance). Kept separate so the two never blur.
    """

    RECRUITER = "recruiter"
    INBOUND = "inbound"
    REFERRAL = "referral"
    JOB_BOARD = "job_board"


class SyncStatus(StrEnum):
    """Per-item categorization returned by `POST /api/granola/sync` (PRD §8).

    * NEW              — external_id not in the DB → row was inserted.
    * UPDATE_AVAILABLE — row existed, Granola's updated_at was newer, and the
                         source-owned columns were REFRESHED from it. Displayed
                         as "Updated": the change is applied, not merely offered.
                         Self-resolving — the write advances the stored stamp, so
                         the next sync reports UP_TO_DATE.
    * UP_TO_DATE       — row exists and is current. No write.
    """

    NEW = "new"
    UPDATE_AVAILABLE = "update_available"
    UP_TO_DATE = "up_to_date"


class SyncLookback(StrEnum):
    """How far back `POST /api/granola/sync` reaches — the "lookback dial".

    A fixed lookback and a high-water-mark cursor are the same mechanism at
    different settings (a lookback is a cursor with an infinite overlap), so the
    overlap is the knob and the user gets to turn it. Replaces the old
    `force_full` boolean, which secretly meant "30 days" and was unreachable
    from the UI.

    * SINCE_LAST_SYNC — the stored `sync_state` cursor (falls back to
                        `granola_initial_lookback_days` when there is none).
    * DAYS_7 / DAYS_90 — a fixed window ending now, ignoring the cursor.
    * EVERYTHING      — no `updated_after` filter at all; the recovery setting.
    """

    SINCE_LAST_SYNC = "since_last_sync"
    DAYS_7 = "7d"
    DAYS_90 = "90d"
    EVERYTHING = "everything"


DEFAULT_SYNC_LOOKBACK: SyncLookback = SyncLookback.SINCE_LAST_SYNC

#: Fixed-window lookbacks → their length in days. Absent = not a fixed window.
SYNC_LOOKBACK_DAYS: dict[SyncLookback, int] = {
    SyncLookback.DAYS_7: 7,
    SyncLookback.DAYS_90: 90,
}


class TimelineEventType(StrEnum):
    """Discriminator for the merged activity timeline (see `models.TimelineEvent`).

    `note` and `meeting` both come from the `notes` table, split by `notes.kind`
    so the frontend can switch on one field and render distinct cards.
    """

    NOTE = "note"
    MEETING = "meeting"
    EMAIL = "email"
    STATUS_CHANGE = "status_change"


class ExtractableField(StrEnum):
    """Which column an LLM proposal is allowed to target (Phase B, Commit 1).

    A CLOSED SET, and that is the point: it rides in the extraction schema as a
    JSON-Schema `enum`, so the decoder cannot emit a field name we have no home
    for. The model is structurally incapable of proposing `company_size`.

    Every member is a FACT SAID OUT LOUD in a conversation. Deliberately absent:

      * `status`      — a pipeline decision, not a fact. The human owns it.
      * `excitement`  — a feeling, and it is his.
      * `kind`, `company_id` — Phase A already learned these from folders.
      * anything on `contacts`.

    `COMPANY_BLURB` is the one member that does not name an `opportunities`
    column: it targets `companies.blurb` (0 of 37 populated). The proposal row
    records which table it means via its own `target` column, not this enum.

    `JD_URL` and `JD_TEXT` (Phase E, Commit 0a) are the two members whose value
    is QUOTED rather than read: a pasted link or posting is its own evidence.
    They arrive almost entirely through `notes.body`, which is why they were
    added in the same change that put `body` into `extract.build_source_text`
    — either one alone changes nothing (`013_processing_pipeline.md` §2-§3).
    Appended, never inserted: `enums.ts` mirrors this as a positional array.
    """

    JOB_TITLE = "job_title"
    LOCATION = "location"
    WORK_MODE = "work_mode"
    SALARY = "salary"
    SOURCE = "source"
    COMPANY_BLURB = "company_blurb"
    JD_URL = "jd_url"
    JD_TEXT = "jd_text"


#: Extractable fields whose value is itself a closed set, and the enum that
#: closes it. Checked in `services.extract` AFTER the model responds — see the
#: constraint-placement note in that module's docstring.
EXTRACTABLE_FIELD_ENUMS: dict[ExtractableField, type[StrEnum]] = {
    ExtractableField.WORK_MODE: WorkMode,
    ExtractableField.SOURCE: OpportunitySource,
}


class DropReason(StrEnum):
    """Why a field the model proposed never became a proposal.

    Every drop is COUNTED AND REPORTED rather than silently swallowed: these
    counts are how we tell "the prompt is working" from "the evidence check is
    being pedantic", and they are what Commit 3's bulk summary prints.

    * NO_EVIDENCE      — the quote is absent from the note. THE ONE THAT MATTERS:
                         it catches a plausible value the model produced from
                         its own priors rather than from this conversation.
    * EMPTY_VALUE      — value or evidence came back blank.
    * INVALID_ENUM     — a closed-set field with a value outside its enum.
    * DUPLICATE_FIELD  — the same field proposed twice; first one wins.
    """

    NO_EVIDENCE = "no_evidence"
    EMPTY_VALUE = "empty_value"
    INVALID_ENUM = "invalid_enum"
    DUPLICATE_FIELD = "duplicate_field"


class ProposalTarget(StrEnum):
    """`field_proposals.target` — which TABLE an accepted proposal writes to.

    Every extractable field but one is an `opportunities` column. `blurb`
    is not, and this is the column that says so on every row rather than
    leaving it to be re-derived at accept time.
    """

    OPPORTUNITY = "opportunity"
    COMPANY = "company"


#: For every extractable field: the table it writes, and the COLUMN NAME in
#: that table. The only place `company_blurb`'s asymmetry is expressed — the
#: enum member is `company_blurb`, the column is `companies.blurb`.
#:
#: Three consumers, all in `services/proposals.py`: resolving `target` /
#: `target_id` when a proposal is created, reading `current_value` at the same
#: moment, and choosing `OpportunityUpdate` vs `CompanyUpdate` on accept.
#: Adding an extractable field is one row here plus a prompt bump.
FIELD_TARGETS: dict[ExtractableField, tuple[ProposalTarget, str]] = {
    ExtractableField.JOB_TITLE: (ProposalTarget.OPPORTUNITY, "job_title"),
    ExtractableField.LOCATION: (ProposalTarget.OPPORTUNITY, "location"),
    ExtractableField.WORK_MODE: (ProposalTarget.OPPORTUNITY, "work_mode"),
    ExtractableField.SALARY: (ProposalTarget.OPPORTUNITY, "salary"),
    ExtractableField.SOURCE: (ProposalTarget.OPPORTUNITY, "source"),
    ExtractableField.COMPANY_BLURB: (ProposalTarget.COMPANY, "blurb"),
    ExtractableField.JD_URL: (ProposalTarget.OPPORTUNITY, "jd_url"),
    ExtractableField.JD_TEXT: (ProposalTarget.OPPORTUNITY, "jd_text"),
}


class ProposalStatus(StrEnum):
    """`field_proposals.status` — where a proposal is in the human gate.

    A REJECTED ROW IS THE MEMORY. There is no second table of refused values:
    the insert path queries this one, and a rejected `(note, field, value)` is
    never offered again (`005_phase_b_plan.md`, Commit 2, re-extraction rule 1).

    The consequence lands on Commit 3, so it is written here too: clearing a
    bad batch is `DELETE ... WHERE prompt_version = N AND status = 'pending'`.
    Run without that second predicate it deletes the human's decisions, and
    every rejected value comes straight back on the next pass.
    """

    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class ProposalSkipReason(StrEnum):
    """Why a VERIFIED extracted field never became a pending proposal.

    Distinct from `DropReason`, and the distinction is the whole review budget:
    a drop is the model failing our check, a skip is the check passing on a
    value that is not worth a human's attention. Both are counted, neither is
    silent.

    * ALREADY_REJECTED — this exact value was refused on this note before.
                         THE RULE THAT KEEPS THE PANEL WORTH READING: re-asking
                         a settled question is what trains a human to stop
                         looking, which kills a human-in-the-loop feature.
    * MATCHES_CURRENT  — the column already holds this value, so there is no
                         change to decide. This is why an ACCEPTED value needs
                         no memory of its own: accepting it writes the column,
                         and the column is the memory. It also catches a value
                         typed in by hand that never saw a proposal.
    * NO_TARGET        — nothing to write to: the note is still unattached
                         (7 of 93 in this database), or `company_blurb` came
                         off an opportunity with no employer.
    * ALREADY_PROPOSED — a DIFFERENT note on the same opportunity is already
                         asking this exact question, so asking again costs a
                         click and adds no information. Measured on the first
                         full-corpus pass (2026-09-02): 24 of 206 proposals were
                         byte-identical repeats — four separate "source =
                         recruiter" rows for one role, three "work_mode =
                         remote". Uniqueness is per-NOTE by design, which is
                         what let them coexist.

                         NOT supersession, and that distinction is why this one
                         is safe to apply automatically: supersession picks a
                         winner among DIFFERENT values, which is a judgement the
                         system cannot make and `strategy.md` §7 parks. This
                         collapses IDENTICAL ones, where there is nothing to
                         judge — three conversations saying "remote" is one
                         answer, not three. The same measurement shows the
                         split: `company_blurb`, `salary` and `location` had
                         ZERO duplicates, because free text never repeats
                         verbatim. Every duplicate was in a closed-set field,
                         where notes agreeing is the normal case.
    """

    ALREADY_REJECTED = "already_rejected"
    MATCHES_CURRENT = "matches_current"
    NO_TARGET = "no_target"
    ALREADY_PROPOSED = "already_proposed"


class TaskKind(StrEnum):
    """`tasks.kind` — which unit of work a task row is (Phase E, Commit 0c).

    One member per handler in `app.worker.HANDLERS`, and that is the whole cost
    of a new kind: a member here, a handler there. Claiming, leases and retries
    are shared (`services/tasks.py`) and a new kind inherits them.
    """

    EMBED_NOTE = "embed_note"
    EXTRACT_NOTE = "extract_note"
    #: Ingest I3. One live task at a time (no subject row); derived when the
    #: last sync started longer ago than `gmail_sync_interval_seconds`.
    SYNC_GMAIL = "sync_gmail"
    #: Ingest I3. Per email: attached to an opportunity, body not yet read.
    FETCH_EMAIL_BODY = "fetch_email_body"
    #: 026 S5. The unattended pipeline sweep: one agent run over the
    #: opportunities a rule nominated. Enqueued, never derived — a button
    #: (S6) or `cron` decides when, not the data.
    AGENT_SWEEP = "agent_sweep"


class TriageStatus(StrEnum):
    """`emails.triage_status` — where a message is in the triage lifecycle
    (`016_email_calendar_plan.md` D3; migration 0016).

    * MATCHED  — the rules attached it to an opportunity. The rules may move it
                 again on a later sync, as the tracker learns more.
    * UNROUTED — admitted, but no rule could pick one opportunity. Waits in the
                 triage list. Invisible to the timeline, the activity rule and
                 the agent, which all read only attached rows.
    * ASSIGNED — a person attached it. The rules never move it.
    * PERSONAL — a person said it is not job mail. A TOMBSTONE: everything but
                 the Gmail id is erased, so the sync skips it for good.
    * FILTERED — the rules said it is not worth a row (unmatched bulk mail).
                 Also a tombstone, for the same reason.
    """

    MATCHED = "matched"
    UNROUTED = "unrouted"
    ASSIGNED = "assigned"
    PERSONAL = "personal"
    FILTERED = "filtered"


#: Statuses a sync may still change. The others are a person's decision, or
#: a tombstone.
RULE_OWNED = frozenset({TriageStatus.MATCHED, TriageStatus.UNROUTED})


class MatchMethod(StrEnum):
    """`emails.match_method` — which D3 rung attached a message, or HUMAN.
    NULL while unrouted. Stored so coverage is measured from data."""

    ADDRESS = "address"
    CONTACT_NAME = "contact_name"
    DOMAIN = "domain"
    COMPANY_NAME = "company_name"
    THREAD = "thread"
    HUMAN = "human"


class TaskStatus(StrEnum):
    """`tasks.status` — where a task is (`013_processing_pipeline.md` §7).

    * PENDING — due at `run_after`: new, or a caught failure awaiting retry
                (`last_error` says which).
    * RUNNING — claimed, with `run_after` as its lease. Past due means its
                worker died; the next claim takes it back.
    * DONE    — finished. Covers nothing: its stamp on the note is the record.
    * FAILED  — out of attempts. Covers the note's CURRENT text, so it is not
                retried until that text changes.
    """

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class AgentRunStatus(StrEnum):
    """`agent_runs.status` — how a tool-loop run ended (Phase E, Commit 1).

    Every exit from the loop writes exactly one of these; a run left RUNNING
    means its process died mid-loop. One member per `stop_reason` that ends a
    run, plus the two the loop itself decides:

    * COMPLETED  — `end_turn`: the model said it was done.
    * CAP_HIT    — the run used its last model call, which is made with tools
                   off so it still answers. Never folded into COMPLETED: that
                   would report partial work as finished.
    * MAX_TOKENS — the turn was cut off. Its tool calls are NOT run: a
                   truncated tool input can still parse as a valid partial one.
    * REFUSED    — `refusal`. Same rule: nothing from that turn is run.
    * ERROR      — anything else: an API error, an unexpected stop reason, a
                   bug in the loop, or the client going away mid-stream.
    * NOT_RUN    — decided before any model call that the run should not
                   happen: the sweep found its mail stale, or nothing to
                   review (026 S5). `error` says why. Recorded, not skipped,
                   so a sweep that did nothing is visible on /agent.
    """

    RUNNING = "running"
    COMPLETED = "completed"
    CAP_HIT = "cap_hit"
    MAX_TOKENS = "max_tokens"
    REFUSED = "refused"
    ERROR = "error"
    NOT_RUN = "not_run"


class AgentStepKind(StrEnum):
    """`agent_steps.kind` — a model call, or one tool call it asked for."""

    MODEL = "model"
    TOOL = "tool"


class BriefStatus(StrEnum):
    """`briefs.status` — how one prep-brief attempt ended (migration 0013).

    Only COMPLETED is ever shown as the latest brief. ERROR covers an API
    failure mid-stream and the client going away; a row left RUNNING means the
    process died while writing it.
    """

    RUNNING = "running"
    COMPLETED = "completed"
    ERROR = "error"


class SuggestionKind(StrEnum):
    """`agent_suggestions.kind` — a work item the agent files (Phase E, Commit 2).

    Only STATUS_CHANGE writes anything on accept, and it writes through
    `update_opportunity` like the form does. The other two are reminders:
    accepting one marks it done.

    Each kind's `dedup_key` decides what counts as "the same suggestion":
    `follow_up` and `prep` — one of each per opportunity; `status_change` — one
    per target status (`status_change:no_response`).
    """

    FOLLOW_UP = "follow_up"
    STATUS_CHANGE = "status_change"
    PREP = "prep"


class SuggestionStatus(StrEnum):
    """`agent_suggestions.status`. DONE is accepted (and, for a status change,
    written); DISMISSED is refused. Either one suppresses a repeat until
    something new happens on the opportunity."""

    PENDING = "pending"
    DONE = "done"
    DISMISSED = "dismissed"


class SuggestionSkipReason(StrEnum):
    """Why `suggest_action` filed nothing — reported to the model, not silent.

    * ALREADY_PENDING   — the same suggestion is waiting for a decision.
    * RESOLVED_RECENTLY — it was done or dismissed, and nothing has happened on
                          the opportunity since (no new note, email or status
                          change). Re-asking a settled question is what trains
                          a person to stop reading the list.
    * MATCHES_CURRENT   — a status change to the status it already has.
    """

    ALREADY_PENDING = "already_pending"
    RESOLVED_RECENTLY = "resolved_recently"
    MATCHES_CURRENT = "matches_current"
