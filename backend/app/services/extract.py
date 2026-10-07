"""LLM extraction — read a note, PROPOSE field values, never write.  OWNER: Phase B, Commit 1.

The loop this sits at the head of (requirements/phase_b_plan.md §3):

    a synced note  ->  extract candidate field values  (LLM, structured output)
                   ->  store as PROPOSALS, never as writes   (Commit 2)
                   ->  show a per-field before/after diff    (Commit 2)
                   ->  human accepts or rejects each field   (Commit 2)
                   ->  accepted values write through the service layer

This module owns the first arrow only. It has NO SQL and performs NO writes:
it is a function of (note, prompt) -> proposals, which is what makes it
testable against fixtures without a database or a network.

WHERE THE CONSTRAINTS LIVE, and why they are not all in one place
-----------------------------------------------------------------
Structured output puts a JSON Schema on the request and constrains sampling, so
`field` — a closed set — is enforced BY THE DECODER: the model is structurally
incapable of proposing a column we have no home for.

`value` is a plain string even for `work_mode` and `source`, which are also
closed sets. A discriminated union would push those into the decoder too, at
the cost of three variant classes threaded through the proposals table, the
router and `api.ts`. For two fields whose valid values are a two-line check,
one flat shape is worth more than the extra constraint — so those are named in
the prompt AND validated here, and a bad value is a counted drop rather than a
parse failure. Revisit if a third closed-set field ever shows up.

The evidence check is OURS by necessity, not by choice: no schema can express
"this string must appear in that other string".
"""

from typing import NamedTuple

from app import anthropic_client
from app.config import get_settings
from app.enums import EXTRACTABLE_FIELD_ENUMS, DropReason, ExtractableField
from app.models import DroppedField, ExtractedField, ExtractionResult, NoteExtraction

# ── The prompt ───────────────────────────────────────────────────────────────
#
# BUMP `extraction_prompt_version` IN config.py WHENEVER THIS CHANGES. It is
# stamped on every proposal, so a bad revision is auditable after the fact
# ("every wrong salary came from v2") and deleting a bad batch is one DELETE.
# Notes are effectively immutable once synced; the PROMPT is what iterates, and
# the re-extraction gate cannot see our own pipeline changing unless we version
# it. Same lesson as Granola's `force_refresh`.

_SYSTEM = """\
You read one conversation from a job search and report field values that the \
conversation states as fact.

The conversation comes in up to three labelled sections: a Summary (an AI \
rewrite of the meeting), Typed notes (text the candidate wrote or pasted — \
links and job descriptions usually live here), and a Transcript (speech). All \
three are evidence. Typed notes state fact just as much as speech does.

The person searching is the one being recruited. Statements come from either \
side of the conversation; a recruiter describing the role is stating fact about \
it just as much as the candidate is.

Report a field ONLY when the conversation says it. Your own knowledge of the \
company, the role or the market is not evidence. If a role at this company \
usually pays a certain range, that is not what this conversation said, and it \
does not go in the output.

For every field you report, copy a short verbatim span from the conversation \
that states it. Copy the words exactly as they appear, including any \
disfluency — do not tidy, correct, translate or summarise them. A span you \
cannot copy exactly is a field you should omit.

jd_url and jd_text are QUOTED, not read: the value is copied verbatim from the \
conversation, and the evidence is the same text as the value.

Prefer omitting a field to guessing at one. An empty result is a correct \
answer for a conversation that states nothing.

A record that a topic was NOT covered is not a value for that field. \
"Salary range not discussed", "we didn't get to location", "TBD — nothing \
said yet" all mean the conversation is silent on that field, so omit it. \
Reporting the absence as the value writes the note-taker's bookkeeping into \
the field itself, which is worse than leaving it empty. This is different from \
the conversation actively stating that something is undetermined — "the band \
isn't set yet, we'd figure it out at offer" is a real answer about \
compensation, and belongs in salary.

The fields:

- job_title    The role's title. The role being discussed, not the person's
               current or previous job.
- location     Where the role is based, as said (a city, a region, "anywhere in
               the US"). Not the location of the call or of the speakers.
- work_mode    One of exactly: remote, hybrid, onsite.
- salary       Compensation as stated, in whatever form it was said — a number,
               a range, "market rate", "still to be determined". Free text on
               purpose; do not normalise it.
- source       How this opportunity first reached the candidate. One of
               exactly: recruiter, inbound, referral, job_board.
- company_blurb  One or two sentences on what the company does, drawn from how
               it was described in this conversation.
- jd_url       A link to this role's job posting, exactly as written. Not a
               link to the company's homepage, a meeting, or a document.
- jd_text      The job description itself, when it was pasted in: the posting's
               own words, copied whole and verbatim. Not the candidate's notes
               about the role, and not a summary of it.
"""

#: Belt and braces on the length cap: a transcript far past this is not a
#: conversation about one role, and truncating is better than a 400. The
#: biggest real transcript in this corpus is ~80k characters.
_MAX_SOURCE_CHARS = 400_000


def build_source_text(note: dict) -> str:
    """The text a proposal must be evidenced against: summary, typed notes, transcript.

    All three, not just the transcript: Granola REWRITES what you type into its
    summary, so a fact can be stated cleanly in the summary and only obliquely
    in the raw transcript (`next_steps.md` §4c — extraction, not template
    parsing). A quote from any one is real evidence.

    `body` (what the candidate typed or pasted) sits between the other two,
    labelled, in the same order and with the same labels as
    `brief._render_notes` — a rewrite, typed text and speech are three kinds of
    evidence, and a reader that cannot tell them apart cannot weigh them. It is
    where pasted links and job descriptions live: without it a correct quote of
    a URL fails the evidence check (`processing_pipeline.md` §2).

    The labels are part of the haystack, so a quote may straddle one. Harmless:
    a label is our text, not a fact, and no field value can be built from it.
    """
    sections = [
        ("", note.get("title")),
        ("Summary:\n", note.get("ai_summary")),
        ("Typed notes (written or pasted by the candidate):\n", note.get("body")),
        ("Transcript:\n", note.get("transcript")),
    ]
    parts = [label + text.strip() for label, text in sections if text and text.strip()]
    return "\n\n".join(parts)[:_MAX_SOURCE_CHARS]


def build_user_prompt(note: dict) -> str:
    """The per-note half of the request. Pure — no client, no database."""
    return f"<conversation>\n{build_source_text(note)}\n</conversation>"


# ── Verification ─────────────────────────────────────────────────────────────


def normalise(text: str) -> str:
    """Collapse whitespace and case for comparison.

    NOT a fuzzy match — the evidence check must still fail on invented text. It
    absorbs exactly the differences a faithful copy legitimately picks up:
    rendered transcripts wrap lines and carry speaker labels, so a quote copied
    across a line break differs from the source by whitespace alone. Without
    this the check rejects good proposals for a reason that has nothing to do
    with whether the model made the value up.

    PUBLIC because Commit 2 needs the SAME rule for a different job: a rejected
    value is remembered under this normalisation, so re-proposing "Remote"
    after "remote" was rejected is suppressed rather than asked again. One
    definition, two call sites — see `services/proposals.py`.
    """
    return " ".join(text.split()).casefold()


def verify(
    extraction: NoteExtraction, source_text: str
) -> tuple[list[ExtractedField], list[DroppedField]]:
    """Split the model's fields into survivors and counted drops.

    THE EVIDENCE CHECK IS THE POINT. A field whose quote is not in the note is
    dropped, which catches the failure mode that matters: a plausible value the
    model produced from its own priors rather than from this conversation. To
    fabricate a value it must also fabricate a quote, and a fabricated quote is
    not in the source.

    What it does NOT catch: a real quote supporting a wrong reading. The model
    can correctly quote "we're flexible on location" and propose
    `location = "Flexible"`. This kills fabrication, not misreading — misreading
    is what the human gate in Commit 2 is for. Do not let the check's existence
    talk you into trusting the output.
    """
    haystack = normalise(source_text)
    kept: list[ExtractedField] = []
    dropped: list[DroppedField] = []
    seen: set[ExtractableField] = set()

    for item in extraction.fields:
        value = item.value.strip()
        evidence = item.evidence.strip()

        closed_set = EXTRACTABLE_FIELD_ENUMS.get(item.field)
        reason: DropReason | None = None
        if not value or not evidence:
            reason = DropReason.EMPTY_VALUE
        elif item.field in seen:
            # First one wins. Two proposals for one field would make per-field
            # approval incoherent — accepting both means one silently
            # overwrites the other.
            reason = DropReason.DUPLICATE_FIELD
        elif closed_set is not None and value.lower() not in {m.value for m in closed_set}:
            reason = DropReason.INVALID_ENUM
        elif normalise(evidence) not in haystack:
            reason = DropReason.NO_EVIDENCE

        if reason is not None:
            dropped.append(
                DroppedField(field=item.field, value=value, evidence=evidence, reason=reason)
            )
            continue

        seen.add(item.field)
        kept.append(
            ExtractedField(
                field=item.field,
                value=value.lower() if closed_set is not None else value,
                evidence=evidence,
            )
        )

    return kept, dropped


# ── Orchestration ────────────────────────────────────────────────────────────
#
# THE CALL IS THE ONLY FORK. Two callers ask this module to read a note: the
# per-note button (`services.proposals.extract_note`, one synchronous request)
# and Commit 3's bulk pass (`app.extract_all`, 90-odd requests as one Batch API
# job). They are different SDK surfaces — the batch has no `messages.parse` and
# no open connection — so something has to differ.
#
# What differs is exactly one step. `build_request` composes the prompt;
# `result_from_parsed` verifies the answer against the note it came from. Both
# callers use both, and fork only on how the bytes travel:
#
#     build_request ─┬─ parse_note_extraction ──┬─ result_from_parsed
#                    └─ submit/collect a batch ─┘
#
# That is the property "one code path" was shorthand for. A proposal from the
# overnight run and one from the button are the same row by construction,
# because the prompt and the evidence check are literally the same functions —
# not because the two paths happen to have been written to agree.


class ExtractionRequest(NamedTuple):
    """Everything needed to ASK about one note, and nothing about how to ask.

    `source_text` rides along because it is not only the prompt input — it is
    the haystack the evidence check needs afterwards, and re-deriving it at
    verification time would let the two drift. In the batch case the answer
    arrives minutes to hours later, so the text it must be checked against has
    to survive the wait; keeping them in one value is what makes that automatic
    rather than a thing to remember.
    """

    note_id: int
    system: str
    user: str
    #: Empty when the note has no title, summary, typed notes or transcript.
    source_text: str


def build_request(note: dict) -> ExtractionRequest:
    """Compose the one request for this note. Pure — no client, no database."""
    source_text = build_source_text(note)
    return ExtractionRequest(
        note_id=int(note["id"]),
        system=_SYSTEM,
        user=build_user_prompt(note),
        source_text=source_text,
    )


def empty_result(note_id: int) -> ExtractionResult:
    """The answer for a note with nothing to read, without asking.

    A note with no title, summary, typed notes or transcript can only come back
    empty, so both callers skip the round trip. Deliberately shaped like a successful
    extraction that found nothing, because that is what it is — not a failure.
    """
    settings = get_settings()
    return ExtractionResult(
        note_id=note_id,
        model=settings.anthropic_model,
        prompt_version=settings.extraction_prompt_version,
    )


def result_from_parsed(
    request: ExtractionRequest,
    parsed: NoteExtraction,
    *,
    model: str,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
) -> ExtractionResult:
    """Verify one model response against its note and package it. NO NETWORK.

    The rejoin point. Everything that decides whether a value is trustworthy —
    the evidence check, the closed-set check, the duplicate rule — happens here
    and therefore happens identically no matter which surface the bytes came
    back on.
    """
    kept, dropped = verify(parsed, request.source_text)
    return ExtractionResult(
        note_id=request.note_id,
        fields=kept,
        dropped=dropped,
        model=model,
        prompt_version=get_settings().extraction_prompt_version,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


def extract_from_note(note: dict, *, http_client=None) -> ExtractionResult:
    """One note in, verified proposals out. Makes exactly one API call.

    Nothing here writes: the caller decides what to do with the result, and in
    Commit 2 that means inserting `field_proposals` rows for a human to accept
    or reject. `http_client` is the test seam — see `app/anthropic_client.py`.

    Raises `anthropic_client.ExtractionUnavailable` when the response cannot be
    read. An empty `fields` list means the conversation stated nothing, which is
    a correct answer; the two are deliberately not the same outcome.
    """
    request = build_request(note)

    if not request.source_text:
        # Nothing to read. Skip the call rather than paying for a round trip
        # that can only come back empty.
        return empty_result(request.note_id)

    parsed, model, input_tokens, output_tokens = anthropic_client.parse_note_extraction(
        system=request.system,
        user=request.user,
        http_client=http_client,
    )
    return result_from_parsed(
        request,
        parsed,
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )
