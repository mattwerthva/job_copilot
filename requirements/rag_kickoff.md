# RAG / Phase 4 — kickoff brief

**Not a design.** Facts a design conversation needs, measured 2026-08-15, plus
the questions worth deciding deliberately. Design decisions belong in the PRD
(§10 Phase 4) once made.

---

## 1. What is actually in the corpus

| | count | notes |
|---|---|---|
| `notes` rows | 62 | 61 Granola + 1 manual |
| with `transcript` | 60 | the bulk of the corpus |
| with `ai_summary` | 61 | Granola's markdown summary |
| with `body` (human-typed) | 2 | seed fixtures only — **see §3** |
| `opportunities` | 17 | |
| with `jd_text` | **1** | PRD names this a RAG source; it's almost empty |
| `emails` | 1 | manual entry only, MVP |

**Volume:**

| | chars | ≈ tokens |
|---|---|---|
| all transcripts | 919,871 | ~230K |
| all summaries | 119,230 | ~30K |

Transcript length: min 14, **median 10,353**, max 80,552 chars. So the median
meeting is ~2.5K tokens and the largest is ~20K — comfortably chunkable, but
*not* embeddable whole at the top end.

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

- **No human-typed text exists.** Granola's public API exposes only its AI
  output — verified 2026-08-15. `notes.body` is NULL on every Granola row. This
  matters because a human's own notes would be the highest-signal input; we
  don't have that lever. *Dated finding, worth re-probing — see the SPIKE-1
  lesson in PRD Amendment C.*
- **`jd_text` is effectively empty** (1 of 17). If job descriptions are meant to
  be a retrieval source, they need a way in first.
- Emails are manual-entry only, so that table is not yet a corpus.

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
