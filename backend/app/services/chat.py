"""Ask questions of the corpus.  OWNER: Phase C, Commit 3.

Same streaming mechanism as the brief; only the SCOPE and the turn count change.
That is what makes this a small module despite being a whole feature — if
anything here had to reach into `anthropic_client` differently, Commit 2's seam
was drawn in the wrong place.

── what gets stuffed, and why it is not retrieval ───────────────────────────
A thread with an empty scope stuffs the whole corpus: every summary and every
transcript, ~494K tokens measured. The alternatives were rejected for reasons
worth keeping:

  * SUMMARIES ONLY (82K tokens) is cheaper and loses exactly the detail
    `next_steps.md` §3 trigger 1 is about. Answering "who asked about Kafka"
    from summaries is answering it from the wrong source.
  * ROUTE-BY-QUESTION is retrieval with a hand-written retriever — Phase C item
    6 built early, badly, and with no control group to measure it against.

A SCOPED thread stuffs only its scope, which makes scope the cheap answer to the
cost problem: three opportunities is ~60K tokens against 494K. That is NOT
retrieval — it is the user telling us what to load, which needs no embeddings
and is worth stating plainly, because it means item 6 has to beat scoping too
and not just corpus-stuffing.

── the ordering is the cache ────────────────────────────────────────────────
`instructions` + `profile` + `corpus` are byte-identical for the life of a
thread, so they go ahead of the breakpoint; the conversation and the new
question go behind it. That is the whole reason scope is fixed at thread
creation (migration 0008): a thread that widened its own context mid-flight
would rebuild the prefix every turn and never read the cache once.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from typing import NamedTuple

from app import anthropic_client
from app.config import get_settings
from app.db import query, query_one, transaction
from app.enums import PIPELINE_STATUSES
from app.services import brief as brief_service

#: $ per 1M input tokens for the configured model, used only for the
#: before-you-send estimate in the UI. A rough number on purpose: the REAL
#: figure is reported by the API afterwards and stored per message.
INPUT_DOLLARS_PER_MTOK = 5.0


@dataclass(frozen=True)
class ChatScope:
    """What a thread is allowed to look at.

    Empty on both = the whole corpus. THE TWO ARE A UNION: "this opportunity,
    plus that unattached note" is the natural reading, and an intersection would
    silently return almost nothing.
    """

    opportunity_ids: tuple[int, ...] = ()
    note_ids: tuple[int, ...] = ()

    @property
    def is_global(self) -> bool:
        return not self.opportunity_ids and not self.note_ids


@dataclass
class ResolvedScope:
    """The notes a scope actually names, plus what it named and could not find.

    `missing` is reported rather than raised. A scope pointing at a
    since-deleted opportunity is a true record of what was asked; failing the
    whole thread over it would lose the conversation to protect a foreign key.
    """

    notes: list = field(default_factory=list)
    missing_opportunity_ids: list[int] = field(default_factory=list)
    missing_note_ids: list[int] = field(default_factory=list)


def _rows_to_notes(rows: list[dict]) -> list:
    return [brief_service._to_note(row) for row in rows]


def resolve(scope: ChatScope) -> ResolvedScope:
    """Load the notes a scope names, oldest first, never duplicated.

    A note can be reached twice — named directly AND attached to a named
    opportunity — so the union is deduplicated by id. Without that the same
    transcript would appear twice in the prefix, which is not just wasteful: two
    copies of one conversation read like two conversations.
    """
    resolved = ResolvedScope()

    if scope.is_global:
        resolved.notes = _rows_to_notes(
            query(
                f"""
                SELECT {brief_service._NOTE_COLUMNS}
                FROM notes n
                JOIN opportunities o ON o.id = n.opportunity_id
                WHERE n.dismissed_at IS NULL AND o.kind = 'pipeline'
                ORDER BY n.occurred_at ASC NULLS LAST, n.id ASC
                """
            )
        )
        return resolved

    found_opportunities = {
        row["id"]
        for row in query(
            "SELECT id FROM opportunities WHERE id = ANY(%(ids)s)",
            {"ids": list(scope.opportunity_ids)},
        )
    }
    resolved.missing_opportunity_ids = [
        oid for oid in scope.opportunity_ids if oid not in found_opportunities
    ]

    rows = query(
        f"""
        SELECT {brief_service._NOTE_COLUMNS}
        FROM notes n
        WHERE n.dismissed_at IS NULL
          AND (n.opportunity_id = ANY(%(opps)s) OR n.id = ANY(%(notes)s))
        ORDER BY n.occurred_at ASC NULLS LAST, n.id ASC
        """,
        {"opps": list(scope.opportunity_ids), "notes": list(scope.note_ids)},
    )
    resolved.notes = _rows_to_notes(rows)

    found_notes = {n.id for n in resolved.notes}
    resolved.missing_note_ids = [nid for nid in scope.note_ids if nid not in found_notes]
    return resolved


# ── the pipeline ledger ──────────────────────────────────────────────────────
#
# The STRUCTURED half of the corpus. Before this existed, corpus chat sent no
# column from `opportunities` at all, and "which applied roles have gone quiet"
# was answered by guessing status from note text — Phase C's category D runs
# say so in both arms. Design and measurements: `requirements/pipeline_ledger.md`.
#
# ~3K tokens for the whole pipeline, so it rides in the cached prefix beside
# the notes rather than behind a tool call.


def _load_ledger(scope: ChatScope) -> list[dict]:
    """One row per pipeline opportunity in scope, with its contact dates.

    LAST CONTACT IS NOTES AND EMAILS ONLY. A status change is the user's own
    bookkeeping, not the employer speaking — measured 2026-09-16, an
    interviewing role had a week-old status change and a conversation that day.
    A follow-up is owed on the employer's silence, so status changes are left
    out on purpose.

    A scoped ledger covers the scoped opportunities plus the owners of any
    scoped notes, so the ledger and the conversations never disagree about what
    is in view.
    """
    if scope.is_global:
        where = ""
        params: dict = {}
    else:
        where = """
          AND (o.id = ANY(%(opps)s)
               OR o.id IN (SELECT opportunity_id FROM notes WHERE id = ANY(%(notes)s)))
        """
        params = {"opps": list(scope.opportunity_ids), "notes": list(scope.note_ids)}

    return query(
        f"""
        WITH contact AS (
            SELECT opportunity_id, occurred_at FROM notes
            WHERE dismissed_at IS NULL AND opportunity_id IS NOT NULL
            UNION ALL
            SELECT opportunity_id, occurred_at FROM emails
            WHERE opportunity_id IS NOT NULL
        )
        SELECT o.id, co.name AS company, o.job_title, o.status, o.excitement,
               o.work_mode, o.salary, o.created_at,
               min(c.occurred_at) AS first_contact,
               max(c.occurred_at) AS last_contact,
               (SELECT count(*) FROM notes n
                WHERE n.opportunity_id = o.id AND n.dismissed_at IS NULL) AS note_count
        FROM opportunities o
        LEFT JOIN companies co ON co.id = o.company_id
        LEFT JOIN contact c ON c.opportunity_id = o.id
        WHERE o.kind = 'pipeline' {where}
        GROUP BY o.id, co.name
        ORDER BY o.id
        """,
        params,
    )


def _today() -> date:
    """Today in the database session's timezone — the one its timestamps are
    returned in — so `days since` agrees with the dates printed beside it."""
    row = query_one("SELECT current_date AS today")
    assert row is not None
    return row["today"]


def _cell(value: object) -> str:
    """One markdown table cell. Salary and titles are free text, and a stray
    pipe or newline in one would silently shift every column after it."""
    if value is None or value == "":
        return "(not recorded)"
    return str(value).replace("|", "/").replace("\n", " ").strip()


def _render_ledger(rows: list[dict], today: date) -> str:
    """The ledger as a table, with `days since` computed HERE.

    Rendering the day count rather than asking the model to subtract dates is
    deliberate: date arithmetic is a correctness risk on the one class of
    question that exists to be exact. The cost is that the prefix changes when
    the date does — a daily invalidation against a cache that lives minutes.

    Dates are taken as the database session returns them, the same convention
    `brief._render_notes` uses for note headings. Converting here and not there
    would give one conversation two different dates in one prompt.
    """
    open_statuses = ", ".join(PIPELINE_STATUSES)
    lines = [
        f"# Pipeline ledger — as of {today.isoformat()}",
        "",
        f"Open (funnel) statuses: {open_statuses}. Every other status is closed or parked.",
        "Last contact = the newest conversation or email; a status change is not contact.",
        "",
        "| opp | company | role | status | excitement (1-5) | work mode | salary "
        "| first contact | last contact | days since contact | notes |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    if not rows:
        return "\n".join(lines[:5] + ["(no pipeline opportunities in scope)"])
    for row in rows:
        last = row["last_contact"]
        if last is None:
            first = "—"
            last_cell = f"none recorded (created {row['created_at'].date()})"
            days = "—"
        else:
            first = row["first_contact"].date().isoformat()
            last_cell = last.date().isoformat()
            days = str((today - last.date()).days)
        lines.append(
            "| "
            + " | ".join(
                [
                    str(row["id"]),
                    _cell(row["company"]),
                    _cell(row["job_title"]),
                    row["status"],
                    _cell(row["excitement"]),
                    _cell(row["work_mode"]),
                    _cell(row["salary"]),
                    first,
                    last_cell,
                    days,
                    str(row["note_count"]),
                ]
            )
            + " |"
        )
    return "\n".join(lines)


_INSTRUCTIONS = """\
You are answering questions about a software engineer's job search, using that
person's own background documents and the record of every conversation in the
tracker.

Ground every factual claim in the material you are given.

  * Quote the span you read a claim from, verbatim, and name the note it is in.
    A quote can be checked; a confidence score cannot.
  * When the material does not answer the question, say so. "No conversation in
    the tracker mentions that" is a useful answer.
  * Do not infer a fact from the absence of one.

The pipeline ledger is the authoritative record of each opportunity's status,
excitement, salary and contact dates. Conversations are evidence about WHY, not
about what state a role is in — never infer a status from a note when the
ledger states it. Notes name their ledger row as "opp N" in their heading.

Some questions are counting or filtering questions — how many, which is most
recent, which have gone quiet. Filter the ledger first, then read only the
conversations for the rows that survive. When a ranking relies on a field the
ledger marks "(not recorded)" for some rows, name those rows and do not invent
a value for them.
"""


def build_context(
    scope: ChatScope, *, transcripts: bool = True, today: date | None = None
) -> tuple[str, ResolvedScope]:
    """The stable half of a thread's prompt: profile + ledger + everything in scope.

    The ledger sits between the profile and the conversations: it is small and
    changes more often than the profile, less often than a growing corpus, and
    the conversations cite it by opportunity id. `today` is injectable so the
    day counts are testable.

    `transcripts=False` renders summaries only. That is not a size knob — it is
    the retrieval arm's half of the split: all 101 summaries fit in context at
    82K tokens, so retrieval's job is the transcripts, which do not. Commit 6
    calls this and then appends the retrieved excerpts.
    """
    resolved = resolve(scope)
    profile = brief_service.load_profile()

    notes = resolved.notes
    if not transcripts:
        notes = [n.model_copy(update={"transcript": ""}) for n in notes]

    parts = [
        "# The candidate's own background",
        brief_service._render_notes(profile)
        if profile
        else "(no profile documents in the tracker)",
        _render_ledger(_load_ledger(scope), today or _today()),
        "# Conversations, oldest first",
        brief_service._render_notes(notes) if notes else "(no conversations in scope)",
    ]
    return "\n\n".join(parts), resolved


class ContextEstimate(NamedTuple):
    """What a thread will cost BEFORE the first question is asked.

    Shown in the UI on purpose. A global thread is ~494K tokens and about $2.47
    on its first turn; discovering that on a bill rather than in the interface
    is how a cost decision gets made by accident.
    """

    notes: int
    chars: int
    estimated_tokens: int
    estimated_first_turn_usd: float
    missing_opportunity_ids: list[int]
    missing_note_ids: list[int]


def estimate(scope: ChatScope) -> ContextEstimate:
    context, resolved = build_context(scope)
    tokens = int(len(context) * brief_service.TOKENS_PER_CHAR)
    return ContextEstimate(
        notes=len(resolved.notes),
        chars=len(context),
        estimated_tokens=tokens,
        # 1.25x because the first turn WRITES the cache; later turns read it at
        # 0.1x, which is the entire argument for the prefix split.
        estimated_first_turn_usd=round(tokens / 1_000_000 * INPUT_DOLLARS_PER_MTOK * 1.25, 4),
        missing_opportunity_ids=resolved.missing_opportunity_ids,
        missing_note_ids=resolved.missing_note_ids,
    )


# ── threads and messages ─────────────────────────────────────────────────────


def create_thread(title: str | None, scope: ChatScope) -> dict:
    row = query_one(
        """
        INSERT INTO chat_threads (title, scope_opportunity_ids, scope_note_ids)
        VALUES (%(title)s, %(opps)s, %(notes)s)
        RETURNING *
        """,
        {
            "title": title,
            "opps": list(scope.opportunity_ids),
            "notes": list(scope.note_ids),
        },
    )
    assert row is not None
    return row


def get_thread(thread_id: int) -> dict | None:
    return query_one("SELECT * FROM chat_threads WHERE id = %(id)s", {"id": thread_id})


def list_threads() -> list[dict]:
    return query(
        """
        SELECT t.*, count(m.id) AS message_count
        FROM chat_threads t
        LEFT JOIN chat_messages m ON m.thread_id = t.id
        GROUP BY t.id
        ORDER BY t.updated_at DESC
        """
    )


def list_messages(thread_id: int) -> list[dict]:
    return query(
        "SELECT * FROM chat_messages WHERE thread_id = %(id)s ORDER BY id ASC",
        {"id": thread_id},
    )


def scope_of(thread: dict) -> ChatScope:
    return ChatScope(
        opportunity_ids=tuple(thread["scope_opportunity_ids"] or ()),
        note_ids=tuple(thread["scope_note_ids"] or ()),
    )


def _history(thread_id: int) -> list[dict]:
    """Prior turns, in API shape. Goes AFTER the cache breakpoint."""
    return [
        {"role": row["role"], "content": row["content"]}
        for row in list_messages(thread_id)
        if row["role"] in ("user", "assistant")
    ]


def _record(thread_id: int, role: str, content: str, usage=None) -> None:
    settings = get_settings()
    with transaction() as conn:
        conn.execute(
            """
            INSERT INTO chat_messages
                (thread_id, role, content, model, prompt_version,
                 input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens)
            VALUES (%(thread)s, %(role)s, %(content)s, %(model)s, %(pv)s,
                    %(in)s, %(out)s, %(cread)s, %(cwrite)s)
            """,
            {
                "thread": thread_id,
                "role": role,
                "content": content,
                "model": usage.model if usage else None,
                "pv": settings.brief_prompt_version if usage else None,
                "in": usage.input_tokens if usage else None,
                "out": usage.output_tokens if usage else None,
                "cread": usage.cache_read_input_tokens if usage else None,
                "cwrite": usage.cache_creation_input_tokens if usage else None,
            },
        )
        conn.execute(
            "UPDATE chat_threads SET updated_at = now() WHERE id = %(id)s", {"id": thread_id}
        )


def ask(
    thread_id: int, question: str, *, retrieve: bool = False, http_client=None
) -> Iterator[str | anthropic_client.StreamedText]:
    """Stream one answer and persist both sides of the turn.

    The user's message is recorded BEFORE the call and the answer after it, so a
    stream that dies mid-flight leaves the question in the thread rather than
    losing it. An empty assistant turn is not recorded — a failed turn should
    read as a question awaiting an answer, not as an answer that said nothing.
    """
    thread = get_thread(thread_id)
    if thread is None:
        raise LookupError(f"no chat thread with id {thread_id}")

    scope = scope_of(thread)
    if retrieve:
        # The hybrid Phase C measured: summaries stay in context (all 101 fit at
        # 82K tokens), transcript chunks are retrieved. Retrieval's job is the
        # content that cannot be sent whole.
        #
        # NOTE this forfeits the cached prefix — a per-question context is a
        # per-question prefix, which is the structural reason the retrieval arm
        # cost MORE than stuffing despite sending 85% less. Chosen per question,
        # not globally, because the trade is latency against cost.
        from app.services import retrieval as retrieval_service

        chunks = retrieval_service.retrieve(question, scope=scope)
        summaries, _resolved = build_context(scope, transcripts=False)
        context = (
            f"{summaries}\n\n# Relevant transcript excerpts\n\n{retrieval_service.render(chunks)}"
        )
    else:
        context, _resolved = build_context(scope)
    history = _history(thread_id)
    _record(thread_id, "user", question)

    answer: list[str] = []
    for chunk in anthropic_client.stream_text(
        instructions=_INSTRUCTIONS,
        stable=context,
        volatile=question,
        history=history,
        http_client=http_client,
    ):
        if isinstance(chunk, anthropic_client.StreamedText):
            if answer:
                _record(thread_id, "assistant", "".join(answer), usage=chunk)
            yield chunk
        else:
            answer.append(chunk)
            yield chunk


def cost_by_thread() -> list[dict]:
    """What each thread has cost, from the API's own numbers.

    The reason the token columns are per-message rather than per-thread: this
    is a GROUP BY instead of a scraped terminal log, and it is what Commit 4's
    harness reads to compare arms. `cache_read` summing to zero across a
    multi-turn thread means the prefix is being invalidated — a bug, and a
    query rather than a hunch.
    """
    return query(
        """
        SELECT thread_id,
               count(*) FILTER (WHERE role = 'assistant') AS answers,
               sum(coalesce(input_tokens, 0))          AS input_tokens,
               sum(coalesce(output_tokens, 0))         AS output_tokens,
               sum(coalesce(cache_read_tokens, 0))     AS cache_read_tokens,
               sum(coalesce(cache_creation_tokens, 0)) AS cache_creation_tokens
        FROM chat_messages
        GROUP BY thread_id
        ORDER BY thread_id
        """
    )
