# Agent goals → tools — working backwards from the questions

**Status: folded in, 2026-10-14.** Written as a proposal alongside an
in-progress Phase E session, then folded into `phase_e_plan.md` (Commits 1, 0d,
2, 2.5, 3, 3b and Phase F) and `ROADMAP.md`. Those are now authoritative; this
doc keeps the reasoning. One change on folding: `get_profile` takes no
`doc=resume|skills` argument and returns an index instead (`phase_e_plan.md`
Commit 1).

Raw ideas: [`TODO_features.md`](./TODO_features.md), which absorbed the original `questions_tasks_for_agents.md` (2026-11-25).

The question this answers: **what are agents in this app *for*?** The tool set
should follow from that. `phase_e_plan.md` picked its three tools to suit one
task ("top opportunities this week"). This doc starts from all the goals and
works out the tools they share.

---

## 1. Sort the goals by shape first

Not every goal needs an agent. `phase_e_plan.md` §0 has the test: **does the
next step depend on reading the last result?** If it doesn't, code decides the
path, and it's a query or a workflow.

| goal | shape | why |
|---|---|---|
| Which opportunities need a follow-up (quiet 1–2 weeks)? | **query** | A `WHERE` clause on last activity, status and contact. No LLM needed. It becomes a *tool* that agents call |
| Summarize an opportunity's status/history when something changes | **workflow**, event-triggered | Fixed steps: load → one LLM call → store. Runs on the 0c worker after extraction |
| Which JDs match my goals? (per JD) | **workflow** | One structured call per JD against the profile docs. No ground truth (`possible_app_flow.md` #7) |
| Tailor a resume / cover letter to a JD | **workflow** | JD + resume → draft. A draft written to Drive is an outward-facing side effect, so it needs its own gate (same reason email drafts are parked) |
| Ingest emails and associate them with opportunities | **ingest pipeline** | A new writer, with the LLM used only for matching. Its own phase |
| **What should I do this week?** | **agent** | It has to see the ledger before it knows which opportunities to open, and read those before it knows what to propose |
| **Prep me for the next interview with X** | **agent** | Which earlier rounds, which interviewer, and which JD gaps matter all depend on what the first reads turn up |
| **What skills should I focus on, given the roles?** | **agent → multi-agent** | Read every open JD (long), extract requirements, compare against the skills doc. A natural fit for map/reduce with sub-agents (§4) |
| **Keep my pipeline tidy without being asked** | **autonomous agent** | A scheduled run that picks its own targets and leaves suggestions. This is Commit 3 |
| Find new matching postings, recommend, apply | **agent**, parked | A new ingest source, bot-blocked boards, no ground truth. `phase_e_plan.md` already parks it |

Two corrections to the mental model:

- **"Always working" doesn't mean an infinite loop.** In practice an autonomous
  agent is a **bounded run that a trigger starts** (cron, or an event such as "a
  note was extracted"). It picks its own targets, writes its findings to
  durable state, and stops. The "always on" part is the trigger plus the state
  it leaves behind, not a process that never exits. The 0c worker already gives
  us both.
- **The useful output of most of these goals is a *suggested action*, not a
  field change.** See §3: today Commit 2/3 have nowhere to put one.

### Decision (2026-10-14): rename the two pre-interview stages

"Submitted, no human contact" and "talked to recruiter/HR, waiting on an
interview" are two stages, and the records already distinguish them. Today
they're stored as `applying` and `applied`. The words don't match those
meanings, and in an agent app **status words are prompt text**: a model shown
`applying` reads "still drafting" and suggests finishing the application.

Rename, with no new stage:

| meaning | today | after |
|---|---|---|
| submitted, no human contact | `applying` | `applied` |
| human contact, awaiting interview | `applied` | `screening` |

Ladder: `bookmark → applied → screening → interviewing`. Stages can be skipped
(a recruiter-sourced role goes straight to `screening`).

- **One migration, swap in order:** `applied → screening` first, *then*
  `applying → applied`. In the reverse order the two groups merge and can't be
  separated again. Apply it to `opportunities.status` **and**
  `status_changes.from_status` / `to_status`. Back up first.
- **The contract mirror:** `Status` + `PIPELINE_STATUSES` in `enums.py` ↔
  `enums.ts`, plus every literal in tests, seed, fixtures, ledger rendering and
  prompts.
- **History is not rewritten:** older docs, commit messages and the Phase C/D
  eval sheets keep the old meaning of `applied`. The CHANGELOG entry states the
  rename so a reader can translate.
- **Sequencing:** a standalone commit ("E0d"), after the in-flight E1 work
  and **before E3**, because the sweep's quiet rule is defined per stage: a
  quiet `applied` → "mark `no_response`?", a quiet `screening` → "follow up with
  the contact". Earlier is better, since E1's tasks read status too.

---

## 2. Tool granularity: progressive disclosure

You're right that `get_opportunity` returning every note is the wrong default.
A tool result is **context the model pays for on every later iteration of the
loop**. A 40 KB transcript returned at step 2 is re-read at steps 3–8.

The pattern is the one a person uses on a filing cabinet: **list → index →
detail → raw.** Every rung returns ids for the next rung down, and the model
only goes deeper where the last result tells it to.

| rung | tool | returns | wraps (exists today) |
|---|---|---|---|
| list | `list_opportunities(status?, quiet_days?, has_contact?, kind=pipeline)` | one row each: id, company, title, status, source, last activity, days quiet, contact y/n | `opportunities.list_opportunities` + the ledger's activity rule (`chat._load_ledger`) |
| index | `get_opportunity(id)` | fields, contacts, status history, and a **note index** (id, kind, title, date, ~1-line), **no bodies** | `opportunities.get_opportunity`, `list_contacts`, `list_status_changes`, `notes.list_notes` |
| detail | `get_note(note_id, part=summary\|body\|transcript)` | one part of one note, with a length cap and a "truncated" flag | `notes.get_note` |
| detail | `get_jd(opportunity_id)` | `jd_text` (or `jd_url` if text is missing) | the opportunity row |
| detail | `get_profile(doc=resume\|skills)` | the user's reference docs | `kind=reference` opportunities' notes |
| search | `search_notes(query, opportunity_id?)` | top-k chunks with note ids | `retrieval.retrieve` |

With that set, the goals in §1 break down like this:

- **This week:** `list_opportunities(quiet_days≥7)` → `get_opportunity` on the
  few that look actionable → `get_note(…, summary)` on the latest note only.
  Transcripts are almost never read.
- **Interview prep:** `get_opportunity` → read the index → `get_note` on the
  prior rounds' summaries → `get_jd` → `get_profile(skills)` →
  `search_notes("questions they asked")`. This is the one goal where a lot of
  material gets read, and the model chooses which parts.
- **Skills gap:** `list_opportunities(open)` → `get_jd` × N → `get_profile`. No
  notes at all.

**For the Phase E question in flight:** keep `get_opportunity` but make it the
*index* rung (no bodies), and add `get_note`. Both are thin wrappers over
existing services, so the change costs about one tool. If the full-dump
version ever proves necessary, it can be a separate `get_opportunity_full`
that a run has to allowlist explicitly.

Design rules that go with it:

- **Bounded results, always.** Cap the size and say so in the result
  (`"truncated": true, "chars": 41203`). A silent cut is the same failure as a
  silent iteration cap.
- **Ids in every result**, so the next call can address what this one found.
- **Filters in the tool, not in the prompt.** "Quiet ≥ 7 days" is a parameter
  the database evaluates, not 72 rows the model scans.
- **A tool is a schema plus a dispatch entry.** SQL stays in services, which is
  unchanged from the plan.

---

## 3. The gap: write tools have nowhere to put a suggestion

`phase_e_plan.md` Commit 2 gives the agent `propose_field_change`, and Commit 3
"files proposals". But `ExtractableField` deliberately excludes `status`
(`enums.py`: *"a pipeline decision, not a fact. The human owns it."*). So the
things the sweep is *for* have no home: "follow up with Sam Ortiz", "this has
been quiet 21 days, mark `no_response`?", "prep for Thursday's round". A sweep
that can only propose `job_title` and `salary` is an extraction pass with extra
steps.

Proposal: a **suggestions inbox**, the agent-side twin of `field_proposals`.

```
agent_suggestions
  id, opportunity_id, agent_run_id
  kind        -- app-layer enum: follow_up | status_change | prep | research | ...
  title, rationale, evidence (note ids / quotes)
  payload     -- jsonb, kind-specific (e.g. {to_status: "no_response"})
  status      -- pending | done | dismissed     (dismissed = memory, as in Phase B)
  created_at, resolved_at
```

and one write tool, `suggest_action(opportunity_id, kind, title, rationale,
evidence, payload?)`.

- It keeps the same safety property as Commit 2: **the agent cannot change
  pipeline state by construction.** A `status_change` suggestion is accepted by
  a human, and the existing `update_opportunity` path does the write.
- It's where the *autonomous* output lands. Without it, "always working" has no
  visible result.
- Dismissed rows suppress repeats, the same rule as `ALREADY_REJECTED`, so the
  inbox stays worth reading.
- It's also the natural sink for later drafts (follow-up email text, tailored
  resume). A draft is a suggestion with a payload; sending stays human.

### 3b. Summary history: a separate table, not merged with suggestions

An opportunity summary (where it stands, what happened, next steps, what to
prep) regenerated whenever something notable changes, and appended rather than
overwritten.

**Keep it separate from `agent_suggestions`**, because the two have different
lifecycles:

| | `opportunity_summaries` | `agent_suggestions` |
|---|---|---|
| what it is | a derived snapshot | a work item |
| lifecycle | append-only, latest wins, never resolved | pending → done / dismissed |
| per opportunity | one current, many historical | several open at once |
| human gate | none (it changes no pipeline state) | yes |
| precedent | `status_changes` | `field_proposals` |

Merging them would make every reader filter by kind, and give the suggestion
lifecycle columns that are meaningless on half the rows. Link them instead: a
suggestion records the `summary_id` it was derived from.

Why it earns its place:

- **It's a tool rung.** `get_summary(opportunity_id)` sits between *list* and
  *index* in §2: a few hundred tokens that replace reading the notes. That
  makes the sweep cheap, since most opportunities need nothing deeper.
- **History buys diffs.** "What changed since the last summary?" is the
  sweep's real question, and it's a comparison of two rows.
- **Staleness is derivable.** Store an input fingerprint (latest note
  `updated_at` + last status change). The summary is owed when the fingerprint
  moves. That's the 0c pattern: a `summarize_opportunity` task kind the worker
  derives, bounded by a daily ceiling like extraction. It also answers
  `possible_app_flow.md` #9 (persist and refresh the brief).
- **It's a workflow, not an agent.** Load → one structured call → insert.

Shape: `id, opportunity_id, created_at, input_fingerprint, model,
prompt_version, summary jsonb {stage, history, next_steps, prep_focus}`.
Structured fields, so an agent can read just `next_steps`.

Sequencing: before E3 (the sweep reads it), after E1. A natural E2.5.

---

## 4. Roadmap: where we are vs. where to go

### What the current Phase E sequence gets right
1 tool loop → 2 gated write → 3 autonomous sweep → 3b orchestrator +
sub-agents is the right *concept* order, and running agents as task kinds on
the 0c worker is the right home. None of that changes.

### Proposed tweaks

1. **Commit 1 tools: the tiered set from §2** instead of the coarse three.
   Same loop, cap, allowlist and traces. First tasks: *this week* and
   *interview prep*. Between them they exercise every rung.
2. **Commit 2: add `suggest_action` + `agent_suggestions`** (§3), alongside
   `propose_field_change`. A minimal UI list with accept/dismiss.
3. **Commit 3 (sweep):** quiet-follow-up plus a status-summary refresh, output
   as suggestions. Same quiet-rule decision the plan already requires.
4. **Commit 3b (multi-agent):** keep the per-opportunity sweep, *or* use the
   **skills-gap** goal instead. Skills-gap shows context isolation more
   clearly: each sub-agent holds one long JD, and the orchestrator reduces their
   findings against the skills doc. Either works. Pick one, and measure it
   against the single-agent version as planned.
5. **New: an agent framework pass on LangGraph right after 3b, not gated on
   Phase D.** Phase D is a *retrieval* framework pass (LangChain retrievers),
   and its deferral reasoning still holds. But that reasoning doesn't cover
   agents, and agents are where an orchestration framework makes its claims.
   Re-implement the 3/3b sweep as a LangGraph graph over **the same tools**
   and compare. Every LangGraph primitive has a hand-built twin here:

   | LangGraph | what we will have built by hand |
   |---|---|
   | `StateGraph` nodes/edges | the tool loop + orchestrator dispatch |
   | checkpointer | `agent_runs` / `agent_steps` + task rows |
   | `interrupt()` (human-in-the-loop) | `field_proposals` / `agent_suggestions` + the gate |
   | `Send` (fan-out to sub-agents) | 3b's child task rows |
   | recursion limit | the iteration cap + cap-hit terminal state |

   That table is the write-up: what the framework absorbed, what it hid, and
   what still had to be built outside it (the worker's leases and spend
   ceiling, most likely). It follows the workspace rule, raw first and then the
   framework, and lands as soon as the raw version exists.

6. **Keep each commit's measurement light.** Iterations, tokens, cost, cap hits
   and accept rate come out of the trace tables for free. Hold heavier eval work
   for 3b-vs-3 and raw-vs-LangGraph, where there's a real comparison.

### Resulting sequence

```
E1  tool loop, tiered read tools, traced        (this week / interview prep)
E0d status rename: applying→applied, applied→screening (after E1 lands)
E2  gated writes: propose_field_change + suggest_action
E2.5 opportunity_summaries + summarize_opportunity task kind; get_summary tool
E3  autonomous sweep on cron → suggestions
E3b orchestrator + sub-agents, measured vs E3
F   LangGraph re-implementation of E3/E3b, same tools, compared
--- then, each its own phase with its own gate ---
    email ingest · drafts (follow-up email, tailored resume → Drive) · job scout
    Phase D (retrieval on LangChain) stays deferred on its own triggers
```

### Decisions this leaves open
- Whether `agent_suggestions` lands in E2 or E3 (E3 is the first commit that
  can't work without it).
- 3b's demo task: per-opportunity sweep or skills-gap.
- Whether F also gets a LangChain `create_agent` pass, or LangGraph only.
  LangGraph is the lower-level primitive and maps onto what we built. LangChain's
  agent API sits on top of it.
