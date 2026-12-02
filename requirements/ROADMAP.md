# Roadmap — phases, steps, progress

**Start here.** This file holds status and nothing else — no reasoning, no
design, no argument. That is the rule that keeps it from rotting into a fourth
long document that disagrees with the other three.

| you want to know | read |
|---|---|
| where we are, what's next | **this file** |
| every design doc, numbered, with what it is | [`README.md`](./README.md) |
| *why* the sequence is what it is | [`strategy.md`](./strategy.md) |
| how to build the current phase | `phase_<n>_plan.md` |
| how to build the current feature | `NNN_<slug>.md` — numbered from `026`; each opens with "Resume here" and a session prompt |
| what we might do, unsequenced | [`TODO_features.md`](./TODO_features.md) |
| how a note becomes chunks and proposals | [`013_processing_pipeline.md`](./013_processing_pipeline.md) |
| how Granola sync behaves | [`granola_integration.md`](./granola_integration.md) |
| what shipped | [`../CHANGELOG.md`](../CHANGELOG.md) |

A backlog item stops being a laundry-list line when it is **sequenced into a
phase** — at that point it appears here with a status.

**Update this in the commit that changes a status**, never as a tidy-up pass.
Same rule as the `schema.sql` ↔ `models.py` ↔ `api.ts` mirror, and for the same
reason: a status file maintained separately is a status file that lies.

`✅ done · 🔶 in progress · ⬜ not started · ⏸ deferred (with a trigger)`

## Next up (set 2026-11-25; draft → send pulled forward 2026-11-30)

1. ~~**E3 — the sweep and the status brief**~~ ✅ 2026-12-01 —
   [`026_sweep_and_status_brief.md`](./026_sweep_and_status_brief.md)
2. **Draft → approve → send** — a follow-up suggestion becomes a draft to
   review, edit and send from the app; sent mail returns through Gmail sync,
   so the record updates itself. Pulled forward: the first sweep's five
   follow-ups were all right, and every one meant leaving the app to act.
   [`027_draft_send.md`](./027_draft_send.md) — S1 (the flow) and S2 (Gmail
   drafts no longer stored) done; S3, the send credential, next.
3. **Triage rows expand** — full email, sender, thread, without leaving the app
4. **E3b — revisit companies** as the multi-agent demo (needs a careers-page tool)
5. **Phase F** — the E3 / E3b agent on LangGraph; an MCP server for the read
   tools after it

Later, each on its own trigger: I4, 2.5 (unless 026 pulls it forward),
I3d-5, multi-user. Process changes (spec-driven docs) wait until
that process has settled elsewhere.

---

## Phase A — data plumbing · `v0.3.0` ✅

Nothing AI works well without these. Plan: [`004_phase_a_plan.md`](./004_phase_a_plan.md)

- ✅ `companies` table — company-level facts shared across roles
- ✅ JD ingest — save `jd_url`, fetch and store `jd_text`
- ✅ Auto-match on sync — folder name → opportunity, or propose a new one
- ✅ Reference documents — the user's own resume/skills, via Granola

---

## Phase B — extract and approve · `v0.4.0` ✅

**The concept: structured output.** An LLM reads what was already said and
proposes field values; a human decides; the service layer writes.
Plan: [`005_phase_b_plan.md`](./005_phase_b_plan.md) · Cost work:
[`006_phase_b_model_cost.md`](./006_phase_b_model_cost.md)

- ✅ 1 — the extraction seam (`services/extract.py`, evidence quotes, no writes)
- ✅ 2 — proposals + the human gate (migration `0007`, per-field accept/reject)
- ✅ 3 — the retroactive pass (`app.extract_all`, Batch API, resumable)

Measured: 93 notes for **$1.98**, 193 accepted / 4 rejected.
`companies.blurb` 0 → 31 of 44; `work_mode` 16 → 41.

---

## Phase C — streaming → scope → retrieval · `v0.5.0` 🔶

**Three concepts, in order: streaming (SSE), scope, then embeddings and
retrieval — with the first two as the control group the third is measured
against.** Plan: [`007_phase_c_plan.md`](./007_phase_c_plan.md)

- ✅ 1 — assembly seam + the question set, written first
- ✅ 2 — the streamed prep brief (SSE, typed frames, cached prefix)
- ✅ 3 — corpus chat, scoped and cached (migration `0008`)
- ✅ 4 — the eval harness, built *before* retrieval existed
- ✅ 5 — chunking + embedding (migration `0009`, 1,122 chunks)
- ✅ 6 — vector retrieval behind the `Retriever` seam
- ✅ recall measured — **92% @5**, and `@10` bought nothing, so `k=5`
- ✅ both arms run — cost, latency, groundedness
- ⏸ **blind correctness scoring** — sheet generated, 40 answers, never scored.
  Superseded 2026-09-17: the corpus moved and the context gained the ledger, so
  those answers describe a configuration that no longer exists and cannot be
  joined to D's. Correctness is measured on D's three-arm sheet instead
  (`008_phase_d_plan.md`, amendment §4)
- ✅ RAG reachable from the chat UI (per-question toggle)
- ✅ CHANGELOG release entry + tag `v0.5.0`

Measured: retrieval sent **85% less context and cost more** ($8.91 vs $8.61) —
it defeats prompt caching by making every prefix unique. It **halves latency**
(12.4s vs 26.1s to first token). Groundedness is a wash (0.73 vs 0.74).

---

## Phase D — the framework pass ⏸ *(deferred 2026-10-06)*

**Re-implement Phase C's retrieval on LangChain.** Same feature, one level of
abstraction up, scored on the same question set through the same harness — which
is why C built the `Retriever` protocol and keyed results by
`(run_id, question_id, arm)`. Plan: [`008_phase_d_plan.md`](./008_phase_d_plan.md)

- ✅ plan it (`008_phase_d_plan.md`)
- ✅ 0 — corpus repair, forced by the precondition failing
  ([`009_phase_d_baseline.md`](./009_phase_d_baseline.md))
- ✅ 0b — the pipeline ledger: corpus chat could not see any opportunity's
  status, so category D was unanswerable in every arm
  ([`011_pipeline_ledger.md`](./011_pipeline_ledger.md)). Lands before 5, in all arms
- ⏸ 1 — stable blind labels, before D's own sheet is generated
- ⏸ 2 — LangChain retriever satisfying the existing protocol, gated on
  identical chunk ids
- ⏸ 3 — the scope pre-filter, asserted rather than trusted
- ⏸ 4 — the caching question, answered by reading the framework's source
- ⏸ 5 — **re-run all three arms together.** C's results cannot be joined to:
  the corpus moved, both arms read the `notes` table, and the context now
  carries the ledger
- ⏸ 6 — write up what the abstraction bought and where it got in the way

Measured while planning: `langchain-core` is **already** a backend dependency
(via `voyageai`); the narrow swap adds **4 packages**, the `langchain` umbrella
6 more.

**The plan's frozen-corpus precondition failed before Commit 1 started** — this
is a live job search and the database moves daily. 101 notes and 1,122 chunks at
planning; 115 notes at repair. Step 0 closed the gap the drift exposed: Granola's
typed notes were never ingested, and a stale-chunk defect hid half the notes
whose text had changed. Sync stays LIVE until Commit 4; the freeze is one
sitting immediately before Commit 5, not the whole phase — reasoning in
[`009_phase_d_baseline.md`](./009_phase_d_baseline.md) §7.

**Deferred 2026-10-06, after 0 and 0b shipped.** Not abandoned and not blocked —
the freeze was never the obstacle. The plan's own §1 concedes the narrow swap
**cannot move Phase C's headline finding**, so what remains buys a third-arm
measurement and a write-up rather than a capability, and it ends in a paid run.
Phase E buys a capability the app does not have. Reasoning and the constraint
that keeps D resumable: [`012_phase_e_plan.md`](./012_phase_e_plan.md) §0.

Fires again on any of:
1. A framework question lands in work that actually needs answering, rather than
   in a plan written in advance.
2. **Retrieval needs changing for its own reasons** — multi-query, reranking, a
   second store. That is the pain a framework is supposed to absorb, and Phase E's
   agentic retrieval may well create it. Build raw, feel the limit, then adopt.
3. The corpus is stable enough that one freeze sitting is convenient rather than
   disruptive.

**The constraint while deferred:** Phase E must not touch `chat.build_context`,
the `chunks` table, or `embedding_version`. All three arms read them, so an edit
there turns "resume D" back into "re-plan D".

---

## Phase E — agents · tool use 🔶

**The concept: tool use.** Structured output let the model fill a shape we chose;
tool use lets it decide which function to call and read the result before deciding
again. Structured output → tool use → agents, in that order (`strategy.md` §5).
Plan: [`012_phase_e_plan.md`](./012_phase_e_plan.md)

Step 0 exists because measuring the corpus for Phase D turned up three holes in
the processing pipeline — reasoning and the task-queue design in
[`013_processing_pipeline.md`](./013_processing_pipeline.md).

- ✅ 0a — extraction can see `body`, and has `JD_URL` / `JD_TEXT` fields.
  `build_source_text` omitted the text the human typed, so pasted JDs were
  unreachable: `jd_url` is populated on **9 of 72** opportunities. Also forced
  migration `0010` — a long `jd_text` could not be rejected (btree size cap)
- ✅ 0b — backfill by hand, once. Embedding: 56 notes, 0 outstanding.
  Extraction scoped to the 17 open opportunities (31 notes, ~$1.08): 73 pending
  proposals, `jd_url` coverage on open roles 2 → up to 8 of 17. The skipped
  notes stay at v1 by decision; 0c's extraction cutover keeps them there
- ✅ 0c — per-unit `embed_note` / `extract_note`, a `tasks` table, a polling
  worker in `make dev`. **Closes the queue/worker decision** (`strategy.md`
  §4). The worker derives its own tasks from `notes` (no enqueue, no separate
  reconciler) and arms each retry at claim time — `013_processing_pipeline.md` §7
- ✅ 1 — the tool loop: tiered read-only tools (list → index → detail, plus
  search), iteration cap, per-run allowlist, every step traced. Tasks: "what
  should I do this week?" and interview prep
  - ✅ 1a — backend: six read tools + dispatcher, the loop, migration `0012`
    (`agent_runs`, `agent_steps`), `POST /api/agent/runs` (SSE)
  - ✅ 1b — `/agent`: each tool call shown as it happens; a partial run never
    reads as a finished one. Typechecked; first seen rendering on the first
    live run
  - ✅ first live run, "this week": 6 model calls, `completed`, ~$0.20, 38s;
    read 5 of 49 opportunities, summaries only, no transcripts
  - ✅ interview prep run, measured against the Phase C brief on the same
    opportunity: agent $0.27 / 7 calls / 42s from summaries; brief $0.42 / 1
    call / 53s from every transcript. Both useful, different emphasis
    ([`012_phase_e_plan.md`](./012_phase_e_plan.md) § Measurement). Briefs are now
    stored with a fingerprint of what they read (migration `0013`), so the
    comparison survives the page
  - ✅ `company` filter on `list_opportunities` — the prep run read the whole
    pipeline list (19.6K chars) to find one employer
  - ✅ 1c — run history: list past runs, open one to replay its steps — with
    each tool result's text and each model call's tokens, which live hides
- ✅ 0d — rename the pre-interview stages: `applying` → `applied`, `applied` →
  `screening` (migration `0014`, order-tested; CHANGELOG says how to read older
  docs)
- ✅ 2 — write tools behind a human gate: `propose_field_change` and
  `suggest_action` (`agent_suggestions`) — the agent cannot change pipeline
  state by construction
  - ✅ built: migration `0015`, both tools, the suggestion panel on the
    opportunity page and `/agent`
  - ✅ first live runs: 6 suggestions filed, 6 done (Phase B: 193 accepted /
    4 rejected); the repeat run skipped all five already done. One run hit
    the cap with no answer, so the last call is now made with tools off and
    the cap is 10 ([`012_phase_e_plan.md`](./012_phase_e_plan.md) Commit 2)
- 🔶 ingest — email + calendar, read-only: job-related mail and upcoming
  meetings synced and matched to opportunities, plus read tools for them.
  Before 3, because the sweep's "quiet" rule counts email and today almost none
  is in the database ([`015_email_calendar_ingest.md`](./015_email_calendar_ingest.md);
  build plan [`016_email_calendar_plan.md`](./016_email_calendar_plan.md))
  - ✅ I1 — Google auth: read-only consent flow, `make google-auth` /
    `google-whoami`, verified live. The refresh token does expire after 7
    days in Testing (2026-10-29); whether publishing the project lifts it is
    untried
  - ✅ I2 — measured on real headers, nothing stored: 668 admitted, clean
    matches after three precision fixes; job-board admission dropped and
    thread expansion added for I3; D3 stays model-free
  - 🔶 I3 — Gmail sync, triage lifecycle and page
    - ✅ I3a — backend: migration 0016, `sync_gmail` + `fetch_email_body`
      task kinds, triage API; re-query instead of a history cursor
    - ✅ I3b — Mail page (sync status, triage), synced mail on the timeline
      with move / personal
    - ✅ I3c — domain learned only from an employer's own domain, a
      `contact_name` rung, contact addresses learned by name; Attach new,
      Pass (`not_interested`), sorted picker with closed roles, Delete;
      remove a contact from one opportunity, shared-contact warning on Edit
    - 🔶 I3d — the worker survives a database restart; sync staleness on
      the Mail page; mail the owner sends admitted and routed by recipient
      domain; triage shows the recipient of sent mail. `make dev` logs to
      `logs/` ✅; loop survives a DB outage (I3d-0) ✅; a scheduler's
      address is never learned as a person's (I3d-6, P5) ✅; staleness
      flag on the Mail page, shared with the agent (I3d-1 ✅, 026 S3); `in:sent`
      measured (I3d-3): 0 of 273 missing today ✅, so the `sent` admission
      rule is deferred with a trigger (I3d-4 ⏸)
      ([`017_mail_direction_fix.md`](./017_mail_direction_fix.md))
    - 🔶 I3e — merge a duplicate opportunity into the keeper (every child
      table re-pointed, fill-when-empty fields, folder mapping carried over);
      warn at create time when the company + POC already has an open role
      ([`018_opportunity_merge.md`](./018_opportunity_merge.md))
  - ⬜ I4 — calendar events
  - 🔶 I5 — agent read tools for mail and upcoming meetings, **direction-aware**:
    ledger splits last inbound / last outbound and `days_quiet` counts from
    inbound (I5-1 ✅; chat keeps a combined column); `list_opportunities`
    returns both dates and `ball_in_court` (I5-2 ✅); follow-up suggestions
    re-arm on inbound only (I5-4 ✅); the prompt judges a follow-up by
    `days_since_outbound` when it is the employer's turn (I5-5 ✅);
    `list_emails` / `get_email`, and email evidence on suggestions (I5-3 ✅, 026 S4)
    ([`017_mail_direction_fix.md`](./017_mail_direction_fix.md) P3)
- ⬜ draft → approve → send: drafts filed as suggestions, sent only by the
  endpoint a person's approval calls, on its own send-capable token
  (`016_email_calendar_plan.md` §5). **Next** — 3 is done (2026-12-01);
  [`027_draft_send.md`](./027_draft_send.md)
- ⬜ 2.5 — `opportunity_summaries`, a `summarize_opportunity` task kind, and a
  `get_summary` tool
- ✅ 3 — the autonomous sweep, as a task kind on the 0c worker, triggered by
  a button on `/agent` or local `cron` (`make sweep`), output as suggestions.
  S1–S6 done (run 12: 5 of 5 right; run 13 from the button: one wrong
  framing, three mail findings in `TODO_features.md`). Forces a definition of "quiet" that
  `6fbc0e8` left open on purpose. Now with the status brief, re-planned in
  [`026_sweep_and_status_brief.md`](./026_sweep_and_status_brief.md)
- ⬜ triage rows expand — full email, sender and thread on the Mail page
- ⬜ 3b — orchestrator + sub-agents, measured against 3 rather than assumed
  better. Demo task open: per-opportunity sweep, skills gap, or (proposed
  2026-11-25) revisiting companies for new roles that fit

Tool set and the 0d / 2 / 2.5 additions:
[`014_agent_goals_and_tools.md`](./014_agent_goals_and_tools.md) (folded in 2026-10-14).

**Not in this phase:** deployment (no feature needs it — `cron` is a scheduled
trigger), a broker, a framework (Phase D for
retrieval, Phase F for agents).

---

## Phase F — the agent framework pass ⬜

**Re-implement the E3 / E3b sweep on LangGraph**, over the same tools, and
compare against the hand-built version. Starts after E3b; not gated on Phase D.
Plan: [`012_phase_e_plan.md`](./012_phase_e_plan.md) "After this phase"

- ⬜ plan it — open: LangGraph only, or a LangChain `create_agent` pass too

---

## Cross-cutting, deferred with triggers ⏸

Each of these has its reasoning and its trigger recorded where it was decided —
this is only the index.

- ⏸ **Source authority as a precedence rule** — fires when JD ingest and
  extraction compete for the same column (`TODO_features.md`)
- ⏸ **Blurb merge** — needs entity resolution first; the assembly it wanted
  shipped in C Commit 1 (`TODO_features.md`)
- ⏸ **Note stage field** — `occurred_at` ordering is the free approximation
  (`strategy.md` §7)
- ⏸ **dev/prod database split** — four triggers listed (`strategy.md` §8)
- ⏸ **Backup on data growth, not just DDL** — needed manually four times now
- ⏸ **Frontend test runner** — `lib/stream.ts` is the first FE code with
  algorithmic content (`TODO_features.md`)
- ⏸ **ANN index for pgvector** — at ~100K chunks; 1,122 today
- ⏸ **Terminology sweep** — mechanical, deferred to avoid burying real changes

---

## Known loose ends

- ✅ **README sweep** (2026-11-09) — rewritten around what shipped; the
  Granola integration notes moved to
  [`granola_integration.md`](./granola_integration.md)

- `backup/pre-scrub` branch still holds pre-rewrite history with a scrubbed
  company name. `git branch -D backup/pre-scrub` finishes the job.
- B-01's `expected_note_ids` were grepped from transcripts only and missed a
  summary-only mention, so 92% recall is a slight under-count of the denominator.
