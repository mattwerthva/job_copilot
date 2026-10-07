# Phase E — tool use, then agents

**The concept: tool use.** Structured output let the model fill fields in a shape
we chose. Tool use inverts the control flow — the model decides *which* function
to call, with what arguments, and reads the result before deciding again. Phase B
and C gave the model text and took back values; E gives it a menu and a loop.

Sequence, unchanged from `next_steps.md` §5: structured output → tool use →
agents. Phase D is deferred, not cancelled — see `ROADMAP.md` for its triggers.

Prerequisites and the queue they need are in
[`processing_pipeline.md`](./processing_pipeline.md). Read that first; the holes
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
Fix the two holes in `processing_pipeline.md` §2–§3 before anything else, because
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

Design and rejected alternatives: `processing_pipeline.md` §7, revised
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
One endpoint, three read-only tools, every call traced.

### The tools
Each is a thin typed wrapper over a service that already exists. **SQL stays in
the service layer** — a tool is a schema plus a dispatch entry, never a query.

| tool | wraps |
|---|---|
| `search_notes(query, opportunity_id?)` | `retrieval.retrieve` |
| `get_opportunity(opportunity_id)` | `timeline.get_opportunity_detail` |
| `pipeline_summary()` | the ledger, promoted out of `chat._load_ledger` |

`search_notes` is the interesting one: it makes retrieval **something the model
elects to call** rather than context stuffed in advance. That is a genuinely
different architecture from either Phase C arm, and if D is ever resumed it is
the obvious fourth arm — which is why `evals/score.py`'s positional blind labels
are worth fixing (D Commit 1) before any sheet is generated again.

### The loop
```
while response.stop_reason == "tool_use":
    for each tool_use block: dispatch, append a tool_result
    re-request
```
- **Hard iteration cap** (start at 8) with an **explicit cap-hit terminal
  state**. A cap that silently truncates is worse than no cap — it reports
  success on partial work.
- **Per-run tool allowlist.** The caller declares which tools this run may use;
  the dispatcher refuses anything else. Authority is bounded by the surface, not
  by an instruction in the prompt.
- **Every step persisted**: iteration index, tool name, input, duration, result
  size, error. This is the audit trail, and it is the thing that makes a failure
  diagnosable after the fact.
- Migration `0012` — `agent_runs`, `agent_steps`.

### Streamed
SSE with typed frames, same conventions as the brief and corpus chat:
`tool_call`, `tool_result`, `delta`, `done`, `error`. The UI showing the model
choose a tool is what makes the mechanism legible rather than magic.

### The first real task
**"Top opportunities this week, and what to do about each."** Chosen because it
cannot be answered by one tool: it needs the ledger for state, `get_opportunity`
for the specifics, and `search_notes` for what was actually said. It exercises
all three tools on one question and it is the thing worth having daily.

---

## Commit 2 — a write tool, behind the gate that already exists

### The decision
`propose_field_change(opportunity_id, field, value, evidence_quote)` writes a
`field_proposals` row through `services/proposals.py`. It does **not** update
`opportunities`.

The agent therefore cannot change pipeline state. Not because it is told not to —
because no tool it holds can. The human gate built in Phase B is the gate, reused
unchanged, and the proposal carries its evidence quote like any other.

Deliberately **not** exposed: `embed_note`, `extract_note`. No judgement in
either, and extraction spends money per call (`processing_pipeline.md` §9).

---

## Commit 3 — the autonomous sweep

### The decision
An agent run that no human asked for: triggered on a schedule, it chooses which
opportunities to examine and files proposals.

- **Runs as a task kind on the 0c worker** (`TaskKind.AGENT_SWEEP`), not as a
  synchronous request. An unattended multi-step run is the case the worker's
  lease, fencing and spend ceiling exist for, and it has no note to derive from,
  so its handler has no `owed` predicate.
- **Trigger:** local `cron` calling `tasks.enqueue()` (a one-line CLI). Not a
  cloud scheduler — see "Not in this phase".
- **Bounded:** at most N opportunities per run, the iteration cap per run, and
  proposals only.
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
- **hand-set statuses win.** A terminal status is a human decision and the sweep
  does not reopen it.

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

### Measured against Commit 3, not assumed better
Same opportunities, both shapes: proposals filed, accept rate, cost, wall time,
cap hits. At this corpus size a single agent may well win; the comparison is
the deliverable. Sub-agent runs are child task rows of the sweep's, so the
worker's guarantees apply to each.

---

## Not in this phase

- **Deployment.** No feature here needs it: a local `cron` is a scheduled
  trigger. A hosted instance would also need a cloud database, and this one holds
  real pipeline data. If it happens it is a separate, separately-justified
  exercise — not a step in the agent phase.
- **A broker.** `processing_pipeline.md` §7 records why Postgres is the queue and
  what would change that.
- **Email ingest and draft writing** (`possible_app_flow.md` #10). A new ingest
  source is its own phase, and *writing drafts a human sends* is the first
  outward-facing side effect in this app — it needs its own gate discussion, not
  a bullet in someone else's plan.
- **LangChain / the framework pass.** Deferred as Phase D with triggers.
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
  (`possible_app_flow.md` #7, #9). Both are prompts over the three tools Commit 1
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
  prompt?" on the Commit 1 task.
- **Cap-hit rate.** How often 8 iterations is not enough is a fact about the task,
  not about the model.
- **Proposal accept rate** on Commit 2, against Phase B's baseline of 193
  accepted / 4 rejected. A sharply worse rate means the agent is proposing from
  weaker evidence than a single-note extraction does.

---

## Verification (every commit)

```bash
cd backend && uv run pytest && uv run ruff check
cd frontend && npm run build
```

Granola ingest stays fixture-driven and never hits the network in tests. Anything
that would call Anthropic in a test is a fake at the client seam, as in Phase B
and C.
