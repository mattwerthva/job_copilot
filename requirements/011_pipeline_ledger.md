# The pipeline ledger — give corpus chat the structured half

**Purpose:** a self-contained work plan for one defect in corpus chat, plus the
design note for the Phase E feature that the defect points at. Written so a
session with no prior context can pick it up.

Status lives in [`ROADMAP.md`](./ROADMAP.md); the backlog is
[`TODO_features.md`](./TODO_features.md).

Measured 2026-09-16.

---

## The problem

Asked in a global chat thread:

> Which roles in the applied or interviewing state have last activity over a
> week old and need a follow-up email? Order them by most important first.

The answer said the tracker has **no per-opportunity status field**, then read
the whole corpus and inferred "open" from note content, surfacing roles that are
`not_selected` and `no_response`.

The model was not wrong about what it was shown. **Corpus chat never sends a
single column from `opportunities`.** `chat.build_context` renders the profile
and every note, and a note header carries only its id, title, date and meeting
type (`brief._render_notes`). The model cannot see status, excitement, salary,
or even which opportunity a note belongs to except by guessing from the title.

This is an asymmetry, not a missing capability: the per-opportunity **brief**
already renders a facts block (`Status:`, `Excitement:`, `Salary:` …, see
`brief.render`). Corpus chat was built on the brief's note renderer and never
got the equivalent.

### It was already on disk

Phase C's category D runs (2026-09-03) show the same failure in both arms:

- D-02, stuff arm: *"none of the notes carry a status field"*
- D-01, rag arm: *"the tracker does not carry an explicit status field, so
  'open' is my inference from the last note in each thread"*

Category D was designed to catch exactly this ("this class of question needs a
tool call" — `007_phase_c_plan.md` §3). It caught something narrower first: **the
questions were not answerable at all, because the structured data was never in
the context.** That has to be fixed before D can say anything about tools.

### The answer is a nine-row query

```sql
-- open roles, last CONTACT (notes + emails), not last status change
SELECT o.id, o.status, o.excitement,
       greatest((SELECT max(occurred_at) FROM notes n
                 WHERE n.opportunity_id = o.id AND n.dismissed_at IS NULL),
                (SELECT max(occurred_at) FROM emails e
                 WHERE e.opportunity_id = o.id)) AS last_contact
FROM opportunities o
WHERE o.kind = 'pipeline' AND o.status IN ('applied', 'interviewing');
```

2026-09-16: **9 rows** (3 applied, 6 interviewing) out of 59 pipeline rows.
Two interviewing roles have last contact older than 7 days (8d and 12d); two
applied roles have **no contact recorded at all**. Excitement was set on only
**4 of the 9** when the question was asked, and **7 of 9** by the time Part 1
was built (the two uncontacted applied roles are the gaps).

Two definitional facts fall out of that, and the plan has to state them rather
than let the model pick:

1. **Status changes are not contact.** One interviewing row has a status change
   7 days old and a conversation today. A status change is the user's own
   bookkeeping; a follow-up is owed on silence from the *employer*.
2. **"No contact recorded" is its own state**, not "infinitely stale". It is
   shown with the row's `created_at` so the reader can judge it.

---

## Part 1 — the ledger (built 2026-09-16)

### The change

Add a **pipeline ledger** to the stable prefix of every corpus-chat context: one
compact row per pipeline opportunity, all statuses included, rendered between
the profile and the conversations.

```
# Pipeline ledger — as of 2026-09-16
Open statuses: bookmark, applying, applied, interviewing, no_response.
Last contact = newest note or email; status changes are not contact.

| opp | company | role | status | excitement | work mode | salary | first contact | last contact | days since | notes |
|-----|---------|------|--------|-----------|-----------|--------|---------------|--------------|-----------|-------|
| 7   | Acme    | Staff Engineer | interviewing | 4 | remote | $210k base | 2026-08-02 | 2026-09-04 | 12 | 5 |
| 12  | Globex  | (not recorded) | applied | (not recorded) | … | … | — | none recorded (created 2026-09-10) | — | 0 |
```

And add the opportunity id to every note header, so a note can be joined to its
ledger row without guessing:

```
### [note 412] Acme - Sam Ortiz — 2026-09-04 (zoom) · opp 7
```

`[note N]` stays the first token — the groundedness check and the citation
instruction both key on it.

Add one paragraph to `_INSTRUCTIONS`: status, excitement and dates come from the
ledger and are authoritative; conversations are evidence about *why*. When a
ranking uses a signal that is missing for some rows (excitement, on 2 of 9
open rows as built), say which rows and do not invent a value.

### Why this and not a tool — yet

- **It fits in the prefix for almost nothing.** ~59 rows × ~150 chars ≈ 9K
  chars, roughly **3K tokens** against a ~500K-token global context. It rides
  the existing cache breakpoint.
- **It is the pattern the brief already uses.** No new mechanism, no new
  concept — it is context assembly finished, not tool use started.
- **It makes category D *answerable*,** which is the precondition for D saying
  anything useful. Today D measures "the facts were absent"; after this it
  measures "the model had the table — did it filter and count correctly?"
  That is the question that decides whether a tool is needed.

### What it costs the cache, stated up front

The ledger is rebuilt from live data, so the prefix changes when any
opportunity is edited, any note or email lands, or the date rolls over (the
"days since" column and the "as of" line). That is at most a handful of
invalidations a day against a cache that expires after minutes of idleness —
it does not change the regime Phase C measured. Rendering `days since` rather
than making the model subtract dates is deliberate: date arithmetic is a
correctness risk for a question that exists to be exact.

Dates, and "today", are taken in the **database session's timezone** — the
convention the note headings already used. The first build converted the
ledger to local time and the tests caught one conversation printed with two
different dates in the same prompt.

### Scope follows for free

A scoped thread renders only the ledger rows for its `opportunity_ids` (plus
rows owning any `note_ids`), so the ledger and the notes can never disagree
about what is in scope.

**Optional, frontend only:** a "add all at status…" control in the thread-scope
picker that resolves to ids **at creation time**. It respects migration 0008 —
scope stays a frozen id list — and turns "of my applied and interviewing roles"
into a ~15-note thread instead of a 500K-token one. Separate commit; skip it if
the ledger alone is enough.

### Where it lands relative to Phase D

**Before Phase D Commit 5 (the three-arm re-run), and it applies to all arms.**
`build_context` is shared by the stuff arm and the retrieval arm, and the
LangChain arm changes only the retriever, so all three pick it up by
construction. D already re-runs every arm because the corpus moved
(`009_phase_d_baseline.md`), so this does not break a join that still exists.

Landing it *after* Commit 5 would mean D's category-D numbers describe a context
known to be missing the data — measured, then immediately obsolete.

Bump `brief_prompt_version` (it is stamped on every chat message), so results
from before and after are separable.

### Work

- `services/chat.py` — `_load_ledger(scope)`: one query, pipeline kind only,
  last contact from undismissed notes and emails, `first contact` likewise,
  note count. `_render_ledger(rows, today)`. Called from `build_context`
  between profile and conversations. SQL stays in the service layer.
- `services/brief.py` — `_NOTE_COLUMNS` gains `n.opportunity_id`;
  `AssembledNote` gains `opportunity_id: int | None`; `_render_notes` appends
  `· opp N` when set. The brief renders the same header; that is fine and
  consistent.
- `_INSTRUCTIONS` — the ledger-authority paragraph above.
- `config.py` — `brief_prompt_version` 1 → 2, and `evals/run.py` stamps it on
  every result row, so runs before and after the ledger are separable.
- `evals/questions.example.json` — add **D-05**, the fictional twin of the
  question above; add the real one to `questions.local.json`, with its
  expected answer written from the SQL before any model runs.
- **No migration. No contract change** (`models.py` / `api.ts` untouched).

### Tests

- Ledger excludes `kind='reference'`.
- Last contact ignores `status_changes` and dismissed notes; takes the newer of
  note and email.
- A row with no notes or emails renders as "none", with `created_at`.
- Scoped ledger contains exactly the scoped opportunities, including the owner
  of a directly scoped note.
- Note header carries `· opp N`, and still begins `### [note N]`.
- `estimate()` still matches `build_context` (it calls it — keep it that way).

### Verification by hand

Ask the question above in a new global thread. Expected: the two interviewing
roles at 8 and 12 days, the two applied roles flagged as "no contact recorded",
nothing terminal, and a stated note that excitement is missing for some rows.

**Cheapest improvement that is not code:** keep excitement set on open rows.
"Most important" has nothing to rank on otherwise.

---

## Part 2 — tools over the pipeline (Phase E, first step)

The ledger answers "filter the pipeline, then reason". It does not scale to
"filter the pipeline, then **search what was said in those roles**" once the
filtered set's transcripts are too big to send whole — and it does nothing for
filters the ledger does not carry (contacts, JD text, proposal state).

That combination — structured filter, then retrieval inside the result — is
tool use, and it is already the first item of Phase E. This section records the
design so Phase E starts from it.

### Typed tools, not text-to-SQL

| tool | backed by |
|---|---|
| `list_opportunities(statuses, contact_older_than_days, order_by, limit)` | a service function, same SQL as the ledger |
| `get_opportunity(id)` | `brief.assemble` — facts, contacts, JD, notes |
| `search_notes(query, opportunity_ids, k)` | `retrieval.retrieve` with a `ChatScope` |

**Why not let the model write SQL:** it breaks the "SQL lives only in the
service layer" invariant; a model-authored query against the live database needs
a read-only role, a statement allow-list and a timeout before it is safe; and
schema comprehension becomes a new failure mode (the `status` vs
`status_changes` distinction above is exactly the kind of thing it gets wrong).
Typed tools are the service layer, exposed. Text-to-SQL is reconsidered only if
the typed tools keep growing parameters to chase ad-hoc questions.

**The composition is already built.** `search_notes` taking `opportunity_ids`
is the retriever's existing `ChatScope` pre-filter — the "SQL then RAG" shape
is `list_opportunities` → ids → `search_notes(scope=ids)`. Nothing in the
retrieval layer changes.

### What Phase E has to measure

- **Caching under a tool loop.** Tool definitions and the profile sit ahead of
  the breakpoint; tool results arrive after it. Unlike retrieval-in-prefix, this
  should keep the cache warm. Measure it with `cost_by_thread`, don't assume it.
- **Category D, fourth arm.** Ledger-in-context versus tool call on the same
  questions. If the ledger arm already answers D exactly, the tool's case rests
  on the filter-then-search questions, and the write-up says so.
- **Turn count and latency** — a tool loop is several round trips.

### Why this stays after Phase D

- **One concept per phase.** D is mid-flight and its whole design is a
  controlled comparison of retrievers. A tool loop changes prompt assembly,
  turn structure and cost shape at once — it would be a fourth variable in a
  three-arm experiment.
- **Part 1 removes most of the pain for this question class** at a fraction of
  the work. What remains — filter then search — is real but not urgent at 9 open
  roles.
- **The sequencing already recorded holds** (`strategy.md` §5 item 8,
  `TODO_features.md` stale-state sweep): tool use raw first, then its framework
  pass, after the retriever's framework pass is finished.

**Trigger to pull it forward:** Part 1 lands and a question that needs
filter-then-search fails in daily use, or D stalls again on its freeze
precondition. Either is a reason to reorder; neither has happened yet.

---

## Not in this plan

- **The stale-state sweep** (proposing follow-ups, status corrections). It is
  the agent that Part 2's tools enable, and it writes through the proposal gate.
  Still after D.
- **Follow-up email drafting.** Needs the emails ingest that is still a backlog
  item (4 emails in the database today).
- **An importance score.** "Most important" is left to the model with the
  ledger's fields and an instruction to say what it ranked on. A stored score
  would be a new column owned by nobody.
