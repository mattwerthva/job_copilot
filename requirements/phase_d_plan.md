# Phase D — the framework pass

**Purpose:** a self-contained build plan for the phase that re-implements Phase
C's retrieval one level of abstraction up, on LangChain, and scores it through
the same harness against the same questions — so that "what did the framework
buy?" is a measured answer rather than an impression.

**Strategy lives in [`next_steps.md`](./next_steps.md)** — §6 (build the
mechanism before the abstraction) is this phase's entire premise. Phase C's build
plan is [`phase_c_plan.md`](./phase_c_plan.md); the version history is
[`CHANGELOG.md`](../CHANGELOG.md).

**Ships as `v0.6.0`.**

Written 2026-09-04, from a live measurement of the database, the lockfile, and
the installed source of `langchain-postgres` 0.0.17.

---

## Deferred 2026-10-06 — read this first

This plan is **paused after Commit 0b, not cancelled.** Status and the triggers
that restart it are in [`ROADMAP.md`](./ROADMAP.md); the reasoning is one
sentence from this plan's own §1 — the narrow swap cannot move Phase C's headline
finding, so what remains buys a third-arm measurement and a write-up, and it ends
in a paid run. Phase E buys a capability instead
([`phase_e_plan.md`](./phase_e_plan.md)).

**The freeze was never the obstacle**, and an earlier draft of the deferral said
it was. §7 of [`phase_d_baseline.md`](./phase_d_baseline.md) is explicit: sync
stays live through Commits 1–4 and the freeze is one sitting immediately before
Commit 5. A live, daily-changing corpus is exactly what that schedule absorbs.

**What keeps this resumable at its planned cost:** Phase E must not touch
`chat.build_context`, the `chunks` table, or `embedding_version` — all three arms
read them. That constraint is recorded as `phase_e_plan.md` §0, and it is the same
reasoning that kept tool use out of `c0f15f8`: a tool loop mid-D would be a
fourth variable in a three-arm comparison.

Commit 1 (stable blind labels) is unaffected and still comes first whenever this
resumes. It is also the one piece of D that Phase E may want independently — an
agentic-retrieval arm is a fourth arm, which is precisely the case positional
blind labels get wrong.

---

## Amended 2026-09-17 — read this before §0

Three of this plan's assumptions moved after it was written. The original text
is left as written throughout (§0's rule), so the amendments live here.

**1. Prompt assembly is no longer what §5 froze.** Corpus chat now carries the
**pipeline ledger** — it previously sent no column from `opportunities` at all,
which made category D unanswerable in every arm
([`pipeline_ledger.md`](./pipeline_ledger.md)). `build_context` is shared by
every arm, so all three see it and the comparison stays like-for-like;
`brief_prompt_version` is **2** and `evals/run.py` stamps it on every result
row. This is exactly why the rows on disk from 2026-09-03 cannot be D's
left-hand side.

**2. The question set is 21, not 20.** D-05 was added with the ledger — the
question that exposed the defect. It is category D, so the scored headline set
is unchanged at 16, and recall still rests on the 13 questions carrying
`expected_note_ids`.

**3. Phase C's arms ARE re-run.** The lines at Commit 5 and in "Already decided"
saying they are not were written before the corpus collision; they are
superseded by [`phase_d_baseline.md`](./phase_d_baseline.md) §7 and by
`ROADMAP.md`. D is no longer a join against C's files — it is one three-arm run
in a single sitting, behind the freeze §7 describes.

**4. Phase C's 40-answer blind sheet will not be scored** (decided 2026-09-17).
It measures a configuration that no longer exists — a corpus of 101 notes and a
context with no ledger — and its numbers cannot be joined to D's. The question
it was meant to answer is answered by D's three-arm sheet instead. **Commit 1's
label fix is unaffected and still comes first**: its deadline is now D's own
sheet rather than C's, and regenerating C's sheet is dropped from its work list.
Phase C therefore closes with cost, latency and groundedness measured and
correctness never scored, which its write-up must say plainly.

---

## 0. State this plan assumes

**Measured 2026-09-04.** Left as written when it goes stale: these figures are
the argument the plan was made on, and rewriting them in place destroys the
record of what was assumed.

### The corpus has not moved since Phase C's arms ran

| | Phase C's run (2026-09-03) | **now (2026-09-04)** |
|---|---|---|
| notes | 101 | **101** |
| notes with a transcript | 100 | **100** |
| chunks | 1,122 | **1,122** |
| chunks with an embedding | 1,122 | **1,122** |
| notes needing embedding | 0 | **0** |
| pipeline opportunities | 53 | **53** |

```bash
docker exec -i job_copilot_pg psql -U dev -d job_copilot <<'SQL'
SELECT 'notes' AS metric, count(*)::text AS v FROM notes
UNION ALL SELECT 'notes w/ transcript', count(*)::text FROM notes WHERE coalesce(transcript,'')<>''
UNION ALL SELECT 'chunks',              count(*)::text FROM chunks
UNION ALL SELECT 'chunks embedded',     count(*)::text FROM chunks WHERE embedding IS NOT NULL
UNION ALL SELECT 'notes needing embed', count(*)::text FROM notes
    WHERE coalesce(transcript,'')<>'' AND embedding_version IS NULL
UNION ALL SELECT 'opportunities',       count(*)::text FROM opportunities WHERE kind='pipeline';
SQL
```

**This is a precondition, not a status line.** Phase D's whole design is a join
against rows that were written on 2026-09-03 against *that* corpus. A Granola
sync between now and D's paid run silently makes the third arm an answer to a
different exam. **Re-run the block above immediately before Commit 5's paid run**
and abort if any number has moved: either roll the sync back, or re-run C's two
arms too and record that the comparison cost three arms instead of one.

Phase C's result files are on disk and are the join's left-hand side:

```
backend/evals/results/20260903T124537Z_stuff.jsonl
backend/evals/results/20260903T130028Z_rag.jsonl
```

### The `chunks` table, which decides how the framework can attach

```
 id                | integer      not null   (PK, sequence)
 note_id           | integer      not null   (FK notes, indexed)
 opportunity_id    | integer      nullable   (indexed)
 ordinal           | integer      not null
 content           | text         not null
 overlap_turns     | integer      not null
 embedding         | vector(1024) nullable
 embedding_model   | text
 embedding_version | integer
 created_at        | timestamptz  not null
```

Two of those types matter and are checked in §2: `content` is `text` (a
character string) and `embedding` is `vector(1024)`.

### LangChain is already a dependency — measured, not assumed

This is the fact that most changes the shape of "frameworks are heavy", and it
was not visible before looking:

```bash
grep -n 'name = "langchain' backend/uv.lock
```

```
937: langchain-core
958: langchain-protocol
970: langchain-text-splitters   ← required by voyageai (uv.lock:2135)
```

**`langchain-core` is in the backend today**, pulled in by `voyageai`, which
depends on `langchain-text-splitters`. Phase C shipped a LangChain transitive
dependency in the commit that added embeddings and nobody noticed, because
nothing imported it. So the framework question is not "do we take on LangChain",
it is "do we take on the parts of it we would actually use".

The real marginal cost, resolved against the current dependency list:

```bash
cd "$SCRATCH" && cat > base.in <<'EOF'
fastapi[standard]>=0.115.0
pydantic-settings>=2.5.0
psycopg[binary]>=3.2.0
httpx>=0.27.0
alembic>=1.19.1
anthropic>=1.0.0
voyageai>=0.3.0
EOF
cp base.in narrow.in && echo "langchain-postgres"        >> narrow.in
cp base.in wide.in   && printf "langchain\nlangchain-postgres\n" >> wide.in
for f in base narrow wide; do
  uv pip compile --python-version 3.13 -q -o $f.txt $f.in
  echo "$f: $(grep -cE '^[a-z0-9_.-]+==' $f.txt) packages"
done
```

| resolution | packages | marginal cost |
|---|---|---|
| today's runtime dependencies | **91** | — |
| `+ langchain-postgres` (the narrow swap) | **95** | **+4**: `langchain-postgres`, `pgvector`, `asyncpg`, `psycopg-pool` |
| `+ langchain` as well (the umbrella) | **101** | +6 more: `langchain`, `langgraph`, `langgraph-checkpoint`, `langgraph-prebuilt`, `langgraph-sdk`, `ormsgpack` |

Resolved versions: `langchain-postgres` 0.0.17, `langchain-core` 1.6.1,
`pgvector` 0.3.6, `sqlalchemy` 2.0.52 (already present — `alembic` requires it).

**Four packages, and `langchain` itself is not one of them.** The narrow swap
does not need the umbrella package at all: `langchain` is chains, agents and
LangGraph, none of which the `Retriever` protocol touches. Recording this now
matters because "we adopted LangChain" and "we adopted `langchain-postgres`" are
different claims, and the second is the true one for this phase. `langgraph`
arrives only if Phase E wants it — which is a Phase E decision made on Phase E's
evidence, not a cost this phase should smuggle in.

**Working agreement:** unchanged. Commit locally after each step, never push,
draft the message to `_commit_msgs/` at the workspace root and wait for approval.
Built sequentially in one session, for the same reason Phase C was: the commits
are a dependency chain, and Commit 2's equivalence gate is what makes Commit 5's
numbers mean anything.

---

## 1. What Phase C left behind, and what D can and cannot ask

### The headline finding is structural, so the narrow swap cannot move it

Phase C measured retrieval sending **85% less context and costing more** ($8.91
vs $8.61), because a per-question context is a per-question prefix: the stuffing
arm writes one cache and reads it thirteen times at 0.1×, the retrieval arm
writes a fresh one every time at 1.25×. The multipliers are unchanged
(1.25× write / 0.1× read on a 5-minute ephemeral cache), so the arithmetic
stands.

**Phase D's narrow swap holds prompt assembly constant by construction**, and
that has a consequence worth stating before any code exists: the third arm
*should* reproduce the `rag` arm's cost and cache figures within noise. If it
does not, the swap changed the context — which is a bug in the swap, not a
finding about the framework. **That expectation is the swap's own correctness
check**, and Commit 5 reports it as one.

So D cannot answer the caching question by running an arm. It has to answer it
by reading what the framework's *chain* abstractions do to a prompt — §3.

### What is genuinely open

- **Does the abstraction fit our schema at all**, or does adopting it mean a
  second copy of the corpus? (§2 — measured, and the answer is not obvious.)
- **Does the scope pre-filter survive?** Ours narrows in the `WHERE` clause
  before the ordering. A post-filtering framework returns fewer than *k* for a
  narrow scope, which is a correctness difference and not a style one. (§2.)
- **Does the framework's retrieval chain place a cache breakpoint anywhere
  useful**, or does it reproduce Phase C's structural loss? (§3.)
- **What does it cost to carry?** (§0 — measured: four packages.)

### What is not open, and would be a wasted phase

Re-tuning `k`, re-chunking, re-writing the question set, or "improving"
retrieval while swapping the implementation. Every one of those changes the exam
at the same time as the answer.

---

## 2. What LangChain actually replaces, concretely

`services/retrieval.py`'s `retrieve()` is **~12 lines of SQL plus a scope
pre-filter**: embed the query, `WHERE` on scope, `ORDER BY embedding <=> :vec`,
`LIMIT k`. That is the entire surface a framework can take over. Everything else
in the retrieval arm — the chunking strategy, what gets embedded, the prompt
assembly, the hybrid "summaries always, transcripts retrieved" shape, the
question set, the harness — stays ours.

**And the chunking is the part worth being loud about.** `phase_c_plan.md`
Commit 5 measured the obvious turn-boundary strategy and the corpus overruled
it: median turn 90 characters, 1,272 turns under 40 characters, one turn of
30,326. `langchain-text-splitters` is *already installed* and offers
`RecursiveCharacterTextSplitter`, and using it here would replace a measured,
corpus-specific decision with a default. It is out of scope (§ Not in this
phase) precisely because it is the tempting thing to do.

### Measured: `langchain_postgres` 0.0.17 ships two vector stores, and they attach differently

```bash
uv venv "$SCRATCH/lcvenv" --python 3.13
VIRTUAL_ENV="$SCRATCH/lcvenv" uv pip install langchain-postgres
cd "$SCRATCH/lcvenv/lib/python3.13/site-packages/langchain_postgres"
grep -n '__tablename__\|sqlalchemy.Column' vectorstores.py
grep -n 'content_column\|embedding_column\|metadata_columns\|id_column' v2/engine.py
```

**Legacy `PGVector` (`vectorstores.py`) owns its own schema.** It defines
`langchain_pg_collection` and `langchain_pg_embedding` — the latter with
`id String`, `collection_id`, `embedding Vector`, `document String`,
`cmetadata JSONB` (`vectorstores.py:201-216`). Our `chunks` table is not that
shape and cannot be made into it without a migration. Adopting `PGVector` means
**re-ingesting all 1,122 chunks into a second set of tables**, and then having
two copies of the corpus that can drift.

**`PGVectorStore` (`v2/`) attaches to an existing table.**
`PGEngine.ainit_vectorstore_table` and the store take `content_column`,
`embedding_column`, `metadata_columns`, `id_column` (`v2/engine.py:154-158`), and
`v2/async_vectorstore.py:205-236` validates against
`information_schema.columns` — the id, content and embedding columns must exist,
content must be a character type, embedding must be a vector. **Our `chunks`
table satisfies all three** (`content text`, `embedding vector(1024)`,
`id integer`), so this path reads the rows Phase C already wrote, with no
migration and no second copy.

**Decision: `PGVectorStore` (v2), pointed at `chunks`.** Rejected alternatives,
both worth naming because they are otherwise re-argued:

- **Legacy `PGVector` with a re-ingest.** Rejected: a second copy of the corpus
  is a maintenance liability and a drift bug waiting to happen, and it would
  also make the comparison dishonest — the two arms would be searching two
  different physical datasets. Falls back to this only if v2 rejects an
  `integer` id column at build time, and if so, that rejection *is* the finding
  and gets written up.
- **A `BaseRetriever` subclass that calls our existing `retrieve()`.** This
  satisfies the LangChain interface while keeping 100% of our SQL. It is the
  *null option* and it must be named, because it is what "the framework bought
  nothing" looks like operationally: if v2 cannot be made to work, falling back
  to this and calling it a LangChain arm would be measuring our own code wearing
  a LangChain jacket. If we end up here, the write-up says so in those words.

### Measured: the scope pre-filter survives, in both stores

This was the correctness worry and the answer is good. `v2` builds the query as

```
SELECT … FROM "<schema>"."<table>" WHERE <filters>
ORDER BY "<embedding_column>" <op> <vec> LIMIT :dense_limit
```

(`v2/async_vectorstore.py:674-676`) — `WHERE` before `ORDER BY` before `LIMIT`,
the same shape as our hand-written SQL. Legacy `PGVector` does the same via
SQLAlchemy: `.filter(*filter_by).order_by(asc("distance")).limit(k)`
(`vectorstores.py:1424-1430`). **Neither post-filters**, so a narrow scope
returns *k* results from within the scope rather than the leftovers of a
corpus-wide top-*k*. Commit 3 asserts this rather than trusting it.

`$or`, `$and`, `$not`, `$in` and `$nin` are all supported
(`vectorstores.py:83-99`), so Phase C's scope — a **union** of two id arrays —
is expressible directly:

```python
{"$or": [{"opportunity_id": {"$in": [...]}},
         {"note_id":        {"$in": [...]}}]}
```

One difference between the two stores is worth recording. Legacy `PGVector`
coerces every metadata comparison to text (`cmetadata[key].astext`,
`vectorstores.py:1206-1241`), so integer ids become string comparisons. `v2`
with real `metadata_columns` compares typed integer columns. **The abstraction
is not uniformly lossy — one of its two implementations is, and the other is
not**, which is a more interesting thing to be able to say than either alone.

### What we still have to write ourselves

- **An `Embeddings` adapter.** `langchain_core.embeddings.Embeddings` requires
  `embed_documents(list[str]) -> list[list[float]]` and
  `embed_query(str) -> list[float]`. Ours already has exactly that pair, with the
  document/query `input_type` distinction Voyage needs — so the adapter is a
  thin class delegating to `services/embeddings.py`. **Deliberately not
  `langchain-voyageai`**: swapping the embedding provider mid-comparison would
  change the vectors, and a query embedded by a different client than the stored
  documents is not comparable (`services/embeddings.py`'s standing constraint).
  Retrieval must run against the *same* 1,122 vectors Phase C measured.
- **A `Retriever`-protocol shim.** LangChain returns `list[Document]`; the
  harness holds a `retrieve(query, k, scope) -> list[RetrievedChunk]`. The shim
  maps back, and `RetrievedChunk.similarity` comes from
  `similarity_search_with_score`. **The protocol does not widen** — that is
  `retrieval.py`'s own instruction, and widening it would force re-running
  Phase C's arm.

### The friction this buys, named in advance

`PGEngine` is built on `create_async_engine` (`v2/engine.py:112`) — **asyncpg
only**. Our backend is synchronous `psycopg`. So the narrow swap introduces a
second database driver and a second connection pool alongside the one the whole
app already uses, for one function. `PGVectorStore` exposes sync
`similarity_search` wrappers over that async engine, so the calling code stays
sync, but the process now holds two ways of talking to the same Postgres. That
is the clearest concrete cost of the abstraction found so far, it is a §4 item
("a second connection story"), and it should be in the write-up whatever the
numbers say.

---

## 3. The caching question — answered by reading, not by running

This is the most interesting thing Phase D can ask, and §1 established that the
narrow swap cannot answer it by running an arm. So Commit 4 answers it by
reading the installed source, and the answer must cite `file:line` in
`site-packages` — not a documentation page, which describes intent rather than
behaviour.

**Three sub-questions, in order, because the second only matters if the first
is yes:**

1. **Can the framework express a cached prefix at all?** `langchain-anthropic`'s
   `ChatAnthropic` passes message content through to the Messages API, and the
   API's mechanism is a `cache_control: {"type": "ephemeral"}` marker on a
   content block. So the question is whether `ChatAnthropic` preserves such a
   block or flattens content to a string somewhere in its message conversion.
   Read `langchain_anthropic/chat_models.py`'s message-conversion path and say
   which.
2. **Does the retrieval chain put a breakpoint anywhere useful?**
   `create_retrieval_chain` / `create_stuff_documents_chain` interpolate
   retrieved documents into a prompt template. Read where the documents land
   relative to the stable instructions. If they land in the system block or
   ahead of the question, the framework reproduces Phase C's loss *by its own
   default template*, which is a real limitation of the abstraction and the
   strongest thing this phase can say.
3. **Is there a placement that would have helped, and did Phase C miss it?**
   Phase C's arms both put everything in one `stable` block. The retrieval arm's
   context is `summaries + retrieved chunks`, and **the summaries half (82K
   tokens) is byte-identical across all fourteen corpus questions** while only
   the ~2,350-token retrieved half varies. A breakpoint *between* them would
   cache the 82K and pay full price only on the chunks — which would change
   Phase C's headline. If the framework's template makes that placement natural,
   the framework bought something Phase C did not know to look for. If it makes
   it impossible, that is the limitation.

**Sub-question 3 is a finding about Phase C, not about LangChain, and it must be
reported as one.** Discovering that our own arm was assembled sub-optimally is
worth more than the framework comparison, and dressing it up as a framework win
would be dishonest. It also does not get fixed inside Phase D: changing the
retrieval arm's prompt assembly mid-comparison changes the exam. It is recorded,
it goes to `TODO_features.md` with its trigger, and the corrected arm is a later
measurement with its own run.

**`langchain-anthropic` is not installed and this phase does not install it.**
Commit 4 reads it in the scratchpad venv, the same way §2's facts were
established. Adding a second Anthropic client to the app would change how the
arms call the API, which is the one thing the narrow swap exists not to do.

---

## 4. What "the framework got in the way" looks like — defined before running

A write-up assembled afterwards from things that happened to annoy us is a mood,
not a finding. So the categories are fixed now, each with a concrete test, and
the write-up reports every category including the empty ones.

| # | Category | What counts as evidence | Already observed? |
|---|---|---|---|
| 1 | **Schema mismatch** | The abstraction cannot read the table we already have, forcing a copy or a migration | Legacy `PGVector` yes; `v2` no (§2) |
| 2 | **Correctness change** | Pre-filter becomes post-filter; a narrow scope returns < *k*; typed ids become string comparisons | `v2` no; legacy yes on typing (§2) |
| 3 | **A second way to do something we already do** | New driver, pool, config, or serialization layer for one function | Yes — asyncpg alongside psycopg (§2) |
| 4 | **Lost control of the prompt** | We can no longer decide what text goes where, or where a cache breakpoint sits | §3 decides |
| 5 | **Opacity at failure** | A retrieval miss cannot be attributed to embedding, filter, or ordering without reading framework source | Commit 3 tests this deliberately |
| 6 | **Version coupling** | The framework pins something the app already pins, or forces an upgrade | `sqlalchemy` is shared with `alembic` — record the resolved version |
| 7 | **Cost to carry** | Packages, install size, import time | §0: +4 packages; import time measured in Commit 2 |

**And the mirror, which is the honest half:** what the framework *bought*.
Same discipline — fixed categories, reported even when empty: lines of our code
deleted, capabilities gained that we did not write (MMR, hybrid search,
score thresholds, the `$or`/`$in` filter language), and anything in §3.

**A category with no evidence is reported as empty.** "Frameworks are heavy"
with an empty row under *cost to carry* is a stronger document than one that
quietly drops the rows that did not go our way.

---

## 5. What is measured, and what is frozen

**Frozen — changing any of these invalidates the join:**

- The 20-question set and its expected answers (`evals/questions.local.json`).
- `k = 5`, on Phase C's pre-registered recall measurement.
- The chunks: the same 1,122 rows, the same vectors, the same embedding model.
- Prompt assembly: `chat_service.build_context(scope, transcripts=False)` plus
  `retrieval_service.render(chunks)`, unchanged.
- The `Retriever` protocol signature.
- The corpus (§0's precondition).

**Measured, and reported per arm and per category:**

- **Recall@5** on the 13 questions carrying `expected_note_ids` — the free,
  deterministic, no-model gate. Phase C got **12 of 13 (92%)**.
- Groundedness, cost (from `usage`), time to first token, total time — all
  already computed by the harness.
- **Correctness**, human, three-point, blind — see below.

**Two numbers Phase D adds because it is the first phase with three arms:**

- **Equivalence**: does the LangChain arm return the *same chunk ids* as the raw
  arm, question for question? This is the sharpest possible check and it is
  free. Anything less than identical needs an explanation before generation runs
  — and B-05, Phase C's single recall miss, must still miss, for the same
  reason.
- **Retrieval latency in isolation**, separately from time-to-first-token. Phase
  C folded the embedding round-trip into TTFT because that is where the user
  feels it. D adds a third database driver and a SQLAlchemy layer to that path,
  so the retrieval segment gets its own number or the framework's overhead hides
  inside a 12-second average.

---

## Commit 1 — stable blind labels, before anything else is scored

### The decision
Change `evals/score.py` so a blind label identifies an *answer*, not a position
in a shuffled list.

### The defect, found by reading the code
`sheet()` shuffles each question's candidates with `random.Random(question_id)`
and labels them positionally — `B-01-a`, `B-01-b`
(`evals/score.py:66-78`). `_label_map()` regenerates the same shuffle to join
scores back (`:82-92`). That works for exactly as long as the number of arms
never changes.

**Shuffling three items with the same seed does not preserve the ordering of
two.** The moment D's rows land in `results/`, `B-01-a` refers to a different
arm than it did when the 40-answer Phase C sheet was generated — silently, with
no error, and the report would attribute Phase C's human scores to the wrong
arms. That is the single worst failure available to this phase: a comparison
that looks fine and is wrong.

### The fix
Derive the label from a stable hash of `_blind_key(row)` (`question_id` + `arm`)
rather than from shuffled position — an opaque, arm-free, order-independent
handle. Blindness is preserved (the label still reveals nothing), the ordering
within a question can still be shuffled for presentation, and adding a fourth
arm in Phase E renumbers nothing.

**This is Commit 1 because the Phase C scoring sheet must be regenerated under
the new scheme *before* the 40 answers are scored.** Scoring them first and
migrating labels afterwards means re-scoring forty answers by hand.

### Work
- `evals/score.py`: stable label derivation; `_label_map` follows.
- Tests: labels are stable when a third arm's rows are added; a score file
  written against two arms still joins correctly against three.
- ~~Regenerate `job_copilot_learning/phase_c_scoring_sheet.md`~~ — dropped
  2026-09-17 with the decision not to score C's sheet (see the amendment). The
  fix still lands first: D's own sheet is generated with three arms present,
  which is the case positional labels get wrong.

---

## Commit 2 — the LangChain retriever, gated on equivalence

### The decision
`services/retrieval_langchain.py`: a second implementation of the `Retriever`
protocol, built on `PGVectorStore` over the existing `chunks` table, plus a
`langchain_core.embeddings.Embeddings` adapter delegating to
`services/embeddings.py`.

**A new module, not a replacement.** `retrieval.py` stays exactly as it is —
both arms must remain runnable, and Phase C's implementation is the control.
Editing it in place would make the comparison a diff against a memory.

### The gate, which runs before a cent is spent
Recall@5 over the 13 questions carrying `expected_note_ids` must reproduce
**12 of 13**, and the retrieved chunk ids must be **identical**, question for
question, to Phase C's raw arm. Recall needs no model call, so this is free and
it is the whole reason the metric was defined in advance.

If the ids differ, stop and attribute it before continuing. The realistic causes,
in order of likelihood: a different distance operator (cosine vs L2 — ours is
`<=>`, cosine), a different similarity-to-distance convention, or an
`input_type` mismatch in the embedding adapter (a query embedded as a document
matches differently, and it fails *silently*).

### Work
- `uv add langchain-postgres` (four packages, §0).
- `services/retrieval_langchain.py`: the `Embeddings` adapter, the store, the
  `RetrievedChunk` mapping.
- The async-engine wiring, and where its connection settings come from
  (`app/config.py`, alongside the existing DSN — not a second source of truth
  about which database we are talking to).
- A script or test that prints the id-level diff against Phase C's `rag` rows.
- Import-time measurement for §4 row 7.
- Tests: against the seeded fixture index the raw retriever already uses; no
  network, no live database.

---

## Commit 3 — the scope pre-filter, asserted rather than trusted

### The decision
Express Phase C's union scope as `{"$or": [{"opportunity_id": {"$in": …}},
{"note_id": {"$in": …}}]}` and assert it narrows before ordering.

### The test that makes it a correctness claim
Seed a fixture index where the *k* nearest chunks corpus-wide are **outside**
the scope. A pre-filter returns *k* chunks from inside the scope; a post-filter
returns zero or a handful. The distinction is invisible on a global scope and on
a wide one, which is exactly why it needs a test built to expose it rather than
an observation that "it seemed to work".

§2 read the generated SQL and expects a pass. **The test exists so that a future
`langchain-postgres` upgrade cannot change this quietly** — that is a real thing
a framework does to you, and a test is the only defence.

### Work
- The filter construction, with the `is_global` case (no filter) separated.
- The pre-filter test above; a test that a scope naming nothing returns nothing
  rather than the whole corpus (the same silent-widening failure `_scope_for`
  guards in the harness).
- §4 row 5: record whether a deliberately broken filter produced an
  attributable error or a silent empty list.

---

## Commit 4 — the caching read

### The decision
Answer §3's three sub-questions from installed source, write the answer into
this file as a measured section, and **build nothing**.

### Why it is its own commit and comes before the paid run
Because it is the one question whose answer cannot be produced by the run, and
because doing it afterwards would let the run's numbers colour it. Phase C's
§4 rule applies unchanged: a conclusion reached after seeing results is a
description of those results.

### Work
- Install `langchain`, `langchain-anthropic` **in the scratchpad venv only**.
- Read and cite: `ChatAnthropic`'s message conversion (does a `cache_control`
  block survive?); `create_stuff_documents_chain`'s prompt template (where do
  documents land?); whether a breakpoint between stable and volatile context is
  expressible.
- Write §3's answer here with `file:line` citations and the resolved package
  versions.
- If sub-question 3 lands: a `TODO_features.md` entry for the split-breakpoint
  retrieval arm, with its trigger, explicitly **not** built in this phase.

---

## Commit 5 — the third arm, and the join

### The decision
`ARMS["rag_langchain"]` in `evals/run.py` — a copy of `rag_arm` with one line
changed, the retriever. `python -m evals.run --arm rag_langchain`. Then the
report over all three result files.

**Phase C's arms are not re-run.** Their rows are on disk; D is a join.
*(Superseded 2026-09-17 — see the amendment above. All three arms run together;
`phase_d_baseline.md` §7 has the ordering and the freeze.)*

### What gets reported, including the losses
Per arm, per category: recall@5, groundedness, correctness, cost, TTFT, total —
plus D's two additions from §5 (chunk-id equivalence, isolated retrieval
latency).

**And explicitly, the result that would mean the swap is wrong:** if
`rag_langchain`'s cost or cache figures differ materially from `rag`'s, the swap
changed the context and the arm is invalid. Say so, find it, and re-run — do not
report it as a framework finding.

### Work
- Backup first (`dbsafety.dump`) — the arms write nothing, but the standing rule
  is a backup before any commit that reads or writes the live database in
  volume, and it has now fired once more than the trigger in
  `next_steps.md` §8 asked for.
- Re-run §0's corpus block and abort on drift.
- `--dry-run` first for the cost estimate, as Phase C did.
- The run, the sheet for the 20 new answers, the report.

---

## Commit 6 — the write-up, and the phase closes

- §4's two tables filled in, empty categories included.
- The comparison written into this file as a measured section.
- `CHANGELOG.md` release entry; tag `v0.6.0`.
- `ROADMAP.md` statuses, **in this commit**.
- `job_copilot_learning/WHAT_I_LEARNED_phase_d.md` — outside this repo, per the
  workspace rule.

**This commit cannot close without Phase C's blind correctness scores.** Until
the 40 answers are scored, the phase has cost, latency and groundedness but no
quality dimension, and "retrieval wins on latency" is not safe to state as a
recommendation — only as a measurement. Commit 1 makes the scoring durable;
the scoring itself is a human evening and it is the gate on this commit.

---

## Not in this phase

- **LangChain's text splitters.** `langchain-text-splitters` is already
  installed and `RecursiveCharacterTextSplitter` is one import away. Using it
  would replace a decision the corpus overruled a default on
  (`phase_c_plan.md` Commit 5: median turn 90 chars, 1,272 turns under 40, one
  turn of 30,326) with that same default. If it is ever tried, it is a separate
  measurement with a re-embed and its own recall number — never a line changed
  inside a comparison.
- **LangChain's chains, agents, or LangGraph.** Not needed by the narrow swap,
  and +6 packages (§0). Phase E decides on Phase E's evidence.
- **An LLM judge.** Phase C produced the human labels that would validate one;
  D produces twenty more. Building the judge is still a later phase, and using
  an unvalidated one to settle this comparison would put an unmeasured
  instrument inside the measurement.
- **Fixing Phase C's prompt assembly** if §3 sub-question 3 lands. Recorded with
  a trigger; changing the arm mid-comparison changes the exam.
- **LlamaIndex.** See below.
- **An ANN index.** Still 1,122 chunks; still deferred at ~100K. And the
  measurement-integrity reason from `phase_c_plan.md` Commit 5 applies with
  extra force here: an approximate index inside a two-implementation comparison
  would make any difference unattributable.

---

## Already decided — do not re-litigate

- **LangChain, not LlamaIndex** (2026-09-04). Not because it is better at
  retrieval — LlamaIndex probably is — but because Phase E is agents, and a
  framework carried forward gives a second data point on the same abstraction
  rather than a one-off. The trade is recorded; it is not re-opened.
- **Narrow first.** Swap `retrieve()` behind the existing protocol and nothing
  else. Widen only if the narrow answer is "it bought nothing", and make that a
  later commit with its own measurement rather than a bigger first one.
- **The same question set and the same expected answers.** A comparison across
  two different exams is not a comparison.
- **Phase C's arms are not re-run**; D is a join over `(run_id, question_id,
  arm)`. *(Superseded 2026-09-17 — all three arms run together; the result key
  is unchanged.)*
- **`k = 5`**, on the recall measured before either arm ran.
- **`PGVectorStore` (v2) over the existing `chunks` table** (§2), with legacy
  `PGVector` and the `BaseRetriever` shim as named, rejected alternatives.
- **Our embeddings, not `langchain-voyageai`** — the stored vectors must be the
  ones Phase C measured.
- **The caching question is answered by reading, not running** (§3), and before
  the paid run.
- **§4's categories are fixed before the run**, and empty ones are reported.

---

## Open decisions carried forward

- **Two connection stories.** The asyncpg engine is accepted for this phase as
  the measured cost of the abstraction (§2, §4 row 3). Whether it stays past
  Phase D is a decision for whichever phase would have to maintain it, and it
  should be made on whether anything else in the app wants an async driver —
  not on retrieval alone.
- **Where a split cache breakpoint would go**, if §3 sub-question 3 lands. Needs
  its own arm and its own run.
- **A dev/prod split** (`next_steps.md` §8). Commit 5 continues a run of commits that
  have each needed a manual backup; the trigger has fired often enough that
  building it is probably cheaper than remembering it.
- **`ai_summary` ownership** (`next_steps.md` §7) — still untouched.
- **The stale-state sweep and the queue decision** — both sequenced after D on
  purpose (`ROADMAP.md`).

---

## Verification (every commit)

```bash
cd backend && uv run pytest -q && uv run ruff check && uv run ruff format --check app tests
cd ../frontend && npm run build
```

Tests must never hit the Anthropic, Voyage, or Postgres network path: the
LangChain retriever is exercised against the same seeded fixture index the raw
one uses, and the eval harness against the committed fictional question set. The
rule is unchanged and so is the reason — a suite that needs a network and two
paid API keys is a suite that gets skipped.

Manual backup before Commit 5:

```bash
cd backend && uv run python -c "from app import dbsafety; print(dbsafety.dump('postgresql://dev:devpass@localhost:5435/job_copilot', label='manual'))"
```

Before the paid run, re-run §0's corpus block and abort on drift.

---

## Suggested prompt for the new session

**Phase D is planned; the next session BUILDS it**, commit by commit, in order,
stopping after each for an approved commit message.

```
Build Phase D for job_copilot, following requirements/phase_d_plan.md.

Read first: requirements/phase_d_plan.md in full, then
backend/app/services/retrieval.py (the seam), backend/evals/score.py
(Commit 1's defect is in the label map) and backend/evals/run.py.

Work through the commits in order. Do not skip Commit 1 — the blind
labels must be stable BEFORE the Phase C scoring sheet is scored, or
forty hand-scored answers get attributed to the wrong arms.

Commit 2's recall gate is free and runs before any paid call: the
LangChain retriever must return the SAME chunk ids as Phase C's raw arm,
question for question, and B-05 must still miss. If the ids differ,
stop and attribute it before going further.

Commit 4 answers the caching question by READING langchain-anthropic's
source in a scratchpad venv and citing file:line. Do not add
langchain-anthropic to the backend.

Before Commit 5's paid run, re-run the corpus block in §0 and abort if
any number has moved — the whole phase is a join against rows written on
2026-09-03 against that exact corpus.

Constraints: no real company or human names anywhere. Update
requirements/ROADMAP.md in the commit that changes a status. Draft each
commit message to _commit_msgs/ and wait for approval; never push.
```
