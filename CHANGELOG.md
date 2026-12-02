# Changelog

High-level increments, newest first. One entry per tagged version; the detail
lives in the commit messages and in `requirements/*.md`.

Versions are **capability milestones**, not releases: each tag marks the point
where a new idea started working end to end. The sequence is deliberate — one
concept per phase, and each capability is built directly before it is rebuilt on
a framework that abstracts it (`requirements/strategy.md` §6).

---

## Unreleased

*Phase E (agents) is in progress; its status is in
[`requirements/ROADMAP.md`](requirements/ROADMAP.md). Phase D is deferred.*
Plan: [`requirements/012_phase_e_plan.md`](requirements/012_phase_e_plan.md)

- **Extraction sees typed notes and JDs.** `build_source_text` now includes the
  note `body`, where pasted job descriptions and links live, and extraction
  gained `jd_url` / `jd_text` fields. Migration `0010` replaces a btree that a
  long `jd_text` exceeded.
- **The task worker (migration `0011`).** Per-note `embed_note` /
  `extract_note` tasks in a Postgres `tasks` table, drained by a polling worker
  started by `make dev`. Tasks are derived from data state rather than enqueued;
  a lease is armed at claim time and doubles per attempt; `attempts` fences a
  worker whose lease expired; extraction is capped per day. Design:
  [`013_processing_pipeline.md`](requirements/013_processing_pipeline.md) §7.
- **The agent tool loop (migrations `0012`, `0013`).** A hand-written loop over
  six read tools (list → detail → search), with a per-run allowlist and an
  iteration cap whose last turn is forced to answer with tools off. Every model
  call and tool result is stored in `agent_runs` / `agent_steps`; `/agent`
  streams the run over SSE and replays past runs. Prep briefs are stored with a
  fingerprint of what they read, so a brief and an agent run on the same
  opportunity can be compared.
- **Agent writes behind the human gate (migration `0015`).**
  `propose_field_change` files into the Phase B proposals table;
  `suggest_action` files into `agent_suggestions`. Neither tool can change
  pipeline state; a person accepts or dismisses each item.
- **Gmail ingest, read-only (migration `0016`).** OAuth with `gmail.readonly`
  (`make google-auth`); `sync_gmail` and `fetch_email_body` task kinds; rules
  that admit job-related threads and match them to opportunities by employer
  domain, contact address, then contact name; a Mail page for triage (attach,
  pass, mark personal) and synced mail on the timeline.
- **Worker resilience.** The worker survives a database outage (back off,
  resume) instead of exiting; failed attempts count against the daily
  extraction cap; `make dev` writes logs to `logs/<run>/`.
  Plan: [`017_mail_direction_fix.md`](requirements/017_mail_direction_fix.md) P1.
- **Mail has a direction.** "Days quiet" counts only from the employer's side;
  the agent sees whose turn it is (`ball_in_court`). Scheduler addresses are
  never learned as a person's.
  Plan: [`017_mail_direction_fix.md`](requirements/017_mail_direction_fix.md) P2–P5.
- **Merge a duplicate opportunity** into the keeper, with a dry-run preview;
  nothing attached is lost.
  Plan: [`018_opportunity_merge.md`](requirements/018_opportunity_merge.md).
- **Agent reads a stage in one call, and reads mail.** `review_pipeline`,
  `list_emails` / `get_email`, email evidence on suggestions, a stale-mail
  flag, and a "Status brief" button.
  Plan: [`026_sweep_and_status_brief.md`](requirements/026_sweep_and_status_brief.md).
- **The pipeline sweep.** An unattended agent run as a worker task: rules pick
  the quiet roles, the model files suggestions through the gate. Triggered by
  "Run sweep" or `make sweep` on cron; 3 runs/day.
  Plan: [`026_sweep_and_status_brief.md`](requirements/026_sweep_and_status_brief.md).
- **Gmail drafts are not stored (migration `0017`).** First step of
  draft → send. Plan: [`027_draft_send.md`](requirements/027_draft_send.md).
- **Housekeeping.** Frontend mock fallbacks and build-scaffolding comments
  removed; `LICENSE` drops "confidential".
- **Stage rename (migration 0014).** `applying` → `applied`, `applied` →
  `screening`. **Reading older material:** in docs, commit messages and the
  Phase C/D eval sheets from before 2026-10-15, `applied` means today's
  `screening` (a human has been in touch) and `applying` means today's
  `applied` (submitted, no contact yet). Those texts are not rewritten.

---

## v0.5.0 — Phase C: streaming, scope, and measured retrieval

*Three mechanisms in a fixed order, with the first two serving as the control
group the third is measured against — and the measurement says something
different from what everyone expects.*
Plan: [`requirements/007_phase_c_plan.md`](requirements/007_phase_c_plan.md)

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
- **Commit 5 — chunking and embedding.** `strategy.md` §3's recommended
  turn-boundary chunking is **wrong, and the corpus is what says so**: 4,009
  turns, median 90 chars, max 30,326 — too small in the common case and too
  large in the tail, simultaneously. Packing with one turn of overlap yields
  **1,122 chunks, median 1,419 chars, p95 1,989**. Three bugs were caught by the
  plan's own "how will we know this was wrong" checks rather than by review.
- **Commit 6 — retrieval.** Vector search with scope as a *pre*-filter, and the
  retriever behind a `Retriever` protocol so Phase D's LangChain pass is a join
  over runs rather than a rewrite.

**Measured on the live corpus, 2026-09-03** — 20 questions, both arms, `k=5`:

| | context sent | cost | groundedness | first token | total |
|---|---|---|---|---|---|
| stuff everything | 1,069,908 chars | **$8.61** | 0.74 | 26.1s | 42.9s |
| retrieve | 162,345 chars | **$8.91** | 0.73 | **12.4s** | **26.5s** |

**Retrieval sent 85% less context and cost more**, and the mechanism is exact:
it hit the cache **0 times in 20** against the stuffing arm's **14 of 20**. A
per-question context is a per-question prefix, so every retrieval request is a
cache *write* at 1.25× where stuffing writes once and reads thirteen times at
0.1×. **Retrieval defeats prompt caching by construction** — the plan predicted
the direction and understated it.

What retrieval wins is **latency**, and not narrowly: half the time to first
token. That is the trade this corpus actually offers.

- **Retrieval recall: 92% @5**, and `@10` was identical — so `k=10` was paying
  for context that never changed an answer, and `k=5` is the setting. The single
  miss needs the *profile* to formulate the query, which no chunking change
  fixes.
- **The chunking the strategy doc recommended was wrong, and the corpus said
  so:** 4,009 turns, median 90 chars, max 30,326 — too small in the common case
  and too large in the tail, at once. Three bugs were caught by the plan's own
  falsification checks rather than by review.
- **The groundedness checker was scoring its own artifacts** at 0.57; it paired
  quote *characters* across a long markdown answer, so the gaps between real
  citations were scored as citations. Fixed, re-scored offline: **0.74**.
- **Blind correctness scoring is outstanding** and deliberately human — an
  unvalidated LLM judge inside the measurement is an unmeasured instrument.

---

## v0.4.0 — Phase B: extract and approve

*The first real AI feature. A model reads what was already said and proposes
values; a human decides; the service layer writes.*
Plan: [`requirements/005_phase_b_plan.md`](requirements/005_phase_b_plan.md)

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
  `requirements/strategy.md` §3).
- Planned Phase B: [`requirements/005_phase_b_plan.md`](requirements/005_phase_b_plan.md).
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
Plan: [`requirements/004_phase_a_plan.md`](requirements/004_phase_a_plan.md)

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

Sequence and status live in [`requirements/ROADMAP.md`](requirements/ROADMAP.md).
Each capability is built on the raw SDK first, then re-implemented on a
framework and scored against the raw version on the same harness, so the
comparison is a measurement rather than an opinion.

| Phase | Scope |
|---|---|
| **E — agents** *(in progress)* | Calendar ingest, agent read tools for mail and meetings, drafted replies behind approval, then an autonomous sweep on the worker that files suggestions |
| **D — retrieval framework pass** *(deferred, with triggers)* | Phase C's retrieval re-implemented on LangChain behind the existing `Retriever` seam, scored as a third arm |
| **F — agent framework pass** | The Phase E sweep re-implemented on LangGraph over the same tools |
