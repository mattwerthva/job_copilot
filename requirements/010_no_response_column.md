# Swap Negotiating out of the pipeline funnel, No Response in

**Purpose:** a self-contained work plan for one UI change, written so a session
with no prior context can pick it up. Small, but it has one real behavioural
consequence that should be chosen rather than discovered.

Status lives in [`ROADMAP.md`](./ROADMAP.md); the backlog is
[`TODO_features.md`](./TODO_features.md).

Measured 2026-09-16.

---

## The problem

The **Negotiating** column in the pipeline grid is dead space — it has never
held a row. What the pipeline actually lacks is a column for opportunities that
are **stalled but not dead**: applied or interviewed, then silence. Not
rejected, not withdrawn, not parked on purpose — just going nowhere.

That state already has a name in the system. It is simply filed as an ending.

## Why this is a tuple change, not a schema change

`Status.NO_RESPONSE` already exists and **13 pipeline rows use it**.
`Status.NEGOTIATING` has **0**. Closed sets in this project are app-layer enums
rather than DB enums (`CLAUDE.md`, architecture invariants), so reclassifying a
status is a membership change in two tuples plus their hand-mirrored copies.
There is no migration and no data backfill.

**Re-measure before starting** — this is a live database and the numbers move:

```bash
docker exec -i job_copilot_pg psql -U dev -d job_copilot \
  -c "SELECT status, count(*) FROM opportunities WHERE kind='pipeline' GROUP BY status ORDER BY 2 DESC;"
```

For reference, 2026-09-16:

| status | rows |
|---|---|
| not_selected | 17 |
| **no_response** | **13** |
| not_interested | 10 |
| bookmark | 9 |
| interviewing | 6 |
| applied | 3 |
| on_hold | 1 |
| **negotiating** | **0** |
| applying | 0 |

## The change

Move `NO_RESPONSE` from `TERMINAL_STATUSES` into `PIPELINE_STATUSES`, and
`NEGOTIATING` the other way. **The contract is mirrored by hand, so both sides
move in the same commit** — that rule is the reason `test_contracts.py` exists.

Touchpoints, all of them:

| file | what |
|---|---|
| `backend/app/enums.py` (~34–51) | the two tuples |
| `frontend/src/lib/enums.ts` (~16–31) | the mirrored arrays |
| `frontend/src/pages/PipelinePage.tsx` (133, 140) | hardcoded zero-fill funnel buckets for `negotiating` and `no_response` — **these break silently if missed** |
| `backend/tests/test_contracts.py` (~38, 43, 51) | pins the backend↔frontend mirror |
| `backend/tests/test_opportunities.py` (~408, 415) | asserts funnel ordering |
| `frontend/src/components/OpportunityGrid.tsx:72` | a comment describing the old ordering |

`STATUS_LABELS` already carries `no_response: "No response"` — no label work.
`negotiating` stays reachable on the detail page: it remains in
`TERMINAL_STATUSES`, which `DetailHeader` already concatenates into its options.

**`test_contracts.py` should fail after changing only one side.** That is the
mirror doing its job. If it passes, the test is not covering what it claims to.

## The behavioural consequence — decide it, do not discover it

Terminal statuses are hidden from the default grid (`enums.is_terminal`,
`include_terminal`). Moving `no_response` into the funnel makes **13 previously
hidden rows visible by default**.

That is the point of the change rather than a side effect — stalled is not
finished, and a stalled opportunity you cannot see is one you cannot chase. But
confirm it is wanted before committing, and say so in the commit message. It is
the only part of this diff that changes what the app shows without being asked.

## One open decision

Where does "No response" sit in the left→right funnel order? The order is
meaningful and rendered as-is.

The simplest reading takes Negotiating's slot at the right end —
`bookmark → applying → applied → interviewing → no response` — which parses as
"went in, then stopped." The alternative, placing it after `applied`, implies
stalling only happens before interviews, which the data does not support.

Recommend one with reasoning before writing code; do not just pick.

## Out of scope

**Computed staleness.** `no_response` is a status set by hand. Deriving "stalled"
from days-since-last-activity is a different and larger feature — it needs an
activity definition, a threshold, and a decision about whether it overrides a
human-set status. If the column would be better sorted by days-since-last-note,
propose it; do not build it here.

**The empty `applying` column.** It has 0 rows today and the same dead-space
argument could be made, but `applying` is a real stage that happens to be empty
this week, not a stage that has never been used. Different question.

## Definition of done

- `/verify` green: backend pytest, `ruff check`, `ruff format --check`,
  frontend build
- The grid shows a No Response column carrying its rows; Negotiating is gone
  from the funnel but still selectable on the opportunity detail page
- The funnel bar's counts are right, including the collapsed "other" bucket
- Commit message drafted to `_commit_msgs/` and approved before any
  `git commit` — see the workspace `CLAUDE.md`. Never push.
