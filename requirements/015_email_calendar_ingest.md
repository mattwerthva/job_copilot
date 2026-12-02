# Email and calendar ingest — read-only, before the sweep

**Status: sequenced 2026-10-15; build plan decided 2026-10-20 in
[`016_email_calendar_plan.md`](./016_email_calendar_plan.md).** Placed after Phase E
Commit 2 and before Commit 3 (`ROADMAP.md`). This doc records why it moved, what
it covers, and the design questions with a leaning on each. Where the plan
departs from a leaning here (§3.4 matching, §3.5 settled as its own table), the
plan says why.

Raw ideas: [`TODO_features.md`](./TODO_features.md), which absorbed the original `questions_tasks_for_agents.md` (2026-11-25).
Earlier position (an app-flow brainstorm, since removed): a new ingest
source is its own phase, and drafts need their own gate. The first half of
that is revised here; the second is unchanged.

---

## 1. Why it moved ahead of Commit 3

Measured on the live database, 2026-10-15:

| | |
|---|---|
| `emails` rows | **11**, all `source='manual'` |
| notes with a future `occurred_at` | **0** |

Two consequences, both for features already planned:

- **The activity rule is notes-only in practice.** Last contact is defined as
  the newest note *or email* (`services/ledger.py`), but almost no email is in
  the database. An opportunity whose recruiter replied by email reads as quiet.
  **Commit 3's sweep is built on that rule**, so without email it would suggest
  follow-ups that were already answered. The sweep is the first feature that
  cannot be right without this; that is why the ingest lands before it rather
  than after 3b.
- **The app does not know when the next interview is.** Granola covers meetings
  that happened; nothing covers meetings that are coming. That is why the
  interview-prep task has to be told who it is for.

Why not earlier than Commit 3: connecting a new source is a different concept
from tool use (auth, sync cursors, matching), and Commits 1–2 do not depend on
it. One concept at a time still holds; this is sequenced at the last point that
keeps the sweep correct.

---

## 2. Scope

**In:** read-only ingest of job-related email and calendar events into the
existing tables (and one new one, §3.5), matched to opportunities, readable by
agents through new read tools.

**Out, unchanged:** drafting or sending email, creating calendar events. Writing
something a human then sends is the first outward-facing side effect in this
app and keeps its own gate (now [`027_draft_send.md`](./027_draft_send.md)). When it comes, a draft
is a suggestion with a payload in Commit 2's `agent_suggestions` inbox; sending
stays human.

---

## 3. Design questions, with a leaning

### 3.1 Sync into the database, or read live through a tool?
**Leaning: sync.** The database is the source of truth, as it is for Granola.
The sweep, the ledger's activity rule and `list_opportunities(min_days_quiet)`
are SQL over local tables; a live-only source would be invisible to all three.
Sync also keeps tests fixture-driven (no network), the rule Granola ingest
already follows.

The alternative worth keeping in view: a tool that queries the mailbox live —
directly, or through an MCP server — at the moment an agent asks. Fresher, no
sync to maintain, but every read costs an API call and nothing outside the agent
can see the data. Possibly right later for *searching* old mail that was never
synced.

### 3.2 Scopes
**Leaning: read-only** (`gmail.readonly`, `calendar.readonly`). The app holds no
scope that could send or change anything. Same principle as the agent's
allowlist: authority is what the credential can do, not what the code promises.

### 3.3 Which mail comes in
**Leaning: only mail that matches the pipeline** — a contact's address, or a
company's domain — plus, optionally, a user-applied label. Personal mail is never
stored. The filter runs before anything is written, not as a later cleanup.

### 3.4 Matching mail and events to opportunities
**Leaning: deterministic first, then the model, behind the gate.** An exact
contact address or a single-company domain attaches directly. Anything ambiguous
(a shared ATS sender, a recruiter working several roles) becomes a proposal a
human accepts — the routing pattern, with the Phase B gate reused. Unmatched
items are not stored.

### 3.5 Where upcoming meetings live
**Open.** Two shapes:
- a future-dated `notes` row of kind `meeting`, which Granola later fills in
  when the meeting is recorded — one row per meeting across its life, but the
  join between a calendar event and a Granola note has to be found;
- a separate `calendar_events` table, linked to the note once it exists —
  cleaner lifecycles, one more table and one more tool.

Decide in the build plan, after looking at what Granola's notes carry about the
calendar event they came from.

### 3.6 Auth on a local app
OAuth installed-app flow; tokens stored locally, gitignored like `backend/.env`.
The worker (0c) runs the sync as task kinds, so retries, leases and the daily
ceiling apply as they do to extraction.

---

## 4. What it unlocks

- **The activity rule becomes true:** an email reply is contact, so "quiet"
  means quiet.
- **New read tools** on the Commit 1 ladder: `list_emails(opportunity_id)` (an
  index, like the note index) and `get_email(id)`; `upcoming_meetings(days)`.
- **Interview prep knows the next interview** — who, when, with whom.
- **Commit 3's follow-up suggestions** can cite the last email and suggest a
  reply; drafting that reply is the gated step that stays out of scope (§2).

---

## 5. Open, to settle in the build plan

- Provider specifics and the OAuth setup steps.
- §3.5, the shape of upcoming meetings.
- Backfill depth: how far back the first sync reads.
- Whether emails get chunked and embedded for `search_notes`, or stay separate.
