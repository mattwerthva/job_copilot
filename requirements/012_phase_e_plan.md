# Phase E — tool use, then agents

**The concept: tool use.** Structured output let the model fill fields in a shape
we chose. Tool use inverts the control flow — the model decides *which* function
to call, with what arguments, and reads the result before deciding again. Phase B
and C gave the model text and took back values; E gives it a menu and a loop.

Sequence, unchanged from `strategy.md` §5: structured output → tool use →
agents. Phase D is deferred, not cancelled — see `ROADMAP.md` for its triggers.

Prerequisites and the queue they need are in
[`013_processing_pipeline.md`](./013_processing_pipeline.md). Read that first; the holes
it records are why this phase has a step 0.

---

## 0. What this phase must not touch

Phase D remains resumable at its planned cost **only if its three arms stay
comparable.** That constrains E:

- **Do not modify `chat.build_context`.** Every arm calls it. A change there
  invalidates any comparison against rows already on disk.
- **Do not modify the `chunks` table or `embedding_version`.** The retrieval arm
  reads both.
- The agent gets **its own** context assembly and its own endpoint. It is a new
  reader of existing services, not an edit to an existing reader.

This is the same reasoning that kept tool use out of the ledger commit
(`c0f15f8`): *"adding a tool loop mid-D would be a fourth variable in a
three-arm comparison."* The constraint is what lets D be picked up later rather
than re-planned.

### Where agency goes, and where it does not

The test for each piece of work: **does the next step depend on reading the
last result?** If not, it is a workflow — code decides the path, even when a
step calls an LLM. Extraction is one: build prompt, one structured call,
evidence check, proposal, human gate. If so, it is an agent.

Considered and rejected (2026-10-07): making the 0c worker itself an agent, with
claim / run / complete as tools. Every step is forced, so the model would make
no decision; and the queue's invariants — one claimer, exactly-once completion,
lease recovery — would become things the model may or may not do, to be
re-guarded in code. The control plane stays deterministic.

The direction that holds instead: **an agent run is a task kind on the 0c
worker.** It inherits the lease and retry, the fencing token, a spend ceiling,
and the task row as the anchor for `agent_runs` / `agent_steps`. Commit 3 runs
that way.

---

## Commit 0a — extraction can see the typed text, and has JD fields

### The decision
Fix the two holes in `013_processing_pipeline.md` §2–§3 before anything else, because
every later step reads the fields they populate.

### Work
- `extract.build_source_text`: add `body`, as its own labelled section between
  summary and transcript. Same ordering rationale as `_render_notes` — a rewrite,
  typed text and speech are three kinds of evidence and a reader that cannot tell
  them apart cannot weigh them.
- `ExtractableField`: add `JD_URL`, `JD_TEXT`. Both target `opportunities`.
- `extract.verify`: JD text is long and quoted verbatim; confirm the evidence
  check does not reject a field whose value *is* its own evidence. If it does,
  that is a rule about short values and needs stating, not bypassing.
- **The contract is frozen and mirrored by hand.** A new `ExtractableField`
  member moves through `app/enums.py` → `app/models.py` → `frontend/src/lib/api.ts`
  and `enums.ts` in the same commit. `test_contracts.py` pins only the Python
  side; the TS mirror is kept by hand and nothing checks it (noted in `6fbc0e8`).
- Tests: a note whose URL appears only in `body` produces a `jd_url` proposal.
  That test is the whole point of the commit and should fail before the fix.

### What the evidence check turned out to do
`verify` does **not** reject a value that is its own evidence. The check is
containment after whitespace folding, and nothing in it is about length; a
test pins an 8 KB quote passing on the same rule as a short one, so a future
length cap has to be a decision.

The size problem was one layer down. Rejecting a long `jd_text` failed —
`field_proposals_memory_idx` is a btree over `value_key`, and a btree entry
caps at ~2.7 KB — so the field could be proposed and accepted but not refused.
Migration **`0010`** re-indexes the memory on `md5(value_key)`; the lookup
compares hash and raw value, so its answer is unchanged. Rationale is in the
migration's docstring. This took `0010`, so the queue and agent migrations
below are `0011` and `0012`.

Not enforced: that a `jd_url` / `jd_text` *value* appears in the note. The
prompt says the evidence is the value, and a compliant answer is therefore
checked, but `verify` checks only the evidence. A model that quotes a real span
and proposes a reconstructed URL passes. The human gate catches it; a
value-must-be-verbatim rule for quoted fields would catch it earlier.

### Verification
`uv run pytest`, `uv run ruff check`, `cd frontend && npm run build`.

---

## Commit 0b — backfill, by hand, once

### The decision
Run the existing resumable commands rather than building anything.

```bash
cd backend
uv run python -m app.embed_all --dry-run    # confirm the work set
uv run python -m app.embed_all              # 47 notes
uv run python -m app.extract_all            # every note, ~$3.20 — see below
```

**Back up first.** `alembic/env.py` dumps before migrations, which this is not —
both commands write thousands of rows with no DDL.

Extraction must run **after 0a** or it pays to re-read text that still cannot see
the JD. Embedding is independent and can run at any point.

**The work set is every note, not the 57 never extracted.** 0a bumps
`extraction_prompt_version` to 2, so all ~152 are outstanding — correctly, since
the 95 already extracted were read without `body`, which is the defect. At
Phase B's ~$0.021 a note that is ~$3.20, not $1.20; `--dry-run` confirms the
count before spending.

Add `make embed` and `make extract` so the manual path is a command.

### Expected after
`jd_url` / `jd_text` populated well above today's 9 and 8 of 72. Record the
actual numbers — the delta is the measurement that says whether 0a worked.

### What happened (2026-10-06)

**Extraction was scoped to open opportunities**, not run over every note:
statuses `bookmark`, `applying`, `applied`, `interviewing` — 17 of 78
opportunities, 31 notes, via `extract_all --opportunity`. A proposal on a closed
opportunity is review work with no use. The other ~120 notes stay at prompt
version 1 **by decision**, not by omission.

**The batch did not start.** 0 of 31 after 69 minutes. Cancelling raced the
first requests: 16 had succeeded (collected with `--batch-id`, ~$0.30 batched),
15 were cancelled and run synchronously through `proposals.extract_note`
(81,767 in / 14,869 out, ~$0.78 at list). About $1.08 total. Cancel, wait for
`ended`, collect, *then* run the remainder — in that order, or the race bills
twice.

| | before | after |
|---|---|---|
| pending proposals at v2 | — | 73 (`salary` 20, `company_blurb` 14, `job_title` 13, `source` 7, `jd_url` 6, `location` 6, `jd_text` 5, `work_mode` 2) |
| open opportunities with `jd_url` | 2 of 17 | 8 of 17 if every `jd_url` proposal is accepted |
| open opportunities with `jd_text` | 1 of 17 | 6 of 17 if accepted |
| longest `jd_text` proposed | — | 7,583 chars — over the btree cap migration `0010` removed |

Every `jd_*` proposal is a fill; none replaces a value. The "after" column is a
ceiling until the human gate has run.

**Embedding:** 56 notes (not 47 — notes synced after the morning count), 26
chunked and 30 stamped below the floor. Chunks 1,357 → 1,712; 0 outstanding.

**What this forced on 0c.** The reconciler as first designed treated every note
below the current prompt version as owed work, so its first pass would have
extracted the ~120 notes deliberately skipped here. Resolved in 0c: extraction is
owed only for text that changed after `extraction_cutover`, and never because
the prompt version moved.

---

## Commit 0c — per-unit functions, a task table, and a worker

Design and rejected alternatives: `013_processing_pipeline.md` §7, revised
2026-10-06 in review — the worker derives its own tasks, the lease is set at
claim time, and handlers carry per-kind policy over shared mechanics. Summary of
work:

- `chunks.embed_note(note_id)` lifted from `embed_all.main()`'s loop body,
  **including** the stamp-anyway-when-below-the-floor rule. `embed_all` becomes a
  driver over `needing_embedding()`.
- Migration **`0011`** — `tasks`, with a partial unique index on
  `(kind, note_id)` over `pending`/`running`. Hand-written raw SQL via
  `op.execute`; no autogenerate.
- `TaskKind` and `TaskStatus` in `app/enums.py` — app-layer enums, not DB enums.
- `services/tasks.py` — derive, enqueue, claim (`FOR UPDATE SKIP LOCKED`, lease
  armed at claim), complete, fail. All SQL lives here or in the service that
  owns a kind's predicate; nothing in a router.
- `app/worker.py` — `Handler` per kind, a claiming loop feeding a thread pool,
  added to `make dev` as a third process. `--once` drains and exits.
- `services/granola.py` — **unchanged.** Nothing enqueues at write time.
- Extraction: owed only for attached notes whose text changed after
  `extraction_cutover`; spend bounded by a daily ceiling, over which tasks stay
  `pending`.

### Verification
Tests that matter: concurrent claims never take the same task; a task whose
lease expired is claimed again; a caught failure records `last_error` and
retries to `max_attempts`, then lands `failed`; a crash on the final attempt
lands `failed`; a new note gets exactly one task per kind, however many passes
run; a note failed for good is not retried, but an edit to it is; a note from
before the cutover is never extracted, and an unattached one is not until it is
filed; over the daily ceiling nothing is claimed.

---

## Commit 1 — the tool loop

### The decision
One endpoint, a tiered set of read-only tools, every call traced. Split in two
so each diff stays reviewable: **1a** the loop, tools, traces and SSE endpoint
(exercised with `curl -N`); **1b** the UI that shows the tool calls.

Revised 2026-10-14 from three coarse tools to the tiered set below — reasoning
in [`014_agent_goals_and_tools.md`](./014_agent_goals_and_tools.md) §2. The coarse
`get_opportunity` wrapped `timeline.get_opportunity_detail`, which returns every
note body; a tool result is context the model re-reads on every later
iteration, so a transcript returned at step 2 is paid for again at steps 3–8.

### The tools — list → index → detail
Each rung returns the ids the next rung down needs, and the model goes deeper
only where the last result tells it to. Each tool is a thin typed wrapper over a
service that already exists. **SQL stays in the service layer** — a tool is a
schema plus a dispatch entry, never a query.

| rung | tool | returns | wraps |
|---|---|---|---|
| list | `list_opportunities(status?, quiet_days?, has_contact?)` | one row per pipeline opportunity: id, company, title, status, last activity, days quiet, contact y/n | the ledger, moved out of `chat._load_ledger` (below) |
| index | `get_opportunity(opportunity_id)` | fields, contacts, status history, and a **note index** (id, kind, title, date) — **no bodies** | `opportunities.get_opportunity`, `list_contacts`, `list_status_changes`, `notes.list_notes` |
| detail | `get_note(note_id, part, offset?)` | one part (`summary` · `body` · `transcript`) of one note, capped, with `truncated` and total `chars` | `notes.get_note` |
| detail | `get_jd(opportunity_id)` | `jd_text`, or `jd_url` when there is no text; same cap and flag | `opportunities.get_opportunity` |
| index | `get_profile()` | an index of the reference notes (id, title, length); reading one is `get_note` | `brief.load_profile` |
| search | `search_notes(query, opportunity_id?)` | top-k chunks with their note ids | `retrieval.retrieve` |

`search_notes` makes retrieval **something the model elects to call** rather
than context stuffed in advance. That is a genuinely different architecture from
either Phase C arm, and if D is ever resumed it is the obvious fourth arm — which
is why `evals/score.py`'s positional blind labels are worth fixing (D Commit 1)
before any sheet is generated again.

`get_profile` takes no `doc=resume|skills` argument, unlike the proposal:
profile documents are notes under a `kind='reference'` opportunity and nothing
marks which is the resume, so selecting one would mean matching titles. The index
plus `get_note` reaches the same text without the guess.

Rules every tool follows:
- **Bounded results, said out loud.** A capped result carries
  `"truncated": true` and the total `chars`; `offset` reads the next window. A
  silent cut is the same failure as a silent iteration cap.
- **Ids in every result**, so the next call can address what this one found.
- **Filters are parameters the database evaluates**, not rows the model scans.
- **Stages are described through the enum.** The `status` parameter's schema
  `enum` is generated from `Status`, and its description is rendered from a
  `STATUS_MEANINGS` map in `app/enums.py`. No tool description or prompt
  hard-codes a status word with a stage meaning, so E0d's rename edits one place.

### The ledger moves; `build_context` does not change
`list_opportunities` needs the ledger's activity rule (notes and emails, status
changes excluded), and that rule exists only in `chat._load_ledger`. Writing a
second query would fork the definition of "quiet" that Commit 3 depends on. So
`_load_ledger` moves to `services/ledger.py` and `chat` imports it; the body of
`build_context` is untouched. A test pins `build_context` output byte-identical
across the move — that is what keeps §0's constraint checkable rather than
asserted.

An opportunity with no contact at all counts its quiet days from `created_at`.

### The loop
Written by hand against the Messages API, not the SDK's tool runner: the
terminal states, per-step traces and allowlist refusals below are the point of
the commit, and owning the loop keeps them visible. A tool-runner rewrite is a
short comparison for later.

```
for i in range(MAX_ITERATIONS):
    response = stream one turn (tools = the allowlisted definitions only)
    if response.stop_reason != "tool_use": terminal state from stop_reason
    append response.content WHOLE; dispatch every tool_use; append all
    tool_results in ONE user message
cap_hit
```
- **Hard iteration cap** (start at 8) with an **explicit `cap_hit` terminal
  state**. A cap that silently truncates is worse than no cap — it reports
  success on partial work. On cap hit the run stops; the last turn's pending
  tool calls are not run, and there is no summarising call. Revisit if cap hits
  turn out to be common.
- **Every stop reason has a terminal state:** `end_turn` → `completed`;
  `max_tokens` → `max_tokens` and `refusal` → `refused`, and in both the turn's
  tool calls are **never** dispatched (a cut-off `tool_use` can parse as a valid
  partial input); anything else → `error`.
- **Per-run tool allowlist, in two layers.** Only allowlisted definitions are
  sent, so the model cannot see the rest; and the dispatcher refuses any name
  not on the run's list, returning an `is_error` result and recording the
  refusal. Authority is bounded by the surface, not by an instruction in the
  prompt.
- **A failing tool is a result, not a crash.** Invalid input or an exception
  becomes an `is_error` tool_result the model reads and works around.
- **Every step persisted**: one row per model call (iteration, tokens,
  duration, stop reason) and one per tool call (tool name, input, duration,
  **full result text**, size, error). Storing the result rather than only its
  size answers the first diagnostic question — what did the model actually see —
  and the data is already in this database.
- Migration `0012` — `agent_runs` (with a nullable `task_id`, so Commit 3's
  worker-run sweeps hang off their task row), `agent_steps`.

### Streamed
SSE with typed frames, same conventions as the brief and corpus chat:
`start`, `token`, `tool_call`, `tool_result`, `done`, `error`. (`token`, not
`delta`, and a leading `start` carrying the run id, to match
`routers/chat.py`.) `done` carries every terminal state, `cap_hit` included;
`error` is reserved for a run that raised. The UI showing the model choose a tool is what makes
the mechanism legible rather than magic.

### The first real tasks
Two, because between them they exercise every rung:

- **"What should I do this week?"** — `list_opportunities(quiet_days=…)` →
  `get_opportunity` on the few that look actionable → `get_note(…, summary)` on
  the latest note. Mostly list and index; transcripts are almost never read.
- **"Prep me for my next interview with X."** — `get_opportunity` → the note
  index → `get_note` on earlier rounds → `get_jd` → `get_profile` + `get_note` →
  `search_notes`. The one task where a lot of material is read, and the model
  chooses which parts.

### 1c — run history
Every run and step is already in `agent_runs` / `agent_steps`; nothing reads
them back yet, so a run is gone from the UI once you navigate away. Two read
endpoints — `GET /api/agent/runs` (newest first: prompt, status, model calls,
tokens, when) and `GET /api/agent/runs/{id}` (the run plus its ordered steps,
tool results included) — and a list + detail view on `/agent` that replays a
past run with the same feed component the live stream uses. Read-only; SQL in
`services/agent.py` with the writes that produced the rows. The detail view is
also the cheapest place to read a run's per-iteration cost curve.

---

## Commit 0d — rename the two pre-interview stages

### The decision
Decided 2026-10-14 ([`014_agent_goals_and_tools.md`](./014_agent_goals_and_tools.md)
§1). Lands **after Commit 1, before Commit 3**: the sweep's quiet rule is defined
per stage. In an agent app status words are prompt text, and `applying` reads as
"still drafting".

| meaning | today | after |
|---|---|---|
| submitted, no human contact | `applying` | `applied` |
| human contact, awaiting interview | `applied` | `screening` |

- **One migration, swapped in order:** `applied → screening` first, *then*
  `applying → applied`; the reverse order merges the two groups irreversibly.
  Applies to `opportunities.status` and `status_changes.from_status` /
  `to_status`. Back up first.
- **The contract mirror:** `Status`, `PIPELINE_STATUSES` and `STATUS_MEANINGS`
  in `enums.py` ↔ `enums.ts`, plus every literal in tests, seed, fixtures and
  ledger rendering.
- **History is not rewritten.** Older docs, commit messages and the Phase C/D
  eval sheets keep the old meaning of `applied`; the CHANGELOG entry states the
  rename so a reader can translate.

---

## Commit 2 — write tools, behind a human gate

### The decision
Two write tools, neither of which changes pipeline state.

`propose_field_change(opportunity_id, field, value, evidence_quote)` writes a
`field_proposals` row through `services/proposals.py`. It does **not** update
`opportunities`.

`suggest_action(opportunity_id, kind, title, rationale, evidence, payload?)`
writes an `agent_suggestions` row — the agent-side twin of `field_proposals`.
Added 2026-10-14 ([`014_agent_goals_and_tools.md`](./014_agent_goals_and_tools.md) §3):
`ExtractableField` excludes `status` on purpose, so without it "follow up with
the contact", "quiet 21 days, mark `no_response`?" and "prep for Thursday" have
nowhere to go, and Commit 3 would be an extraction pass with extra steps.

```
agent_suggestions
  id, opportunity_id, agent_run_id
  kind        -- app-layer enum: follow_up | status_change | prep | research | ...
  title, rationale, evidence (note ids / quotes)
  payload     -- jsonb, kind-specific (e.g. {to_status: ...})
  status      -- pending | done | dismissed   (dismissed suppresses repeats)
  created_at, resolved_at
```

A minimal UI list with accept / dismiss. A `status_change` suggestion is
accepted by a human and written through the existing `update_opportunity` path.

The agent therefore cannot change pipeline state. Not because it is told not to —
because no tool it holds can. The human gate built in Phase B is the gate, reused
unchanged, and the proposal carries its evidence quote like any other.

Deliberately **not** exposed: `embed_note`, `extract_note`. No judgement in
either, and extraction spends money per call (`013_processing_pipeline.md` §9).

### As built (2026-10-15)

- **`propose_field_change(note_id, field, value, evidence_quote)`**, not
  `opportunity_id`: every `field_proposals` row needs a note, and the quote has
  to be checked against one. The opportunity comes from the note. It builds a
  one-field `ExtractionResult` and sends it through `extract.verify` and
  `create_from_extraction`, so an agent proposal faces the same evidence check
  and the same three skips as an extracted one. That isn't a parallel
  implementation; the only difference is the new `agent_run_id` column. A
  pending row for the same note and field is replaced, whichever path wrote it.
- **Errors vs skips.** A quote not in the note, a closed-set value outside its
  enum, a note from another opportunity, or a status change on a closed
  opportunity comes back as an **error result** with a way to fix it, so the
  model can retry in the same run. A redundant item is a **skip** with a reason
  and a one-line meaning: already rejected or already pending, matches current,
  or resolved recently.
- **Dedup.** At most one pending suggestion per (opportunity, `dedup_key`),
  enforced by a partial unique index. `follow_up` and `prep` are one each per
  opportunity; `status_change` is one per target status. A done or dismissed
  suggestion holds until something new happens on the opportunity: a note or
  email entering the tracker or dated later, or a status change.
  `notes.updated_at` is not used, for the reason the brief fingerprints give.
- **Interactive runs hold the write tools** (decided 2026-10-15), so they are
  seen working and their accept rate measured before Commit 3 runs unattended.
  `READ_TOOLS` stays the default in `agent.run` for any other caller.
- **UI.** Agent proposals land in the existing proposal queue, labelled with
  their run. Suggestions get their own panel, on the opportunity page and,
  pipeline-wide, on `/agent`.

### Measured: first live runs (2026-10-19)

Same prompt twice: *"Which opportunities need a follow-up this week? File
suggestions for the ones that do."* Prices as in § Measurement.

| | run 3 | run 4 (same prompt, next day) |
|---|---|---|
| model calls / status | 8 / `cap_hit` | 7 / `completed` |
| wall time / cost | 59s / ~$0.29 | 64s / ~$0.30 |
| opportunities opened | 8 of 51 | 8 of 51 |
| suggestions filed | 5 (all `follow_up`) | 1 |
| skipped `resolved_recently` | — | 5, exactly the five already done |
| error results | 1: cited a note from another opportunity | 1: passed an opportunity id as a note id |
| person's decision | 5 done | 1 done |
| field proposals | 0 | 0 |

- **Accept rate 6 / 6**, in line with Phase B's 193 accepted / 4 rejected.
  Six is too few to separate them; what it does show is that a run reading
  whole opportunities before filing does not produce noise.
- **Dedup held live.** The second run re-derived the same five follow-ups and
  every one came back skipped; the one it filed came from a note added after
  them. This is the property Commit 3's nightly sweep depends on.
- **Run 3 lost its answer to the cap.** Six calls of reading, then call 7
  filed six suggestions in one turn, one of them an error. Call 8 asked for
  one more tool, very likely the retry, and that was the cap, so the run ended
  with five suggestions filed and no answer saying so. The error-retry design
  worked; the loop's exit did not. **Fix:** the last call now goes out with
  `tool_choice: none` and a line telling the model it has no calls left, so a
  capped run still answers (and is still recorded `cap_hit`). The cap went
  8 → 10, since the forced answer takes a call of its own. Changing
  `tool_choice` invalidates the cached message blocks, so that one call pays
  a cache write; only runs that reach the cap pay it.
- **Feedback from the person deciding:** follow-ups were acted on by email,
  outside the tracker, and one reply (a re-posted role) only reached the
  second run because a note was added by hand. Email sync is the next step
  for that reason. The other ask was for a suggestion to *do* its task: a
  status change already does; a drafted follow-up or a prep document is a new
  output kind, in `TODO_features.md` and after ingest, because a follow-up
  draft needs the thread.

---

## Before Commit 3 — email and calendar ingest, read-only

Sequenced here 2026-10-15; reasoning and design questions in
[`015_email_calendar_ingest.md`](./015_email_calendar_ingest.md), and it gets its own
build plan. The short version: `emails` holds 11 hand-entered rows and no note
is future-dated, so the activity rule this phase's sweep is built on is
notes-only in practice, and interview prep cannot know when the next interview
is. Read-only scopes; drafting and sending stay out.

---

## Commit 2.5 — opportunity summaries, kept current by the worker

### The decision
An append-only `opportunity_summaries` table, a `summarize_opportunity` task kind
the 0c worker derives, and a `get_summary(opportunity_id)` tool. Reasoning in
[`014_agent_goals_and_tools.md`](./014_agent_goals_and_tools.md) §3b.

- **A workflow, not an agent:** load → one structured call → insert.
- **Staleness is derived, the 0c pattern:** each row stores an input fingerprint
  (latest note `updated_at` + last status change); a summary is owed when the
  fingerprint moves. Bounded by a daily ceiling, like extraction.
- **Separate from `agent_suggestions`:** a summary is a derived snapshot
  (append-only, latest wins, no gate — precedent `status_changes`); a suggestion
  is a work item (pending → done / dismissed — precedent `field_proposals`). A
  suggestion records the `summary_id` it was derived from.
- **A tool rung between list and index:** a few hundred tokens that replace
  reading the notes, which is what makes the sweep cheap.

Shape: `id, opportunity_id, created_at, input_fingerprint, model,
prompt_version, summary jsonb {stage, history, next_steps, prep_focus}`.

---

## Commit 3 — the autonomous sweep

### The decision
An agent run that no human asked for: triggered on a schedule, it chooses which
opportunities to examine and files suggestions — follow-ups on quiet
opportunities, and status changes — through Commit 2's tools. It reads Commit
2.5's summaries first and goes deeper only where one says to.

- **Runs as a task kind on the 0c worker** (`TaskKind.AGENT_SWEEP`), not as a
  synchronous request. An unattended multi-step run is the case the worker's
  lease, fencing and spend ceiling exist for, and it has no note to derive from,
  so its handler has no `owed` predicate.
- **Trigger:** local `cron` calling `tasks.enqueue()` (a one-line CLI). Not a
  cloud scheduler — see "Not in this phase".
- **Bounded:** at most N opportunities per run, the iteration cap per run, and
  proposals and suggestions only.
- **Traced:** same `agent_runs` / `agent_steps` rows, so an unattended run is as
  auditable as an interactive one.

### The open definition this forces
"Quiet" needs a rule. `6fbc0e8` left it open deliberately: *"needs a definition
of activity, a threshold, and a rule for whether it overrides a status a person
set by hand."* Decide it here, in the doc, before the code:

- **activity** = the later of last note and last email `occurred_at`; status
  changes are bookkeeping and do not count (same definition the ledger already
  uses)
- **threshold** = configurable, days
- **per stage** (after Commit 0d): a quiet `applied` suggests marking
  `no_response`; a quiet `screening` suggests following up with the contact
- **hand-set statuses win.** A terminal status is a human decision and the sweep
  does not reopen it.

Commit 1's `list_opportunities(quiet_days)` already uses the activity half of
this rule, through the shared ledger; this section adds the threshold and the
per-stage meaning.

---

## Commit 3b — the sweep as orchestrator and sub-agents

### The decision
Re-implement Commit 3's sweep as **orchestrator–workers**: a lead agent picks the
opportunities worth examining and starts one sub-agent per opportunity. Each
sub-agent holds only that opportunity's material and the Commit 1–2 tools, and
returns its proposals and a short finding to the orchestrator.

What it buys is **context isolation**: one sub-agent's notes never crowd another
opportunity's reasoning, and each context stays the size of one opportunity
rather than the whole pipeline. What it costs is coordination — more calls, a
hand-off format, and a second loop to cap and trace.

**Open: the demo task.** The per-opportunity sweep above, or the **skills gap**
("what should I focus on, given the open roles?") — one sub-agent per open JD,
the orchestrator reducing their findings against the profile. Skills gap shows
context isolation more clearly, since each sub-agent holds one long JD. Decide
before 3b starts; either is measured the same way.

### Measured against Commit 3, not assumed better
Same opportunities, both shapes: proposals filed, accept rate, cost, wall time,
cap hits. At this corpus size a single agent may well win; the comparison is
the deliverable. Sub-agent runs are child task rows of the sweep's, so the
worker's guarantees apply to each.

---

## After this phase — Phase F, the agent framework pass

Re-implement the Commit 3 / 3b sweep as a **LangGraph** graph over the same
tools, and compare. Not gated on Phase D: D is a *retrieval* framework pass and
its deferral reasoning still holds, but that reasoning does not cover agents,
which is where an orchestration framework makes its claims. Raw first, then the
framework — so it starts once 3b exists. Reasoning in
[`014_agent_goals_and_tools.md`](./014_agent_goals_and_tools.md) §4.

| LangGraph | built by hand in this phase |
|---|---|
| `StateGraph` nodes / edges | the tool loop + orchestrator dispatch |
| checkpointer | `agent_runs` / `agent_steps` + task rows |
| `interrupt()` | `field_proposals` / `agent_suggestions` + the gate |
| `Send` (fan-out) | 3b's child task rows |
| recursion limit | the iteration cap + `cap_hit` |

**Open:** LangGraph only, or a LangChain `create_agent` pass as well.

---

## Not in this phase

- **Deployment.** No feature here needs it: a local `cron` is a scheduled
  trigger. A hosted instance would also need a cloud database, and this one holds
  real pipeline data. If it happens it is a separate, separately-justified
  exercise — not a step in the agent phase.
- **A broker.** `013_processing_pipeline.md` §7 records why Postgres is the queue and
  what would change that.
- **Drafting or sending email** (now [`027_draft_send.md`](./027_draft_send.md)). *Writing drafts a
  human sends* is the first outward-facing side effect in this app — it needs
  its own gate discussion, not a bullet in someone else's plan. (Read-only
  email ingest moved into this phase on 2026-10-15, before Commit 3.)
- **A framework.** The retrieval framework pass is Phase D, deferred with
  triggers; the agent framework pass is Phase F, after 3b.
- **A job-board scouting agent** — browse postings in several steps, judge fit,
  propose new opportunities. A real agent use, parked: it is a new ingest
  source (its own phase, like email), job boards block bot fetches
  (`services/jd.py` records LinkedIn doing so), and "is this a fit?" has no
  ground truth. Revisit after 3b, which builds the orchestration it would use.
- **Event-triggered agents** — e.g. after a note is extracted, "does this need a
  follow-up?". Mechanically cheap after 0c (`tasks.enqueue()` from a handler);
  held until Commit 3 has shown what an unattended run needs. Drafting only —
  sending is the outward-facing gate above.
- **Match scoring and weekly digests as separate features**
  (backlog: [`TODO_features.md`](./TODO_features.md)). Both are prompts over the three tools Commit 1
  builds, so they are cheap *after* it and premature before. Note that "is this
  role worth my time" has no ground truth and so cannot be evaluated the way
  retrieval was — that is a reason to build it, use it, and trust it less, not a
  reason to skip it.

---

## Measurement

Phase C measured retrieval because there was a control to measure it against.
Most of E has no such control, and saying so is better than inventing one. What
*is* measurable:

- **Tool-loop cost and latency per task**, from `agent_runs` — iterations, tokens,
  wall time. Enough to answer "does the loop pay for itself versus one stuffed
  prompt?" — and for interview prep the stuffed prompt already exists: Phase C's
  streamed brief assembles the whole opportunity into one call. Same
  opportunity, both paths, is a real comparison rather than a hypothetical one.
- **Cost per iteration**, from the per-call `agent_steps` rows. Each iteration
  resends the whole history, so this shows how much of a run is re-reading.
- **Cap-hit rate.** How often the cap (8, then 10 from Commit 2) is not enough
  is a fact about the task, not about the model.
- **Proposal accept rate** on Commit 2, against Phase B's baseline of 193
  accepted / 4 rejected. A sharply worse rate means the agent is proposing from
  weaker evidence than a single-note extraction does.

### Measured: interview prep, agent vs brief (2026-10-15)

One opportunity, both paths. It is a hard case on purpose: two open roles at the
same employer, with the conversations not always clear about which one they
meant. Prices are list ($5 / $25 per M; cache write 1.25x, read 0.1x).

| | agent run 2 | Phase C brief |
|---|---|---|
| model calls | 7 | 1 |
| wall time | 42s | 53s |
| tokens read | 101.5K (76.3K from cache) | 60.2K (none from cache) |
| tokens written | 2,800 | 3,714 |
| cost | **$0.27** | **$0.42** |
| what it read | opportunity, summaries, profile, one 19.6K-char pipeline list | all 7 transcripts in full, profile |

- **The loop was cheaper despite reading more tokens.** Its history is cached, so
  each re-read costs a tenth. The brief's prompt is mostly the per-opportunity
  part, which comes after the cache breakpoint by design, and its cached profile
  prefix had expired, so this run paid to write it again.
- **The brief's estimate ran 15% low:** 51.0K estimated against 60.2K actual.
  `TOKENS_PER_CHAR` (0.313) was measured on the whole corpus; transcript-heavy
  input runs higher.
- **Quality: both useful, aligned, different emphasis** (the maintainer's
  read). The agent answered the question it was asked: how the last round went
  and how to handle it in the next one, with more analysis of the two-roles
  confusion. The brief was a where-are-we account. Neither was wrong. The agent
  got there without reading a transcript, so at this size summaries are enough
  for prep and the transcripts mainly cost money.
- **One wasted read:** finding the opportunity by employer meant
  `list_opportunities(include_closed=true)`, 19.6K chars. A `company` filter
  removes it.

The brief is stored (`briefs`, migration 0013), so this comparison can be
re-read rather than re-run.

---

## Verification (every commit)

```bash
cd backend && uv run pytest && uv run ruff check
cd frontend && npm run build
```

Granola ingest stays fixture-driven and never hits the network in tests. Anything
that would call Anthropic in a test is a fake at the client seam, as in Phase B
and C.
