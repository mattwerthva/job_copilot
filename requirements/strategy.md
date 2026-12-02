# Strategy and sequencing decisions

> **A decision record, written 2026-08-16 and last revised 2026-10-07.** It is
> kept as written, because code comments and later plans cite its sections by
> number. **It is not the current status:** where the project stands and what
> comes next live in [`ROADMAP.md`](./ROADMAP.md). §1 (corpus counts as of
> 08-21) and §5 (the phase sequence as first proposed) are historical; the
> reasoning in §2–§4 and §6–§8 is what the rest of `requirements/` builds on.
> Index of every design doc: [`README.md`](./README.md).

Written after the Granola sync work landed and the backlog was attached by
hand. Priority order: usefulness in daily use first.

Backlog lives in [`TODO_features.md`](./TODO_features.md). Corpus measurements in
[`003_rag_kickoff.md`](./003_rag_kickoff.md). Decision history in [`PRD.md`](./PRD.md) §12.

---

## 1. Where we are

*Updated 2026-08-21.*

| | 08-14 | 08-21 |
|---|---|---|
| opportunities | 17 | **44** (43 pipeline + 1 reference) |
| distinct companies | — | 40 |
| notes | 21 | **81** |
| notes attached to an opportunity | 7 | **74** |
| unattached (inbox) | 55 | 7 |
| notes with a transcript | 60 | 80 |
| profile documents | 0 | 5 |
| opportunities with `jd_text` | 1 | 5 |

The ingest pipeline is done and the data is connected. **The corpus is now
genuinely usable**, and the constraint has moved twice in four days.

### The user's own data is in — through Granola, not a new UI

Five notes (resume variants, skills-and-gaps, tech projects) were ingested under
a dedicated Granola folder, landing as a `kind='reference'` opportunity.
~22K chars / ~5.5K tokens, near-verbatim: **pasted markdown survives Granola's
summariser far better than typed prose does.**

That closes the "we know nothing about the user" gap using the pipeline that
already exists — no new forms, no double entry. Two consequences:

1. **It is not a role, and the schema now says so.** Migration 0004 added
   `opportunities.kind` (`pipeline` | `reference`), mirroring `notes.kind`
   (PRD §2.5). Reference rows are excluded from the grid and funnel — otherwise
   the first ranking feature would rank a resume as a live job — but are still
   offered in the attach picker, since filing profile notes there is the point.
   Flipping it is a normal PATCH from the detail page; no hand-run SQL.
2. **It contains real PII** (phone, email, home town). Fine in the database,
   never in the repo. It becomes a live consideration the moment profile text
   goes into a prompt.

### The remaining constraint: the structured fields are empty, and the answers are already in the transcripts

| field | filled (of 43 pipeline rows) |
|---|---|
| job_title | 17 |
| salary | 9 |
| jd_text | 5 |
| jd_url / jd_blurb | 4 |
| location | 3 |
| company_url | **2** |

Salary, title and work mode were *discussed on the calls*. They sit in 1.09M
chars of transcript we already hold — just not in columns.

**This is an extraction problem, not a retrieval problem**, and it works
retroactively across all 80 transcripts.

**The gap is widening, not closing.** Between 08-18 and 08-21 the corpus grew
19% (21 new notes) while field coverage barely moved — `company_url` is still 2.
Manual entry is not keeping up, and was never going to.

---

## 2. What Granola can't do, and why that's the opening

Granola is structurally **per-meeting**. It summarizes one conversation well. It
cannot see across them, which means it cannot tell the user:

- this is round 3 with Northwind, and rounds 1–2 both circled systems-design depth
- you've been asked about fintech experience in four interviews across three
  companies — that's a pattern, not an incident
- whether outcomes cluster at a particular interview stage
- across 40 opportunities, the same missing skill keeps recurring

Teal has the resume and the posting but never heard the conversation. Granola
heard the conversation but forgets it by the next one. **job_copilot is the only
place both exist**, which makes *longitudinal, cross-opportunity reasoning* the
defensible layer — and it happens to be exactly the list of questions the user wrote.

**Corollary:** don't rebuild per-meeting summarization. Granola wins that and it
isn't the interesting part. Build the layer above it.

---

## 3. What should we RAG?

Candidates raised: notes, transcripts, summaries, emails, JDs, company blurbs,
resume/skills. The honest answer for **today's** data:

### The working set fits in a context window

| scope | size (2026-08-21) |
|---|---|
| largest single opportunity (7 meetings) | **~38K tokens** |
| all 81 summaries, entire portfolio | **~44K tokens** |
| every transcript we hold | ~273K tokens |

Every question on the list is scoped either to **one opportunity** ("prep me for
this interview") or to **all summaries** ("rank my opportunities"). Both fit in a
single modern context window. When you already know which opportunity you're
asking about, you don't need to *search* for the context — you need to *assemble*
it. That's a SQL join, not an embedding pipeline.

**Recommendation: don't build RAG yet.** Build context assembly + good prompts.

### When RAG becomes the right tool

Genuinely, not as a formality — build it the moment any of these is true:

1. **Detail-level retrieval across everything** — *"who asked about Kafka?"*,
   *"where did anyone mention equity refresh?"* Summaries lose this; transcripts
   are too big to send whole.
2. ~~**The corpus outgrows the window**~~ — **retired 2026-08-23.** This was
   written against a 200K window, which transcripts had passed at ~273K tokens.
   Current frontier models have a **1M-token** window: every transcript fits in
   one request with room to spare, and all 81 summaries (~44K) fit many times
   over. At the current growth rate this will not fire for a long time. It was a
   real trigger and it is now a false one; leaving it on the list would have made
   the whole list untrustworthy.
3. **Cost/latency of stuffing** becomes annoying at the frequency he actually uses it.

**Triggers 1 and 3 both fire the moment a chat feature exists**, which is why
retrieval moved into Phase C (§5). Trigger 1 *is* a chat question; trigger 3
follows because chat is high-frequency and stuffing 273K tokens costs roughly
$1.37 and several seconds every single time.

Both argue for embedding **transcript chunks** specifically, since that's the
content that can't be sent whole and where the detail lives. Summaries are
already dense enough to pass verbatim.

### If/when we do: what to embed, in priority order

1. **Transcript chunks** — turn-boundary splits (the stored `Me:` / `Them:` format
   already gives natural boundaries), scoped by `opportunity_id`.
2. **JD text** — once it exists. High value for gap analysis, and small.
3. **Resume / skills** — the missing other half of every comparison.
4. **Emails** — when that table stops being one manual row.
5. ~~Summaries~~ — low value to embed; they fit in context verbatim.
6. ~~Company blurbs~~ — better as a fetched fact than a retrieval target.

---

## 4. Do we need an ingest queue and a RAG worker?

> **Answered 2026-10-06: yes, and this section's premises are what changed.**
> The text below is left as written — it records the state it was decided
> against, and the measurement that overturned it is in
> [`013_processing_pipeline.md`](./013_processing_pipeline.md) §6. In short: this section
> measured ~80 on-demand documents at ~25 seconds and found none of its three
> criteria met. All three now hold — 152 notes with `force_refresh` bursts over
> all of them, and a path whose retries are documented in `f70fd7a` and
> `9a6ebc6` rather than hypothesised. Its own prescription is followed, not
> overridden: the queue is taken in the cheapest form that is still a queue, and
> it is Postgres rather than a broker because a broker's enqueue cannot share the
> note's transaction. (Revised 2026-10-06: the worker derives its tasks from
> `notes`, so there is no enqueue at all — `013_processing_pipeline.md` §7.) Phase E
> Commit 0c.

**Not yet — and the reason is worth stating precisely**, because "add a queue" is
the kind of decision that gets made by default rather than on evidence.

A queue earns its place when work is (a) slow enough to break a request cycle,
(b) failure-prone enough to need retries, or (c) bursty enough to need smoothing.
Today's ingest is ~80 documents, on-demand, from a button the user presses,
taking ~25 seconds. None of the three applies.

What *does* apply, and is worth building now because it's cheap:

- **Idempotent, resumable processing.** Already the pattern — `force_refresh`
  exists precisely because reprocessing must be re-runnable when the pipeline
  changes. That property, not the queue, is what makes a pipeline production-grade.
- **A processing-state column** (`embedded_at`, `embedding_version`) so "what still
  needs work?" is a query rather than a guess. This is the piece that makes a queue
  *easy to add later* and is useful without one.

### Backups cover migrations, not the data that actually accrues

`alembic/env.py` dumps before any migration against a non-disposable database.
That protects schema changes — but between 08-18 and 08-21, 21 notes and 21
attach decisions landed with **no migration and therefore no backup**. The
irreplaceable asset is the hand-triage, and it grows continuously while the
schema sits still.

Wanted: a periodic or post-sync dump. `dbsafety.dump()` already does the work;
what's missing is a trigger that fires on *data* growth rather than DDL.

When embedding moves to "on every sync, for every new note", the natural step is a
background task, then a real queue when concurrency or retries actually hurt. Going
straight to Celery/Redis for 60 on-demand documents adds an operational component
— a broker to run, a worker to deploy, a failure mode to monitor — to buy
throughput nothing is asking for.

---

## 4c. Don't build a template parser — build an extractor

A tempting idea: type a structured `JD - title` note in Granola (company, URL,
blurb, salary) and parse the fields out on sync. **It cannot work as stated.**

Granola rewrites what you type. The API returns only `summary_markdown` /
`summary_text`, which are Granola's *interpretation*. A Tracker note typed as
free notes came back restructured under Granola's own headings
(`# Recruiter Call Overview`, `- Target salary: $170,000-$200,000`). Any
field-parser assuming a fixed typed layout breaks the first time the summariser
decides differently — and you'd be fighting the tool to keep it happy.

*(Pasted markdown survives far better than typed prose — that's why the profile
documents came through near-verbatim. But "usually survives" is not a contract.)*

**Use an LLM extractor over the note content instead.** Pydantic schema → one
call → proposed field values → human confirms. Better on every axis:

- robust to Granola reshaping; write naturally, no template discipline
- not opinionated about format — the thing to avoid
- it *is* the AI capability worth learning (structured output, then tool use)
- it **backfills the 59 notes already held**, not just future ones

**Merge policy**, matching the ingest ownership rules already in place: fill when
the column is empty, *propose* when the stored value is a placeholder (`TBD`),
never silently overwrite a human edit.

## 4d. One role per opportunity; companies get their own table

Some companies have several roles worth tracking, each with its own JD, salary
and fit. The tempting move — make an opportunity a *company* containing roles —
is wrong: **status is per-role.** You are rejected from a role, not a company,
and an opportunity that is `interviewing` for role A and `not_selected` for
role B has no coherent funnel position.

So: **opportunity stays one role and remains the pipeline unit.** Add a
`companies` table for what is genuinely company-level (blurb, website,
industry); two roles at one company become two opportunities sharing a
`company_id`.

- funnel semantics unchanged
- company blurb entered or extracted **once**, shared by every role
- "which companies am I talking to" becomes a `GROUP BY`
- cross-opportunity analysis gains a real company dimension

Precedent exists — Amendment A did exactly this shape to contacts — and the UI
pattern is the existing POC combobox.

**Decide it before extraction starts writing**, since extraction needs to know
where company blurb lands; changing that afterwards means redoing the work and
migrating data. Current data makes it cheap: 38 distinct companies across 41
pipeline rows, and the only duplicates are placeholder `TBD` rows.

## 5. Recommended sequence

**Phase A — close the data gaps (nothing AI works well without these)**

> **Build plan: [`004_phase_a_plan.md`](./004_phase_a_plan.md)** — commit-by-commit, with
> the `TBD`-is-NULL rule, the JD fetch/paste split, and the folder-id mapping
> already decided.

1. **`companies` table** — small additive migration, and it unblocks where
   extracted company facts land. See §4d.
2. **JD ingest** — save `jd_url`, fetch and store `jd_text`. 3 of 41 today.
3. **Auto-match on sync** — folder name → existing opportunity, or propose a new
   one with company + POC pre-extracted. Folder leaf names already carry both.

*(The user profile is no longer on this list — it landed as reference notes.)*

**Phase B — the first real AI feature: extract-and-approve**

§4c (LLM extraction) and A.2 (JD ingest) are **one feature, not two**. The loop:

```
sync → for each new/changed note, extract candidate field values
     → show a before/after diff per field, in the UI
     → human approves per field (or all)  → write through the service layer
```

Why this is the right first build — it lands all three priorities at once:

- **useful now:** fills columns that are 90% empty, and runs retroactively over
  the 59 notes already held. It pays off the day it ships, not on the next sync.
- **AI-native:** forced-schema structured output is the foundational technique,
  and the approval UI is the pattern every later AI write reuses (propose →
  human confirms → service layer writes). Same shape as attach/dismiss.
- **a real stepping stone:** structured output → tool use → multi-step agents.
  Extraction is built on the tool-calling mechanism without yet handing the
  model control of the loop, which is the honest order to learn them in.

Deliberately NOT LangGraph yet. Orchestration is worth learning, but not before
there is anything to orchestrate — and a single well-built extract-and-approve
loop teaches the primitives that any framework later abstracts.

**Reusable from `job_copilot_legacy`:** the Anthropic client + settings
scaffolding, and its streaming setup. Its embedding/RAG code is not needed at
this stage (see §3 — retrieval is deferred).

**Sub-decisions to make when building it:**
- confidence/uncertainty representation — what does "not sure" look like in the UI?
- per-field vs whole-note approval (per-field, probably: some values will be right
  and some wrong in the same extraction)
- what happens on re-extraction of a note already approved — the `force_refresh`
  problem again, in a new costume

**Phase C — retrieval and chat** *(pulled forward 2026-08-23 — see below)*

4. **The stuffing baseline first.** Per-opportunity prep brief: assemble JD +
   transcripts + summaries + status history → one streamed Claude call. Answers
   "prep me for the next interview", "how did the last one go", "what's the gap".
   Highest-value thing in the backlog, needs no retrieval infrastructure — and it
   becomes the control group for what follows.
5. **Streaming chat across the corpus.** Ask questions of everything at once.
   This is the feature that fires §3's triggers 1 and 3: it *is* detail-level
   retrieval, and it is high-frequency enough that stuffing 273K tokens per
   question is both slow and needlessly expensive.
6. **Then raw RAG, and measure it against 4.** Embed transcript chunks
   (`pgvector` is already installed), own the chunking and the retrieval. Run the
   same question set both ways and record cost, latency, and answer quality —
   including the questions where retrieval loses.

**Phase D — the framework pass**

7. Re-implement Phase C's retrieval in LangChain / LlamaIndex. Same feature,
   different level of abstraction, so "what does the framework buy and where does
   it get in the way" is answerable from experience. This is the workspace's
   build-raw-then-reimplement rule (`ai_learning/CLAUDE.md`) applied to the one
   place where framework abstractions are genuinely load-bearing.

**Phase E — agents**

8. Tool-use over the pipeline; portfolio analysis across all opportunities as one
   such tool; then the autonomous/monitoring ideas.
9. **This is where §4's queue decision reopens.** "No queue yet" is correct while
   ingest is a button a human presses. A continuously-running agent is exactly
   the trigger that makes one right — the deferral has a scheduled expiry, not an
   indefinite one.

### Why retrieval moved up (2026-08-23)

Retrieval was originally Phase D, deferred on the grounds that the data did not
justify it. That was measured against the app's needs alone, and it missed that
**the chat feature fires §3's triggers by itself**: trigger 1 is literally a chat
question ("who asked about Kafka?"), and trigger 3 follows because chat is
high-frequency — stuffing 273K tokens per question costs roughly $1.37 and
several seconds, every time.

So retrieval is not being pulled forward against the criteria; the next feature
meets them. Nothing in §3 had to be relaxed, and item 6 makes the decision
falsifiable rather than assumed: build both, run the same questions through
each, and keep the numbers.

---

## 6. Build the mechanism before the abstraction

The phase order is not arbitrary, and the rule is worth stating once so it is
not re-argued per phase:

**Build each capability raw, then rebuild it on the framework that abstracts
it.** Phase C owns its own chunking, embedding, and retrieval; Phase D
re-implements the same feature on LangChain / LlamaIndex. The second pass is
cheap because the feature and its evaluation already exist, and it is the only
way to judge what the abstraction is actually buying.

The same rule explains why Phase C builds the stuffing baseline (§5 item 4)
*before* retrieval (item 6): you cannot claim retrieval helped without a control
to measure it against. Both passes are kept, and so is the question set they are
scored on.

---

## 7. Open decisions

- **Where does a generated summary live?** `ai_summary` is Granola-owned and gets
  overwritten on re-sync by design. A generated one needs its own column or a
  provenance-aware ownership rule. `Source.LLM` already exists in the enum.
  *(Note: the goal is an intelligence layer ABOVE Granola's summaries, not a
  replacement for them — so this may stay hypothetical.)*
- ~~**Extraction confidence + review UX.**~~ **Resolved** (`005_phase_b_plan.md`,
  Commit 1 shipped 2026-08-26): confidence is represented as an **evidence
  quote, not a number** — a quote is checkable by code and a score is not — and
  the confirm step is **per-field**, reusing the attach/dismiss shape as this
  entry intended.
- **Should a note carry its STAGE in the interview process?** Raised 2026-08-26
  from live extraction over five real notes. Facts about an opportunity arrive
  in layers — lead → recruiter screen → hiring manager → tech round → finals —
  and each layer states different things. Measured consequence: the 85K-char
  technical interview yielded one field while a 14K recruiter screen yielded
  six. Yield tracks stage, not size.
  - **Not the same as `notes.meeting_type`** (`zoom`/`phone`/…), which is the
    *medium*. Not the same as `opportunities.status` either: that is the
    opportunity's stage, and it is too coarse — recruiter screen, hiring
    manager, tech round and finals all collapse into `interviewing`.
  - **A free approximation exists today:** `status_changes` + `notes.occurred_at`
    tells you what status the opportunity was in when the note happened. That
    separates early from late without a new column, but not the sub-stages.
  - **If built, propose it — don't auto-classify.** Granola titles already carry
    the stage in roughly 3 of 5 real notes ("… recruiter screening", "…
    Technical Interview"), so it can be prefilled and corrected, the same shape
    as attach/dismiss and folder matching. Stage-aware extraction driven by an
    LLM-*derived* stage is a two-step pipeline where errors compound silently: a
    note misclassified as a tech round gets a prompt that never asks for salary,
    and the miss leaves no trace.
  - **Deferred out of Phase B**, which is one concept (structured output) and has
    Commit 3 outstanding (Commit 2 shipped 2026-08-31). Deferring is cheap *because* Commit 1 versions
    the prompt: adding stage-awareness later is a `extraction_prompt_version`
    bump and a re-run, which is exactly what that column exists for. What the
    insight changes **now** is how Commit 3's bulk output is read — recorded
    there, not here.
- **Should extraction be per-OPPORTUNITY rather than per-note?** The layering
  above is the argument. What you actually want is "given everything known about
  this opportunity, what is the salary — later statements winning" and per-note
  extraction cannot express that: it produces N independent proposals with no
  notion of supersession. Per-opportunity extraction handles layering natively,
  because layering is just ordering by `occurred_at`.
  - **This is a Phase C shape, not a Phase B one.** It needs the same
    assemble-an-opportunity's-full-history machinery the prep brief needs
    (§5, Phase C item 4). Building it in Phase B means building that twice.
  - Phase B stays per-note deliberately. Revisit when the brief exists.
- **Embedding provider** — `job_copilot_legacy` used Voyage (Anthropic's
  recommended partner) with a local-model fallback. Reuse unless there's a reason
  not to; note the vector dimension is fixed at column-definition time.
- **A dev/prod database split, and a one-command local stack.** Deferred with
  triggers — see §8.
- ~~Is the profile one row or a document set?~~ **Resolved:** it arrives as
  Granola notes under a `kind='reference'` opportunity. No new table needed;
  it flows through the ingest path everything else uses.

---

## 8. Local environment — a dev/prod split, and why not yet

Raised 2026-08-31, while verifying Phase B commit 2.

### What exists today, and the name that misleads

| instance | port | database | data | volume |
|---|---|---|---|---|
| `job_copilot_pg` | 5435 | `job_copilot` | **the real pipeline** | named; survives `down` |
| `job_copilot_pg_test` | 5436 | `job_copilot_test` | disposable, rebuilt per run | none; `down` wipes it |

**There is no prod. The database called "dev" holds the production data.**
`app/dbsafety.py` already documents the trap and why `_dev` was struck from the
disposable list: the word invites casual treatment, and `job_copilot` is the
only copy of months of hand-triage.

### What a split would buy, against what is already covered

| benefit | status |
|---|---|
| schema changes rehearsed before real data | **covered** — the suite rebuilds from the real migrations, and `alembic/env.py` dumps first |
| protection from a mistyped connection string | **covered** — separate instance, separate credentials, one name predicate driving three guards |
| deploy rehearsal | **does not apply** — single-user tool, no deploy target |
| several developers not colliding | **does not apply** — one developer |
| **safe exploratory runs** | **the actual gap** |

### The gap is exploratory work, not the test suite

Verifying commit 2 end to end meant pointing the running app at the live
database: a paid model call against a real transcript, a real value written to
`opportunities.location`, and a rejection row created — which is *permanent
suppression state*, not a display artefact. It was reverted with hand-written
SQL. `opportunities.updated_at` had already been bumped by the trigger and
could not be restored.

Nothing was lost, and the mechanism is the point: there was no safer path
available. This is the same shape as §4's "backups cover migrations, not the
data that actually accrues" — the protected operation is DDL, and the risky one
is everything else.

### Rebuilding a dev database from Granola — open, and the interesting option

Tempting, because the notes come from Granola and re-sync is idempotent. The
catch is that Granola supplies the raw text and none of the *meaning*:

| | source | arrives from a re-sync? |
|---|---|---|
| `notes` title / summary / transcript | Granola | ✅ |
| **which opportunity a note is attached to** | a human clicking attach | ❌ |
| `opportunities`, `companies`, `contacts` | UI-owned (PRD §2.3) | ❌ |
| `status`, `status_changes` | human pipeline decisions | ❌ |
| `external_folder_id` mappings | learned from past attaches | ❌ |

So a **straight** re-sync yields N *unattached* notes, and an unattached note is
exactly the case that proposes nothing (`ProposalSkipReason.NO_TARGET`) — a
database that cannot exercise the feature being developed.

**But the structure does not have to be hand-built, and that is the open
question.** This project already proposes all of it:

- `app/foldername.py` reads `{company} [- {role}] - {POC}` off a folder name,
  **correct on 31 of the 34 real folders** (the other 3 are single-segment, where
  "no POC" is the right answer)
- `services/notes._prefill_from` turns that into a create-an-opportunity proposal
- `attach_note` already creates the opportunity, company and contact in one call

Chained — sync N notes, parse each folder name, create and attach — that is a
populated dev database with no hand-triage, reusing machinery Phase A shipped.
The proposals exist to be corrected by a human, and in a **dev** database being
wrong on 3 of 34 costs nothing, which is the whole reason this is worth trying
here and not in the live one.

What it still would not reproduce is `status` / `status_changes` and
`excitement` — genuine human decisions with no upstream. Irrelevant to extraction
(which reads title, summary and transcript, and writes none of those columns),
but it means a Granola-built dev database is not a substitute for the live one
when the thing under test is the pipeline itself.

**Unresolved, and worth measuring before committing to it:** what fraction of
auto-attached notes land on a sensible opportunity, and whether the absent status
history bites anything beyond the funnel. Roughly 30–40 lines if it works.

### If built, the simpler shape is a clone with a LIMIT

```
dbsafety.dump(prod) → restore into job_copilot_dev
                    → DELETE opportunities WHERE id NOT IN (N most recent)
                    → cascades remove the rest
```

Small, deterministic, no network call, and it keeps the real attachments and
status history rather than synthesising them. Half the code of the Granola route
and none of the open questions — but it is a *copy* of real data, where the
Granola route derives a fresh one, which is the better property if it works.

The two are not exclusive: the clone is the fast path to a usable dev database
now, and the Granola rebuild is the better long-term shape. Try the clone first;
reach for the rebuild when a *fresh* dev database, rather than a smaller copy of
the live one, is what is actually wanted.

`job_copilot_test` stays ephemeral and CI-owned either way — it must never depend
on a live Granola call or on the live database existing.

### A small dataset is right for screens and wrong for prompts

Normal advice — develop against a small fixture — is **partly wrong here**. For
an extraction feature the corpus *is* the problem being solved. Every figure this
phase turns on (yield by note stage, cost per note, accept rate by model, whether
the evidence check is too strict) only exists against real transcripts; the
near-miss suppression gap recorded in `005_phase_b_plan.md` surfaced from one real
transcript's phrasing and could not have come from a fixture.

So: a small dev database for building screens and wiring, yes. Prompt work and
anything intended to be *measured*, no. The failure mode is silent — a prompt
tuned against five notes looks excellent and is tuned to nothing.

### Naming, and the ordering that makes it safe

If this is built, the names should say `dev` and `prod` rather than leaving the
live database answering to "dev". That means widening `dbsafety`'s predicate
from *"disposable iff `_test`"* to a two-sided rule — the exact change that file
warns about, since `_dev` was removed from it once already.

Safe only in this order:

1. rename the live database `job_copilot` → `job_copilot_prod`
2. **then** widen the predicate to `_test | _dev`, and add an explicit `_prod` guard
3. **then** create `job_copilot_dev`

Reversed, there is a window in which the live data answers to a name the code
has just begun treating as scratch. That, plus the docker volume rename,
`settings.postgres_container`, backup filenames and every stored connection
string, is why this is its own commit with its own backup — never a step inside
another one.

### Not the fix for the three-terminal problem

Running Postgres, uvicorn and Vite as one `docker compose` is a separate idea
and a worse one on macOS: bind-mounted `node_modules` and Vite HMR through
Docker Desktop's filesystem layer trade a fast inner loop for a slow one plus a
new class of "the change did not appear". There is currently no Makefile and no
shell script in this repo; the actual fix is ~10 lines that bring up the
containers and run both dev servers natively with trap cleanup.

A `docker-compose.prod.yml` serving a static build is a **deploy** story, and
there is no deploy target.

### Deferred, and what would change that

Nothing is currently unsafe: commit 3 already requires a manual
`dbsafety.dump()`, and `prompt_version` on every proposal row makes a bad batch
a targeted `DELETE ... AND status = 'pending'` rather than a restore. Backup
before, restore after is adequate at this size.

Revisit when any of these fires:

1. **A deploy target appears** (home server, Tailscale) — the prod compose and
   static build earn themselves that day, and not before.
2. **A second person works on the code.**
3. **An exploratory run damages live data in a way a restore does not cleanly
   undo** — the `updated_at` bump above is the harmless version of this.
4. **Hand-reverting after a run becomes routine** rather than occasional. That
   is the signal that the cost has crossed the build cost.
