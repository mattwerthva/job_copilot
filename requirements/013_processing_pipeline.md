# Processing pipeline — the holes, and the task queue that closes them

**Purpose.** Extraction and embedding are the two LLM passes over a note. Both
were built as one-shot backfills driven by a human at a shell, and the corpus has
since become live. This records what that cost, measured; two unrelated defects
found while measuring it; and the design that closes them.

Supersedes the "not yet" in [`next_steps.md`](./next_steps.md) §4 — that section's
premises are stated against ~80 on-demand documents and no longer hold.

---

## 1. What was found, measured

Counts taken 2026-10-06 against the dev database, using the services' own
predicates rather than hand-written ones.

| | |
|---|---|
| notes | 152 (150 with a transcript, 150 with `body`) |
| chunks | 1,357 — **unchanged since the 2026-09-17 repair**, when there were 114 notes |
| needing embedding (`chunks.needing_embedding`) | **47** |
| never extracted | **57** |
| extracted but source text moved | **13** |
| `opportunities.jd_url` populated | **9 of 72** |
| `opportunities.jd_text` populated | **8 of 72** |

A note on the embedding figure, because a wrong one was quoted first: staleness
must be read from `source_updated_at > embedded_at`, which is Granola's clock.
`notes.updated_at` fires on *any* write to the row — including our own extraction
and embedding stamps — so using it reports roughly four times as much stale work
as exists. The predicate in `services/chunks.py` is the authority.

---

## 2. Hole 1 — extraction cannot see what the human typed

`extract.build_source_text` assembles `title + ai_summary + transcript`.
**`body` is not in it**, and 150 of 152 notes now carry `body`.

Commit `1df8ec8` added `body` (Granola's `private_notes_markdown` — the text the
user typed or pasted, as opposed to Granola's rewrite of it). It measured the
consequence of not having it: *"12 of 60 notes carried a URL present in the
private notes and absent from the summary ... unreachable by extraction, by
chat, by briefs and by retrieval."* It then fixed chat, briefs and retrieval
through `_render_notes` — and left `build_source_text` alone. Extraction is the
one reader still blind to it.

This is why pasted job descriptions do not reach `opportunities`: the JD note for
an opportunity can contain the URL verbatim and extraction never sees the bytes.

## 3. Hole 2 — there are no JD fields to extract into

`ExtractableField` is exactly six members: `JOB_TITLE`, `LOCATION`, `WORK_MODE`,
`SALARY`, `SOURCE`, `COMPANY_BLURB`. There is no `JD_URL` and no `JD_TEXT`.

**The two holes compound, and the order of repair is forced.** Adding `JD_URL` to
the enum on its own changes nothing, because the text extraction reads still
excludes the place URLs live. Fix `build_source_text` first, then add the fields,
then backfill — in that order, or the backfill pays to re-read text that still
cannot answer.

## 4. Hole 3 — nothing triggers either pass

The document-embedding path has exactly one caller: `app/embed_all.py`, a CLI
module a human runs. Extraction's bulk path is `app/extract_all.py`, likewise.
`services/granola.py` writes notes and calls neither; its only mention of
embedding is a comment. There is no `make` target for either.

That was a deliberate choice, recorded in `embed_all.py`'s own docstring — *"NOT
A QUEUE ... a one-shot pass over ~100 documents from a command a human runs."*
Correct for a fixed Phase C backfill. Wrong once the corpus started moving
daily, because nothing re-runs the pass and the gap is silent.

**The detection layer is healthy and is what makes this cheap to fix.**
`needing_embedding()` carries all three staleness conditions — never embedded,
our strategy moved, the source's text moved — and `1310027` fixed the third.
"What needs processing?" is a query, not a progress file that can disagree with
the database. The missing piece is only the trigger.

## 5. What is NOT a hole

`body` is not embedded — `needing_embedding` selects `transcript` only. That is
deliberate, decided on measurement in `445303d` (+6.1% to the stuffing arm, +40%
to the retrieval arm, which keeps a 5x advantage), and it carries a re-evaluation
trigger. Leave it. Typed notes reach the model through context, not the index.

---

## 6. §4 re-evaluated on evidence

§4 sets the test: a queue earns its place when work is **(a)** slow enough to
break a request cycle, **(b)** failure-prone enough to need retries, or **(c)**
bursty enough to need smoothing. It then measured ~80 on-demand documents at ~25
seconds and concluded none of the three applied.

All three now apply:

- **(a)** A re-embed of the outstanding 47 notes is minutes of serial API calls,
  not seconds. `force_refresh` over the full corpus is 150.
- **(b)** Documented in the commit history, not hypothesised: `f70fd7a` batches
  by tokens and paces for the rate limit; `9a6ebc6` retries transient network
  failures. This path fails in normal operation.
- **(c)** `sync(force_refresh=True, lookback=EVERYTHING)` touches every note at
  once. Bursty by construction, and it is the recovery path the last two repairs
  both needed.

§4's prescription is followed rather than overridden: *"the natural step is a
background task, then a real queue when concurrency or retries actually hurt."*
Retries already hurt — they are the (b) above — so the queue is taken now, in
the cheapest form that is still a queue.

---

## 7. Design

### Unit of work is one note, not one pass

The structural problem is that embedding's per-note logic is the *body of a loop*
in `embed_all.main()` — chunking, token batching, `embed_documents`,
`replace_chunks` and progress printing, interleaved. Nothing but that CLI can
invoke it.

Extraction already has the right shape: `proposals.extract_note(note_id)` exists
and is what the UI's re-extract button calls. Embedding is the odd one out.

So: lift `chunks.embed_note(note_id)` out of that loop, and `embed_all` becomes a
thin driver over `needing_embedding()` + `embed_note()`. No behaviour change.

**One trap.** The "below the floor → stamp anyway with zero chunks" rule in that
loop is load-bearing; its comment records that skipping the stamp left 29 notes
queued forever. It must move *into* `embed_note`, not stay in the driver, or a
worker calling the function directly reintroduces the bug.

### A task table, with work derived into it

A worker could poll `needing_embedding()` with no new schema. Rejected: a derived
query **cannot distinguish "not done yet" from "attempted nine times and still
failing."** That is the same failure as the 29 notes above — work that
over-reports as pending with no way to see why. The retry limit and the failure
record are the point, and they need a row.

But the task row does not have to be written by the code that wrote the note.
**The worker derives it.** Each pass, every handler runs its "what is owed?"
query and inserts a task for each owed note that no task covers. Derivation
decides *what* exists; the row records *how it went*. (Revised 2026-10-06 —
the first draft enqueued from `services/granola.py` and kept a separate
reconciler. See "What this replaced" below.)

```
tasks
  id           bigserial
  kind         text        -- TaskKind: embed_note | extract_note
  note_id      int         -- FK notes(id) ON DELETE CASCADE, nullable
  payload      jsonb       -- for kinds that need more than a note id
  status       text        -- TaskStatus: pending | running | done | failed
  attempts     int         default 0
  max_attempts int         default 3
  last_error   text
  run_after    timestamptz default now()   -- due time, AND the lease (below)
  created_at   timestamptz
  updated_at   timestamptz

UNIQUE (kind, note_id) WHERE status IN ('pending', 'running')
```

`kind` and `status` are **app-layer enums** in `app/enums.py`, not DB enums —
same invariant as every other closed set here. The partial unique index is what
makes derivation idempotent: two workers deriving the same gap at once collide,
and the second insert is a no-op. A note may still have one `running` task and
one `pending` one — an edit landing mid-run deserves its own pass.

### Which tasks cover a note

A note is owed work when its kind's predicate holds **and** no task covers it.
A task covers a note when it is

- `pending` or `running` — the work is already in hand, or
- `failed` **and created after the note's text last changed** — that version of
  the text has had its attempts. An edit in Granola moves `source_updated_at`,
  so the new text is uncovered and gets a fresh task.

A `done` task covers nothing. Its effect is the stamp it left
(`embedded_at`, `extracted_at`), which already makes the predicate false; if
the predicate is true again — the text moved, the embedding version moved —
the work is genuinely owed again.

| case | result |
|---|---|
| new note | uncovered → one task |
| note done | its stamp clears the predicate → nothing |
| failed for good | the failed task covers that text → not retried forever |
| that note is then edited | new text, uncovered → fresh task |
| worker down a day | nothing lost — the next pass derives everything owed |

### Each kind's predicate

- **`embed_note`** — `needing_embedding()`'s three staleness conditions, shared
  as one SQL fragment so the CLI and the worker cannot disagree. No cutover:
  embedding is free and has no human review step.
- **`extract_note`** — attached to an opportunity, has text, and its text
  changed after **`extraction_cutover`** (config) and after its last
  extraction. Three things this deliberately is **not**:
  - **not status-filtered.** Anything new is extracted whatever its stage.
  - **not prompt-version-driven.** A prompt bump would otherwise queue the whole
    corpus — spend, plus a review flood. Re-extracting after a prompt change
    stays a deliberate `make extract ARGS="--opportunity …"`.
  - **not for unattached notes.** An inbox note can only produce `NO_TARGET`
    skips, and stamping it extracted would stop it being read once it is
    filed. Filing it makes it owed.

  The cutover is what keeps the ~120 notes skipped on purpose in 0b
  (`phase_e_plan.md`) out of the queue.

### Claiming: the lease is set at claim time

```sql
UPDATE tasks
SET status = 'running', attempts = attempts + 1, updated_at = now(),
    run_after = now() + :lease * 2 ^ attempts       -- the deadline, set in advance
WHERE id IN (
  SELECT id FROM tasks
  WHERE kind = :kind
    AND status IN ('pending', 'running')            -- running + past due = abandoned
    AND run_after <= now()
  ORDER BY run_after, id
  FOR UPDATE SKIP LOCKED
  LIMIT :n
)
RETURNING *
```

This is the **visibility-timeout** model (SQS works this way). Claiming a task
does not just mark it running — it schedules the retry. So a crash and a caught
failure recover through one mechanism: a worker that dies can write nothing, and
does not need to, because the row already says "try me again at T". There is no
`claimed_at` and no stuck-task sweeper.

- **A caught failure** writes once: `last_error`, and `status = 'pending'`
  (or `failed` on the last attempt). The retry time is the one already armed.
  Flipping status costs nothing — the error is being written anyway — and it
  keeps "running" distinguishable from "failed, waiting to retry".
- **A crash on the final attempt** leaves `running` with attempts spent. The
  claim takes it once past due; the worker sees `attempts > max_attempts` and
  writes `failed` without running it.
- **The lease must exceed the slowest run**, or a live task is re-claimed and
  runs twice. It is per kind, starts in minutes, doubles per attempt (which is
  the backoff), and lives in `config.py`.
- **Two clocks meet in the covered rule.** `source_updated_at` is Granola's
  clock and `created_at` is ours. If Granola's runs ahead, a note that just
  failed for good can get one more task before a later one covers it — a
  bounded extra attempt, not a loop.
- **Delivery is at-least-once.** A crash after the stamp commits but before
  `done` is written re-runs the task. For embedding that is a wasted call; for
  extraction it replaces its own pending proposals with equivalent ones and
  spends ~$0.02. Accepted.

`SKIP LOCKED` makes concurrent workers safe without an external broker, and is
what makes this scale horizontally: N worker processes split a backlog with no
coordination.

### Why not an external broker

SQS, Pub/Sub and a local RabbitMQ were all considered. The decisive argument is
**dual-write**: with a broker, the enqueue is not in the note's transaction, so
a note can commit with its message lost, or a message publish for a transaction
that rolled back. Deriving the task from the note removes the second write
entirely — there is no enqueue to get out of step with.

Secondary: `make dev` is fully local today. SQS or Pub/Sub puts cloud credentials
or an emulator in the development loop. A local RabbitMQ would preserve locality
but still carries the dual-write, and adds a container, to buy routing and fanout
that nothing here needs.

If throughput ever demands a broker, `embed_note` / `extract_note` are unchanged
and only `services/tasks.py` moves. That is the property worth protecting, and
it is why the per-unit refactor comes first regardless.

### Handlers: policy per kind, mechanics shared

```python
Handler(
    run,            # embed_note / extract_note, by note id
    owed_sql,       # this kind's predicate — the SQL lives in its owning service
    lease, max_attempts,
    concurrency,    # how many in flight at once
    claim_limit,    # e.g. extraction's daily ceiling
    enabled,        # API key configured? A worker without one claims nothing
)
```

What differs per kind is **policy**. What is shared — the claim statement,
complete, fail, the final-attempt rule — lives once in `services/tasks.py`,
because that is the part that passes tests and then double-runs under real
concurrency. A new kind is an enum member and a `HANDLERS` entry, and inherits
correct locking. A kind not derived from notes (Phase E Commit 3's sweep) leaves
`owed_sql` empty and calls `tasks.enqueue()`.

### The worker: one process, a claiming loop, a thread pool

`python -m app.worker`, a third process in `make dev`. A separate process rather
than a FastAPI startup task, because a worker that dies should not take the API
with it, and because the API is reloaded on every edit.

The loop that claims tasks is separate from the threads that run them:

```
loop:
    derive (at most once per poll interval)
    for each enabled handler: claim up to (free slots, claim_limit)
    submit each claimed task to the pool
    nothing claimed and nothing finished? wait up to poll interval
```

It claims the next task as soon as a slot frees, and sleeps only when there is
nothing to claim — so under a backlog it never idles, and when idle it costs one
cheap query per interval.

- **Threads, not `asyncio`.** The stack is synchronous (`psycopg`, the Anthropic
  and Voyage clients); `asyncio.gather` would need it all rewritten. The work is
  I/O-bound, the GIL is released while waiting, and `db.get_conn()` opens a
  connection per call, so threads share nothing.
- **Claim only what can start now.** The lease clock starts at claim; a task
  queued behind a full pool burns its lease waiting. Claim size = free slots.
- **Embedding concurrency is 1, and must stay 1 on the free tier.**
  `embeddings._pace` holds Voyage to 3 RPM with a module-level timestamp and no
  lock; two threads would both read it as clear. A lock would serialise them
  anyway. Raise it after `voyage_min_request_interval` goes to 0.
- **One process for both kinds, for now.** Splitting by kind is a later change
  to the worker's entry point, not to the handlers or the table.

### Cost asymmetry: extraction spends, embedding does not

Phase B measured 93 notes extracted for **$1.98** — about $0.021 a note.
Embedding is effectively free at this volume. A worker that extracts therefore
spends money unattended, which embedding does not.

Decided: extraction spend is bounded by **a daily ceiling on `extract_note`
tasks** — done today plus in flight. Over the ceiling the handler claims
nothing and tasks stay `pending` — a cap is not an error, and work deferred to
tomorrow is the correct behaviour. The ceiling lives in `config.py` so it is
visible and changeable without a migration.

### What this replaced

The first draft of this section (2026-10-06, same day) had sync enqueue tasks
inside the note's transaction and a separate periodic reconciler finding what
sync missed. Both are gone:

- **Sync enqueue** existed to beat dual-write. Deriving the task removes the
  write it was protecting, and leaves `services/granola.py` untouched.
- **The reconciler** existed because a queue can drop work. Derivation inside
  the worker *is* the reconciler, run every pass, so nothing can be missed and
  there is no second schedule to operate.
- **`claimed_at` + a stuck-task sweep**, proposed in review, are replaced by the
  lease set at claim time.

The cost is latency — up to one poll interval — and an anti-join over ~150
notes per pass, both trivial here. If the derive query ever dominates, it can
move to its own process without changing the table or the handlers.

---

## 8. What stays manual

**Backfill.** 47 notes needing embedding and 57 never extracted are a one-time
debt, and `embed_all` / `extract_all` already handle it idempotently and
resumably. They are run by hand, once, after §2 and §3 are fixed. Extraction's
backfill costs roughly **$1.20** at the measured rate for the 57 — but fixing §2
bumps the prompt version, which makes every note outstanding (~152, ~$3.20).
That is correct: the extracted notes were read without `body`.

The alternative — re-extracting 57 notes through the UI button one at a time —
was considered and is slower and more error-prone than the command that exists,
for the same money.

**`make embed` / `make extract`** are added so the manual path is a command
rather than a remembered incantation.

---

## 9. Deferred, with triggers

- **A real broker.** Trigger: a second worker is genuinely needed, or routing /
  fanout appears, or the app is deployed somewhere the worker cannot sit beside
  the database.
- **Task kinds beyond the two.** The table is general enough to carry more, but
  nothing else is asked for yet. Adding a kind should be an enum member and a
  dispatch entry, nothing more.
- **Exposing `embed_note` / `extract_note` as model-callable tools.** Deliberately
  not done. There is no judgement in either, and `extract_note` spends money per
  call — exposing it hands the model cost authority with no decision to make.
  They are service functions the worker calls. Trigger: a concrete task an agent
  cannot complete without one.
- **A post-sync data dump** (§4's other half — 21 notes once landed with no
  migration and therefore no backup). Still open, still wanted, unchanged by
  this.

---

## 10. Order of work

1. `body` into `build_source_text`; `JD_URL` / `JD_TEXT` into `ExtractableField`
   with their proposal targets.
2. Backfill by hand: `embed_all`, then `extract_all`.
3. `chunks.embed_note`; `embed_all` becomes its driver.
4. Migration `0011` — `tasks`; enums; `services/tasks.py`; handlers;
   `app/worker.py`, which derives its own work. Nothing in sync changes.

Steps 1 and 2 are correctness and must precede 4, or the worker's first act is to
extract notes through a reader that still cannot see the text.
