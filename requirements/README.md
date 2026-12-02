# requirements/ — index

Every design document in this folder, with what it is and where it stands.
**Current status and what's next live in [`ROADMAP.md`](./ROADMAP.md)**; the
"status" column here says only whether a document is still being worked from,
or is kept as the record of a decision.

Plans and decision records are kept as written. A plan written in August
describes the code as it was in August; read it for the reasoning, and read
the code or ROADMAP for the current state.

## Living documents

Unnumbered: each spans the whole project rather than one piece of work.

| document | what it is |
|---|---|
| [`ROADMAP.md`](./ROADMAP.md) | phases, steps and status. **Start here** |
| [`TODO_features.md`](./TODO_features.md) | the backlog: everything not yet sequenced |
| [`PRD.md`](./PRD.md) | the original product spec (MVP) and its decision history |
| [`strategy.md`](./strategy.md) | strategy and sequencing: what to RAG and when, no queue yet, extractor over parser, one role per opportunity, mechanism before abstraction |
| [`granola_integration.md`](./granola_integration.md) | how Granola sync behaves, verified against the live API |

## Plans and decision records

Numbered `NNN_slug.md`, oldest first: each was written for one piece of work —
a phase, a feature, a fix or a spike. `019`–`025` are unused: `026` was
numbered before the older documents were. The "formerly" column is for reading
commit messages from before 2026-12-01, which cite the old names.

| # | document | formerly | what it is | status |
|---|---|---|---|---|
| 001 | [`001_spike_findings_granola.md`](./001_spike_findings_granola.md) | `spike_findings_granola.md` | Granola API spike: what the public API returns | record; superseded in places by a 2026-08-15 re-probe and `granola_integration.md` |
| 002 | [`002_granola_sync_fix.md`](./002_granola_sync_fix.md) | `granola_sync_fix.md` | Granola sync diagnosis and fix | done 2026-08-13 |
| 003 | [`003_rag_kickoff.md`](./003_rag_kickoff.md) | `rag_kickoff.md` | corpus measurements before any retrieval design | record; superseded by `strategy.md` and 007 |
| 004 | [`004_phase_a_plan.md`](./004_phase_a_plan.md) | `phase_a_plan.md` | Phase A — data plumbing | done · `v0.3.0` |
| 005 | [`005_phase_b_plan.md`](./005_phase_b_plan.md) | `phase_b_plan.md` | Phase B — extract and approve | done · `v0.4.0` |
| 006 | [`006_phase_b_model_cost.md`](./006_phase_b_model_cost.md) | `phase_b_model_cost.md` | Phase B model choice and cost arithmetic | record |
| 007 | [`007_phase_c_plan.md`](./007_phase_c_plan.md) | `phase_c_plan.md` | Phase C — brief, chat, and measured retrieval | done · `v0.5.0` (blind scoring deferred) |
| 008 | [`008_phase_d_plan.md`](./008_phase_d_plan.md) | `phase_d_plan.md` | Phase D — retrieval re-implemented on LangChain | deferred 2026-10-06, with triggers |
| 009 | [`009_phase_d_baseline.md`](./009_phase_d_baseline.md) | `phase_d_baseline.md` | Phase D's frozen-corpus precondition, and what the eval harness measures | record |
| 010 | [`010_no_response_column.md`](./010_no_response_column.md) | `no_response_column.md` | No Response replaces Negotiating in the funnel | done |
| 011 | [`011_pipeline_ledger.md`](./011_pipeline_ledger.md) | `pipeline_ledger.md` | the pipeline ledger: structured state for chat and the agent | done |
| 012 | [`012_phase_e_plan.md`](./012_phase_e_plan.md) | `phase_e_plan.md` | Phase E — tool use, then agents | **active** |
| 013 | [`013_processing_pipeline.md`](./013_processing_pipeline.md) | `processing_pipeline.md` | how a note becomes chunks and proposals; the task worker | done (migration `0011`) |
| 014 | [`014_agent_goals_and_tools.md`](./014_agent_goals_and_tools.md) | `agent_goals_and_tools.md` | agent goals worked back to a tool set | folded into 012, 2026-10-14 |
| 015 | [`015_email_calendar_ingest.md`](./015_email_calendar_ingest.md) | `email_calendar_ingest.md` | email and calendar ingest: why, and the design questions | record; the plan is 016 |
| 016 | [`016_email_calendar_plan.md`](./016_email_calendar_plan.md) | `email_calendar_plan.md` | email and calendar ingest — build plan | **active**: Gmail built; calendar (I4) not started |
| 017 | [`017_mail_direction_fix.md`](./017_mail_direction_fix.md) | `mail_direction_fix.md` | mail direction: owner's mail vs. the employer's | mostly built; P4 open, P2's rule deferred |
| 018 | [`018_opportunity_merge.md`](./018_opportunity_merge.md) | `opportunity_merge.md` | merge a duplicate opportunity | M1, M2 built; M3 (create-time warning) open |
| 026 | [`026_sweep_and_status_brief.md`](./026_sweep_and_status_brief.md) | — | the pipeline sweep and the status brief | done 2026-12-01 |
| 027 | [`027_draft_send.md`](./027_draft_send.md) | — | draft, approve, send | **active**: S1, S2 done |

Also formerly here: `next_steps.md` is now `strategy.md`; `possible_app_flow.md`
(an app-flow brainstorm, resolved 2026-10-06) was removed on 2026-12-01, and
everything it left open is in `TODO_features.md` or `027`.
