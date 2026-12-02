# Phase D — the baseline collision, and what the eval harness actually measures

**Purpose:** Phase D's plan opens with a frozen-corpus precondition and an
instruction to abort if it has moved. It has moved. This document explains what
the harness measures, why the drift matters, what it costs to resolve each way,
and recommends one.

**Written 2026-09-08**, from a live read of `backend/evals/`, the results files
on disk, and the database.

Companion documents: the phase plan is [`008_phase_d_plan.md`](./008_phase_d_plan.md),
the harness was built in [`007_phase_c_plan.md`](./007_phase_c_plan.md) Commit 4.

---

## 1. The harness, end to end

Five files, ~750 lines. Read in this order they tell a single story.

### `questions.py` — the exam, written before the system existed

Twenty questions in four categories, loaded from `questions.local.json` (real,
gitignored) with `questions.example.json` (fictional cast, committed) as the
fallback. The split exists so the test suite runs on a fresh clone with no
database, no API key, and no real name anywhere near it.

| category | what it tests | count | scope |
|---|---|---|---|
| **A** | per-opportunity — retrieval must not *lose* here | 6 | named opportunity |
| **B** | cross-corpus detail — one thing said once, somewhere | 6 | whole corpus |
| **C** | cross-opportunity synthesis — patterns across many | 4 | whole corpus |
| **D** | structured queries in disguise — really SQL | 4 | whole corpus |

Category D is scored and then **excluded from the headline**. It is a
tripwire: if retrieval's losses concentrate there, the harness is working and
the finding is "this class of question wants a tool call," which is a later
phase's conclusion.

**14 of 20 questions are whole-corpus.** That number is the whole of §3.

### `run.py` — an arm is a parameter, not a code path

The central design decision, and the one Phase D depends on entirely:

```python
ARMS: dict[str, Callable[[Question], Answer]] = {"stuff": stuff_arm, "rag": rag_arm}
```

An arm is a function `(question) -> Answer`. Results are appended to JSONL keyed
by `(run_id, question_id, arm)`. Phase D adds a third entry to that dict and
**joins over runs** rather than rewriting anything. That is why Phase D is a
small phase — the comparison machinery already exists.

The two existing arms:

- **`stuff_arm`** (the control) — `chat_service.build_context(scope)`: the
  candidate profile plus *every note in scope, summaries and full transcripts*.
- **`rag_arm`** (the treatment) — a **hybrid**, named as one so the comparison
  is not quietly testing a strawman. `build_context(scope, transcripts=False)`
  gives all summaries; retrieval supplies transcript excerpts on top. Summaries
  are the large half (~82K tokens); retrieval contributes ~4,700.

Both arms stream, and both record time-to-first-token separately from total,
because the retrieval arm pays an embedding round-trip *before* the first token
and one combined number would hide that.

`_scope_for()` resolves opportunity **names** to ids and raises
`UnresolvedScope` when a name matches nothing — because empty scope means
"whole corpus" everywhere else in this codebase, so falling through would
silently convert a per-opportunity question into a corpus-wide one and then
score both arms on a question neither was asked.

### `groundedness.py` — the computed number

`supported / total`, where every quoted span in the answer is asserted to
actually appear in **what that arm was shown** (not the whole corpus — grading
the retrieval arm against everything would pass a quote from a chunk it never
received, which is the failure groundedness exists to catch, inverted).

Reuses `extract.normalise` so "the same string" has one definition project-wide.
`total == 0` is `cited_nothing`, tracked separately from a score of 1.0.

### `score.py` — blind, human, seeded

Both arms' answers are written to a sheet with **labels stripped and order
shuffled**, seeded on the question id so the sheet regenerates identically. A
human scores `correct` / `partial` / `wrong`, then the labels are joined back.

The docstring is explicit about why: *"The person scoring built one of the arms
and wants it to win. That is not a character flaw, it is the default condition
of anyone evaluating their own work, and it costs one function to remove."*

No LLM judge — an unvalidated judge would put an unmeasured instrument inside
the measurement. Phase C's human labels are exactly what would validate one
later.

---

## 2. What Phase C actually recorded

Aggregates from the two results files, which are the left-hand side of Phase D's
join:

```
backend/evals/results/20260903T124537Z_stuff.jsonl
backend/evals/results/20260903T130028Z_rag.jsonl
```

| | stuff (control) | rag (treatment) |
|---|---|---|
| context chars, avg | 1,069,908 | **162,345** |
| cache read tokens, avg | 313,269 | 0 |
| time to first token | 26.08s | **12.38s** |
| total time | 42.95s | **26.50s** |
| groundedness | **0.744** | 0.730 |
| cited nothing | 0 | 0 |
| rows / errors | 20 / 0 | 20 / 0 |

The headline Phase C finding: retrieval **loses on cost** (it forfeits the
cached prefix — note the 313K cache reads on the control against zero on the
treatment) and **wins on latency** (roughly half the time to first token).
Groundedness is a wash.

Phase D asks one question against these numbers: *what does the framework buy?*

---

## 3. The collision, measured

Phase D's plan states the precondition and the remedy
([`008_phase_d_plan.md`](./008_phase_d_plan.md) §0):

> **Re-run the block above immediately before Commit 5's paid run** and abort if
> any number has moved: either roll the sync back, or re-run C's two arms too
> and record that the comparison cost three arms instead of one.

Re-run 2026-09-08:

| metric | C's run (09-03) | D's plan (09-04) | **now (09-08)** |
|---|---|---|---|
| notes | 101 | 101 | **107** |
| notes with a transcript | 100 | 100 | **106** |
| notes needing embedding | 0 | 0 | **6** |
| chunks | 1,122 | 1,122 | 1,122 |
| chunks embedded | 1,122 | 1,122 | 1,122 |
| pipeline opportunities | 53 | 53 | 53 |

**The corpus moved again while this document was being written** — 106 notes at
the start of the session, 107 by the end, newest row stamped 23:53 UTC. That is
not an anecdote, it is the structural point: this is a live job search, and a
frozen-corpus experiment sitting on top of it decays daily.

### Why "chunks haven't moved" does not rescue it

The tempting read is that retrieval operates over `chunks`, `chunks` is still
1,122, so the comparison is safe. **It is not**, and the reason is worth stating
precisely because it is easy to get backwards:

**Both arms call `build_context`, and `build_context` reads the `notes` table.**

- The **stuff** arm's entire context is notes.
- The **rag** arm's *large half* (all summaries, ~82K tokens) is also notes.
  Only its small half — the retrieved excerpts — comes from the frozen `chunks`.

So six new notes change the input to both arms on every whole-corpus question.
The frozen chunk table protects the least of it.

### The blast radius, by question

- **14 of 20 questions are whole-corpus** (all of B, C, D). Every one of them
  now has six extra notes in context for both arms. **All 14 are affected.**
- **6 questions are opportunity-scoped** (category A). Affected only if a new
  note attached to a named opportunity. Measured: **3 of the 6 new notes attach
  to opportunities that category-A questions name** (opportunity ids 50 and 51).

That is not a marginal drift. On today's database, a Phase D run joined against
Phase C's files would be comparing answers to different questions and reporting
the difference as a framework effect.

---

## 4. The choices

### Cost, priced rather than guessed

`uv run python -m evals.run --arm stuff --dry-run` makes no API calls. Today:

```
                whole corpus  14 question(s)    515,505 tok  $3.22 first + $3.35 cached = $6.57
20 questions, about $7.68 for one arm of one run.
```

The stuff arm is the expensive one — its whole-corpus context is now 515K tokens
(it was ~494K when the plan was written). The rag arm's context averaged 15% of
stuff's, so it is materially cheaper. Rough totals:

| | API cost | human scoring |
|---|---|---|
| D's arm only, joined to C's stale files | ~$2 | 20 answers |
| **all three arms re-run on today's corpus** | **~$11–12** | **60 answers** |

**The money is not the constraint — about $10 separates the honest option from
the dishonest one.** The real cost is the blind scoring: 60 judgments instead of
20, an evening rather than an hour.

### Option A — freeze and run now, against C's stale files

Pay ~$2, join to existing results, publish the comparison.

**Rejected.** Every whole-corpus question changed input. The reported delta
would mix "what LangChain did" with "what six new meetings did," and there is no
way to separate them after the fact. This is the option the plan's abort
instruction exists to prevent.

### Option B — roll the sync back

Delete the six notes, run the three arms on a 101-note corpus.

**Rejected on operational grounds.** The database is the source of truth for a
live job search; deleting real meeting notes to protect an experiment inverts
the priority. It would also have to be repeated before every future paid run.

### Option C — re-run all three arms on today's corpus

Re-run stuff and rag alongside the new LangChain arm, all against the 107-note
corpus, and record in the write-up that the comparison cost three arms instead
of one.

**This is the plan's own named remedy.** Costs ~$11–12 and 60 blind judgments.
Phase C's original files stay on disk as a historical record; the Phase D
write-up reports a three-arm run and says why.

### Option D — reduce the exposure first, then run C

Embed the six new notes (bringing `chunks` current), *then* run all three arms.

Same cost as C plus the embedding, and it removes a second inconsistency:
right now the rag arm's summaries include six notes whose transcripts are **not
in the chunk table**, so retrieval structurally cannot reach them. Running
without embedding first would hand the retrieval arms a corpus they can see in
summary but not search — a handicap that is an artifact of timing, not a
property of retrieval or of the framework.

---

## 5. Recommendation

**Option D.** Embed the outstanding notes, then run all three arms in one sitting.

The reasoning:

1. **The comparison must be internally consistent, and D is the only option
   that makes it so.** C leaves the retrieval arms unable to search notes
   they can see summarised — a silent handicap that would land on exactly the
   arms Phase D is measuring.
2. **The cost objection is weaker than it looks.** ~$10 more than the dishonest
   option, and the scoring load — 60 blind judgments — is the actual price.
3. **Three arms in one run is a stronger artifact than three arms across two
   dates**, independent of the drift. Same corpus, same day, same question set.

### Preconditions before the paid run

- Embed the outstanding notes; confirm `notes needing embedding` is 0.
- **Stop syncing Granola until the run completes.** Hours, not days — see the
  scheduling note in §7, which is what makes that window short.
- Re-run the §3 count block immediately before the run and record the numbers
  in the write-up as the corpus the three arms actually saw.
- Re-run the dry-run to price it at that moment; the estimate moves with the
  corpus.

### What this says about the design, for later

Phase D's frozen-corpus precondition is correct for a controlled comparison and
**structurally fragile against a live database**. The plan already anticipated
this — it wrote the abort instruction rather than assuming stability. Worth
carrying forward: any future paid comparison should either pin its corpus
explicitly (a snapshot table, or a note-id allowlist recorded in the run) or
accept that its arms must be re-run together every time.

That is a Phase E design note, not a Phase D change. Recording it here so it is
not rediscovered.

---

## 6. What actually happened, 2026-09-14/15

§5 was written to be executed and then was, with one change of order that this
section records rather than hides.

### The corpus gap was fixed FIRST, on purpose

§6 of the original draft parked ingesting Granola's `private_notes_markdown`
as "must not land before Phase D's run." **That was reversed, and the argument
for reversing it is the same one §5 makes for Option D over Option A:** the
re-baseline is mandatory anyway, so the marginal API cost of fixing the corpus
first is zero. Doing it afterwards means paying for the run twice.

What landed (commits `1310027`, `1df8ec8`):

- **`notes.body` is ingested.** The 2026-08-15 spike recorded "no raw user-typed
  text" in the API and said to re-check; on re-probe the payload carries
  `private_notes_markdown`. 114 of 115 notes now have it — 134,346 characters.
- **22 notes carry a URL the AI summary dropped**, 31 distinct URLs, previously
  unreachable by extraction, chat, briefs or retrieval.
- **A stale-chunk defect was found and fixed.** `needing_embedding` could not
  see notes whose SOURCE text moved after embedding: 12 of 112 were in that
  state, invisible to the query whose job is to report them.
- **`embedding_version` 1 → 2**, because a `force_refresh` re-ingest is
  invisible to every timestamp-derived signal — it rewrites our columns while
  Granola's never moved.

### Typed notes go in CONTEXT, not in the index — decided on measurement

The open question was whether `body` should also be chunked and embedded.
Measured against the whole-corpus scope before deciding:

| | before | with typed notes | growth |
|---|---|---|---|
| stuff arm | 549,563 tok | 583,243 tok | +6.1% |
| rag arm | 84,296 tok | **117,976 tok** | **+40%** |

**Context, for now.** The rag arm keeps a 5x context advantage over stuff, and
Phase C's own rule applies unchanged: summaries are not embedded because they
fit, and `body` is 33K tokens. Indexing it would give the model *less* JD
content, not more — retrieval returns `k=5` chunks, so a pasted job description
would appear only when a query matched it, in fragments, competing with
transcript chunks for those five slots. In context, all 114 are present in full.

An earlier draft of this reasoning claimed stuffing `body` would "roughly
double" the rag arm's context. It is +40%. The error was comparing a
corpus-wide addition against the scope-AVERAGED figure in Phase C's results
file, which mixes narrow per-opportunity questions with whole-corpus ones.

**The deferral has a trigger**, so it is re-evaluated on evidence rather than
on memory: index typed notes when `body` no longer fits in context alongside
the summaries, **or** when a measured run shows retrieval losing on questions
whose answers live in typed notes. The three-arm run is what would produce the
second signal.

Not a small piece of work when it comes: the chunker packs speaker turns and
half the bodies fall under its 500-char floor, so it needs a markdown-aware
splitter, a `source_field` column to keep two content types from deleting each
other's rows, and — the expensive part — a re-measurement of `k`, which was
settled at 5 on evidence gathered against a transcript-only index.

---

## 7. The scheduling constraint, which is not what it first looks like

**The third arm does not exist yet.** `evals.run.ARMS` holds `stuff` and `rag`;
the LangChain retriever is Phase D's Commit 2. So "run all three arms" cannot
happen until that is built, and running the two existing arms now would
reintroduce exactly the drift this document exists to prevent — a third arm
scored weeks later against a corpus that moved in between.

That inverts the freeze advice in a useful direction:

- **Syncing can resume now.** The corpus is expected to move while Phase D's
  arm is built; re-embedding is cheap and resumable, so drift before the run
  costs pennies, not dollars.
- **The freeze belongs immediately before the paid run**, not before the build.
  Its true length is one sitting.
- **Re-embed inside that freeze**, after the last sync, so `chunks` and `notes`
  describe the same corpus when the arms run.

The ordering that follows: build Commits 1–4 with sync live → freeze → sync once
→ re-embed → re-run the §3 counts → run all three arms → unfreeze.
