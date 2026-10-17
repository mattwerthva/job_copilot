"""Field proposals — the human gate between extraction and a write.  OWNER: Phase B, Commit 2.

Commit 1 built `services/extract.py`: a note in, verified field values out, and
nothing written. This module is the rest of the loop
(`requirements/phase_b_plan.md` §3):

    a synced note  ->  extract candidate field values   (Commit 1)
                   ->  store as PROPOSALS, never writes  ← here
                   ->  show a per-field before/after diff (frontend)
                   ->  human accepts or rejects each field
                   ->  accepted values write THROUGH THE SERVICE LAYER  ← here

THE MODEL PROPOSES, THE SERVICE LAYER WRITES, THE HUMAN DECIDES. Same shape as
Granola attach/dismiss and Phase A's folder proposals — three features, one
interaction pattern, so the next AI write reuses it rather than inventing a
fourth.

WHY ACCEPT GOES THROUGH `services.opportunities` AND NOT AN UPDATE STATEMENT
---------------------------------------------------------------------------
Nothing here writes `opportunities` or `companies` directly. `accept()` builds
a Pydantic `OpportunityUpdate` / `CompanyUpdate` and hands it to the same
function the inline UI edit calls.

It matters less for what those functions do today — `location` needs none of
`update_opportunity`'s status logging or JD side effects — than for the next
rule somebody adds to them. A direct UPDATE here means AI writes silently opt
out of every future invariant, and PRD §2.3's "N writers, one service layer"
stops being an invariant and becomes a slogan. The LLM is the fourth writer;
it uses the same door as the form.

`model_validate({column: value})` is what makes that work against the partial-
update contract: Pydantic records `model_fields_set` from what was passed in,
so `model_dump(exclude_unset=True)` downstream sees exactly one key and every
other column is left alone.

THE THREE REASONS A VERIFIED VALUE NEVER BECOMES A PROPOSAL
-----------------------------------------------------------
See `enums.ProposalSkipReason`. All three protect the same scarce resource —
the human's willingness to keep reading the panel — and all three are counted
rather than silently applied, because a silent skip and a broken prompt look
identical from the outside.
"""

from datetime import datetime
from typing import Any

from app.config import get_settings
from app.db import query, query_one, transaction
from app.enums import (
    FIELD_TARGETS,
    ExtractableField,
    ProposalSkipReason,
    ProposalStatus,
    ProposalTarget,
)
from app.models import (
    CompanyUpdate,
    DroppedField,
    ExtractedField,
    ExtractionResult,
    NoteExtraction,
    NoteExtractRun,
    OpportunityUpdate,
    ProposalCreateResult,
    ProposalOut,
    SkippedProposal,
)
from app.services import extract
from app.services import notes as notes_service
from app.services import opportunities as opportunities_service
from app.services.tasks import TEXT_CHANGED_AT


class ProposalNotPending(RuntimeError):
    """Accept/reject on a proposal that was already decided.

    A conflict, not a not-found: the row exists and its decision stands. Worth
    distinguishing because the honest cause is two tabs open on one panel, and
    "already decided" is a much better thing to read than a silent second write.
    """


class ProposalTargetMissing(RuntimeError):
    """The row an accepted proposal would write to is gone.

    `opportunity_id` carries an ON DELETE CASCADE so an opportunity cannot
    orphan its proposals. A `company` target can, in principle: `target_id`
    points at one of two tables and so carries no foreign key. Rather than
    write nothing and report success, this raises.
    """


# ── reads ───────────────────────────────────────────────────────────────────

#: Every proposal read joins the note, so the panel can say WHICH conversation
#: said this without a second request.
_SELECT = """
    SELECT p.*, n.title AS note_title, n.occurred_at AS note_occurred_at
    FROM field_proposals p
    JOIN notes n ON n.id = p.note_id
"""


def _row_to_out(row: dict) -> ProposalOut:
    return ProposalOut(**row)


def list_for_opportunity(opportunity_id: int, include_decided: bool = False) -> list[ProposalOut]:
    """This opportunity's proposals, oldest conversation first.

    Chronological, not newest-first like the timeline: an opportunity's facts
    arrive in layers (a lead has a company, a recruiter screen states the title
    and comp, a technical round restates none of it), so reading the proposals
    in the order the conversations happened reads as a progression. Yield tracks
    the note's STAGE rather than its size — `phase_b_plan.md` Commit 3 measured
    an 85K-char technical interview yielding one field against a 14K recruiter
    screen yielding six — and until a stage field exists (`next_steps.md` §7)
    the date is the closest thing to a stage label there is.

    `include_decided` returns accepted and rejected rows too. Same idiom as
    `include_dismissed` / `include_terminal` elsewhere: the default view hides
    what has been dealt with, and the flag is how you audit it. Reading the
    rejected rows back matters more here than usual — they ARE the memory, so
    "why is it not proposing X?" is answered by looking at them.
    """
    rows = query(
        _SELECT
        + """
        WHERE p.opportunity_id = %(opportunity_id)s
          AND (%(include_decided)s OR p.status = 'pending')
        ORDER BY n.occurred_at ASC NULLS LAST, p.id ASC
        """,
        {"opportunity_id": opportunity_id, "include_decided": include_decided},
    )
    return [_row_to_out(row) for row in rows]


def get_proposal(proposal_id: int) -> ProposalOut | None:
    """One proposal, or None."""
    row = query_one(_SELECT + " WHERE p.id = %(id)s", {"id": proposal_id})
    return _row_to_out(row) if row else None


# ── creating proposals from an extraction ───────────────────────────────────


def _current_value(row: dict | None, column: str) -> str | None:
    """The target column's value, with empty string folded to "nothing there".

    `job_title = ''` and `job_title IS NULL` both mean the column is empty, and
    a proposal against either one is a FILL rather than a change. Folding them
    here means the rest of this module has one notion of "populated".
    """
    if row is None:
        return None
    value = row.get(column)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def create_from_extraction(
    result: ExtractionResult, *, agent_run_id: int | None = None
) -> ProposalCreateResult:
    """Turn one `ExtractionResult` into pending rows. THE ONLY WRITER OF THIS TABLE.

    Phase E's agent writes here too, through `propose_from_agent`, which builds
    a one-field `ExtractionResult` and passes its run id. Same skips, same
    insert: an agent proposal is not a second kind of row.

    Every verified field lands in exactly one outcome, and every outcome is
    counted:

      created   — a pending row now exists for it (fresh, or having displaced an
                  earlier pending row for the same note+field)
      replaced  — how many of those displaced an earlier pending row
      skipped   — ALREADY_REJECTED / MATCHES_CURRENT / NO_TARGET

    Atomic per note: a half-inserted extraction would leave the panel showing
    some of one conversation's fields and not others, with no way to tell which.
    """
    note = query_one(
        "SELECT id, opportunity_id FROM notes WHERE id = %(id)s", {"id": result.note_id}
    )
    if note is None:
        return ProposalCreateResult(note_id=result.note_id)

    created: list[ProposalOut] = []
    replaced = 0
    skipped: list[SkippedProposal] = []

    with transaction() as conn:
        opportunity, company = _load_targets(conn, note["opportunity_id"])

        for item in result.fields:
            target, column = FIELD_TARGETS[item.field]
            target_row = opportunity if target is ProposalTarget.OPPORTUNITY else company

            # NO_TARGET: an unattached inbox note (7 of 87 here), or a
            # company_blurb off an opportunity with no employer. An unknown
            # employer is the ABSENCE of a row, not a row named "TBD", so there
            # is genuinely nothing to write to.
            if target_row is None:
                skipped.append(
                    SkippedProposal(
                        field=item.field, value=item.value, reason=ProposalSkipReason.NO_TARGET
                    )
                )
                continue

            value_key = extract.normalise(item.value)
            current = _current_value(target_row, column)

            # MATCHES_CURRENT: no change, so nothing to decide. This is why an
            # ACCEPTED value needs no memory of its own — accepting wrote the
            # column, and the column is the memory. It catches a hand-typed
            # value that never saw a proposal too.
            if current is not None and extract.normalise(current) == value_key:
                skipped.append(
                    SkippedProposal(
                        field=item.field,
                        value=item.value,
                        reason=ProposalSkipReason.MATCHES_CURRENT,
                    )
                )
                continue

            # ALREADY_REJECTED: THE RULE THAT KEEPS THE PANEL WORTH READING.
            # A rejected row IS the memory — no second table — and `value_key`
            # is why "Remote" after a rejected "remote" is the same question
            # rather than a new one.
            if _is_rejected(conn, note["id"], item.field, value_key):
                skipped.append(
                    SkippedProposal(
                        field=item.field,
                        value=item.value,
                        reason=ProposalSkipReason.ALREADY_REJECTED,
                    )
                )
                continue

            # ALREADY_PROPOSED: another note on this opportunity is already
            # asking this exact question. Collapsing IDENTICAL values is not
            # supersession — there is no winner to pick, because the values do
            # not differ. Three conversations saying "remote" is one answer.
            if _is_already_proposed(
                conn, note["opportunity_id"], item.field, value_key, note["id"]
            ):
                skipped.append(
                    SkippedProposal(
                        field=item.field,
                        value=item.value,
                        reason=ProposalSkipReason.ALREADY_PROPOSED,
                    )
                )
                continue

            # A pending row for this note+field is the model's PREVIOUS opinion
            # and nobody has decided on it, so a newer run replaces it outright
            # — value, evidence, model and prompt_version together. If v2 fixed
            # a wrong salary, v2's answer is the one that should be on screen.
            # Deleting rather than updating keeps one insert path.
            displaced = conn.execute(
                """
                DELETE FROM field_proposals
                WHERE note_id = %(note_id)s AND field = %(field)s AND status = 'pending'
                RETURNING id
                """,
                {"note_id": note["id"], "field": item.field.value},
            ).fetchone()
            if displaced is not None:
                replaced += 1

            row = conn.execute(
                """
                INSERT INTO field_proposals (
                    note_id, opportunity_id, target, target_id, field,
                    current_value, proposed_value, value_key, evidence,
                    status, model, prompt_version, agent_run_id
                ) VALUES (
                    %(note_id)s, %(opportunity_id)s, %(target)s, %(target_id)s, %(field)s,
                    %(current_value)s, %(proposed_value)s, %(value_key)s, %(evidence)s,
                    'pending', %(model)s, %(prompt_version)s, %(agent_run_id)s
                )
                RETURNING *
                """,
                {
                    "note_id": note["id"],
                    "opportunity_id": note["opportunity_id"],
                    "target": target.value,
                    "target_id": target_row["id"],
                    "field": item.field.value,
                    "current_value": current,
                    "proposed_value": item.value,
                    "value_key": value_key,
                    "evidence": item.evidence,
                    "model": result.model,
                    "prompt_version": result.prompt_version,
                    "agent_run_id": agent_run_id,
                },
            ).fetchone()
            created.append(_row_to_out({**row, "note_title": None, "note_occurred_at": None}))

    # Re-read through the note join so `created` carries the same shape a GET
    # would return. Same reasoning as `update_opportunity` re-reading: one extra
    # query is cheap, two code paths that disagree about a payload are not.
    if created:
        fresh = {c.id for c in created}
        created = [p for p in list_for_opportunity(note["opportunity_id"]) if p.id in fresh]

    return ProposalCreateResult(
        note_id=result.note_id, created=created, replaced=replaced, skipped=skipped
    )


#: `prompt_version` on an agent-filed row. An agent proposal is identified by
#: `agent_run_id`, and its "prompt" is the whole run, which the trace holds.
AGENT_PROMPT_VERSION = 0


class AgentProposalDropped(ValueError):
    """The agent's value failed the same check an extracted one must pass —
    most often a quote that is not in the note. Reported to the model as an
    error result so it can read the note and try again."""

    def __init__(self, dropped: DroppedField) -> None:
        super().__init__(dropped.reason.value)
        self.dropped = dropped


def propose_from_agent(
    note_id: int,
    field: ExtractableField,
    value: str,
    evidence: str,
    *,
    agent_run_id: int | None,
) -> ProposalCreateResult | None:
    """The agent's `propose_field_change`, as one extracted field. None if the
    note does not exist; raises `AgentProposalDropped` if the value fails
    verification.

    NOT A SECOND IMPLEMENTATION. The evidence check is `extract.verify` against
    `extract.build_source_text`, and the skips and insert are
    `create_from_extraction`, so a proposal from the agent and one from the
    extraction pass are held to the same rules by construction. One
    consequence, kept on purpose: a pending row for the same note and field is
    REPLACED, whichever wrote it. Nobody has decided on it, and the newer
    opinion is the one to show.
    """
    note = query_one(
        "SELECT id, title, ai_summary, body, transcript FROM notes WHERE id = %(id)s",
        {"id": note_id},
    )
    if note is None:
        return None
    kept, dropped = extract.verify(
        NoteExtraction(fields=[ExtractedField(field=field, value=value, evidence=evidence)]),
        extract.build_source_text(note),
    )
    if dropped:
        raise AgentProposalDropped(dropped[0])
    result = ExtractionResult(
        note_id=note_id,
        fields=kept,
        model=get_settings().anthropic_model,
        prompt_version=AGENT_PROMPT_VERSION,
    )
    return create_from_extraction(result, agent_run_id=agent_run_id)


def _load_targets(conn, opportunity_id: int | None) -> tuple[dict | None, dict | None]:
    """(opportunity row, company row) — two queries, not one per field."""
    if opportunity_id is None:
        return None, None
    opportunity = conn.execute(
        "SELECT * FROM opportunities WHERE id = %(id)s", {"id": opportunity_id}
    ).fetchone()
    if opportunity is None or opportunity.get("company_id") is None:
        return opportunity, None
    company = conn.execute(
        "SELECT * FROM companies WHERE id = %(id)s", {"id": opportunity["company_id"]}
    ).fetchone()
    return opportunity, company


def _is_already_proposed(
    conn, opportunity_id: int, field: ExtractableField, value_key: str, note_id: int
) -> bool:
    """Is another note on this opportunity already asking this exact question?

    Scoped to the OPPORTUNITY, unlike `_is_rejected` which is per-note — and the
    difference is deliberate. A rejection is a judgement about one conversation's
    claim; a duplicate is the same claim arriving twice, and which conversation
    carried it does not change the answer.

    `note_id <> :note_id` excludes this note's own pending row, which the insert
    path is about to replace. Without it a re-extraction of one note would skip
    its own field forever, because it would find the row it is replacing.

    THE FIRST NOTE TO SAY IT WINS, and that falls out rather than being decided:
    the bulk pass walks notes chronologically (`notes.needing_extraction`), so
    the surviving row is the earliest conversation that stated the value. The
    evidence quote on it is therefore the first time it was said, which is the
    more useful one to read.
    """
    row = conn.execute(
        """
        SELECT 1 FROM field_proposals
        WHERE opportunity_id = %(opportunity_id)s AND field = %(field)s
          AND value_key = %(value_key)s AND status = 'pending'
          AND note_id <> %(note_id)s
        LIMIT 1
        """,
        {
            "opportunity_id": opportunity_id,
            "field": field.value,
            "value_key": value_key,
            "note_id": note_id,
        },
    ).fetchone()
    return row is not None


def _is_rejected(conn, note_id: int, field: ExtractableField, value_key: str) -> bool:
    """Has this exact value already been refused on this note?

    Note-scoped, matching `phase_b_plan.md`'s rule 1 as written. The wider
    scope — remembering the refusal for the whole opportunity — would also stop
    a second note that states the same value from re-asking, and is worth
    revisiting if that turns out to be common in Commit 3's bulk review.

    `md5(value_key)` is what `field_proposals_memory_idx` indexes (migration
    0010 — a long `jd_text` overflows a btree entry). The hash predicate lets
    the index serve the lookup; the raw comparison beside it makes a collision
    harmless. Drop either and the query is wrong or slow.
    """
    row = conn.execute(
        """
        SELECT 1 FROM field_proposals
        WHERE note_id = %(note_id)s AND field = %(field)s
          AND md5(value_key) = md5(%(value_key)s) AND value_key = %(value_key)s
          AND status = 'rejected'
        LIMIT 1
        """,
        {"note_id": note_id, "field": field.value, "value_key": value_key},
    ).fetchone()
    return row is not None


# ── the human gate ──────────────────────────────────────────────────────────

#: target -> (the partial-update model, the service function that applies it).
#: Both writers live in `services.opportunities`; neither is reimplemented here.
_WRITERS: dict[ProposalTarget, tuple[type, Any]] = {
    ProposalTarget.OPPORTUNITY: (OpportunityUpdate, opportunities_service.update_opportunity),
    ProposalTarget.COMPANY: (CompanyUpdate, opportunities_service.update_company),
}


def accept(proposal_id: int) -> ProposalOut | None:
    """Write the proposed value through the service layer, then mark it accepted.

    THAT ORDER IS NOT ARBITRARY. The write opens its own transaction (the
    service functions own theirs), so the two steps are not one atomic unit,
    and the failure between them has to fail in the safe direction:

      write -> mark   a crash leaves the column written and the proposal
                      pending. You see it once more, accept it once more, and
                      the second write is byte-identical. Harmless — and
                      re-extraction will not raise it again either, because
                      MATCHES_CURRENT now suppresses it.
      mark -> write   a crash records `accepted` for a write that never
                      happened. That is a lie in the audit trail, and audit is
                      half of why `model` and `prompt_version` are on the row.

    Rule 2 of the re-extraction rules is satisfied by the human, not by code:
    a populated column shows as a CHANGE in the panel, and this function only
    runs because they looked at it and said yes.
    """
    row = query_one("SELECT * FROM field_proposals WHERE id = %(id)s", {"id": proposal_id})
    if row is None:
        return None
    if row["status"] != ProposalStatus.PENDING.value:
        raise ProposalNotPending(f"proposal {proposal_id} is already {row['status']}")

    target = ProposalTarget(row["target"])
    _, column = FIELD_TARGETS[ExtractableField(row["field"])]
    update_model, write = _WRITERS[target]

    # One key in, one column out. Pydantic validates it on the way — including
    # re-checking work_mode / source against their enums, on a value that has
    # been sitting in a database row since it was extracted.
    payload = update_model.model_validate({column: row["proposed_value"]})
    if write(row["target_id"], payload) is None:
        raise ProposalTargetMissing(
            f"proposal {proposal_id} targets {target.value} {row['target_id']}, "
            "which no longer exists"
        )

    return _decide(proposal_id, ProposalStatus.ACCEPTED)


def reject(proposal_id: int) -> ProposalOut | None:
    """Refuse the value. Writes nothing but this row — and this row is the memory.

    Nothing else has to happen: `create_from_extraction` consults the rejected
    rows on every insert, so the refusal is what stops the value being offered
    again on the next prompt version.
    """
    row = query_one("SELECT status FROM field_proposals WHERE id = %(id)s", {"id": proposal_id})
    if row is None:
        return None
    if row["status"] != ProposalStatus.PENDING.value:
        raise ProposalNotPending(f"proposal {proposal_id} is already {row['status']}")
    return _decide(proposal_id, ProposalStatus.REJECTED)


def _decide(proposal_id: int, status: ProposalStatus) -> ProposalOut | None:
    with transaction() as conn:
        conn.execute(
            """
            UPDATE field_proposals
            SET status = %(status)s, decided_at = now()
            WHERE id = %(id)s AND status = 'pending'
            """,
            {"id": proposal_id, "status": status.value},
        )
    return get_proposal(proposal_id)


# ── the whole loop, for one note ────────────────────────────────────────────


def record_extraction(result: ExtractionResult) -> NoteExtractRun:
    """Turn one extraction into proposals and stamp the note. MAKES NO API CALL.

    THE REJOIN POINT for the two callers that ask a model to read a note: the
    per-note button below, and Commit 3's bulk pass over the whole corpus. One
    of them made a synchronous request and the other collected a line out of a
    Batch API result file hours later — and from here on that is invisible.

    Which is the point. The three suppression rules, the audit stamp on every
    row and the processing-state stamp on the note all live in one place, so a
    proposal created overnight and one created by a click are the same row by
    construction rather than by two implementations agreeing.

    The stamp is written LAST, after the proposals are committed, so a failure
    anywhere above leaves the note looking unprocessed and the next pass picks
    it up again. That single ordering choice is what makes the bulk pass
    resumable: "what still needs processing?" stays a query over `notes`
    (`services.notes.needing_extraction`) with no separate progress file that
    could disagree with the database.
    """
    batch = create_from_extraction(result)
    notes_service.mark_extracted(result.note_id, result.prompt_version)

    return NoteExtractRun(
        note_id=result.note_id,
        created=batch.created,
        replaced=batch.replaced,
        skipped=batch.skipped,
        dropped=result.dropped,
        model=result.model,
        prompt_version=result.prompt_version,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
    )


#: "This note is owed an extraction", over `notes` aliased `n`, with an
#: `%(cutover)s` parameter. What `app.worker`'s extract handler derives tasks
#: from (`processing_pipeline.md` §7). Each clause is a decision:
#:
#:   * ATTACHED. An inbox note can only produce NO_TARGET skips, and stamping it
#:     extracted would stop it being read once it is filed. Filing it is what
#:     makes it owed.
#:   * HAS SOMETHING TO READ beyond a title — a Granola note can exist before its
#:     summary or transcript does, and its text arriving moves `source_updated_at`.
#:   * CHANGED AFTER THE CUTOVER. Keeps notes deliberately left unextracted
#:     (Phase E 0b) out of the queue. Not status-filtered: anything new is
#:     extracted whatever stage its opportunity is in.
#:   * CHANGED AFTER ITS LAST EXTRACTION. And deliberately NOT "below the current
#:     prompt version": a prompt bump would queue the whole corpus — spend, plus
#:     a review flood. Re-extracting after a prompt change stays a manual
#:     `make extract ARGS="--opportunity …"`.
EXTRACTION_OWED = f"""
    n.opportunity_id IS NOT NULL
    AND (coalesce(n.ai_summary, '') <> '' OR coalesce(n.body, '') <> ''
         OR coalesce(n.transcript, '') <> '')
    AND {TEXT_CHANGED_AT} > %(cutover)s
    AND (n.extracted_at IS NULL OR {TEXT_CHANGED_AT} > n.extracted_at)
"""


def extract_note(note_id: int, *, http_client=None) -> NoteExtractRun | None:
    """Extract one note and turn the result into proposals. One live API call.

    The human-invoked half of the loop. Commit 3's bulk pass does not call this
    — it cannot, because the Batch API replaces the *call* in the middle — but
    it shares both halves around it: `extract.build_request` /
    `extract.result_from_parsed` on the way out and back, and
    `record_extraction` above on the way into the database.

    NOT the per-OPPORTUNITY extraction parked in `next_steps.md` §7. This is the
    same per-note call Commit 1 built; the only new thing is that a human can
    ask for it on one note. Nothing here knows about supersession or about
    assembling an opportunity's full history, which is what that decision is
    about and what Phase C's brief machinery will provide.

    Raises `anthropic_client.ExtractionUnavailable` when the response cannot be
    read — deliberately not the same outcome as a conversation that stated
    nothing, which comes back as a run with no created proposals.
    """
    note = query_one("SELECT * FROM notes WHERE id = %(id)s", {"id": note_id})
    if note is None:
        return None

    return record_extraction(extract.extract_from_note(note, http_client=http_client))


def pending_count(opportunity_id: int) -> int:
    """How many proposals await a decision. Used by tests and Commit 3's summary."""
    row = query_one(
        "SELECT count(*) AS n FROM field_proposals "
        "WHERE opportunity_id = %(id)s AND status = 'pending'",
        {"id": opportunity_id},
    )
    return int(row["n"]) if row else 0


def last_extracted(note_id: int) -> tuple[datetime | None, int | None]:
    """(extracted_at, extraction_version) for one note — the processing-state gate."""
    row = query_one(
        "SELECT extracted_at, extraction_version FROM notes WHERE id = %(id)s", {"id": note_id}
    )
    if row is None:
        return None, None
    return row["extracted_at"], row["extraction_version"]
