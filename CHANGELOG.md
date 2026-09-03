# Changelog

High-level increments, newest first. One entry per tagged version; the detail
lives in the commit messages and in `requirements/*.md`.

Versions are **capability milestones**, not releases: each tag marks the point
where a new idea started working end to end. The sequence is deliberate — one
concept per phase, and each capability is built directly before it is rebuilt on
a framework that abstracts it (`requirements/next_steps.md` §6).

---

## Unreleased — Phase C in progress

*Streaming, scope, and retrieval. The first two ship as working features; the
third ships as code with its measurement outstanding.*
Plan: [`requirements/phase_c_plan.md`](requirements/phase_c_plan.md)

- **Commit 1 — the assembly seam, and the question set written first.** One
  opportunity in, everything a model needs out; no LLM, no route, no UI.
  Measured against the live database: the largest opportunity renders to
  **58,649 real tokens** against a 1M window, so this is a `JOIN` and not a
  search. The question set is written *before* any of the three features exist,
  because a set written afterwards describes the output rather than testing it.
- **Commit 2 — the streamed brief (SSE).** The phase's new mechanism. Typed
  frames rather than raw text, because once the first byte flushes the status is
  already 200 and a failure can no longer be a 500 — so a stream that ends
  without a `done` is a failure by construction. Prompt caching verified rather
  than asserted: **10,022 tokens written on the first call, read on every one
  after**.
- **Commit 3 — corpus chat, scoped and cached.** Scope is two id arrays and a
  union, fixed at thread creation — which is what makes the cached prefix stable
  for a thread's life. Verified live: turn 2 sent **443 uncached tokens against
  19,851 served from cache**.
- **Commit 4 — the eval harness, built before retrieval exists.** Quality is
  three numbers fixed in advance: groundedness computed by reusing Phase B's
  evidence-quote check, retrieval recall@k, and *blind* human correctness.
  Deliberately not an LLM judge — an unvalidated judge inside the measurement is
  an unmeasured instrument.
- **Commit 5 — chunking and embedding.** `next_steps.md` §3's recommended
  turn-boundary chunking is **wrong, and the corpus is what says so**: 4,009
  turns, median 90 chars, max 30,326 — too small in the common case and too
  large in the tail, simultaneously. Packing with one turn of overlap yields
  **1,122 chunks, median 1,419 chars, p95 1,989**. Three bugs were caught by the
  plan's own "how will we know this was wrong" checks rather than by review.
- **Commit 6 — retrieval.** Vector search with scope as a *pre*-filter, and the
  retriever behind a `Retriever` protocol so Phase D's LangChain pass is a join
  over runs rather than a rewrite.

**Outstanding, and deliberately so:** the scored comparison. It needs the real
question set with expected answers written from the database *before* any model
sees them, a `VOYAGE_API_KEY` and the embedding backfill, and an evening of
blind scoring. Until those exist Phase C has built the instrument and not yet
taken the measurement — which is the honest state to record.

---

## v0.4.0 — Phase B: extract and approve

*The first real AI feature. A model reads what was already said and proposes
values; a human decides; the service layer writes.*
Plan: [`requirements/phase_b_plan.md`](requirements/phase_b_plan.md)

**Measured on the live corpus, 2026-09-02** — 93 notes read for **$1.98** total,
210 proposals, **193 accepted / 4 rejected**. What it filled:

| column | before | after |
|---|---|---|
| `companies.blurb` | **0** of 42 | **31** of 44 |
| `work_mode` | 16 of 51 | **41** of 53 |
| `source` | 18 of 51 | **45** of 53 |
| `job_title` | 22 of 51 | **44** of 53 |
| `salary` | 10 of 51 | **34** of 53 |
| `location` | 3 of 51 | **16** of 53 |

*(Two opportunities and two companies were created during the review, so the
denominators moved; the gains are not measured against a frozen base.)*

- **Separated the engineering record from the learning notes.** Decision docs
  here are written for maintainers; anything written for another reader moved to
  the parent workspace, which has no remote. See `CLAUDE.md` → *Who this repo's
  documentation is for*.
- **Re-sequenced the roadmap** so retrieval and chat come before the framework
  pass, and retired a RAG trigger that had become factually false (see
  `requirements/next_steps.md` §3).
- Planned Phase B: [`requirements/phase_b_plan.md`](requirements/phase_b_plan.md).
- **Phase B commit 1 — the extraction seam.** One note in, verified field values
  out, nothing written. Each value carries an evidence quote instead of a
  confidence score, and a value whose quote is not in the note is dropped: a
  quote is checkable by code and a number is not.
- **Phase B commit 2 — proposals and the human gate.** Extracted values land in
  `field_proposals` and are accepted or rejected **one field at a time**, with a
  before → after diff on the opportunity page. Accepting writes through the
  existing service layer, so the LLM is the fourth writer through the same door
  as the form, not a fifth path around it. A rejected value is never proposed
  again — the rejected row is the memory, and that rule is what keeps the panel
  worth reading.
- **Phase B commit 3 — the retroactive pass.** `python -m app.extract_all` reads
  the notes already in the database through the **Batch API**: half price, in
  exchange for latency nobody is waiting on. It is idempotent and resumable
  because each note is stamped only after its proposals commit, so "what still
  needs processing?" is a query rather than a progress file — and because the
  batch id is a durable handle, a crash after submission costs nothing instead
  of a second full-price pass.
- **The bulk pass is not a second extraction pipeline.** The Batch API replaces
  exactly one step; the prompt, the evidence check and the three suppression
  rules are the same functions the per-note button calls, so a proposal created
  overnight and one created by a click are the same row by construction.
- **`dropped` and `skipped` stay two numbers, and each names its field.** A drop
  is the model failing our evidence check; a skip is the check passing on a
  value nobody needs to decide about. One count cannot tell a working prompt on
  a settled pipeline from a hallucinating one on an empty pipeline — and the
  first live run proved the field name matters too, by failing to say which
  field it had suppressed.

---

## v0.3.0 — Phase A: data plumbing

*The gaps that had to close before AI features had anywhere to write.*
Plan: [`requirements/phase_a_plan.md`](requirements/phase_a_plan.md)

- **Companies are their own table.** Employer facts (site, blurb) live once, not
  once per role. An unknown employer is `NULL`, never a row named "TBD" — so six
  different unknown employers stay six independent rows.
- **Job descriptions can be ingested.** Paste is the primary path; fetching from
  a URL is best-effort and fails visibly. Measured: 2 of 4 real job boards return
  usable text, and one of those is a sign-in wall.
- **Opportunities remember the Granola folder they came from**, so the next note
  from a conversation proposes its own home instead of prompting a duplicate.
- **Long fields collapse.** Transcripts became readable in the app for the first
  time — they had been shipped to the browser and thrown away.
- Guardrails: real data can't be seeded or rebuilt, migrations back up first,
  and the repo is swept for personal data before every commit.

## v0.2.0 — Granola ingest, matured

*Turning a working sync into one that can be trusted unattended.*

- Sync cursor derives from the data, not the local clock.
- Upstream edits are applied, not merely badged as available.
- Transcripts and markdown summaries ingested; summaries render as markdown.
- The source folder and note URL are cached on every synced note.
- The test suite gets its own Postgres container, so tests can never touch real
  data.

## v0.1.0 — the MVP tracker

*A Teal-quality opportunity database with a meeting timeline.*

- FastAPI + psycopg + Alembic backend; React 19 + TS + Tailwind + TanStack Query
  frontend; Postgres in Docker.
- Opportunities, contacts, notes, emails, status history, and the funnel.
- Granola meetings sync into an inbox; a human attaches or dismisses each one.
- Opportunities are labelled `{company} - {primary POC}`, because early on the
  person is the thing that identifies the row.

---

## Planned

Each of these is one concept, and the order is the point — the mechanism is
learned before the abstraction over it.

| Version | Phase | Concept being learned |
|---|---|---|
| `v0.4.0` | **B — LLM extraction** | Structured output: a schema-constrained model call, proposals a human approves |
| `v0.5.0` | **C — retrieval + chat** | Embeddings, chunking, vector search — built raw, and measured against just stuffing the context |
| `v0.6.0` | **D — the framework pass** | The same retrieval feature re-implemented in LangChain / LlamaIndex, so the abstraction can be compared against the thing it abstracts |
| `v0.7.0` | **E — agents** | Tool use, then a loop the model drives |
