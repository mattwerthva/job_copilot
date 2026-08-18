# Where we are, and what to build next

**Written 2026-08-16**, after the Granola sync work landed and Matt attached the
backlog by hand. Priorities as stated: **1) useful to Matt, 2) possibly a
marketable product, 3) AI learning** — assessed in that order.

Backlog lives in [`TODO_features.md`](./TODO_features.md). Corpus measurements in
[`rag_kickoff.md`](./rag_kickoff.md). Decision history in [`PRD.md`](./PRD.md) §12.

---

## 1. Where we are

| | 2026-08-14 | 2026-08-16 |
|---|---|---|
| opportunities | 17 | **40** |
| notes attached to an opportunity | 7 | **55** |
| unattached (inbox) | 55 | **7** |
| opportunities with `jd_text` | 1 | **3** |
| notes with a transcript | 60 | 60 |

The ingest pipeline is done and the data is connected. Two days ago the blocker
was that nothing was attached to anything; Matt fixed that manually. **The corpus
is now genuinely usable**, and the next constraint has moved.

### The new constraint: we know a lot about the conversations and almost nothing about the job

- **`jd_text`: 3 of 40.** Every gap-analysis question — *what does this JD want
  that I don't have* — is unanswerable without it.
- **Nothing about Matt is stored at all.** No resume, no skills, no salary floor,
  no direction. Half of every question he wants answered is *"…that I don't have"*
  and *"…what I'm seeking"*, and the system has no representation of either.

This is now the binding constraint, not model choice and not retrieval. **The AI
cannot reason about a comparison when only one side exists.**

---

## 2. What Granola can't do, and why that's the opening

Granola is structurally **per-meeting**. It summarizes one conversation well. It
cannot see across them, which means it cannot tell Matt:

- this is round 3 with Oyster, and rounds 1–2 both circled systems-design depth
- you've been asked about fintech experience in four interviews across three
  companies — that's a pattern, not an incident
- whether outcomes cluster at a particular interview stage
- across 40 opportunities, the same missing skill keeps recurring

Teal has the resume and the posting but never heard the conversation. Granola
heard the conversation but forgets it by the next one. **job_copilot is the only
place both exist**, which makes *longitudinal, cross-opportunity reasoning* the
defensible layer — and it happens to be exactly the list of questions Matt wrote.

**Corollary:** don't rebuild per-meeting summarization. Granola wins that and it
isn't the interesting part. Build the layer above it.

---

## 3. What should we RAG?

Candidates raised: notes, transcripts, summaries, emails, JDs, company blurbs,
resume/skills. The honest answer for **today's** data:

### The working set fits in a context window

| scope | size |
|---|---|
| largest single opportunity (7 meetings) | **~34K tokens** |
| all 61 summaries, entire portfolio | **~30K tokens** |
| every transcript we hold | ~230K tokens |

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
2. **The corpus outgrows the window** — roughly 4–5× today, or once emails and
   full JD text land.
3. **Cost/latency of stuffing** becomes annoying at the frequency he actually uses it.

Trigger 1 is the likely one, and it argues for embedding **transcript chunks**
specifically, since that's the content that can't be sent whole and where the
detail lives. Summaries are already dense enough to pass verbatim.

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

**Not yet — and the reason is worth stating precisely**, since job descriptions do
ask for this.

A queue earns its place when work is (a) slow enough to break a request cycle,
(b) failure-prone enough to need retries, or (c) bursty enough to need smoothing.
Today's ingest is ~60 documents, on-demand, from a button Matt presses, taking
~25 seconds. None of the three applies.

What *does* apply, and is worth building now because it's cheap:

- **Idempotent, resumable processing.** Already the pattern — `force_refresh`
  exists precisely because reprocessing must be re-runnable when the pipeline
  changes. That property, not the queue, is what makes a pipeline production-grade.
- **A processing-state column** (`embedded_at`, `embedding_version`) so "what still
  needs work?" is a query rather than a guess. This is the piece that makes a queue
  *easy to add later* and is useful without one.

When embedding moves to "on every sync, for every new note", the natural step is a
background task, then a real queue when concurrency or retries actually hurt. Going
straight to Celery/Redis for 60 documents is résumé-driven design — and being able
to *explain that judgment* interviews better than having built it.

---

## 5. Recommended sequence

**Phase A — close the data gaps (nothing AI works well without these)**

1. **JD ingest** — save `jd_url`, fetch and store `jd_text`. 3 of 40 today.
2. **Matt's profile** — resume, skills, salary floor, direction. Currently absent
   entirely; it's the other half of every question.
3. **Auto-match on sync** — folder name → existing opportunity, or propose a new one
   with company + POC pre-extracted. Folder leaf names already carry both.

**Phase B — the first real AI feature**

4. **Per-opportunity prep brief.** Assemble JD + transcripts + summaries + status
   history → one streamed Claude call. Answers "prep me for the next interview",
   "how did the last one go", "what's the gap". This is the highest-value thing in
   the whole backlog and needs no retrieval infrastructure.

**Phase C — cross-opportunity**

5. **Portfolio analysis** over all summaries (~30K tokens, single call): recurring
   gaps, repeated questions, where things stall, ranking, full-time vs contract.
   This is the part Granola structurally cannot do.

**Phase D — retrieval, when triggered**

6. Embed transcript chunks once trigger 1 or 2 in §3 fires. Add
   `embedded_at`/`embedding_version` at that point.

**Phase E — agents**

7. Tool-use over the pipeline; then the autonomous/monitoring ideas. This is also
   the natural place for a LangChain/LlamaIndex pass, where framework abstractions
   are actually load-bearing.

---

## 6. Notes on the learning goal (priority 3)

Phases A–C teach context assembly, prompt design, structured output, streaming,
and evaluation — which is closer to what "AI engineer" means in practice than a
naive RAG tutorial, and the raw RAG credential already exists in
`job_copilot_legacy`.

Worth keeping: *"I measured the corpus, found the working set fit in context, and
deliberately deferred RAG until detail-level retrieval justified it"* is a
stronger interview answer than *"I built RAG."* Senior hires are made on judgment,
not tool selection. The RAG work still happens here — just when the data earns it,
which makes the story real rather than decorative.

---

## 7. Open decisions

- **Where does a generated summary live?** `ai_summary` is Granola-owned and gets
  overwritten on re-sync by design. A generated one needs its own column or a
  provenance-aware ownership rule. `Source.LLM` already exists in the enum.
- **Is the profile (resume/skills) one row, or a document set?** Affects whether
  it's a table or part of the eventual `documents` table.
- **Embedding provider** — `job_copilot_legacy` used Voyage (Anthropic's
  recommended partner) with a local-model fallback. Reuse unless there's a reason
  not to; note the vector dimension is fixed at column-definition time.
