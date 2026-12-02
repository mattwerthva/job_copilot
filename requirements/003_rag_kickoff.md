# RAG / Phase 4 — kickoff brief

**Not a design.** Facts a design conversation needs, plus the questions worth
deciding deliberately. Design decisions belong in the PRD (§10 Phase 4) once
made. Sequencing lives in [`next_steps.md`](./next_steps.md), which supersedes
this file where they disagree.

**Measured 2026-08-17** (fixture rows removed, corpus is all real).

---

## 1. What is actually in the corpus

| | count | notes |
|---|---|---|
| `notes` rows | 60 | all real; seed fixtures deleted |
| with `transcript` | 59 | the bulk of the corpus |
| attached to an opportunity | 53 | connected — was 7 |
| with a Granola folder | 53 | `{company} - {POC}` |
| `opportunities` | 41 | 38 distinct companies |
| with ≥1 note | 32 of 41 | |
| with `jd_text` | **3** | PRD names this a retrieval source; it's near-empty |
| `emails` | 4 | manual entry only |

**Volume:**

| | chars | ≈ tokens |
|---|---|---|
| all transcripts | 919,905 | ~230K |
| all summaries | 120,473 | ~30K |

Transcript length: **median 10,678**, max 80,552 chars. The median meeting is
~2.7K tokens, the largest ~20K — comfortably chunkable, but *not* embeddable
whole at the top end.

### The structured fields are mostly empty — and the values are in the transcripts

| field | filled (of 41) |
|---|---|
| job_title | 14 |
| salary | 7 |
| jd_url | 4 |
| jd_text / jd_blurb | 3 |
| location | 3 |
| company_url | **2** |

This is the single most important fact for planning. Salary, title, and work
mode were *discussed on the calls* and sit in the transcripts we already hold —
they are simply not in columns. **Extraction, not retrieval, is what unlocks
them**, and it works retroactively over all 59 notes.

## 2. Shape of the text

Transcripts are stored as merged speaker turns, timestamps dropped:

```
Them: Hey Matt.

Me: Hello, how are you?

Them: Just as a sanity check — how do I pronounce your name?
```

- Labels are only `Me` / `Them`. Granola's API carries attribution, not names,
  so a transcript cannot tell you *which* interviewer said something.
- Blank-line-separated turns are a natural chunk boundary.
- Quality varies: several notes are test recordings ("Test test.", 14 chars).
  Short transcripts are noise, not signal — worth a floor.
- `ai_summary` is markdown (`# Heading`, `- bullet`) — already structured, and
  roughly 8× denser than the transcript it came from.

## 3. Known gaps

- **Granola reshapes whatever you type.** The API returns only
  `summary_markdown` / `summary_text`, which are Granola's *interpretation*, not
  your literal words. A typed "template" note comes back restructured under
  Granola's own headings. **Consequence: never build a field-parser that assumes
  a fixed typed format — it will break.** An LLM extractor over the summary is
  robust to the reshaping and is the right tool. (Verified 2026-08-17 against a
  real Tracker note.)
- **Notes never recorded are not exposed at all.** Hand-typed notes with no
  recording are invisible to the API — the folder exists, the note does not.
  Triggering a recording in Granola makes them sync. *Dated finding; re-probe
  before treating as permanent, per the SPIKE-1 lesson in PRD Amendment C.*
- **`jd_text` is effectively empty** (3 of 41). If job descriptions are meant to
  be a retrieval source, they need a way in first.
- **Nothing about Matt is stored** — no resume, skills, salary floor, or
  direction. Half of every question the product should answer is *"…that I don't
  have"* or *"…what I'm seeking"*, and that side does not exist yet.
- Emails are manual-entry only (4 rows), so that table is not yet a corpus.

## 4. What already exists to build on

- **Postgres 17 via the `pgvector/pgvector:pg17` image** — the extension is
  available; no DB swap needed. `CREATE EXTENSION vector` has not been run yet.
- **Alembic** — a `documents` table is a new revision (0004+). Hand-written raw
  SQL, no autogenerate. See CLAUDE.md.
- **The service-layer rule holds:** SQL lives only in `backend/app/services/`.
  An embedding writer is just another writer through the same layer — the
  `source` provenance column pattern (PRD §2.3) should extend to it.
- **No AI dependencies are installed yet.** No `anthropic`, no embedding client.
- **`force_refresh`** is the precedent for re-processing: when the pipeline
  changes, previously-processed rows need re-embedding, and nothing about the
  source data will have changed to signal it. Expect the same shape of problem.

## 4b. Sources vs. derivations — keep the line crisp

Candidate list raised in conversation: transcripts, summaries, JD text, company
blurb, **skills gap**, **role alignment**.

The last two are **not corpus — they are conclusions.** Sources get embedded;
derivations get *computed from* sources, stored, and re-derived when the sources
change (the lesson `force_refresh` already taught). Embedding your own
conclusions and retrieving them later is a "memory" pattern — a real technique,
a different system, and much later.

| retrieval **sources** | derived **outputs** |
|---|---|
| transcripts, summaries | skills gap |
| JD text, company blurb | role alignment / fit score |
| resume + skills profile | interview assessment, prep briefs |
| emails (once real) | cross-opportunity patterns |

## 5. Questions worth deciding, not defaulting

1. **What is a chunk?** A whole note, a summary, a fixed token window, or a
   speaker turn? The median transcript is ~2.5K tokens; the max is ~20K.
2. **Embed transcripts, summaries, or both?** Summaries are dense and already
   interpreted (lossy); transcripts are verbose and high-recall. Both means
   deciding how to rank across two very different densities.
3. **What question is retrieval actually answering?** "What did they say about
   comp at Acme?" (needs transcripts) is a different system from "which
   opportunities mentioned Kubernetes?" (summaries would do).
4. **Where does opportunity scoping happen** — a metadata filter on the vector
   search, or post-filter? 52 notes carry `external_folder_id`, and attached
   notes carry `opportunity_id`.
5. **Re-embedding trigger.** What happens when a transcript is refreshed by a
   sync, or when the chunking strategy changes?
6. **Which embedding model, and does the choice lock the schema?** Dimension is
   fixed at column-definition time.

## 6. Learning-goal constraint (CLAUDE.md, workspace)

> *"Build a concept raw first, then re-implement the same POC with the
> framework."*

RAG is the case that rule was written for. **Raw first** — embeddings API,
pgvector, retrieval loop, by hand — and only then a LangChain / LlamaIndex
variant, so the framework's abstractions can be judged against something felt.
Don't start with the framework.
