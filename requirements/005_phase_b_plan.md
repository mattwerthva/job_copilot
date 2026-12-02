# Phase B — extract and approve

**Purpose:** a self-contained build plan for the first real AI feature. Phase A
closed the data gaps; this fills the columns that are still empty, using an LLM
to read what has already been said and propose values a human accepts.

**Strategy lives in [`strategy.md`](./strategy.md)** — §4 (why no queue
yet), §4c (extract, don't parse templates), §5 (the phase order), §6 (build the
mechanism before the abstraction). This file is the *how*. Decision history is
[`PRD.md`](./PRD.md) §12; Phase A's build plan is
[`004_phase_a_plan.md`](./004_phase_a_plan.md); the version history is
[`CHANGELOG.md`](../CHANGELOG.md).

**Ships as `v0.4.0`.**

Written 2026-08-23, from a live measurement of the database and a check of
current model facts.

---

## 0. State this plan assumes

**A snapshot, measured 2026-08-23.** Left as written: these figures are the
argument the plan was made on, and rewriting them in place destroys the record
of what was assumed. Where it stands now is under the table.

| | |
|---|---|
| opportunities | 43 pipeline + 1 reference |
| companies | 35 (2 with a url, **0 with a blurb**) |
| notes | 81 with a summary, 80 with a transcript |
| summaries | 176K chars (~44K tokens) |
| transcripts | 1.09M chars (~273K tokens) |
| biggest single note | ~21K tokens |
| average note | ~3.9K tokens |
| migrations | at `0006` |
| tests | 219 passing |

### Re-measured 2026-09-02, with Commits 1 and 2 shipped

Two measurements the same day, either side of a Granola sync — the second is
the one Commit 3 actually ran against. Both are kept because the gap between
them is the argument for re-measuring rather than trusting a figure: six notes
and two opportunities arrived in the time it took to plan one commit.

| | 2026-08-23 | 09-02 pre-sync | **09-02 post-sync** |
|---|---|---|---|
| opportunities | 43 pipeline + 1 reference | 49 pipeline + 1 reference | **51 pipeline** |
| companies | 35 (2 url, 0 blurb) | 40 (3 url, 0 blurb) | **42** (**still 0 blurb**) |
| notes | 81 summary / 80 transcript | 87 / 86 | **93** (0 with no text) |
| unattached notes | — | 7 | **7** |
| summary + transcript | 1.27M chars | — | **1.43M chars** |
| biggest single note | ~21K tokens | 85K chars | **85K chars** (~27K tokens) |
| average note | ~3.9K tokens | 14.9K chars | **15.4K chars** (~4.8K tokens) |
| migrations | at `0006` | at `0007` | at **`0007`** |
| tests | 219 passing | 262 passing | **278 passing** |

**The target columns, out of 51 pipeline rows** — the case for this feature,
and it has got *stronger*, not weaker:

| column | 2026-08-23 (of 43) | **now (of 51)** |
|---|---|---|
| `job_title` | 17 | 22 |
| `source` | 15 | 18 |
| `work_mode` | 13 | 16 |
| `salary` | 9 | 10 |
| `jd_text` | 5 | 6 |
| `location` | **3** | **still 3** |
| `companies.blurb` | **0** | **still 0** |

Eight more roles arrived and not one of these columns moved much. Manual entry
is not closing them, which is the premise the whole phase rests on.

**Read this table by value, not by emptiness.** `location` is the emptiest and
matters least: the search is for fully remote roles, so **`work_mode` is the
column that actually gates a decision** and `location` is at best a check that
a "remote" role is not hybrid in disguise. The two worth judging this feature
on are `work_mode` and **`companies.blurb` (0 of 42)** — the blurb because it is
the only target where every proposal is a genuine fill rather than a contest
with a value a human already typed.

**Commit 3 measured a real limit on the premise, and it is worth carrying:**
a column being empty is not the same claim as *the answers are in the
transcripts*. See its measured section below.

**Also worth carrying into Commit 3:** 7 of 93 notes are still **unattached**
(`opportunity_id IS NULL`). Those have no target row, so the bulk pass will
report them as `NO_TARGET` skips rather than failures — expect the count and do
not read it as a broken prompt.

**How empty the target columns are, out of 43 pipeline rows:**

| column | populated |
|---|---|
| `job_title` | 17 |
| `source` | 15 |
| `work_mode` | 13 |
| `salary` | 9 |
| `jd_text` | 5 |
| `location` | **3** |
| `companies.blurb` | **0** |

That table is the case for this feature. The pipeline holds 81 conversations
about these roles, and the database knows the location of three of them.

**Re-measure before starting** — the corpus moves, and this table is the
argument. The query, so the numbers are comparable rather than re-derived:

```bash
docker exec -i job_copilot_pg psql -U dev -d job_copilot <<'SQL'
\pset border 2
SELECT 'job_title' AS column_name, count(*) FILTER (WHERE job_title <> '' ) AS populated FROM opportunities WHERE kind='pipeline'
UNION ALL SELECT 'source',    count(*) FILTER (WHERE source IS NOT NULL)    FROM opportunities WHERE kind='pipeline'
UNION ALL SELECT 'work_mode', count(*) FILTER (WHERE work_mode IS NOT NULL) FROM opportunities WHERE kind='pipeline'
UNION ALL SELECT 'salary',    count(*) FILTER (WHERE salary <> '')          FROM opportunities WHERE kind='pipeline'
UNION ALL SELECT 'jd_text',   count(*) FILTER (WHERE jd_text <> '')         FROM opportunities WHERE kind='pipeline'
UNION ALL SELECT 'location',  count(*) FILTER (WHERE location <> '')        FROM opportunities WHERE kind='pipeline'
UNION ALL SELECT 'company blurb', count(*) FILTER (WHERE blurb IS NOT NULL) FROM companies
ORDER BY populated DESC;
SQL
```

### Prerequisites this phase does not have yet

- **`ANTHROPIC_API_KEY` is not set.** It is in neither `backend/.env` nor
  `backend/.env.example` — this phase is the first thing in the project that
  needs one. Commit 1 adds it to `.env.example` (the example only; the real key
  is gitignored and never committed).
- **`anthropic` is not a dependency.** Also Commit 1 — see §1.

**Working agreement:** unchanged from Phase A — commit locally after each step,
never push, draft the message to a file and wait for approval. Drafts go to
`_commit_msgs/` at the workspace root, not the session scratchpad.

---

## 1. What changed while this was being planned

### The roadmap was re-sequenced, and Phase B got smaller

Retrieval and chat moved **up**, into Phase C (`strategy.md` §5). Two
consequences for this file:

- The **per-opportunity prep brief** is no longer a Phase B commit. It moved to
  Phase C, where it serves as the *stuffing baseline* that retrieval is measured
  against. Building it here would have meant building it twice.
- Phase B is now exactly one concept: **structured output**. Extraction,
  proposals, a human gate, and a retroactive pass. Nothing else.

That is a narrowing, not a loss — the phase gets easier to finish and easier to
say what was learned from.

### The MVP's no-LLM-dependency rule ends here

`backend/pyproject.toml` carries a standing note: *"no AI/LLM dependencies in
MVP; anthropic/voyageai arrive in the AI-merge phase."* This is that phase.
Commit 1 adds `anthropic` and rewrites that note to say what is now true.
`voyageai` stays out — that is the embedding dependency, and embedding is
Phase C.

### One measured fact that outlived its conclusion

Every transcript in this database (~273K tokens) now fits inside a single 1M
context window, as do all 81 summaries (~44K) many times over. That retired
§3's trigger 2 outright — it had been written against a 200K window.

It did **not** retire the case for retrieval: triggers 1 and 3 still stand, and
Phase C's chat feature fires both. The fact is recorded here because it is the
reason Phase C can build a stuffing baseline *at all* — on a 200K window there
would have been nothing to compare against.

---

## 2. What extraction actually is

One idea, and it is worth stating precisely before any code exists.

A **structured output** call is an ordinary model request with a JSON Schema
attached. The model is constrained to return a value matching that schema, so
the response is a validated object rather than prose that has to be parsed. In
the Python SDK that is `client.messages.parse(...)` with a Pydantic model, and
the result arrives as an instance of that model.

This matters for the learning arc, not just for convenience:

> **structured output → tool use → agents**, in that order.

Tool use is the same mechanism — a schema, a constrained response — with the
model choosing *when* to invoke it. An agent is a loop that hands the model
control of what to do next. Phase B builds on the mechanism without giving the
model the loop, which is the honest order to learn them in.

**Deliberately not LangGraph.** Orchestration is worth learning, and it is worth
learning *after* there is something to orchestrate. One well-built
extract-and-approve loop teaches the primitives any framework later abstracts;
the framework pass belongs where it can be compared against the raw version
(`ai_learning/CLAUDE.md` — build raw first, then re-implement).

---

## 3. The loop

```
a synced note  →  extract candidate field values  (LLM, structured output)
               →  store as PROPOSALS, never as writes
               →  show a per-field before/after diff in the UI
               →  human accepts or rejects each field
               →  accepted values write through the service layer
```

Every arrow is a place something can go wrong, and the third one is why this
shape was chosen: **the model proposes, the service layer writes, the human
decides.** That is the same shape as Granola attach/dismiss and the same shape
as Phase A's folder proposals. Three features, one interaction pattern — which
is the point. The next AI write reuses it rather than inventing a fourth.

---

## Commit 1 — the extraction seam  ✅ shipped 2026-08-26

### The decision
A `services/extract.py` that takes one note and returns a validated Pydantic
object. No writes, no UI, no loop. A pure function of (note, prompt) → proposal
set, so it can be tested against fixtures without a network call.

### What it extracts
Only fields that are **facts stated in the conversation**, and only fields the
app already has a home for:

| target | why it is safe to extract |
|---|---|
| `opportunities.job_title` | ~~said out loud in almost every screen~~ — **wrong, measured 2026-08-26.** Across five real notes it was stated as the role's own title exactly once. What transcripts *do* contain is other people's titles: the interview panel's ("staff engineer", "principal engineer"), other employees', and team composition ("8 developers, 1 team lead"). Still worth extracting — but expect low yield from meetings, and expect the existing 20-of-46 population to have come from JD text and manual entry, not conversations |
| `opportunities.location` | said out loud; 3 of 43 populated |
| `opportunities.work_mode` | closed set — the enum constrains it |
| `opportunities.salary` | free text on purpose; a range is a legitimate value |
| `opportunities.source` | closed set |
| `companies.blurb` | "what does this company do" — 0 of 35 populated |

**Not extracted:** `status` (a pipeline decision, not a fact — the human owns
it), `excitement` (a feeling, and it is his), `kind`, `company_id` (Phase A
already learned that from folders), anything on `contacts`.

### Every proposal carries its evidence, and that replaces a confidence score

`strategy.md` lists "confidence/uncertainty representation" as an open
sub-decision. **The answer is a quote, not a number.**

Each extracted field must come back with an `evidence` string: the span of the
transcript the value was read from. A field with no evidence is not proposed.

This beats a self-reported confidence score for one concrete reason: **a quote
is checkable and a number is not.** Code can assert the quote actually appears
in the source text and drop the proposal when it does not, which catches the
failure mode that matters — a plausible value the model produced from its own
priors rather than from the conversation. A `0.9` cannot be checked by anything.

It is also better UI. "Remote (US) — *'…so this one's fully remote, US only'*"
is a decision a human can make in a second. "Remote (US), confidence 0.87" asks
them to audit a number whose scale nobody knows.

### Work
- `anthropic` dependency; `ANTHROPIC_API_KEY` in `backend/.env`, never committed
- `app/config.py` gains the key and the model id (settings, not literals)
- `app/models.py`: `ExtractedField` (`field`, `value`, `evidence`),
  `NoteExtraction` (the schema the model is constrained to)
- `services/extract.py`: `extract_from_note(note) -> NoteExtraction`
- the request sets `effort` explicitly rather than taking the default — see
  the cost section below, where it is the main lever
- evidence verification: drop any field whose quote is not in the source
- tests: fixture-driven, **no network** — same rule the Granola tests follow

### Model choice, and the cost of the whole thing

The full working — every assumption named, and a list of what to challenge — is
[`006_phase_b_model_cost.md`](./006_phase_b_model_cost.md). The summary:

Default to the current flagship (`claude-opus-5`). Cost of a full pass over all
81 notes:

```
input   ~400K tokens  ($5 / 1M)   = $2.00   -- 317K corpus + ~1K prompt/schema × 81 calls
output   ~50K tokens  ($25 / 1M)  = $1.25   -- with thinking held down; see below
                                  ≈ $3.25 for the entire corpus
                                  ≈ $1.63 via the Batch API
```

Two things that estimate gets wrong if you skip them:

**Input is per-call, not per-corpus.** 317K is the transcript and summary text.
Each of the 81 calls also carries the instructions and the output schema — about
1K tokens apiece, so ~80K on top. Per-call overhead is invisible in a corpus
measurement, and it is a fifth of the input bill.

**Thinking is on by default on `claude-opus-5`, and thinking bills as output.**
Omitting the `thinking` parameter does not mean "no thinking" on this model — it
runs adaptive. (That changed from Opus 4.8, where omitting it meant off, so the
habit is worth un-learning.) At the default `high` effort an unconstrained pass
can produce several times the 50K of output above, which is $4–6 rather than
$1.25. Set effort explicitly:

```python
thinking={"type": "adaptive"},
output_config={"effort": "low"},    # low | medium | high | xhigh | max
```

Reading a transcript and quoting the salary back is not a reasoning-heavy task;
`low` or `medium` is the whole saving, and it is a bigger lever than the model
choice. Do **not** reach for `thinking={"type": "disabled"}` instead — Opus 5
permits it below `xhigh` effort, but disabled thinking on this model can leak
`<thinking>` tags into the response. Low effort with thinking on is the same
saving without the failure mode.

**Use the Batch API for full-corpus passes.** 81 notes with nobody waiting is
the definition of a batch workload; it is 50% off and costs nothing in quality.
That saves more than dropping two model tiers would.

### Why the default is quality, in lifetime terms

A cheaper tier (`claude-haiku-4-5`, $1/$5) does the same pass for about $0.65,
or $0.33 batched. But the prompt will be re-run over the whole corpus maybe
10–20 times while it is tuned, which puts the *entire life of the feature* at
roughly $33 on Opus 5 against $7 on Haiku. A $26 spread is not a decision.

What is scarce here is review attention. Every wrong proposal costs a rejection,
and a human who stops reading is the exact failure mode §Commit 2 is built to
avoid. A cheaper model does not save money in any sense that matters at this
size; it spends a scarcer budget.

So drop a tier on evidence, not on principle — and the evidence is already
queryable, because `field_proposals` stamps `model` on every row. Run a sample
of notes through each model and compare accept rate grouped by model. That costs
about fifty cents and settles the question that guessing cannot.

Include `claude-sonnet-5` ($3/$15 — $1.95 a pass, $0.98 batched) in that
comparison rather than assuming the answer is one of the two extremes.

One constraint to keep in view before standardising on Haiku: its context window
is 200K, against 1M on Opus 5 and Sonnet 5. Irrelevant per note — the largest is
~21K — but the corpus as a whole is ~400K, so any later feature that wants all of
it in one context rules Haiku out.

`client.messages.count_tokens` gives real numbers per note. Estimating tokens
with `tiktoken` would be wrong — that is a different tokenizer for a different
vendor's models.

---

## Commit 2 — proposals, and the approve loop  ✅ shipped 2026-08-31

### The decision
Migration `0007`: a `field_proposals` table. Extraction writes rows here.
Nothing else writes them, and accepting one goes through the existing service
layer rather than touching columns directly.

```
field_proposals
  id, note_id, opportunity_id, target        -- 'opportunity' | 'company'
  field, current_value, proposed_value, evidence
  status                                      -- pending | accepted | rejected
  model, prompt_version, created_at, decided_at
```

`model` and `prompt_version` are not bookkeeping — they are what makes a bad
prompt revision auditable after the fact ("every wrong salary came from v2").

### Per-field approval, not per-note
Some values in one extraction will be right and some wrong; that is the normal
case, not the exception. Whole-note approval forces the human to reject four
correct fields to avoid one bad one, and they will stop reading.

### Re-extraction: the `force_refresh` problem in a new costume
`strategy.md` flags this and it is the subtlest decision here. Rules:

1. **Never re-propose a rejected value.** A rejected `(note, field, value)` is a
   decision. Re-offering it every run trains the human to stop reading, which is
   the failure mode that kills a human-in-the-loop feature.
2. **Never overwrite a human-entered value silently.** If the column is
   populated, the proposal shows as a *change* and needs an explicit accept.
3. **Re-extract when the prompt changes, not when the note changes.** Notes are
   effectively immutable once synced; prompts are what will iterate. `notes`
   gains `extracted_at` + `extraction_version`, so "what still needs
   processing?" is a query rather than a guess (§4's processing-state column).

That third one is the same lesson as Granola's `force_refresh`: the gate cannot
see *our own* pipeline changing, so version the pipeline and compare.

### Two keys, because they do two different jobs

The rules above use "the same value" twice and they do not mean the same scope.
Kept apart in the schema so neither drifts into the other:

| | key | why |
|---|---|---|
| **uniqueness** | `(note_id, field) WHERE status='pending'` | one note states a field once; two competing pending rows make per-field approval incoherent — accepting both means one silently overwrites the other |
| **suppression** | `(note_id, field, value_key) WHERE status='rejected'` | rule 1, as written above |

Uniqueness is per-NOTE and not per-opportunity **on purpose.** Collapsing
pending proposals across the notes of one opportunity is *supersession*, and
supersession is exactly what `strategy.md` §7 parks for Phase C — it needs the
assemble-an-opportunity's-full-history machinery the prep brief needs. Per-note
data with per-opportunity uniqueness would be half-building the parked feature
and calling it an index.

`value_key` is the normalised proposed value (`extract.normalise` — whitespace
collapsed, case folded). Keyed on the raw string instead, "Remote" after a
rejected "remote" sails straight through, and rule 1's failure mode arrives
through a capitalisation.

### The third suppression rule, which rule 2 implies

If the proposed value **already equals** what the column holds, there is no
change, so there is nothing to decide. Skip it, counted as `MATCHES_CURRENT`.

This is why an **accepted** value needs no memory of its own: accepting wrote
the column, and the column is the memory. It also catches a value typed in by
hand that never saw a proposal — a better rule than "suppress accepted values"
for exactly that reason.

### Clearing a bad batch must carry a status predicate

Commit 3's `DELETE ... WHERE prompt_version = N` deletes the rejected rows too,
and every refused value comes straight back on the next pass. Always:

```sql
DELETE FROM field_proposals WHERE prompt_version = N AND status = 'pending';
```

Decided rows are the human's, not the model's batch.

### Work
- migration `0007`: `field_proposals`, plus `notes.extracted_at` /
  `notes.extraction_version`
- `services/proposals.py`: create, list pending, accept (→ service layer write),
  reject
- routes: `GET /api/opportunities/{id}/proposals`,
  `POST /api/proposals/{id}/accept|reject`, and
  `POST /api/notes/{id}/extract` — **added to this commit**, because without a
  trigger nothing in Commit 2 can create a proposal from the UI and the only way
  to verify it is hand-inserted rows. Commit 3's bulk pass then loops the thing
  that already exists rather than being a second code path. It is *not* the
  per-opportunity extraction parked in `strategy.md` §7 — same per-note call
  Commit 1 built, only human-invoked
- UI: a review panel on the opportunity detail page — field, current → proposed,
  the evidence quote, accept / reject; full width under the header, and rendering
  nothing at all when there is nothing pending
- mirrors: `models.py` ↔ `api.ts` in the same commit
- tests: accepting writes through the service layer; rejecting is remembered;
  a populated column produces a change proposal, not a silent write

### Measured on the first live run, 2026-08-31

One real note (10.3K chars, an early-stage screen) at `claude-opus-5` /
`effort: medium`: 5,756 input + 573 output tokens, **all six fields proposed,
none dropped**, every one a fill against an empty column. Consistent with
`006_phase_b_model_cost.md` §8's calibration and with the stage-tracks-yield
finding — this was an early note.

Rejecting one field and re-extracting the same note confirmed rule 1
(`already_rejected`) and the replace-the-pending-row behaviour (4 replaced).

**It also surfaced the one gap in `MATCHES_CURRENT`, and it is worth writing
down rather than fixing by guessing.** A `location` was accepted; the same note
re-extracted proposed the same place with a qualifier appended — the shape is
`"<region> area"` → `"<region> area preferred"`. Not an exact match, so it is
not suppressed, and a settled field is back in the review queue as a *change*
proposal.

Leaving it alone, deliberately:

- it only fires on **re-extraction of the same note**, which in normal operation
  happens only on a prompt-version bump — not on every sync
- the near-miss is *visible*: the panel shows it as "replaces" with the current
  value struck through, so the human judges it in a second rather than being
  misled
- the obvious fix — a containment or fuzzy comparison — would also suppress
  `"Austin"` → `"Austin, TX"`, which is a real improvement you want to see. The
  cure is worse

**Commit 3 is where this gets decided on evidence:** the bulk pass will show how
often near-miss variants of an accepted value recur. It cannot fire on a FIRST
pass over never-extracted notes, and the 2026-09-02 rehearsal confirmed that —
it becomes measurable on a re-run after a prompt bump. If it is
common, the answer is probably to key the memory on the *target* rather than the
note (so a decision about the role covers every conversation about it) — not to
loosen the comparison.

---

## Commit 3 — the retroactive pass  ✅ shipped 2026-09-02

### Why this is a commit and not a script
The feature pays off the day it ships, not on the next sync: 93 conversations
are already sitting in the database and the columns above are 0–43% populated.
A one-shot run over the existing corpus is the whole point.

### Work
- `python -m app.extract_all` — idempotent, resumable, skips notes already at
  the current `extraction_version`
- Batch API for the bulk pass (50% cheaper, and this is not latency-sensitive)
- prints a summary: notes processed, proposals created, fields skipped and
  dropped — **each naming its field**, see the measured section
- **back up first.** `alembic/env.py` dumps before migrations, but this run
  creates hundreds of rows with no DDL. `strategy.md` §4 already wants a
  data-growth backup trigger; this is the commit that needs it.

### The Batch API is a different surface, and one step is not shared

The suggested prompt for this commit said `extract_note(note_id)` was "the unit
this commit loops — Commit 2 built it so the bulk pass would not be a second
code path." **Half of that is not true, and the half that is matters.**

`extract_note` is call + verify + persist welded together. The Batch API
replaces the *call* — no `messages.parse` helper, no open connection, results
arriving minutes later in any order — so looping it is impossible. Something
has to fork. The question was only how much, and the answer is one step:

```
extract.build_request          compose the prompt          shared
   submit_extraction_batch  ⟷  parse_note_extraction       THE FORK
extract.result_from_parsed     evidence + enum checks      shared
proposals.record_extraction    proposals + the stamp       shared
```

Commit 1's `extract_from_note` was split to make that seam exist; it kept its
signature and every existing test. "One code path" was shorthand for the real
property, which is now enforced by construction rather than by two
implementations agreeing: a proposal from the overnight run and one from the
button run through the same evidence check and the same three suppression
rules, because they are the same functions.

One consequence worth stating: the schema is derived twice. The sync path lets
the SDK build it from `output_format=NoteExtraction`; the batch path calls
`anthropic.transform_schema(NoteExtraction)` — the same function the SDK calls
internally. Both derive from the model class, so there is no hand-written copy
to drift, and a test asserts the batch request carries it.

### Resumability, and what a half-completed batch costs

`notes.extracted_at` / `extraction_version` (migration `0007`) make "what still
needs processing?" a query:

```sql
SELECT * FROM notes
WHERE extraction_version IS NULL OR extraction_version < :current
ORDER BY opportunity_id NULLS LAST, occurred_at ASC NULLS LAST, id ASC
```

`IS NULL OR <`, deliberately not `<>`: rolling a bad prompt version *back*
must not re-run the corpus. The ORDER BY is the **review** order, not the run
order — results arrive unordered regardless.

The stamp is written per note, **last**, after that note's proposals commit. So
the query above is always exactly the remaining work, with no progress file
that could disagree with the database. Errored, expired and unreadable results
leave their notes unstamped and the next run picks up precisely those.

**The failure that needed designing for is none of those.** It is the process
dying after submission but before the results are read — the batch is already
paid for, and a database-only notion of "remaining work" would re-run and pay
twice. The batch id is the durable handle (results live 29 days), so it is
printed loudly on submission and `--batch-id` skips straight to collection.

### Expect to throw the first run away
The first prompt will be wrong in ways that are only visible in bulk output.
Reviewing 200 proposals is how the prompt gets fixed. `prompt_version` on every
row is what makes deleting a bad batch a `DELETE ... WHERE prompt_version = 1
AND status = 'pending'` rather than an archaeology project.

### Read the yield by note STAGE, or this review will go wrong

**A note late in the process is supposed to produce almost nothing.** An
opportunity's facts arrive in layers — a lead has a company and not much else, a
recruiter screen is where the title, comp, location and work mode get stated, and
a technical interview digs into stack and requirements while restating none of
the above, because it was all settled two conversations earlier.

Measured on five real notes, 2026-08-26:

| note | stage | fields |
|---|---|---|
| 1.3K chars | early / thin | **0** |
| 5.3K chars | recruiter screen | 2 |
| 14K chars | recruiter screen | **6** |
| 30K chars | company screening | 3 |
| **85K chars** | **technical interview** | **1** |

Yield tracks the stage, not the size: the largest note in the entire corpus
produced one field, and a note a sixth its length produced six.

**This is the trap.** Low yield on a late-stage note looks exactly like a broken
prompt, and it is not — it is the model correctly declining to invent what the
conversation does not say. That misreading was made twice inside one hour while
measuring this, once on `job_title` and once on the 85K note. Reviewing bulk
output without the stage in view means "fixing" a prompt that is working, and it
spends the reviewer attention Commit 2 is built to protect.

Until a stage field exists (`strategy.md` §7), sort the bulk review by
`occurred_at` within each opportunity and read it as a progression. The earliest
notes should carry the field values; the latest should mostly be quiet.

### Measured on the rehearsal run, 2026-09-02

**16 notes — two whole opportunity arcs plus three unattached** — at
`claude-opus-5` / `effort: medium`, batched. Whole arcs rather than a spread of
unrelated notes, because the arc is the review unit: it is the only selection
that exercises the stage progression, puts competing proposals from different
notes of one opportunity in front of the reviewer, and covers both an
all-columns-empty opportunity (every proposal a fill) and an
already-populated one (`MATCHES_CURRENT` and change proposals).

| | |
|---|---|
| wall clock | **13 minutes** (24h window; the guarantee is not the expectation) |
| requests | 16 submitted, **16 succeeded**, 0 errored, 0 expired |
| cost | **$0.29** actual against $0.35 estimated |
| proposals created | **15** — `job_title` 6, `company_blurb` 5, `salary` 2, `source` 2 |
| dropped | **0** |
| skipped | **2**, both `MATCHES_CURRENT` on `work_mode` |
| output tokens | **182/note** against §8's 401/note |

Four findings, three of which contradict something this plan predicted.

**1. `NO_TARGET` never fired, and §0 said it would.** All three unattached notes
returned *no fields at all*, so there was nothing to suppress. The prediction
assumed an unattached note yields values that then hit a missing target row; on
this sample they simply said nothing extractable. The `NO_TARGET` path is
therefore still unexercised against real data.

**2. The columns that matter behaved well; the emptiest one did not, and does
not matter.** `work_mode` — the column that actually gates this search, because
the target is fully remote roles — was proposed twice and correctly suppressed
both times as `MATCHES_CURRENT` against values already on the row. That is the
whole mechanism working. `company_blurb`, the other column worth judging on
(0 of 42), produced 5 of the 15 proposals.

`location` was never proposed at all, and **the model was right not to**: the
populated opportunity's stored location appears in **none of its eight notes**
(it was typed in from somewhere other than a conversation), and none of the 16
rehearsal notes contain `based in`, `located in`, `office in` or `headquarter`.
Corpus-wide 18 of 93 notes do carry that language, none of them in this sample.

**Do not chase this.** `location` is the lowest-value target in the set — see
§0 — so the honest conclusion is that this corpus states work mode
conversationally and states location somewhere else, and that costs nothing.
The general lesson is worth keeping though, because it applies to every column:
*a column being empty and its answer being in a transcript are different
claims*, and §0's table only establishes the first.

**3. `dropped = 0` means the evidence check earned nothing here.** It is proven
by fixture to catch fabrication, and on 16 real notes it caught none, which is
consistent with the model declining rather than inventing. Worth watching
across the full run: sustained zero either means the model is scrupulous or
means the check is too lenient to fire, and only volume distinguishes them.

**4. The stage-not-size finding held, harder than before.** The 85K-char
technical interview produced **1** field; a 1.5K-char note produced **3**.
Notes that returned nothing spent ~10 output tokens (an immediate empty
answer), except one 2.2K note that spent 252 tokens and still declined — the
model doing the work and concluding the conversation says nothing.

**The run also exposed a defect in its own summary**, which is why the per-note
line now names the field behind every skip and drop. `skip:matches_current×1`
cannot distinguish "the model correctly re-proposed the `work_mode` already on
the row" from "the model never found `work_mode` at all" — opposite diagnoses,
identical output. Nothing persists a skip (a suppressed value is deliberately
not a row), so the information was gone; recovering it meant re-downloading the
batch results. `note_line` now emits `skip:matches_current(work_mode)`, with a
test.

**One handling rule the bulk output makes urgent.** Proposals and raw results
contain real company names and real role titles — that is what they are *for*.
The reviewing workflow tempts you to paste a summary into a decision doc, and
this repo is shared. Keep bulk output in the terminal or the sibling learning
folder; every figure in this section is deliberately nameless.

### Still open after the rehearsal

- **The full pass over the remaining 77 notes has not been run.** One command,
  ~$1.45 batched. It is worth running for `company_blurb` and `work_mode`
  coverage, not to settle anything about `location`.
- **The near-miss `MATCHES_CURRENT` gap** (Commit 2's measured section) cannot
  fire on a first pass over never-extracted notes and did not. It becomes
  measurable on a re-run after a prompt bump.
- **Competing proposals for one field are now real, not hypothetical.** One
  opportunity in the rehearsal produced five `job_title` proposals, three
  `company_blurb` and two `salary`, each from a different conversation.
  Uniqueness is per-NOTE by design, so they coexist and accepting two is a
  silent last-write-wins. This is the supersession case `strategy.md` §7
  parks for Phase C, and the rehearsal has now produced it on real data.
- **One of those blurb sets described two different organisations** — a staffing
  firm and the end client it placed the role at. Every quote was accurate; the
  data model simply does not separate "who is hiring" from "who placed it".
  Accepting the wrong one writes an agency's description onto the employer
  record shared by every role there. It is the clearest argument yet for why
  this feature proposes rather than writes, and it shapes the blurb-merge idea
  in [`TODO_features.md`](./TODO_features.md).

---

## Not in this phase

**The assembled brief** (JD + transcripts + summaries + status history → one
streamed call) is now Phase C item 4. It is a one-shot context-assembly call with
no new mechanism in it, and Phase C needs it as the control group for retrieval.
Building it here would mean building it twice and measuring it against nothing.

**Anything retrieval-shaped.** No embeddings, no chunking, no `pgvector` — that
is Phase C, and mixing it in would make it impossible to say which phase taught
what.

---

## Already decided — do not re-litigate

- **Extraction, not template parsing** — Granola rewrites what you type
  (`strategy.md` §4c)
- **Propose, never auto-write** — the third such feature; same shape as
  attach/dismiss and Phase A's folder proposals
- **No queue or worker** — §4. Idempotent reprocessing and a processing-state
  column are the useful parts, and both are in Commit 2
- **Retrieval is Phase C, not deferred indefinitely** — §3's triggers 1 and 3
  fire the moment chat exists, and §5 sequences the baseline before the retrieval
- **The framework pass is Phase D** — same feature, one level of abstraction up
  (`strategy.md` §6). Structured output → tool use → agents, in that order
- **`voyageai` stays out** — that is the embedding dependency; embedding is
  Phase C

---

## Verification (every commit)

```bash
cd backend && uv run pytest -q && uv run ruff check && uv run ruff format --check app tests
cd ../frontend && npm run build
```

Tests must never hit the Anthropic API. Extraction is exercised against stored
response fixtures, the same rule `services/granola.py` and `services/jd.py`
already follow — a suite that needs a network and a paid API key is a suite that
gets skipped.

Manual backup before the retroactive pass:

```bash
cd backend && uv run python -c "from app import dbsafety; print(dbsafety.dump('postgresql://dev:devpass@localhost:5435/job_copilot', label='manual'))"
```

---

## Suggested prompt for the new session

**Phase B is closed and tagged `v0.4.0`.** The next session PLANS Phase C — it
writes `requirements/007_phase_c_plan.md` and does not build. Same shape as this
file: what to build, in what order, what was rejected and why.

```
Plan Phase C for job_copilot and write requirements/007_phase_c_plan.md. Do not
build anything this session — the deliverable is the plan.

WHERE THINGS STAND
Phase B shipped and is tagged v0.4.0: an LLM reads a note, proposes field
values with a verbatim evidence quote, a human accepts or rejects one field
at a time, and accepted values write through the service layer. The whole
corpus has been through it — 93 notes for $1.98, 193 proposals accepted,
0 pending. companies.blurb went 0 of 42 -> 31 of 44; work_mode 16 -> 41.
So the structured columns are populated for the first time, which matters
because Phase C's features read them.

READ FIRST
- requirements/strategy.md §3 (when RAG becomes the right tool — note
  trigger 2 is already retired), §5 (the phase sequence), §6 (build the
  mechanism before the abstraction), §7 (open decisions, incl. parked
  supersession)
- requirements/005_phase_b_plan.md — especially Commit 3's measured sections.
  The useful part is not the extraction detail, it is how a phase plan is
  written here: decisions with their rejected alternatives, and figures
  that were measured rather than assumed.
- requirements/TODO_features.md — several entries carry caveats aimed at
  Phase C. Read the ones on source authority, blurb merge, and the
  stale-opportunity nudge.
- CHANGELOG.md v0.4.0 for the measured outcome.

THE SEQUENCE, AND IT IS NOT NEGOTIABLE
strategy.md §5 items 4, 5, 6, in that order, ALL THREE. Do not compress
or skip item 5 — that is an explicit decision (2026-09-02), not an
oversight to optimise away.

  4. Per-opportunity prep brief. Assemble JD + transcripts + summaries +
     status history into ONE streamed call. No retrieval. This is the
     highest-value feature in the backlog AND the control group item 6 is
     measured against.
  5. Streaming chat across the whole corpus. The feature that actually
     fires §3's retrieval triggers.
  6. Raw RAG — own the chunking, embedding and retrieval (pgvector is
     already installed) — scored against item 4 on the same question set.
     Record cost, latency and quality INCLUDING the questions where
     retrieval loses.

Phase D re-implements item 6 on LangChain (§6). So item 6's evaluation
harness and question set are not throwaway — design them to be reused by
the framework pass, because that comparison is the entire point of D.

THE NEW CONCEPT IN ITEM 4 IS STREAMING (SSE), and it is the reason the
brief comes first: one mechanism at a time. Phase B was structured output;
this is streaming; item 6 is embeddings and retrieval.

DECIDE THESE EXPLICITLY IN THE PLAN
- What goes in the assembled context for item 4, and what is left out. The
  corpus is ~1.43M chars; one opportunity is far smaller, so measure a real
  one rather than assuming.
- The question set. Write it early — it is what items 4 and 6 are both
  scored on. Include a few questions that are really STRUCTURED QUERIES
  ("which open roles have no note newer than 21 days" is
  max(occurred_at) GROUP BY opportunity_id), labelled as such. Scoring
  retrieval on questions that are actually SQL makes retrieval look bad
  and teaches nothing.
- Chunking strategy for item 6, and how you will know it was wrong.
- Whether chat history persists, and where.
- What "quality" means before you measure it. A number you define after
  seeing results is not a measurement.

CONSTRAINTS
- Do not build. If a decision needs a fact, MEASURE it against the live
  database and record the query, the way 005_phase_b_plan.md §0 does.
- No real company or human names in the plan or in commit messages — the
  repo is shared. Human names matter most.
- Docs here are engineering decision records for maintainers. Anything
  written for another audience belongs in the sibling learning folder.
- Commit locally after each step with an approved message; never push.

I am a senior backend engineer, new to Applied AI; explain frontend choices
a bit more than backend ones.
```
