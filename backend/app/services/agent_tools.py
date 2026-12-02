"""The agent's tools, and the dispatcher that runs them.

Nine read tools (Commit 1, plus `review_pipeline` from 026 S2 and the two mail
tools from S4) and two write tools (Commit 2). The write tools file
rows a person decides on — a proposal or a suggestion — and nothing else; see
"write tools" below.

A tool is THREE things and no SQL: a JSON Schema the model reads, a Pydantic
model that validates what the model sent, and a function over a service that
already exists. Every query lives in the service it always lived in.

── the tools are a ladder: list → index → detail, plus search ───────────────
A tool result is context the model re-reads on EVERY later iteration of the
loop, so a transcript returned at step 2 is paid for again at steps 3–8. Each
rung therefore returns the ids the next rung down needs, and nothing deeper:

    list    list_opportunities   one row per opportunity
    batch   review_pipeline      a whole stage: ledger facts + newest summaries
    index   get_opportunity      fields, contacts, history, a note INDEX
            get_profile          an index of the candidate's own documents
            list_emails          one opportunity's mail: date, direction, subject
    detail  get_note             one part of one note, capped
            get_jd               the job description, capped
            get_email            one email's body, capped
    search  search_notes         top-k chunks, each with its note id

Reasoning: `requirements/014_agent_goals_and_tools.md` §2. The batch rung is the
exception that proves the rule: when a question covers EVERY opportunity in a
stage, descending two rungs per opportunity costs a model call per few roles
(agent run 9: six of ten calls), so one call returns the stage's newest
summaries — still never a body or transcript (`026_sweep_and_status_brief.md`).

── the dispatcher is where authority lives ──────────────────────────────────
`dispatch` refuses any tool not on the run's allowlist, and turns every failure
— an unknown tool, invalid input, a missing row, an exception — into an error
RESULT the model can read, never an exception that ends the run. A prompt
instruction asking the model to stay within its tools is a request; this is
the enforcement.

── why hand-written schemas ─────────────────────────────────────────────────
Pydantic can generate these, but it wraps every optional field in
`anyOf: [{…}, {type: null}]` and moves enums behind `$ref`. The schema is
prompt text, so it is written to be read. `tests/test_agent_tools.py` asserts
each schema's properties match its model's fields, so the two cannot drift.
"""

import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.enums import (
    EXTRACTABLE_FIELD_ENUMS,
    PIPELINE_STATUSES,
    STATUS_MEANINGS,
    DropReason,
    ExtractableField,
    ProposalSkipReason,
    Status,
    SuggestionKind,
    SuggestionSkipReason,
)
from app.models import SuggestionEvidence
from app.services import (
    brief,
    emails,
    gmail_sync,
    ledger,
    notes,
    opportunities,
    pipeline_review,
    proposals,
    retrieval,
    suggestions,
)
from app.services.chat import ChatScope

#: Characters per detail-rung result. ~2K tokens: a whole summary or typed
#: note fits; a transcript (often 40K+) does not, and arrives in windows the
#: model asks for by `offset`. Big enough that most reads are one call, small
#: enough that a read it did not need costs little on the iterations after it.
TEXT_CAP = 8_000

#: Chunks per search. Phase C measured recall@10 identical to recall@5.
SEARCH_K = retrieval.DEFAULT_K


class ToolError(Exception):
    """An expected failure the model should read and work around — a missing
    row, nothing recorded. Reported as an error result, not a crash."""


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ── rendering helpers ─────────────────────────────────────────────────────────


def _iso(value: date | datetime | None) -> str | None:
    if value is None:
        return None
    return value.date().isoformat() if isinstance(value, datetime) else value.isoformat()


def _window(text: str, offset: int) -> dict:
    """One capped window of `text`, saying out loud whether it was cut.

    A silent cut is the same failure as a silent iteration cap: the model would
    take part of a transcript for all of it.
    """
    chunk = text[offset : offset + TEXT_CAP]
    end = offset + len(chunk)
    return {
        "text": chunk,
        "offset": offset,
        "chars": len(text),
        "truncated": end < len(text),
        "next_offset": end if end < len(text) else None,
    }


def _parts(summary: str | None, body: str | None, transcript: str | None) -> dict:
    """Length of each readable part, so the model can choose which to fetch."""
    return {
        "summary_chars": len(summary or ""),
        "body_chars": len(body or ""),
        "transcript_chars": len(transcript or ""),
    }


def _status_guide() -> str:
    """Every stage with its meaning, rendered from the enum — never typed out
    here, so a rename edits `enums.STATUS_MEANINGS` and nothing else."""
    return "; ".join(f"{s.value} = {STATUS_MEANINGS[s]}" for s in Status)


# ── list ──────────────────────────────────────────────────────────────────────


class ListOpportunitiesInput(_Input):
    status: Status | None = None
    include_closed: bool = False
    min_days_quiet: int | None = Field(default=None, ge=0)
    has_contact: bool | None = None
    company: str | None = Field(default=None, min_length=1)
    ball_in_court: Literal["us", "them"] | None = None


def list_opportunities(args: ListOpportunitiesInput) -> dict:
    if args.status is not None:
        statuses = [args.status.value]
    elif args.include_closed:
        statuses = None
    else:
        statuses = [s.value for s in PIPELINE_STATUSES]
    rows = ledger.load(
        statuses=statuses,
        min_days_quiet=args.min_days_quiet,
        has_contact=args.has_contact,
        company=args.company,
        ball_in_court=args.ball_in_court,
    )
    return {
        "as_of": _iso(ledger.today()),
        "count": len(rows),
        "opportunities": [
            {
                "opportunity_id": row["id"],
                "company": row["company"],
                "job_title": row["job_title"],
                "status": row["status"],
                "excitement": row["excitement"],
                "last_inbound": _iso(row["last_inbound"]),
                "last_outbound": _iso(row["last_outbound"]),
                "days_quiet": row["days_quiet"],
                "days_since_outbound": row["days_since_outbound"],
                "ball_in_court": row["ball_in_court"],
                "has_contact": row["last_contact"] is not None,
                "note_count": row["note_count"],
            }
            for row in rows
        ],
    }


# ── batch: a whole stage in one read (026 S2) ─────────────────────────────────

#: Newest summaries returned per opportunity, by stage — the brief's "less
#: detail further down". A stage not listed gets note titles only.
REVIEW_SUMMARIES: dict[Status, int] = {Status.INTERVIEWING: 2, Status.SCREENING: 1}

#: Newest notes indexed per opportunity (id, title, date), summarised or not.
#: Older ones are counted, and reachable through get_opportunity.
REVIEW_NOTE_INDEX = 3

#: Characters of one summary. Above the measured average (~1.9K for
#: `interviewing`), so most arrive whole; a long one says it was cut.
REVIEW_SUMMARY_CAP = 2_500


#: Opportunities one `review_pipeline(opportunity_ids)` call may name — the
#: sweep's per-run bound with room to spare, so the batch stays one read.
REVIEW_IDS_CAP = 20


class ReviewPipelineInput(_Input):
    status: Status | None = None
    opportunity_ids: list[int] | None = Field(default=None, min_length=1, max_length=REVIEW_IDS_CAP)

    @model_validator(mode="after")
    def _one_scope(self) -> "ReviewPipelineInput":
        if (self.status is None) == (self.opportunity_ids is None):
            raise ValueError("give exactly one of status or opportunity_ids")
        return self


def review_pipeline(args: ReviewPipelineInput) -> dict:
    """A whole stage, or a named set of opportunities (the sweep's candidates,
    026 S5). Detail follows each row's OWN stage either way, so a mixed set
    reads exactly as each row would in its stage's review."""
    if args.status is not None:
        rows = ledger.load(statuses=[args.status.value])
    else:
        rows = ledger.load(opportunity_ids=args.opportunity_ids)
    ids = [row["id"] for row in rows]
    notes_by = pipeline_review.newest_notes(ids, REVIEW_NOTE_INDEX)
    contacts_by = pipeline_review.contacts(ids)
    pending_by = pipeline_review.pending_suggestions(ids)

    def note(n: dict, summaries: int) -> dict:
        out = {
            "note_id": n["id"],
            "kind": n["kind"],
            "title": n["title"],
            "occurred_at": _iso(n["effective_at"]),
        }
        if n["rank"] <= summaries:
            text = n["ai_summary"] or ""
            out["summary"] = text[:REVIEW_SUMMARY_CAP] or None
            out["summary_chars"] = len(text)
            out["summary_truncated"] = len(text) > REVIEW_SUMMARY_CAP
        return out

    def opportunity(row: dict) -> dict:
        newest = notes_by.get(row["id"], [])
        summaries = REVIEW_SUMMARIES.get(Status(row["status"]), 0)
        return {
            "opportunity_id": row["id"],
            "company": row["company"],
            "job_title": row["job_title"],
            "status": row["status"],
            "excitement": row["excitement"],
            "entered_status_at": _iso(row["entered_status_at"]),
            "last_inbound": _iso(row["last_inbound"]),
            "last_outbound": _iso(row["last_outbound"]),
            "days_quiet": row["days_quiet"],
            "days_since_outbound": row["days_since_outbound"],
            "ball_in_court": row["ball_in_court"],
            "contacts": [
                {"contact_id": c["id"], "name": c["name"], "title": c["title"]}
                | ({"primary": True} if c["is_primary"] else {})
                for c in contacts_by.get(row["id"], [])
            ],
            "note_count": row["note_count"],
            "newest_notes": [note(n, summaries) for n in newest],
            "pending_suggestions": [
                {"suggestion_id": s["id"], "kind": s["kind"], "title": s["title"]}
                for s in pending_by.get(row["id"], [])
            ],
        }

    # Quiet is only quiet if the mail is current (026 S3): a reply that has not
    # been synced reads as silence. Interactive runs are not refused — a
    # person is reading — so the fact goes in the result, for the answer.
    mail = gmail_sync.status()
    return {
        "as_of": _iso(ledger.today()),
        "mail_synced_at": _iso(mail.last_success_at),
        "mail_stale": mail.stale,
        "status": args.status.value if args.status else None,
        "count": len(rows),
        "opportunities": [opportunity(row) for row in rows],
    }


# ── index ─────────────────────────────────────────────────────────────────────


class GetOpportunityInput(_Input):
    opportunity_id: int


def get_opportunity(args: GetOpportunityInput) -> dict:
    opp = opportunities.get_opportunity(args.opportunity_id)
    if opp is None:
        raise ToolError(f"no opportunity {args.opportunity_id}")
    return {
        "opportunity_id": opp.id,
        "company": opp.company.name if opp.company else None,
        "company_blurb": opp.company.blurb if opp.company else None,
        "job_title": opp.job_title,
        "status": opp.status.value,
        "excitement": opp.excitement,
        "salary": opp.salary,
        "location": opp.location,
        "work_mode": opp.work_mode.value if opp.work_mode else None,
        "source": opp.source.value if opp.source else None,
        "jd_url": opp.jd_url,
        "jd_text_chars": len(opp.jd_text or ""),
        "own_notes": opp.notes,
        "created_at": _iso(opp.created_at),
        "contacts": [
            {
                "contact_id": c.id,
                "name": c.name,
                "title": c.title,
                "primary": c.id == opp.primary_contact_id,
            }
            for c in opportunities.list_contacts(opp.id)
        ],
        "status_history": [
            {
                "from": s.from_status.value if s.from_status else None,
                "to": s.to_status.value,
                "on": _iso(s.changed_at),
            }
            for s in opportunities.list_status_changes(opp.id)
        ],
        "notes": [
            {
                "note_id": n.id,
                "kind": n.kind.value,
                "title": n.title,
                "occurred_at": _iso(n.occurred_at or n.created_at),
                **_parts(n.ai_summary, n.body, n.transcript),
            }
            for n in notes.list_notes(opp.id)
        ],
    }


class GetProfileInput(_Input):
    pass


def get_profile(_: GetProfileInput) -> dict:
    return {
        "documents": [
            {
                "note_id": n.id,
                "title": n.title,
                **_parts(n.summary, n.typed_notes, n.transcript),
            }
            for n in brief.load_profile()
        ]
    }


# ── detail ────────────────────────────────────────────────────────────────────

NotePart = Literal["summary", "body", "transcript"]
_NOTE_COLUMN: dict[str, str] = {"summary": "ai_summary", "body": "body", "transcript": "transcript"}


class GetNoteInput(_Input):
    note_id: int
    part: NotePart
    offset: int = Field(default=0, ge=0)


def get_note(args: GetNoteInput) -> dict:
    note = notes.get_note(args.note_id)
    if note is None:
        raise ToolError(f"no note {args.note_id}")
    text = getattr(note, _NOTE_COLUMN[args.part]) or ""
    if not text:
        raise ToolError(f"note {note.id} has no {args.part}")
    if args.offset >= len(text):
        raise ToolError(f"offset {args.offset} is past the end ({len(text)} chars)")
    return {
        "note_id": note.id,
        "opportunity_id": note.opportunity_id,
        "title": note.title,
        "occurred_at": _iso(note.occurred_at or note.created_at),
        "part": args.part,
        **_window(text, args.offset),
    }


class GetJdInput(_Input):
    opportunity_id: int
    offset: int = Field(default=0, ge=0)


def get_jd(args: GetJdInput) -> dict:
    opp = opportunities.get_opportunity(args.opportunity_id)
    if opp is None:
        raise ToolError(f"no opportunity {args.opportunity_id}")
    if not opp.jd_text:
        # Not an error: "no JD text, but here is the URL" or "nothing recorded"
        # are both true answers the model should be able to state.
        return {"opportunity_id": opp.id, "jd_url": opp.jd_url, "jd_text": None}
    if args.offset >= len(opp.jd_text):
        raise ToolError(f"offset {args.offset} is past the end ({len(opp.jd_text)} chars)")
    return {"opportunity_id": opp.id, "jd_url": opp.jd_url, **_window(opp.jd_text, args.offset)}


# ── mail: an index rung and a detail rung (026 S4, planned as I5-3) ───────────

#: Emails listed per opportunity. Measured 2026-11-30: the busiest opportunity
#: has 43, the 90th percentile 15, so this cuts almost nothing — it is the
#: bound every tool has, not a page size.
EMAIL_INDEX_CAP = 50


class ListEmailsInput(_Input):
    opportunity_id: int


def list_emails(args: ListEmailsInput) -> dict:
    if opportunities.get_opportunity(args.opportunity_id) is None:
        raise ToolError(f"no opportunity {args.opportunity_id}")
    rows, total = emails.index(args.opportunity_id, EMAIL_INDEX_CAP)
    return {
        "opportunity_id": args.opportunity_id,
        "count": total,
        "truncated": total > len(rows),
        "emails": [
            {
                "email_id": r["id"],
                "date": _iso(r["effective_at"]),
                "direction": "out" if r["sent"] else "in",
                # Who is on the other side: the recipients of mail the owner
                # sent, the sender of anything else (`017_mail_direction_fix.md` P4).
                "counterpart": (
                    ", ".join(r["to_addrs"]) if r["sent"] else (r["from_name"] or r["from_addr"])
                ),
                "subject": r["subject"],
                "body_chars": r["body_chars"] or 0,
            }
            for r in rows
        ],
    }


class GetEmailInput(_Input):
    email_id: int
    offset: int = Field(default=0, ge=0)


def get_email(args: GetEmailInput) -> dict:
    email = emails.get_email(args.email_id)
    if email is None:
        raise ToolError(f"no email {args.email_id}")
    if email.opportunity_id is None:
        # Triage mail is not pipeline mail until a person places it, and a
        # message marked personal keeps nothing to read.
        raise ToolError(f"email {email.id} is not attached to an opportunity")
    text = email.body or email.snippet or ""
    if args.offset and args.offset >= len(text):
        raise ToolError(f"offset {args.offset} is past the end ({len(text)} chars)")
    sent = emails.is_sent(email.id)
    return {
        "email_id": email.id,
        "opportunity_id": email.opportunity_id,
        "date": _iso(email.occurred_at or email.created_at),
        "direction": "out" if sent else "in",
        "from": email.from_name or email.from_addr,
        "to": email.to_addrs,
        "subject": email.subject,
        # The body was never fetched; Gmail's one-line preview is all there is.
        "preview_only": email.body is None and bool(email.snippet),
        **_window(text, args.offset),
    }


# ── search ────────────────────────────────────────────────────────────────────


class SearchNotesInput(_Input):
    query: str = Field(min_length=1)
    opportunity_id: int | None = None


def search_notes(args: SearchNotesInput) -> dict:
    scope = ChatScope(opportunity_ids=(args.opportunity_id,)) if args.opportunity_id else None
    chunks = retrieval.retrieve(args.query, k=SEARCH_K, scope=scope)
    return {
        "results": [
            {
                "note_id": c.note_id,
                "opportunity_id": c.opportunity_id,
                "similarity": round(c.similarity, 3),
                "excerpt": c.content,
            }
            for c in chunks
        ]
    }


# ── write tools (Commit 2) ────────────────────────────────────────────────────
#
# Neither writes pipeline state. Each files a row a person decides on: a
# proposal in the Phase B queue, or a suggestion. The checks live in the
# services, not here, so the result tells the model what happened in terms it
# can act on: proposed, skipped and why, or an error to correct and retry.

_PROPOSAL_SKIPS: dict[ProposalSkipReason, str] = {
    ProposalSkipReason.ALREADY_REJECTED: (
        "the person already rejected this value from this note; do not propose it again"
    ),
    ProposalSkipReason.MATCHES_CURRENT: "the field already holds this value",
    ProposalSkipReason.NO_TARGET: (
        "nothing to write to: the note is not attached to an opportunity, or the "
        "opportunity has no employer for company_blurb"
    ),
    ProposalSkipReason.ALREADY_PROPOSED: "the same value is already waiting for review",
}

_SUGGESTION_SKIPS: dict[SuggestionSkipReason, str] = {
    SuggestionSkipReason.ALREADY_PENDING: "the same suggestion is already waiting for review",
    SuggestionSkipReason.RESOLVED_RECENTLY: (
        "the person already did or dismissed this, and nothing new has happened on "
        "the opportunity since; do not file it again"
    ),
    SuggestionSkipReason.MATCHES_CURRENT: "the opportunity already has that status",
}


class ProposeFieldChangeInput(_Input):
    note_id: int
    field: ExtractableField
    value: str = Field(min_length=1)
    evidence_quote: str = Field(min_length=1)


def propose_field_change(args: ProposeFieldChangeInput, run_id: int | None) -> dict:
    try:
        result = proposals.propose_from_agent(
            args.note_id, args.field, args.value, args.evidence_quote, agent_run_id=run_id
        )
    except proposals.AgentProposalDropped as exc:
        if exc.dropped.reason is DropReason.NO_EVIDENCE:
            raise ToolError(
                f"The evidence quote is not in note {args.note_id}. Copy a span verbatim "
                "from its summary, typed notes or transcript (get_note), then try again."
            ) from exc
        if exc.dropped.reason is DropReason.INVALID_ENUM:
            allowed = ", ".join(m.value for m in EXTRACTABLE_FIELD_ENUMS[args.field])
            raise ToolError(
                f"'{args.value}' is not a valid {args.field}; use one of: {allowed}."
            ) from exc
        raise ToolError(f"Not proposed: {exc.dropped.reason.value}.") from exc
    if result is None:
        raise ToolError(f"There is no note {args.note_id}.")
    if result.created:
        proposal = result.created[0]
        return {
            "outcome": "proposed",
            "proposal_id": proposal.id,
            "opportunity_id": proposal.opportunity_id,
            "replaced_a_pending_proposal": result.replaced > 0,
        }
    skip = result.skipped[0].reason
    return {"outcome": "skipped", "reason": skip.value, "meaning": _PROPOSAL_SKIPS[skip]}


class SuggestActionInput(_Input):
    opportunity_id: int
    kind: SuggestionKind
    title: str = Field(min_length=1, max_length=200)
    rationale: str = Field(min_length=1)
    evidence: list[SuggestionEvidence] = Field(default_factory=list)
    to_status: Status | None = None


def suggest_action(args: SuggestActionInput, run_id: int | None) -> dict:
    try:
        outcome = suggestions.suggest(
            args.opportunity_id,
            args.kind,
            args.title,
            args.rationale,
            args.evidence,
            args.to_status,
            agent_run_id=run_id,
        )
    except suggestions.SuggestionInvalid as exc:
        raise ToolError(str(exc)) from exc
    if outcome["outcome"] == "skipped":
        reason = outcome["reason"]
        return {"outcome": "skipped", "reason": reason.value, "meaning": _SUGGESTION_SKIPS[reason]}
    return outcome


# ── the registry ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict
    input_model: type[_Input]
    #: Read tools take the validated input; write tools also take the run id
    #: (`writes=True`), which they stamp on the row they file.
    run: Callable[..., dict]
    writes: bool = False

    def definition(self) -> dict:
        """The tool as the Messages API takes it."""
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
        }


def _schema(properties: dict, required: Sequence[str] = ()) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


_OPP_ID = {"type": "integer", "description": "An opportunity_id from an earlier result."}
_OFFSET = {
    "type": "integer",
    "minimum": 0,
    "description": "Where to start reading. Pass next_offset from a truncated result.",
}


def _registry() -> dict[str, Tool]:
    tools = [
        Tool(
            name="list_opportunities",
            description=(
                "List the job opportunities in the pipeline, one row each, with how long "
                "each has been quiet. Call this first when a question is about the "
                "pipeline as a whole, or to find an opportunity's id. Open stages only "
                "unless include_closed is set. last_inbound = the employer's newest "
                "conversation or email; last_outbound = the newest email the user sent. "
                "days_quiet = days since last_inbound (or since the row was created if "
                "the employer never spoke); the user's own emails do not reset it, and a "
                "status change is not contact. ball_in_court = 'them' when the user's "
                "email is newer than anything the employer said (waiting on their reply), "
                "else 'us'. days_since_outbound = days since last_outbound. "
                f"Stages: {_status_guide()}."
            ),
            input_schema=_schema(
                {
                    "status": {
                        "type": "string",
                        "enum": [s.value for s in Status],
                        "description": "Only this stage.",
                    },
                    "include_closed": {
                        "type": "boolean",
                        "description": "Include closed and parked stages too. Default false.",
                    },
                    "min_days_quiet": {
                        "type": "integer",
                        "minimum": 0,
                        "description": "Only opportunities quiet at least this many days.",
                    },
                    "has_contact": {
                        "type": "boolean",
                        "description": "true: someone has been in touch; false: never.",
                    },
                    "ball_in_court": {
                        "type": "string",
                        "enum": ["us", "them"],
                        "description": (
                            "Only rows where it is this side's turn: 'them' = the user "
                            "wrote last and is waiting; 'us' = the employer spoke last, "
                            "or nobody has."
                        ),
                    },
                    "company": {
                        "type": "string",
                        "minLength": 1,
                        "description": (
                            "Only employers whose name contains this, case-insensitive. "
                            "Use it to find one company's roles instead of listing the "
                            "whole pipeline; add include_closed to see its closed roles too."
                        ),
                    },
                }
            ),
            input_model=ListOpportunitiesInput,
            run=list_opportunities,
        ),
        Tool(
            name="review_pipeline",
            description=(
                "Every opportunity in ONE stage (or the opportunity_ids you name), with "
                "what is needed to say where each "
                "stands: the list_opportunities fields, entered_status_at (when it moved "
                "into this stage), contacts, the newest notes (id, title, date), the "
                "newest notes' summaries for the most active stages, and suggestions "
                "already pending. Use it instead of opening opportunities one by one "
                "when the question covers a whole stage — a status brief, or what is "
                "owed across a stage; call it once per stage. Read a note with get_note "
                "only when a summary is not enough, and do not re-file a pending "
                "suggestion. mail_stale = true means Gmail sync is behind "
                "(mail_synced_at is the last good sync): a reply may have arrived that "
                "is not stored, so say so in the answer before calling any role quiet. "
                f"Stages: {_status_guide()}."
            ),
            input_schema=_schema(
                {
                    "status": {
                        "type": "string",
                        "enum": [s.value for s in Status],
                        "description": "The stage to review. Give this or opportunity_ids.",
                    },
                    "opportunity_ids": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "minItems": 1,
                        "maxItems": REVIEW_IDS_CAP,
                        "description": "Review exactly these opportunities instead of a stage.",
                    },
                },
            ),
            input_model=ReviewPipelineInput,
            run=review_pipeline,
        ),
        Tool(
            name="get_opportunity",
            description=(
                "One opportunity's fields, contacts, status history, and an index of its "
                "notes (id, title, date, and how long each part is) — but no note text. "
                "Call this when a row from list_opportunities is worth a closer look, "
                "then read only the notes you need with get_note."
            ),
            input_schema=_schema({"opportunity_id": _OPP_ID}, required=["opportunity_id"]),
            input_model=GetOpportunityInput,
            run=get_opportunity,
        ),
        Tool(
            name="get_profile",
            description=(
                "An index of the candidate's own documents — resume, skills, projects — "
                "with ids and lengths but no text. Call this when a question needs the "
                "candidate's background, then read a document with get_note."
            ),
            input_schema=_schema({}),
            input_model=GetProfileInput,
            run=get_profile,
        ),
        Tool(
            name="get_note",
            description=(
                "One part of one note: 'summary' (an AI summary of a meeting), 'body' "
                "(text the candidate typed or pasted), or 'transcript' (the full "
                f"conversation). At most {TEXT_CAP} characters per call; a longer part "
                "comes back with truncated=true and a next_offset to continue from. "
                "Prefer summary; read a transcript only when the exact words matter."
            ),
            input_schema=_schema(
                {
                    "note_id": {"type": "integer", "description": "A note_id from an index."},
                    "part": {"type": "string", "enum": ["summary", "body", "transcript"]},
                    "offset": _OFFSET,
                },
                required=["note_id", "part"],
            ),
            input_model=GetNoteInput,
            run=get_note,
        ),
        Tool(
            name="get_jd",
            description=(
                "An opportunity's job description text, or its URL when no text was "
                f"saved. At most {TEXT_CAP} characters per call, with truncated and "
                "next_offset like get_note. Call this when a question turns on what the "
                "role asks for."
            ),
            input_schema=_schema(
                {"opportunity_id": _OPP_ID, "offset": _OFFSET}, required=["opportunity_id"]
            ),
            input_model=GetJdInput,
            run=get_jd,
        ),
        Tool(
            name="list_emails",
            description=(
                "An index of one opportunity's email, newest first: email_id, date, "
                "direction ('in' = from the employer's side, 'out' = the user sent it), "
                "counterpart, subject and body length — no body text. Call this when "
                "what happened is in mail rather than in a conversation, such as whether "
                "an application was sent or a recruiter replied; then read the emails "
                "you need with get_email."
            ),
            input_schema=_schema({"opportunity_id": _OPP_ID}, required=["opportunity_id"]),
            input_model=ListEmailsInput,
            run=list_emails,
        ),
        Tool(
            name="get_email",
            description=(
                "One email: date, direction, from, to, subject and body. At most "
                f"{TEXT_CAP} characters of body per call, with truncated and next_offset "
                "like get_note. preview_only = true means the body was never fetched and "
                "the text is Gmail's one-line preview."
            ),
            input_schema=_schema(
                {
                    "email_id": {
                        "type": "integer",
                        "description": "An email_id from list_emails.",
                    },
                    "offset": _OFFSET,
                },
                required=["email_id"],
            ),
            input_model=GetEmailInput,
            run=get_email,
        ),
        Tool(
            name="search_notes",
            description=(
                f"Semantic search over every conversation; returns the {SEARCH_K} closest "
                "excerpts, each with its note_id. Call this to find where something was "
                "said when you do not know which note it is in. Pass opportunity_id to "
                "search one opportunity's notes only."
            ),
            input_schema=_schema(
                {
                    "query": {"type": "string", "description": "What to look for."},
                    "opportunity_id": _OPP_ID,
                },
                required=["query"],
            ),
            input_model=SearchNotesInput,
            run=search_notes,
        ),
        Tool(
            name="propose_field_change",
            description=(
                "Propose a value for one of an opportunity's fields, stated in one of its "
                "conversations. Nothing changes until the person accepts it in the "
                "proposal queue. The evidence quote must be copied verbatim from that "
                "note, or the proposal is refused; read the note first. Fields: "
                f"{', '.join(f.value for f in ExtractableField)}. The result says whether "
                "it was proposed or skipped and why; a skip is not an error."
            ),
            input_schema=_schema(
                {
                    "note_id": {
                        "type": "integer",
                        "description": "The note that states the value.",
                    },
                    "field": {"type": "string", "enum": [f.value for f in ExtractableField]},
                    "value": {"type": "string", "description": "The value to store."},
                    "evidence_quote": {
                        "type": "string",
                        "description": "A short span, copied exactly, that states the value.",
                    },
                },
                required=["note_id", "field", "value", "evidence_quote"],
            ),
            input_model=ProposeFieldChangeInput,
            run=propose_field_change,
            writes=True,
        ),
        Tool(
            name="suggest_action",
            description=(
                "Suggest something the person should do about one opportunity. It goes "
                "on their list to mark done or dismiss; nothing changes on its own. "
                "Kinds: follow_up (contact someone; say who and why), status_change "
                "(set to_status; applied only if they accept, and never on a closed "
                "opportunity), prep (prepare for a coming conversation). Give a short "
                "title and the rationale. Evidence quotes, if any, must be verbatim from "
                "one of this opportunity's notes (note_id) or emails (email_id) — one of "
                "the two per item; leave evidence empty when the reason is not a quote, "
                "such as how long it has been quiet. Moving a role to a later stage needs "
                "evidence: an application confirmation or a sent application supports "
                "applied; a recruiter or hiring manager arranging a call supports "
                "screening. A message the user sent is not by itself evidence of an "
                "application — it may be networking. File only what the material "
                "supports. The result says whether it was filed or skipped and why."
            ),
            input_schema=_schema(
                {
                    "opportunity_id": _OPP_ID,
                    "kind": {"type": "string", "enum": [k.value for k in SuggestionKind]},
                    "title": {
                        "type": "string",
                        "maxLength": 200,
                        "description": "One line, e.g. 'Follow up with Sam Ortiz'.",
                    },
                    "rationale": {
                        "type": "string",
                        "description": "Why, in a sentence or two, grounded in what you read.",
                    },
                    "evidence": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "note_id": {"type": "integer"},
                                "email_id": {"type": "integer"},
                                "quote": {"type": "string"},
                            },
                            "required": ["quote"],
                            "additionalProperties": False,
                        },
                    },
                    "to_status": {
                        "type": "string",
                        "enum": [s.value for s in Status],
                        "description": "status_change only.",
                    },
                },
                required=["opportunity_id", "kind", "title", "rationale"],
            ),
            input_model=SuggestActionInput,
            run=suggest_action,
            writes=True,
        ),
    ]
    return {tool.name: tool for tool in tools}


TOOLS: dict[str, Tool] = _registry()

#: Every read tool — the default for a run that names no allowlist.
READ_TOOLS: tuple[str, ...] = tuple(name for name, tool in TOOLS.items() if not tool.writes)

#: The two tools that file rows for a person to decide on (Commit 2).
WRITE_TOOLS: tuple[str, ...] = tuple(name for name, tool in TOOLS.items() if tool.writes)

#: What an interactive /agent run holds: everything. Safe because every write
#: is gated — decided 2026-10-15, so the write tools are seen working, and
#: their accept rate measured, before anything runs unattended.
ALL_TOOLS: tuple[str, ...] = tuple(TOOLS)


def definitions(allowlist: Sequence[str]) -> list[dict]:
    """The definitions a run may see — ONLY its allowlist, in registry order.

    The first of the allowlist's two layers: the model cannot choose a tool it
    is never shown. `dispatch` is the second.
    """
    unknown = set(allowlist) - set(TOOLS)
    if unknown:
        raise ValueError(f"allowlist names unknown tools: {sorted(unknown)}")
    return [tool.definition() for name, tool in TOOLS.items() if name in allowlist]


# ── dispatch ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Outcome:
    """What one tool call produced, for the tool_result AND for the trace."""

    content: str
    is_error: bool
    duration_ms: int
    #: Short machine-readable reason when `is_error`; None otherwise. Kept apart
    #: from `content` so the trace can be grouped by failure kind.
    error: str | None = None


def dispatch(
    name: str, tool_input: object, allowlist: Sequence[str], *, run_id: int | None = None
) -> Outcome:
    """Run one tool call. NEVER raises: every failure is an error result.

    The model reads an error result and adapts — tries another tool, or says it
    cannot answer. An exception would end the run and lose every step before
    it, which is the worse outcome for anything short of a bug in the loop.
    """
    started = time.monotonic()

    def done(content: object, error: str | None = None) -> Outcome:
        text = content if isinstance(content, str) else json.dumps(content, default=str)
        elapsed = int((time.monotonic() - started) * 1000)
        return Outcome(content=text, is_error=error is not None, duration_ms=elapsed, error=error)

    if name not in allowlist:
        # The second layer. Reached when a model names a tool it was not shown,
        # which is rare but possible — and from Commit 3 on, different runs
        # hold different lists.
        return done(f"Tool '{name}' is not available in this run.", error="not_allowed")
    tool = TOOLS.get(name)
    if tool is None:
        return done(f"There is no tool named '{name}'.", error="unknown_tool")

    try:
        args = tool.input_model.model_validate(tool_input)
    except ValidationError as exc:
        return done(f"Invalid input for {name}: {exc}", error="invalid_input")

    try:
        return done(tool.run(args, run_id) if tool.writes else tool.run(args))
    except ToolError as exc:
        return done(str(exc), error="tool_error")
    except Exception as exc:  # noqa: BLE001 — see docstring: a result, not a crash
        return done(f"{name} failed: {type(exc).__name__}: {exc}", error="exception")
