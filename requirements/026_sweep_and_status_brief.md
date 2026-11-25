# 026 — the pipeline sweep and the status brief

**Phase E, Commit 3 (plus 2.5's role in it).** The first numbered feature doc:
new feature and phase docs are `NNN_slug.md`, numbered on from the 25
unnumbered docs that preceded this one. Existing docs keep their names.

## Resume here

**Next step: S1 — re-plan against what changed.** Nothing is built yet.
Update this section in the commit that finishes a step.

A new session starts with the prompt below; it does not change from step to
step, because this doc holds the state.

```text
Read requirements/026_sweep_and_status_brief.md and follow it. Do the step
named under "Resume here", and only that step: read the docs it points to,
do the work, run /verify if code changed, draft the commit message to
_commit_msgs/, update "Resume here" and the step table, then stop for review.
```

## The goal

One place that says what needs doing across the pipeline, filed as suggestions
a person accepts or dismisses on `/agent`:

- **Follow-ups owed:** an open role where the employer has gone quiet, judged
  by whose turn it is (`ball_in_court`, `days_since_outbound`), not by the
  last message in either direction.
- **Status changes owed:** `applied` gone quiet → `no_response`; a `bookmark`
  with evidence of an application or a screen → that later stage. Roles
  applied to directly, with no contact, still get the first kind.
- **A status brief:** "summarize everything in `interviewing`" — last step,
  next steps, prep items, whether a follow-up is owed — with less detail for
  `screening`, `applied` and `bookmark`, and the few things that matter most
  across the group.

The brief and the sweep read the same per-opportunity facts, which is why they
are one doc. A run's answer is already stored (`agent_runs.final_text`), so a
brief can be re-read later with its date; staleness is visible, not hidden.

## Read first

| | |
|---|---|
| the sweep as planned | [`phase_e_plan.md`](./phase_e_plan.md) Commit 3, and Commit 2.5 (summaries) |
| whose turn it is | [`mail_direction_fix.md`](./mail_direction_fix.md) P3, P3b |
| the ledger SQL | `backend/app/services/ledger.py` |
| the tools and the gate | `backend/app/services/agent_tools.py`, `suggestions.py`, `agent.py` |

## What changed since Commit 3 was written

S1 turns each of these into a decision recorded here.

1. **"Quiet" is defined now.** The plan's rule ("the later of last note and
   last email") predates direction. The ledger counts `days_quiet` from inbound
   only and adds `ball_in_court`; Commit 3's per-stage rule should be written
   in those terms.
2. **Stale mail makes wrong suggestions.** If Gmail sync has not run, a reply
   that arrived looks like silence. The sweep must refuse to run, or say so,
   when sync is stale (I3d's staleness signal exists on the Mail page).
3. **A status-brief run hit the model-call cap** and did not finish
   (find it in run history, `/agent`). Measure that run's steps before choosing a fix. The likely
   cause is one detail call per opportunity; if so, the fix is in the tool
   data, not the prompt, as with I5.
4. **Batch tool or 2.5 summaries.** Both make "every role in a status" one
   read. A batch tool computes on demand from existing rows; 2.5 adds a table,
   a task kind and a model call per opportunity, kept current by the worker.
   Decide which one this needs first. Phase D's freeze still holds either way:
   no edits to `chat.build_context`, `chunks` or `embedding_version`.
5. **Bookmark → later stage** is new. It needs evidence (a sent application, a
   recruiter reply), and the evidence rules from Commit 2 apply.
6. **Trigger.** The plan says a worker task on local `cron`. An on-demand run
   from `/agent` first, with `cron` after, may be the smaller step. Decide.

## Steps

`✅ done · 🔶 in progress · ⬜ not started · ⏸ deferred`

| step | what | acceptance |
|---|---|---|
| ⬜ S1 | Re-plan: measure the capped run; decide items 1–6 above in this doc; replace S2+ below with the real steps | maintainer approves the decisions; no code |
| ⬜ S2+ | *Placeholder, written by S1.* Expected shape: the batch read, then the sweep's rules and gate, then the brief, then the trigger | each step has a test or a measured live run |

## Not in this doc

Triage-row expansion, 3b, Phase F, draft → send, I5-3, I4. See
[`ROADMAP.md`](./ROADMAP.md).
