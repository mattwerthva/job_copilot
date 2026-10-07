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

### A task table, not derived work

A worker could poll `needing_embedding()` with no new schema. Rejected: a derived
query **cannot distinguish "not done yet" from "attempted nine times and still
failing."** That is the same failure as the 29 notes above — work that
over-reports as pending with no way to see why. The retry limit and the failure
record are the point, and they need a row.

```
tasks
  id           bigserial
  kind         text       -- TaskKind: embed_note | extract_note
  note_id      int        -- FK notes(id) ON DELETE CASCADE, nullable
  payload      jsonb      -- for kinds that need more than a note id
  status       text       -- TaskStatus: pending | running | done | failed
  attempts     int        default 0
  max_attempts int        default 3
  last_error   text
  run_after    timestamptz default now()   -- backoff
  created_at   timestamptz
  updated_at   timestamptz
```

`kind` and `status` are **app-layer enums** in `app/enums.py`, not DB enums —
same invariant as every other closed set here.

### Claiming, and why polling is enough

```sql
UPDATE tasks SET status = 'running', attempts = attempts + 1
WHERE id IN (
  SELECT id FROM tasks
  WHERE status = 'pending' AND run_after <= now()
  ORDER BY id
  FOR UPDATE SKIP LOCKED
  LIMIT 1
)
RETURNING *
```

`SKIP LOCKED` makes concurrent workers safe without an external broker. At this
volume one worker is enough; the lock discipline is there so a second is a
configuration change rather than a rewrite.

### Why not an external broker

SQS, Pub/Sub and a local RabbitMQ were all considered. The decisive argument is
not cost or operational weight — it is **dual-write**. With an external broker the
enqueue is not in the same transaction as the note insert, so there are two new
failure modes: note committed with the message lost, and message published with
the transaction rolled back. A task row is written **in the same transaction as
the note**, so there is one commit and no gap.

Secondary: `make dev` is fully local today. SQS or Pub/Sub puts cloud credentials
or an emulator in the development loop. A local RabbitMQ would preserve locality
but still carries the dual-write, and adds a container, to buy routing and fanout
that nothing here needs.

If throughput ever demands a broker, `embed_note` / `extract_note` are unchanged
and only the enqueue and the claim move. That is the property worth protecting,
and it is why the per-unit refactor comes first regardless.

### The reconciler stays, with a new job

`needing_embedding()` is not replaced. It becomes the **enqueuer of last resort**:
a periodic pass that finds domain-level gaps the sync path missed and creates
tasks for them. Queue for latency, reconciler for correctness — the queue can
drop work, the reconciler cannot miss it.

This is also what licenses a simple worker. A polling loop with no durability
guarantees of its own is acceptable *because* a reconciler exists behind it.

### The worker is a process

`python -m app.worker`, added to `make dev` alongside the backend and frontend —
that recipe already traps and kills a process group, so a third line fits the
existing pattern. A separate process rather than a FastAPI startup task, because
a worker that dies should not take the API with it, and because the API is
reloaded on every edit.

### Cost asymmetry: extraction spends, embedding does not

Phase B measured 93 notes extracted for **$1.98** — about $0.021 a note.
Embedding is effectively free at this volume. A timer that creates extraction
tasks therefore spends money unattended, which embedding does not.

Decided: extraction tasks carry the same shape as any other, and spend is bounded
by **a configured daily ceiling on completed `extract_note` tasks**. Over the
ceiling the worker leaves tasks `pending` rather than failing them — a cap is not
an error, and work deferred to tomorrow is the correct behaviour. The ceiling
lives in `config.py` so it is visible and changeable without a migration.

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
4. Migration `0011` — `tasks`; enums; `services/tasks.py`; `app/worker.py`;
   sync enqueues in the note's transaction; reconciler pass.

Steps 1 and 2 are correctness and must precede 4, or the worker's first act is to
extract notes through a reader that still cannot see the text.
