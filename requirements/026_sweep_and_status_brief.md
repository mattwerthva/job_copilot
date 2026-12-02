# 026 — the pipeline sweep and the status brief

**Phase E, Commit 3 (plus 2.5's role in it).** The first numbered feature doc:
new feature and phase docs are `NNN_slug.md`. The older docs were numbered
`001`–`018` on 2026-12-01; see [`README.md`](./README.md).

## Resume here

**All steps done.** S6, the trigger, is built and was run live from the
button ([§ Built: S6](#built-s6-2026-11-30), run 13 in
[§ Found: run 13](#found-run-13-2026-12-01)); the crontab line is the
maintainer's to install. **Next: draft → send**, in
[`027_draft_send.md`](./027_draft_send.md), opening with a talk-through of
the flow with the maintainer before any code. Run 13's three findings are in `TODO_features.md` § Mail
and data in; the `DRAFT` one corrupts the ledger and should go early.

Earlier steps: decisions ([§ Decisions (S1)](#decisions-s1-2026-11-25)), the batch
read ([§ Measured: S2](#measured-s2-2026-11-30)), stale mail
([§ Built: S3](#built-s3-2026-11-30)), mail reads with email evidence
([§ Built: S4](#built-s4-2026-11-30)), the sweep
([§ Built: S5](#built-s5-2026-11-30)), and its trigger
([§ Built: S6](#built-s6-2026-11-30)).
Update this section in
the commit that finishes a step.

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
| the sweep as planned | [`012_phase_e_plan.md`](./012_phase_e_plan.md) Commit 3, and Commit 2.5 (summaries) |
| whose turn it is | [`017_mail_direction_fix.md`](./017_mail_direction_fix.md) P3, P3b |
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

## Decisions (S1, 2026-11-25)

### Measured first: the capped status-brief run (agent run 9, 2026-11-21)

Prompt: a table of every `interviewing` role — where it stands, next steps,
actions owed, and whether a follow-up or a status change is due. Prices as in
`012_phase_e_plan.md` § Measurement.

| | |
|---|---|
| status / model calls | `cap_hit` / 10 of 10; call 10 was the forced answer (`tool_choice: none`), so the run still answered (4,161 chars) |
| wall time / cost | 108s / ~$0.42 (cache read 145k, cache write 29k, output 6.6k tokens) |
| what the calls did | 1 list · 2 opening opportunities · 3 reading note summaries · 1 search · 2 filing · 1 forced answer |
| tool calls | 1 `list_opportunities`, 8 `get_opportunity`, 10 `get_note(summary)`, 2 `search_notes`, 6 `suggest_action`, 1 `propose_field_change` |
| tool result text | ~46k chars of reads (list 2.4k, opportunities 12.9k, summaries 23.4k, search 7.4k), each re-sent on every later call |
| filed | 4 follow-ups (2 done, 1 dismissed, 1 pending), 2 skipped by the gate (`already_pending`, `resolved_recently`), 1 field proposal |
| outlier | one `search_notes` call took 18.9s of the 108 |

**The hypothesis was half right.** It was not one call per opportunity: the
model already fetched four opportunities per call, in parallel. The cost is
the *descent* — every opportunity needs two rungs (`get_opportunity` for the
note index, then `get_note` for the latest summary) before the model knows
where it stands, so eight roles spent six calls reading. A batch read that
returns the ledger row *and* the latest summary per opportunity collapses
calls 2–5 into one. The fix is in the tool data, as with I5; the prompt and
the cap (10) stay.

### 1. Quiet, per stage, in the ledger's terms

Candidate selection is a **workflow**, not a judgement: SQL picks the
opportunities that meet a rule, then the model reads them and decides what,
if anything, to file. That is the test from `012_phase_e_plan.md` §0 — whether a
role is quiet does not depend on reading anything; whether a follow-up is
really owed does.

| stage | candidate when | the model decides |
|---|---|---|
| `interviewing`, `screening` | `ball_in_court = them` and `days_since_outbound ≥ active_days`, **or** `ball_in_court = us` and `days_quiet ≥ active_days` | `follow_up` (a nudge, or a reply owed) — or nothing, if the latest note says the employer set a later date |
| `applied` | days since **max(last inbound, entered `applied`)** ≥ `applied_days` | `status_change` → `no_response`; a `follow_up` only if there is a contact to write to |
| `bookmark` | evidence only, item 5 — no quiet rule | `status_change` → a later stage |
| terminal, `on_hold` | never | — (the gate already refuses reopening a terminal status) |

`active_days` = 7 and `applied_days` = 21, in `config.py`; both are starting
values to tune against the accept rate.

`ball_in_court = us` does not mean the owner owes the next move: a meeting
note counts as inbound, so right after an interview the ball reads `us` while
the employer owes the feedback. That is why the rule only nominates the role
and the model reads the latest summary before filing — run 9's follow-ups
were exactly this case ("feedback promised by Monday; nothing since").

**One change to the ledger's clock, for `applied` only.** `days_quiet` counts
from `created_at` when nothing inbound exists, so a role bookmarked months ago
and moved to `applied` yesterday reads months quiet and would be suggested
`no_response` the next morning. The applied rule counts from the later of the
last inbound and the status change *into* the current status. That date
(`entered_status_at`) is a new column on `ledger.load`'s rows; `days_quiet`
itself and chat's rendered ledger are unchanged (Phase D freeze, and the
golden file in `tests/test_chat.py`). Measured today it changes the candidate
count by one in `screening` and one in `interviewing`; the guard is for the
next bookmark that gets applied to.

**Size of the first sweep:** 20 of 22 `applied` roles are 21+ days quiet by
either clock. The first run will file most of them; the per-run bound (S5)
and the dedup gate make that a queue to work through rather than a flood
re-filed nightly.

### 2. Stale mail: the sweep refuses, the brief says so

If Gmail sync is behind, a reply that arrived looks like silence, and the
sweep would file a wrong follow-up with a confident rationale.

- **The sweep refuses to start** when the last successful sync is older than
  3× `gmail_sync_interval_seconds`. It ends as a recorded run with the reason,
  not a silent skip, so a laptop that slept all night shows up as "did not
  run: mail 9h stale" on `/agent`.
- **An interactive run (the brief) is not refused** — a person is reading it.
  The batch read returns `mail_synced_at` and `mail_stale`, and the prompt
  says to state it in the answer when stale.

**Correction to item 2 above:** the staleness *signal* does not exist yet. The
Mail page shows the sync's age ("Synced 3 h ago") but nothing flags it;
I3d-1 (flag past 3× interval) is still open. The threshold moves into the
backend — `GmailSyncStatus.stale`, computed in `gmail_sync.status()` — so the
sweep, the batch read and the Mail page read one definition. That closes
I3d-1 as part of S3.

### 3. The capped run

Measured above. Fix: the batch read (item 4). Acceptance is the same prompt
re-run, completing under the cap.

### 4. A batch read first; 2.5 stays deferred

**Decided: a batch tool**, `review_pipeline(status)`. One call returns, per
opportunity in that status:

- the ledger row (`days_quiet`, `days_since_outbound`, `ball_in_court`,
  `entered_status_at`), contact names, and the last status change;
- the newest note's `ai_summary` — the newest **two** for `interviewing`,
  one for `screening`, titles and dates only for `applied` and `bookmark`
  (the brief's "less detail further down");
- pending suggestions on the opportunity, so the model does not try to
  re-file what is already waiting;
- note ids throughout, so `get_note` can go deeper where a summary is not
  enough.

Bounded like every other tool: a per-opportunity cap on summary text, a
`truncated` flag and total `chars`. Estimated size from today's averages:
~26k chars for `interviewing` (7 roles × 2 summaries × ~1.9k), ~29k for
`screening`, a few k for `applied`. It is a service function over existing
rows (`ledger.load` + `notes`), so it costs no model calls and is never stale.

**Why not 2.5 first.** 2.5 adds a table, a task kind and one model call per
opportunity on every change, to produce a condensed `{stage, history,
next_steps, prep_focus}`. The per-note `ai_summary` already exists for every
extracted note, and the latest one is usually where an opportunity stands.
Build the cheap read, measure it, and let the measurement say whether a
condensed summary is missing.

**2.5's trigger:** the batch read for one status no longer fits the cap, or
live runs keep descending to `get_note` on older notes because the newest
summary does not carry the state (count it in the S2 and S5 runs).

Phase D's freeze holds: nothing here touches `chat.build_context`, `chunks`
or `embedding_version`.

### 5. Bookmark → a later stage needs mail the agent cannot read yet

5 of 8 bookmarks have mail the owner sent; their evidence of an application
is in email. Today a suggestion's evidence must be a quote from a **note**
(`suggestions._check_evidence`), and no agent tool returns an email. So the
rule from Commit 2 cannot be met for the case this item is about.

**Decided:** evidence may cite an email as well as a note — `{email_id,
quote}`, quote checked verbatim against the email's subject and body with the
same `extract.normalise`, and the email must belong to the opportunity. And
the email read rung planned as **I5-3** is pulled forward from its deferral:
`list_emails(opportunity_id)` (date, direction, counterpart, subject,
email_id — no bodies) and `get_email(email_id)` (body, capped, same
`truncated` contract). 773 of 796 routed emails have a body stored.

What counts as evidence, in the prompt: an application confirmation or a
sent application → `applied`; a recruiter or hiring-manager reply arranging
a call → `screening`. A sent message alone is not evidence of an application
— it may be networking.

### 6. Trigger: on demand first, then `cron`

**Decided: the sweep is a worker task from the start, started by a button.**
`POST /api/agent/sweep` enqueues `TaskKind.AGENT_SWEEP`; the worker runs it
with nobody watching, under the lease, fencing and spend ceiling. That is
everything an unattended run needs except the clock. `cron` is then one line
calling the same `tasks.enqueue()`, added once on-demand runs have a measured
accept rate.

Rejected: running the sweep as an interactive SSE run first. It would prove
the prompt but not the unattended path, and the unattended path is the point
of Commit 3. The **brief** stays interactive — a person asks and reads it —
and needs no endpoint: it is a prompt over `review_pipeline`, saved on
`/agent` so it is one click, and its answer is already stored with its date.

## Steps

`✅ done · 🔶 in progress · ⬜ not started · ⏸ deferred`

| step | what | acceptance |
|---|---|---|
| ✅ S1 | Re-plan: measure the capped run; decide items 1–6; write the steps | decisions above, approved by the maintainer; no code |
| ✅ S2 | `review_pipeline(status)` tool + service; `entered_status_at` on `ledger.load`; the brief as a saved prompt on `/agent` | tool tests (shape, per-stage detail, caps, pending suggestions); `test_chat` golden file unchanged; live: run 9's prompt re-run completes under the cap — calls, cost and wall time recorded here against run 9's 10 / $0.42 / 108s |
| ✅ S3 | `GmailSyncStatus.stale` in `gmail_sync.status()`; the Mail page flags it (closes I3d-1); `review_pipeline` returns `mail_synced_at` / `mail_stale` | unit test on the threshold; live: stop the worker, the page flags it after 3× interval |
| ✅ S4 | Email evidence on suggestions; `list_emails` / `get_email` (I5-3) | tests: an email quote passes, a quote not in the email and an email from another opportunity are errors; live: a run reads a thread and cites it |
| ✅ S5 | The sweep: candidate rules (item 1) in SQL, `AGENT_SWEEP` task kind with its own prompt and allowlist, refuses on stale mail, at most N opportunities per run | tests: candidate selection per stage incl. the `entered_status_at` case; stale mail → recorded refusal, no model call; live: one run, suggestions filed and their accept rate recorded here |
| ✅ S6 | Trigger: a "Run sweep" button on `/agent` (`POST /api/agent/sweep`); then the `cron` line | live: button → task 3146 → run 13 on `/agent`; `cron` line written (`make sweep`), installed by the maintainer |

S2 first because the brief and the sweep both read it; S3 and S4 before S5
because the sweep depends on both.

## Measured: S2 (2026-11-30)

Run 9's prompt, verbatim, re-run as agent run 10 with `review_pipeline` in
the allowlist. Same model, same cap, same prices.

| | run 9 (before) | run 10 (`review_pipeline`) |
|---|---|---|
| status / model calls | `cap_hit` / 10 | `completed` / 6 |
| wall time / cost | 108s / ~$0.42 | 81s / ~$0.33 |
| calls spent reading | 6 | 3 (1 batch read · 1 with two searches · 1 `get_opportunity`) |
| read tool calls | 21 | 4 |
| `get_note` calls | 10 | 0 |
| read result text | ~46k chars | ~48k chars, 33.7k of it the one batch read |
| filed | 4 follow-ups, 1 proposal; 2 skipped | 3 follow-ups, 1 prep, 1 `status_change` → `no_response`; 1 skipped (`resolved_recently`) |

- **The fix held.** No `get_note` call at all: the newest two summaries were
  enough for every `interviewing` role, so 2.5's trigger ("keeps descending
  to older notes") did not fire. The one deeper read, `get_opportunity` on
  a role with a single summarised note, followed a search about that role;
  the trace does not record why (the model wrote no text that turn), and
  what it adds over the batch row is the status history and own notes.
- **Fewer calls, same text.** The run read about as much as run 9 but in one
  result instead of twenty-one, so it re-sent it over five calls, not nine.
  The cost drop is smaller than the call drop for that reason: the batch
  result is written to cache once (~$0.17 of the $0.33) and read cheaply
  after.
- **The batch read is bigger than estimated:** 33.7k chars for 7 roles
  (~4.8k each) against the S1 estimate of ~26k. The per-role overhead —
  contacts, three note entries, pending suggestions — is larger than the
  summaries alone. `screening` (16 roles, one summary each) has not been
  measured; if it passes ~40k, cap the roles per call before S5 reads it.
- **`search_notes` was slow again:** one of two calls took 19.3s, as in run 9
  (18.9s). Two of two runs, so it is not a one-off; outside this doc's
  scope, but it is now a quarter of the run's wall time.
- Run 10 filed a `status_change` because the prompt asked for one ("change
  status to NoResponse"); the **Status brief** button's prompt asks the
  model not to file anything. That button's prompt has not been run live.

## Built: S3 (2026-11-30)

- **One definition.** `gmail_sync.status()` sets `stale` when the last
  *successful* sync is older than `STALE_AFTER_INTERVALS` (3) ×
  `gmail_sync_interval_seconds` — 45 min at today's 900s — or there has
  never been one. Measured from success, not start: a sync that keeps
  starting and failing stores nothing, so its mail is as old as the last
  one that worked. Computed against the database clock, like `SYNC_OWED`.
- **The Mail page** shows "Mail is stale" in every phase, not only idle: a
  worker that died mid-sync leaves the row "running" forever, and one that
  never picks up **Sync now** leaves it "queued". When idle, the bar now
  refetches every 5 min (was never), so a page left open notices.
- **`review_pipeline`** returns `mail_synced_at` and `mail_stale`; the tool
  description tells the model to say so in the answer before calling any
  role quiet. The Status brief prompt is unchanged — the instruction lives
  with the field, so the sweep (S5) inherits it.
- Tests: the threshold either side of 3× (and never-synced, and the
  interval read from settings); `review_pipeline` stale and fresh.
- Live: `GET /api/gmail/sync` on the running app reads `stale: false`.
- **Live, the stop-the-worker check (2026-11-30):** the worker was stopped
  after the last sync at 13:58 UTC and restarted at 14:57 — a 58-minute
  gap in the `sync_gmail` task log, past the 45-minute threshold (about
  14:44). The maintainer saw the Mail page flag it, and the flag clear once
  syncing resumed (`stale: false` after the 21:28 sync).

## Built: S4 (2026-11-30)

- **Evidence may cite an email.** `SuggestionEvidence` carries exactly one
  of `note_id` / `email_id` (a validator refuses both or neither); rows filed
  before S4 cite a note and read unchanged. An email quote is checked like a
  note's: the email must belong to the opportunity, and the quote must be in
  `emails.readable_text` — the subject, then the body, or Gmail's preview
  line when no body was fetched — under `extract.normalise`. That function
  is also what `get_email` shows, so a quote copied from the tool passes.
  Stored evidence omits the empty key; the API returns both, `null` for the
  absent one (`api.ts` mirrors it), and the suggestion card says "email N".
- **`list_emails(opportunity_id)`** — the index rung: `email_id`, date,
  `direction` (`out` = Gmail's `SENT` label, the ledger's rule), counterpart
  (recipients for sent mail, sender otherwise — `017_mail_direction_fix.md` P4),
  subject, `body_chars`. No bodies. Capped at 50 with `count` / `truncated`;
  measured today, the busiest opportunity has 43 emails, the 90th percentile 15.
- **`get_email(email_id, offset)`** — the detail rung: the body in
  `TEXT_CAP` windows with the same `truncated` / `next_offset` contract as
  `get_note` (bodies: median 2.3k chars, p90 7.3k, max 35k). Falls back to
  the preview with `preview_only: true` when no body is stored (23 of 798
  routed emails; 18 have neither). Refuses mail not attached to an
  opportunity — triage mail is not pipeline mail until a person places it.
- **The evidence rule from decision 5** is in `suggest_action`'s
  description, not the system prompt: an application confirmation or a sent
  application → `applied`; someone arranging a call → `screening`; a sent
  message alone is not an application. Same choice as S3 — the instruction
  lives with the tool, so the sweep (S5) inherits it with its allowlist.
- Both tools are read tools, so every allowlist built from the registry
  (`READ_TOOLS`, `ALL_TOOLS`) holds them; nothing else enumerates tools.
- Tests: index shape, direction and counterpart, no body text, the cap;
  body windows, preview fallback, unplaced and missing mail refused;
  an email quote files (subject and body, whitespace and case ignored), a
  quote not in the email and an email from another opportunity are errors,
  citing both a note and an email is an error, a preview-only email is
  quotable.
- **Live (agent run 11, 2026-11-30):** a question about one bookmark —
  had an application been sent? check its email. `completed` in 7 model
  calls, 31s, ~$0.14 (cache read 54k, cache write 13k, output 1.5k tokens).
  Three calls went to finding the role (the prompt named the recruiter, not
  the company: `list_opportunities`, `search_notes`, `review_pipeline`),
  then `list_emails` (2 emails, 378 chars) and both `get_email` reads in
  one call. Filed one `follow_up` citing `email_id`; its quote spans a
  double space and a line break from the original message, and the check
  passed it. **No status change, correctly:** the only mail was the owner's
  question and nothing came back, and the answer says so — the "a sent
  message is not an application" line working on the case it was written
  for. Not exercised live: the positive case (mail shows an application →
  `applied`); the unit tests cover the check, and S5's first run will
  exercise it across every bookmark.

## Built: S5 (2026-11-30)

Code, tests and one live run.

- **Two halves, `services/sweep.py`.** Which opportunities: `nominate()`, a
  rule over `ledger.load` rows — decision 1's table, as written. It is code
  over the ledger's SQL-computed fields rather than one SQL `WHERE`, because
  the applied clock (`max(last_inbound, entered_status_at)`) and the per-stage
  branch read more plainly as a function, and the inputs are already computed
  by the database; the model still decides nothing about selection. What to
  file: one agent run, its prompt naming the candidates and the reason each
  was picked, told to read them with one `review_pipeline` call.
- **`review_pipeline(opportunity_ids)`.** The tool takes exactly one of
  `status` or `opportunity_ids` (≤ 20), and summary detail now follows each
  row's own stage, so a mixed set reads as each stage's review would. Rows
  gained `status`; `summaries_per_opportunity` is gone (it was one number for
  one stage). The status brief's calls are unchanged.
- **Bookmark rule:** a candidate when it has any note or mail — there is no
  quiet rule (decision 1), and evidence can only be in something to read.
- **The bound is a queue, not a fixed top-N.** At most
  `sweep_max_opportunities` (8) per run: `interviewing`, `screening`,
  `bookmark`, `applied`, longest-waiting first. **Added beyond S1:** without
  an exclusion, the same top eight would be re-read every night and the rest
  starved — the dedup gate stops re-*filing*, not re-*reading*. So a role is
  not nominated while it has a pending suggestion, or when a `done` sweep
  examined it (ids in the task's `payload`) and nothing has happened since —
  a note, mail in either direction, a status change — unless
  `sweep_active_days` have passed. Known cost: a dismissed suggestion with no
  news since is re-read once a week, and the gate skips it.
- **Stale mail refuses** before any read: an `agent_runs` row with the new
  status **`not_run`** and the reason ("mail is stale: last synced 9.0 h ago",
  "mail has never synced"). An empty candidate list is `not_run` too. No model
  call in either case. `not_run` is mirrored in `enums.ts` and shown on
  `/agent`.
- **`TaskKind.AGENT_SWEEP`** on the worker: enqueued, never derived; lease
  900s; concurrency 1; **one attempt** (a retry re-pays the whole run, and the
  next trigger is the retry); enabled with an Anthropic key; spend ceiling
  `sweep_daily_limit` = 3 runs/day. An `error` run fails the task
  (`SweepFailed`); `cap_hit` is an outcome and the task is `done`.
- **Allowlist:** `review_pipeline`, `get_opportunity`, `get_note`,
  `list_emails`, `get_email`, `suggest_action`. Not `search_notes` (19s in
  two of two runs; the candidates are already named), `list_opportunities`,
  `get_jd`, `get_profile`, `propose_field_change`. The system prompt is the
  shared one; the sweep's instructions are its user prompt.
- Tests (`tests/test_sweep.py`, 19): each stage's rule either side of its
  threshold; the `entered_status_at` case; closed and `on_hold` never; order;
  pending and already-examined exclusion, news re-arming it, the recheck
  window, a failed sweep counting for nothing; stale and never-synced mail →
  `not_run` with no model call; nothing due → `not_run`; a scripted run reads
  its candidates in one batch, records the task, allowlist and payload; the
  bound; an error run raises; `review_pipeline` by id and its one-scope rule.

- **Live (agent run 12, task 3133, 2026-11-30).** 42 roles were due; the
  first eight by the order above (2 `interviewing`, 6 `screening`).
  `completed` in 7 model calls, 82s, **~$0.46** (cache read 131k, cache
  write 38k, output 6.3k tokens) — against run 10's 6 / 81s / $0.33 for a
  brief over seven roles. Run by hand through the worker's calls (enqueue →
  claim with lease → `sweep.run` → `complete`): the running worker predated
  the commit.

  | | |
  |---|---|
  | reads | 1 `review_pipeline` (8 ids, 18.5k chars — ~2.3k a role) · 6 `list_emails` · 5 `get_email` · 1 `get_note` |
  | filed | 5 `follow_up`, 4 citing an email and 1 a note — every quote passed the check |
  | skipped | 3 `resolved_recently` — both `interviewing` roles and one `screening` |
  | errors | none |
  | accept rate | **5 of 5** judged right by the maintainer (2026-11-30) |

  - **Three of eight slots went to roles the gate then refused.** Each had a
    follow-up done or dismissed with nothing inbound since. The exclusion
    above covers *examined by a sweep*, but these were resolved from
    interactive runs (9, 10), so the first sweep could not know. The model
    still said in its answer that a nudge looked due on two of them, which
    is right: dismissing a suggestion is not the same as sending the mail.
    Candidate fix, not built: also exclude a role whose follow-up was
    resolved after its last inbound activity — the gate's own rule, applied
    at nomination. Not built: 5 of 5 filed were right, so the cost is
    three wasted reads in the first run, not wrong suggestions.
  - **"Accept" fits a nudge badly.** All five were judged right, but none
    is acted on in the app: a follow-up means leaving it to draft and send,
    so a suggestion stays `pending` until the mail goes out. The accept rate
    above is the maintainer's judgment, not five clicks. Draft → send in the
    app is what closes that loop (`TODO_features.md`).
  - **Mail is where the evidence was.** Four of five filed suggestions quote
    an email; the reads went to the mail rung (11 calls), not to notes. S4
    was a prerequisite in practice, not just on paper.
  - **2.5's trigger: one descent.** One `get_note`, on a `screening` role
    whose single summary was not the note that held the latest recruiter
    reply. One in eight; not yet the pattern the trigger asks for.
  - **No status changes:** no `applied` or `bookmark` role was in the first
    eight. The answer flagged three `screening` roles that never got as far as
    a JD as `no_response` candidates if the nudges go unanswered — the
    stage rule for `screening` has no such path yet.

## Built: S6 (2026-11-30)

Code, tests, and one live click (task 3146 → run 13). The crontab line is
the maintainer's to install.

- **One trigger, two callers.** `POST /api/agent/sweep` →
  `sweep.request()` enqueues one `agent_sweep` task with one attempt, the
  handler's own setting. The button on `/agent` and `make sweep` (curl to the
  same route) take that one path, so a scheduled sweep and a clicked one
  differ only in who asked. Nothing runs in the request: the worker runs it
  under the lease, fencing and spend ceiling, as decision 6 requires.
- **Idempotent while live.** A request while a sweep is `pending` or
  `running` returns that task, not a second one; the live-task index
  (`tasks_one_live_idx`, `NULLS NOT DISTINCT`) makes it so even for two
  requests at once.
- **Refused past the daily limit (429), not queued.** The worker's
  `claim_limit` would hold a queued task until midnight and then run it
  unannounced — a sweep at an hour nobody chose. So the refusal is at the
  door, with the count ("3 of 3 sweeps already run today"), and the button
  is disabled with the same count under it. **503** without an Anthropic
  key: the handler is disabled then, and a queued task would wait forever.
- **`GET /api/agent/sweep`** — `SweepStatus`: the newest sweep task's status
  and error, the agent run it started (`run_id`), and `started_today` /
  `daily_limit`. `TaskStatus` is now served, so it is mirrored in
  `enums.ts` (`TASK_STATUSES`); `TaskKind` still is not.
- **`SweepBar` on `/agent`**, modelled on the Mail page's `GmailSyncBar`:
  polls every 3s while `pending` / `running`, once a minute otherwise (so a
  `cron` sweep shows up on a page left open); "run N" opens the run in the
  history replay; the run list and suggestions refetch when the task ends.
  A `pending` task reads "waiting for the worker" whether the worker is slow
  or not running — the page cannot tell, and does not guess.
- Tests (`tests/test_sweep.py`, 7 more): empty status; a request queues one
  single-attempt task; a second request while pending or running is the same
  task; status names the run a finished task started; past the limit is
  refused and nothing is queued; the route queues and reports; 503 without a
  key and 429 past the limit.
- **Live (2026-12-01):** **Run sweep** → task 3146 → run 13, `completed`,
  visible in history and opened from "run N". What it filed is in
  [§ Found: run 13](#found-run-13-2026-12-01).

### The `cron` line

```cron
# job_copilot: the pipeline sweep, weekdays 08:30 (needs `make dev` running)
30 8 * * 1-5  cd /path/to/job_copilot && make sweep >> logs/sweep-cron.log 2>&1
```

- **It only asks.** `make sweep` POSTs to the running backend; if `make dev`
  is down, curl fails and the log says so. Nothing is queued, so nothing
  runs late.
- **macOS `cron` skips a missed time** when the machine is asleep — it does
  not catch up on wake. That is the safe direction: a catch-up at wake time
  is when mail is most likely stale.
- **The wake-up race, fixed: the worker holds the sweep while mail syncs.**
  Within a minute of waking, the worker would claim the owed Gmail sync and
  the sweep in one pass; the sweep found mail stale and recorded `not_run`
  with a fresh sync seconds away, spending one of the day's three. Now the
  sweep's `claim_limit` is 0 while Gmail is connected and a sync is owed or
  live (`sweep.held_for_mail`), so it starts on the first pass after the
  sync. "Owed" as well as "live", because the sync task may not exist yet:
  the worker derives at most once per poll interval on a monotonic clock,
  which on macOS does not advance during sleep. **Not a way to hide a
  refusal:** a sync that keeps failing leaves gaps where none is live and
  the next is not yet due; the sweep starts in one and records "mail is
  stale" as before (tested). Not connected → nothing held, since no sync
  will come. Rejected: retrying a refused sweep, which re-pays the whole run
  and spends the day's budget on the refusal.

## Found: run 13 (2026-12-01)

The first sweep started from the button (task 3146): `completed` in 5 model
calls, 86s, ~$0.35 (cache read 57k, cache write 25k, output 6.5k tokens);
8 `suggest_action` calls, 7 filed, 1 skipped by the gate. The maintainer
judged them right **except one**, and that one shows a gap in the batch read:

- **An `interviewing` role was judged from its newest note, which was not
  its newest event.** The row's three notes were all from one day's
  meetings (end: "send the longer Calendly links"). Since then, the role had
  moved on *in mail only*: an assessment invite, a missed deadline, and two
  emails from the owner asking for a reset, unanswered. The model filed a
  "nudge them to schedule" follow-up without calling `list_emails`. A
  follow-up was owed; this one was about the wrong thing. The row shows mail
  only as dates (`last_inbound`, `last_outbound`), so nothing in it said the
  notes were stale. **Fix, not built:** `review_pipeline` carries the newest
  few emails per role as headers (date, direction, subject, a ~200-char
  snippet; no bodies), so mail newer than the newest note can be seen without
  descending. Cost: roughly 0.5–1k chars a role against S2's 2.3–4.8k.
- **Gmail drafts are stored, and counted as inbound.** The ledger's
  direction rule is "not `SENT` = inbound", and a draft has only `DRAFT`. 14
  draft rows exist, all attached. Harmless in this case (the draft was sent
  minutes later), but a draft saved and not sent reads as the employer
  replying, and moves `ball_in_court` to `us`. **Fix, not built:** skip
  `DRAFT` at sync, and delete the stored ones in a migration.
- **Checked and ruled out: a reply the app could not see.** Gmail itself
  has nothing from the employer after the owner's last email. What did turn
  up is a separate gap: the recruiter's two earlier LinkedIn messages were
  `filtered` at sync (bulk sender, subject names no tracked company), and a
  filtered row is never re-evaluated once the opportunity exists. Not the
  cause here (nothing from LinkedIn after them), but recruiter messages over
  LinkedIn whose subject names no company are dropped for good.

All three are in `TODO_features.md` § Mail and data in. The first is
2.5-adjacent (it is "the newest summary does not carry the state", counted
in S5's terms: one in eight again), but it is fixable in the batch read
without a summary table.

## Not in this doc

Triage-row expansion, 3b, Phase F, draft → send, I4. (I5-3 was pulled
in as S4.) See
[`ROADMAP.md`](./ROADMAP.md).
