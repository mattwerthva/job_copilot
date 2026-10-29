"""Assemble ONE opportunity into everything a model needs.  OWNER: Phase C, Commit 1.

A pure function of the database: `assemble()` reads, `render()` formats, and
neither one calls a model. That split is deliberate and is the same one Phase B
Commit 1 drew around extraction — the expensive, non-deterministic step should
be the *only* untested step, so everything up to the request boundary is
fixture-testable and free to iterate on.

WHY THIS IS A JOIN AND NOT A SEARCH. Measured 2026-09-02 with
`client.messages.count_tokens` (`phase_c_plan.md` §0): the largest opportunity
in the corpus assembles to **48,051 real tokens** and the median to **5,260**,
against a 1M-token context window. There is nothing to retrieve. When you
already know which opportunity you are asking about you do not need to *search*
for the context — you need to *assemble* it, and that is SQL.

WHAT IS DELIBERATELY LEFT OUT, each for a stated reason:

  * Every other opportunity. The brief is per-opportunity BY CONSTRUCTION, and
    that is what makes it a clean control group for Phase C item 6: when
    retrieval wins a cross-corpus question it is because the brief was never
    scoped to the corpus, not because it was starved of it.
  * Sibling roles at the same company. Status is per-role (`next_steps.md`
    §4d), so a rejection on role A is not context for an interview for role B.
    The genuinely company-level part is the blurb, and that rides along on
    `opportunity.company`.
  * `field_proposals`. Those are the model's own prior guesses; feeding them
    back is a loop. A REJECTED proposal is a human decision to disbelieve
    something, and replaying it is exactly the trained-to-stop-reading failure
    Phase B's suppression rules exist to prevent.
  * Dismissed notes. Dismissal is a human judgment that the note is noise.
"""

from typing import NamedTuple

from app.db import query
from app.models import AssembledContext, AssembledNote, EmailOut, StatusChangeOut
from app.services import opportunities as opportunities_service

#: Above this, `assemble` starts dropping transcripts. Set at roughly 200K
#: tokens — FOUR TIMES the largest real opportunity (48K) — so it is a guard
#: against a future corpus and not a live constraint. Expressed in characters
#: because that is what we have before a token count; the measured ratio on this
#: corpus is 0.313 tokens/char, so 640K chars ≈ 200K tokens.
#:
#: `chars // 4` is the estimate this repo used before Phase C and it is WRONG BY
#: ~25% on this corpus — see `phase_c_plan.md` §0. Use 0.313, or `count_tokens`
#: when a decision rests on it.
MAX_CONTEXT_CHARS = 640_000

#: Measured 2026-09-02 across seven scopes; held to within a percent on each.
TOKENS_PER_CHAR = 0.313


class RenderedBrief(NamedTuple):
    """The prompt, split at the cache boundary.

    THE SPLIT IS THE POINT, and it is a cost decision rather than a formatting
    one. Prompt caching is a PREFIX MATCH: one changed byte invalidates
    everything after it. `instructions` and `profile` are byte-identical on
    every brief and every chat turn this app will ever make, so they go in
    front; `opportunity` changes per call and goes behind. The caller puts the
    cache breakpoint between them.

    Reads cost 0.1x and writes 1.25x, so this pays for itself on the second
    call — and the claim is CHECKABLE rather than assumed: if
    `usage.cache_read_input_tokens` is zero across repeated briefs, something is
    invalidating the prefix (a timestamp in the instructions is the classic) and
    that is a bug, not a tuning question.
    """

    instructions: str
    profile: str
    opportunity: str

    @property
    def stable_chars(self) -> int:
        """Characters ahead of the cache breakpoint."""
        return len(self.instructions) + len(self.profile)

    @property
    def total_chars(self) -> int:
        return self.stable_chars + len(self.opportunity)

    @property
    def token_estimate(self) -> int:
        """Approximate, using the measured ratio. NOT a substitute for
        `count_tokens` when money or a design decision depends on it."""
        return int(self.total_chars * TOKENS_PER_CHAR)


#: Shared by `brief` and `chat.resolve`, so one change here reaches every
#: assembled context. `body` joined this list on 2026-09-14, when Granola's
#: payload began exposing what the human typed (`services.granola._map_document`).
_NOTE_COLUMNS = """
    n.id, n.opportunity_id, n.title, n.occurred_at, n.meeting_type,
    coalesce(n.ai_summary, '') AS summary,
    coalesce(n.transcript, '') AS transcript,
    coalesce(n.body, '') AS body
"""


def _to_note(row: dict) -> AssembledNote:
    return AssembledNote(
        id=row["id"],
        opportunity_id=row["opportunity_id"],
        title=row["title"] or "(untitled)",
        occurred_at=row["occurred_at"],
        meeting_type=row["meeting_type"],
        summary=row["summary"],
        transcript=row["transcript"],
        typed_notes=row["body"],
    )


def load_profile() -> list[AssembledNote]:
    """The user's own reference documents — resume, skills, projects.

    These arrive through Granola under a `kind='reference'` opportunity
    (`next_steps.md` §1), so there is no second ingest path and no form. They
    are ~9,333 tokens measured, and they are HALF of every interesting question:
    "what does this JD want that I don't have" and "is this a fit for what I'm
    seeking" are both unanswerable without them.

    Loaded separately from the opportunity's notes because they are the STABLE
    half of the prompt — identical on every call, and therefore the part worth
    caching.
    """
    rows = query(
        f"""
        SELECT {_NOTE_COLUMNS}
        FROM notes n
        JOIN opportunities o ON o.id = n.opportunity_id
        WHERE o.kind = 'reference' AND n.dismissed_at IS NULL
        ORDER BY n.occurred_at ASC NULLS LAST, n.id ASC
        """
    )
    return [_to_note(row) for row in rows]


def _load_notes(opportunity_id: int) -> list[AssembledNote]:
    """Attached, undismissed notes, OLDEST FIRST.

    Oldest-first is not a preference. An opportunity's facts arrive in layers —
    a lead states a company, a recruiter screen states comp and work mode, a
    technical round digs into stack while restating none of it — so read as a
    progression the brief tells a story, and read newest-first it announces the
    ending. Phase B measured that layering directly (yield tracks stage, not
    size) and `next_steps.md` §7 parks the explicit stage field; ordering by
    `occurred_at` is the free approximation of it.
    """
    rows = query(
        f"""
        SELECT {_NOTE_COLUMNS}
        FROM notes n
        WHERE n.opportunity_id = %(id)s AND n.dismissed_at IS NULL
        ORDER BY n.occurred_at ASC NULLS LAST, n.id ASC
        """,
        {"id": opportunity_id},
    )
    return [_to_note(row) for row in rows]


def _load_emails(opportunity_id: int) -> list[EmailOut]:
    rows = query(
        """
        SELECT * FROM emails
        WHERE opportunity_id = %(id)s
        ORDER BY occurred_at ASC NULLS LAST, id ASC
        """,
        {"id": opportunity_id},
    )
    return [EmailOut(**row) for row in rows]


def _enforce_budget(notes: list[AssembledNote], profile_chars: int) -> list[int]:
    """Drop transcripts oldest-first until the context fits. Returns what it dropped.

    NEVER SILENT. An answer built on a quietly shortened context is
    indistinguishable from a correct one, which is the single failure mode worth
    designing against here — the same distinction `ExtractionUnavailable` draws
    in Phase B between "the conversation said nothing" and "we could not read
    the reply".

    Transcripts first, keeping their summaries, because a summary is roughly 8x
    denser than the transcript it came from: dropping the transcript loses the
    phrasing and keeps the fact. Oldest first because the newest conversation is
    the one being prepared for.

    Does not fire on the current corpus — the largest opportunity is a fifth of
    the budget. It exists because the failure it prevents is invisible.
    """
    dropped: list[int] = []
    # `typed_notes` counts toward the budget but is never DROPPED to meet it.
    # Same reason summaries are not: it is dense, and at ~133K chars corpus-wide
    # it is a twentieth of the transcripts. Dropping it would buy almost nothing
    # and lose the pasted job descriptions, which are the densest evidence here.
    total = profile_chars + sum(
        len(n.summary) + len(n.transcript) + len(n.typed_notes) for n in notes
    )
    for note in notes:  # already oldest-first
        if total <= MAX_CONTEXT_CHARS:
            break
        if not note.transcript:
            continue
        total -= len(note.transcript)
        note.transcript = ""
        note.transcript_dropped = True
        dropped.append(note.id)
    return dropped


def assemble(opportunity_id: int) -> AssembledContext | None:
    """Everything known about one opportunity. `None` if the id is unknown."""
    opportunity = opportunities_service.get_opportunity(opportunity_id)
    if opportunity is None:
        return None

    profile = load_profile()
    notes = _load_notes(opportunity_id)
    dropped = _enforce_budget(
        notes, sum(len(n.summary) + len(n.transcript) + len(n.typed_notes) for n in profile)
    )

    return AssembledContext(
        opportunity=opportunity,
        contacts=opportunities_service.list_contacts(opportunity_id),
        status_changes=[
            StatusChangeOut(**row)
            for row in query(
                """
                SELECT * FROM status_changes
                WHERE opportunity_id = %(id)s
                ORDER BY changed_at ASC, id ASC
                """,
                {"id": opportunity_id},
            )
        ],
        notes=notes,
        emails=_load_emails(opportunity_id),
        profile=profile,
        dropped_transcripts=dropped,
    )


# ── Rendering ────────────────────────────────────────────────────────────────

_INSTRUCTIONS = """\
You are helping a software engineer prepare for and reason about a job search.

You are given that person's own background documents, then everything the
tracker knows about ONE opportunity: its structured facts, the people involved,
how its status has moved, and the full record of every conversation about it,
oldest first.

Ground every factual claim in the material you are given.

  * When you state something that was said in a conversation, quote the span it
    came from verbatim and name the note it is in. A quote can be checked; a
    confidence score cannot.
  * When the material does not answer something, say so plainly. "The JD is not
    in the tracker" is a useful sentence. An invented salary band is not.
  * Do not infer a fact from the absence of one. A short early call that states
    little is a short early call, not a warning sign.

Facts about an opportunity arrive in layers, and later conversations usually
supersede earlier ones. When two notes disagree, prefer the later one and say
that you are doing so.
"""


def _render_notes(notes: list[AssembledNote]) -> str:
    parts: list[str] = []
    for note in notes:
        when = note.occurred_at.date().isoformat() if note.occurred_at else "date unknown"
        head = f"### [note {note.id}] {note.title} — {when}"
        if note.meeting_type:
            head += f" ({note.meeting_type})"
        # The join key to the pipeline ledger (`chat._render_ledger`). Appended,
        # never prepended: `[note N]` must stay the first token, because the
        # citation instruction and the groundedness check both key on it.
        if note.opportunity_id is not None:
            head += f" · opp {note.opportunity_id}"
        body = [head]
        if note.summary:
            body.append(f"Summary:\n{note.summary}")
        # Between the summary and the transcript on purpose. Labelled rather
        # than merged into either because it is a DIFFERENT KIND of evidence:
        # the summary is a rewrite, the transcript is speech, and this is text
        # the candidate typed or pasted — which is where job descriptions and
        # links live, and they are quotable as the employer's own words.
        if note.typed_notes:
            body.append(f"Typed notes (written or pasted by the candidate):\n{note.typed_notes}")
        if note.transcript:
            body.append(f"Transcript:\n{note.transcript}")
        elif note.transcript_dropped:
            body.append("Transcript: (omitted — context budget; the summary above is retained)")
        parts.append("\n\n".join(body))
    return "\n\n".join(parts)


def render(ctx: AssembledContext) -> RenderedBrief:
    """Format an assembled context into the three prompt parts.

    Stable parts first — see `RenderedBrief` for why the split exists.
    """
    profile = (
        "# The candidate's own background\n\n" + _render_notes(ctx.profile)
        if ctx.profile
        else "# The candidate's own background\n\n(no profile documents in the tracker)"
    )

    o = ctx.opportunity
    facts = [
        f"Company: {o.company.name if o.company else '(unknown)'}",
        f"Role: {o.job_title or '(not recorded)'}",
        f"Status: {o.status}",
        f"Work mode: {o.work_mode or '(not recorded)'}",
        f"Location: {o.location or '(not recorded)'}",
        f"Salary: {o.salary or '(not recorded)'}",
        f"Source: {o.source or '(not recorded)'}",
        f"Excitement: {o.excitement if o.excitement is not None else '(not recorded)'}",
    ]
    if o.company and o.company.blurb:
        facts.append(f"About the company: {o.company.blurb}")

    sections = ["# This opportunity\n\n" + "\n".join(facts)]

    if o.jd_text:
        sections.append(f"## Job description\n\n{o.jd_text}")
    else:
        # Said out loud rather than left blank: 6 of 53 rows have jd_text, so a
        # brief that quietly omits the section invites the model to fill the gap
        # from its priors about what the role probably wants.
        sections.append("## Job description\n\n(not in the tracker)")

    if ctx.contacts:
        people = "\n".join(
            f"- {c.name}" + (f" — {c.title}" if c.title else "") for c in ctx.contacts
        )
        sections.append(f"## People\n\n{people}")

    if ctx.status_changes:
        moves = "\n".join(
            f"- {sc.changed_at.date().isoformat()}: {sc.from_status or '(new)'} -> {sc.to_status}"
            for sc in ctx.status_changes
        )
        sections.append(f"## Status history\n\n{moves}")

    if ctx.notes:
        sections.append(f"## Conversations, oldest first\n\n{_render_notes(ctx.notes)}")
    else:
        sections.append("## Conversations, oldest first\n\n(no conversations recorded)")

    if ctx.emails:
        mail = "\n\n".join(
            # A synced message's body arrives a task after its match; until
            # then Gmail's snippet is all there is (ingest I3).
            f"### [email {e.id}] {e.subject or '(no subject)'}\n{e.body or e.snippet or ''}"
            for e in ctx.emails
        )
        sections.append(f"## Emails\n\n{mail}")

    return RenderedBrief(
        instructions=_INSTRUCTIONS,
        profile=profile,
        opportunity="\n\n".join(sections),
    )
