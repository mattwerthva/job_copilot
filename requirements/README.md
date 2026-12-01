# requirements/ — index

Every design document in this folder, oldest first, with what it is and where it
stands. **Current status and what's next live in [`ROADMAP.md`](./ROADMAP.md)**;
the "status" column here says only whether a document is still being worked
from, or is kept as the record of a decision.

Plans and decision records are kept as written. A plan written in August
describes the code as it was in August; read it for the reasoning, and read
the code or ROADMAP for the current state.

## Living documents

| document | what it is |
|---|---|
| [`ROADMAP.md`](./ROADMAP.md) | phases, steps and status. **Start here** |
| [`TODO_features.md`](./TODO_features.md) | the backlog: everything not yet sequenced |
| [`PRD.md`](./PRD.md) | the original product spec (MVP) and its decision history |
| [`granola_integration.md`](./granola_integration.md) | how Granola sync behaves, verified against the live API |

## Plans and decision records

Feature and phase documents are numbered `NNN_slug.md` from `026` on. The
older ones carry the number shown here and will be renamed to it; until then
each keeps its current filename, so existing links resolve. `021`–`025` are
unused: `026` was numbered before the older documents were.

| # | document | what it is | status |
|---|---|---|---|
| 001 | [`spike_findings_granola.md`](./spike_findings_granola.md) | Granola API spike: what the public API returns | record; superseded in places by a 2026-08-15 re-probe and `granola_integration.md` |
| 002 | [`granola_sync_fix.md`](./granola_sync_fix.md) | Granola sync diagnosis and fix | done 2026-08-13 |
| 003 | [`rag_kickoff.md`](./rag_kickoff.md) | corpus measurements before any retrieval design | record; superseded by 004 and 008 |
| 004 | [`next_steps.md`](./next_steps.md) | strategy: what to RAG and when, no queue yet, extractor over parser, one role per opportunity, mechanism before abstraction | record, 2026-08-16 → 10-07 |
| 005 | [`phase_a_plan.md`](./phase_a_plan.md) | Phase A — data plumbing | done · `v0.3.0` |
| 006 | [`phase_b_plan.md`](./phase_b_plan.md) | Phase B — extract and approve | done · `v0.4.0` |
| 007 | [`phase_b_model_cost.md`](./phase_b_model_cost.md) | Phase B model choice and cost arithmetic | record |
| 008 | [`phase_c_plan.md`](./phase_c_plan.md) | Phase C — brief, chat, and measured retrieval | done · `v0.5.0` (blind scoring deferred) |
| 009 | [`phase_d_plan.md`](./phase_d_plan.md) | Phase D — retrieval re-implemented on LangChain | deferred 2026-10-06, with triggers |
| 010 | [`phase_d_baseline.md`](./phase_d_baseline.md) | Phase D's frozen-corpus precondition, and what the eval harness measures | record |
| 011 | [`no_response_column.md`](./no_response_column.md) | No Response replaces Negotiating in the funnel | done |
| 012 | [`pipeline_ledger.md`](./pipeline_ledger.md) | the pipeline ledger: structured state for chat and the agent | done |
| 013 | [`phase_e_plan.md`](./phase_e_plan.md) | Phase E — tool use, then agents | **active** |
| 014 | [`possible_app_flow.md`](./possible_app_flow.md) | open app-flow questions | resolved 2026-10-06; open ideas moved to the backlog |
| 015 | [`processing_pipeline.md`](./processing_pipeline.md) | how a note becomes chunks and proposals; the task worker | done (migration `0011`) |
| 016 | [`agent_goals_and_tools.md`](./agent_goals_and_tools.md) | agent goals worked back to a tool set | folded into 013, 2026-10-14 |
| 017 | [`email_calendar_ingest.md`](./email_calendar_ingest.md) | email and calendar ingest: why, and the design questions | record; the plan is 018 |
| 018 | [`email_calendar_plan.md`](./email_calendar_plan.md) | email and calendar ingest — build plan | **active**: Gmail built; calendar (I4) not started |
| 019 | [`mail_direction_fix.md`](./mail_direction_fix.md) | mail direction: owner's mail vs. the employer's | mostly built; P4 open, P2's rule deferred |
| 020 | [`opportunity_merge.md`](./opportunity_merge.md) | merge a duplicate opportunity | M1, M2 built; M3 (create-time warning) open |
| 026 | [`026_sweep_and_status_brief.md`](./026_sweep_and_status_brief.md) | the pipeline sweep and the status brief | done 2026-12-01 |
| 027 | [`027_draft_send.md`](./027_draft_send.md) | draft, approve, send | **active**: S1, S2 done |
