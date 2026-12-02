# Mail direction — diagnosis & fix plan

**Status:** mostly built (2026-11-12 → 11-30); P4 is open and P2's `sent`
rule is deferred with a trigger. Step status is in §4 and ROADMAP. Slots into
the ingest track as **I3d** (admission + liveness) and an amendment to **I5**
(agent read tools) in
[`016_email_calendar_plan.md`](./016_email_calendar_plan.md).
**Investigated:** 2026-11-11, against the live database and mailbox, read-only.

Symptom: asked "which opportunities are waiting on feedback for over a week and
need a follow-up email?", the agent suggested following up with a recruiter the
owner had emailed the day before.

**It is three independent failures, stacked.** Fixing any one alone would not
have prevented the suggestion.

---

## 1. Evidence

| Probe | Result |
|---|---|
| The follow-up, in Gmail Sent | sent ~16h after the last successful sync; new thread; recipient `sam@acme.example`; subject does not name the company |
| Last `sync_gmail` task / last task of **any** kind | 2026-11-10 04:47 UTC, both. Syncs had run every 15 min until then |
| `app.worker` process | absent. The `make dev` shell, uvicorn and vite still running |
| The ladder (`mail_rules.match`) over that message, current index | `no_match` |
| Stored mail carrying Gmail's `SENT` label | **221 of 571** live rows (address 80, human 54, thread 45, company_name 25, domain 17) |
| LinkedIn-sent mail on opportunities | 96 routed by `contact_name`, 2 by `thread`, **0 by address** |
| What the agent's tools return about mail | `list_opportunities.last_contact` (one date). `get_opportunity` returns no mail at all |

The agent's own evidence was a meeting note ("will follow up within 3–4
business days"), plus a `days_quiet` that could not see the follow-up.

---

## 2. Problems

### P1 — the worker died silently

**Cause (from the captured terminal output):** the Postgres containers were
recreated at 2026-11-10 04:55 UTC, when the loopback port binding from
`cbc8f35` was applied (a changed port mapping forces Compose to recreate the
container). The worker's next poll got `psycopg.OperationalError: connection
refused` inside `Worker.derive()`. `run_forever` has no error handling around
`derive()` or `fill()` — only around each task's handler — so a database
restart of a few seconds ended the process for good. uvicorn survived the same
outage because it handles errors per request.

Not the cause, though it showed up in the same log earlier that evening:
`GoogleAuthExpired` on `fetch_email_body`. The Testing-mode refresh token
expired after 7 days; those tasks retried, and syncs worked again after a
re-auth. It will happen again every 7 days until the project is published,
which is one more reason for the staleness signal below.

`make dev` runs uvicorn, vite and the worker as background children of one
shell and `wait`s for all of them. When one exits, the others keep running and
nothing is printed again. Gmail sync, embedding and extraction all stopped,
and the UI showed nothing wrong: the app, the pages and the agent kept working
on data that had stopped updating.

**Fix (I3d):**
- **The worker survives a database outage.** Catch exceptions around each
  loop turn in `run_forever` (`derive` + `fill`), log them, back off
  (exponential, capped at ~60s) and continue. A task's own failure is already
  retried through `attempts`; this covers the loop itself. `--once` stays
  fail-fast, since it is run by hand and should exit non-zero.
- **Make a dead worker visible.** The Mail page already reads `sync_state`;
  show the age of `last_success_at` and flag it when it passes ~3× the sync
  interval. That one signal covers every cause (a crash, a token expiry, a
  laptop asleep), where a process supervisor covers only the first.
- **Make `make dev` fail loudly.** When any child exits, stop the rest so the
  terminal visibly ends. The obvious tool, `wait -n`, needs bash ≥ 4.3 and
  macOS ships 3.2 (the same constraint as GNU Make 3.81 in the Makefile
  header), so this is a poll loop over the child pids, or a `trap` on the
  worker's subshell that kills the process group.
- **Logs on disk.** Done: `make dev` tees each process to
  `logs/<run>/{backend,frontend,worker}.log` (gitignored; `logs/latest` points
  at the newest run). Pruning is a separate, manual `make clean-logs`, so
  `make dev` never deletes anything. The processes still write to stdout and
  the runner decides where it goes — no file handlers inside the app.

**Rejected:** a supervisor (launchd, `honcho`, `overmind`). It restarts a
crashing worker in a loop and hides the cause; the staleness signal is what
was missing, and a supervisor would not have provided it. With the loop
catching its own errors, the remaining crashes are bugs worth seeing.

### P2 — sent mail is admitted only when the recipient is already known

Gmail queries don't exclude Sent, the `address` and `domain` rules include
`to:` terms, and the ladder routes on To/Cc (`Message.counterparts`). So sent
mail is ingested — 221 rows — **when the tracker already knows the recipient's
address or the employer's domain.** A first message to a new address fails
every rule:

| rule | why it misses a cold outbound message |
|---|---|
| `address` | the recipient's real address was never stored (see §3) |
| `domain` | learned only from a company URL or an address a person assigned; neither existed |
| `contact_name` | matches the **sender's** display name, and the owner is the sender |
| `company_name` | the subject didn't name the company |

**Fix (I3d):** a `sent` admission rule — `in:sent after:{since}` — with routing
left to the ladder. For a message the owner sent, try the counterparts' domains
against the tracked company names with `domain_resembles` (already used to gate
domain learning), so `acme.example` routes to Acme without a stored URL. A
sent message that still doesn't match is tombstoned `filtered`, like unmatched
thread-expansion mail: it never becomes triage work.

Why admit all sent mail rather than add more `to:` terms: the owner's own
outbound mail is low volume and almost never noise, so admitting all of it and
dropping what doesn't route is cheaper and more reliable than guessing recipient
terms in advance. **Measure before shipping:** count `in:sent` over the D6
window, and how many of those the ladder routes, the same way I2 measured the
other rules.

#### Measured (I3d-3, 2026-11-13)

`make mail-dryrun ARGS="--sent"`, window from 2026-08-16, nothing stored.

| | count |
|---|---|
| `in:sent` in the window | **273** |
| already stored | **273** — 184 matched, 59 assigned, 30 marked personal by hand |
| not stored (what the rule would add today) | **0** |

The gap P2 describes is real but **transient**: a cold outbound message is
missing only until the tracker learns the recipient (a contact added, a reply
routed). Then the `address` rule's `to:` term admits it on the next sync. The
follow-up in §1 has since been stored that way.

How long the window stays open, for the 79 sent messages stored after the
first sync: 21 within 1h, 17 within a day, 41 later. The late ones cluster on
three storage dates (11-04, 11-09, 11-12), which are the days sync resumed
after an outage (token expiry, then P1), so the lag mostly measures outages
rather than missing rules. Messages sent while syncs were running were stored
within hours.

The candidate rung (counterpart domain `domain_resembles` a tracked company),
run over the 247 stored sent rows and compared with where they sit:

| | agrees | disagrees | ambiguous | no candidate |
|---|---|---|---|---|
| assigned (a person's placement) | 3 | 0 | 0 | 56 |
| matched | 66 | 1 | 2 | 119 |

Precise where it fires (69 of 70 decided agree), but it fires on fewer than a
third: most of the owner's mail goes to agency, consumer and relay addresses,
which no company name resembles.

**A defect in the fix as written above:** a sent message that does not route
is tombstoned `filtered`, and the sync never re-reads a stored row, tombstones
included. Today the cold outbound case heals itself once the address is
known; with the tombstone it would be lost for good. Whatever I3d-4 becomes,
unmatched sent mail must not be tombstoned.

**Decision: I3d-4 deferred (2026-11-19).** It would admit nothing today, and
the late storage it targets came from outages, which I3d-0 (the loop survives
them) and I3d-1 (a visible staleness flag) address directly. Direction-aware
tools (I5) do not depend on it: they read the `SENT` label on mail that is
already stored.

**Trigger:** a re-run of `make mail-dryrun ARGS="--sent"` reports sent mail
*not stored* while syncs are healthy, or the sweep (Commit 3) suggests a
follow-up the owner already sent. If it is built, unmatched sent mail is left
unstored, so the next sync reads it again, rather than tombstoned.

### P3 — the agent cannot tell its owner's mail from the employer's

`ledger.load` builds `last_contact` from `notes ∪ emails` with no direction.
Its docstring says last contact is "the employer speaking", and that a
follow-up is owed on the employer's silence. The SQL does not implement that:
every one of the 221 sent rows resets `days_quiet`. Had the follow-up been
ingested, the opportunity would have shown 1 day quiet and dropped out of the
answer — the right result for the wrong reason, and wrong the other way when
the owner has sent five unanswered nudges.

And the model has nothing to reason with: `get_opportunity` returns no mail, so
the only thing it ever learns about email is one date.

**This is a tool-data fix, not a prompt fix.** A prompt cannot ask the model to
weigh information its tools never return.

**Fix (I5, amended):**
1. **Ledger:** replace `last_contact` with `last_inbound` (employer: notes and
   received mail) and `last_outbound` (mail the owner sent). Direction from
   `'SENT' = ANY(labels)` — already stored, no migration. `days_quiet` counts
   from `last_inbound`, which is what its docstring always claimed. Chat's
   golden-file test (`tests/test_chat.py`) pins the rendered ledger, so either
   chat keeps a combined column or the golden file is regenerated in the same
   commit, on purpose.
   *Decided 2026-11-19: chat keeps the combined column.* `ledger.load` returns
   `last_contact` over both directions beside the two new dates, so
   `build_context` and its golden file are unchanged and Phase D's freeze
   holds. The cost: corpus chat stays direction-blind ("days since contact"
   still moves on the owner's mail) until Phase D resumes and can take the
   change on purpose. Measured at the switch: 10 of 50 open roles had the
   owner's mail as their newest contact; 5 changed `days_quiet`, by 2 to 43
   days.
2. **`list_opportunities`:** return both dates, plus `ball_in_court`:
   `them` when `last_outbound > last_inbound`, else `us`. Computed in SQL so a
   filter and the reported value cannot disagree — the reason `days_quiet` is
   computed there.
3. **`list_emails(opportunity_id)`** (already planned for I5): an index rung —
   date, direction, counterpart, subject, email id; `get_email(id)` for a body.
4. **Prompt, last and small:** "when the last message is yours, a follow-up is
   not yet owed — say when one will be."

   *As built (I5-5):* that line is too absolute — an email the owner sent two
   weeks ago with no answer does deserve a nudge. So `list_opportunities` also
   returns `days_since_outbound` (computed in SQL, so the model never
   subtracts dates), and the line says: when `ball_in_court` is `them`, judge
   the follow-up by `days_since_outbound`, not `days_quiet`, and if the owner
   wrote recently, say when a nudge would be due.

   *Live run (agent run 8, 2026-11-19, the original question):* completed in 5
   model calls, 46s; read the list, 4 opportunities and 4 note summaries.
   It filed 2 follow-ups, both where the owner's last email was 9 and 11 days
   old, and each rationale names that email and its age — the model now
   reasons from the direction it could not see before. It also tried the §1
   opportunity again, and the suggestion gate refused it `resolved_recently`
   (I5-4): that follow-up was marked done and nothing inbound has arrived.
   The literal acceptance case — a follow-up sent the day before — has no
   live instance today (0 open roles with outbound under 7 days and
   `days_quiet` ≥ 7); the unit tests cover it.

### P3b — suggestions re-arm on the owner's own mail

`suggestions._LAST_ACTIVITY` counts any email after a decision as "something
new happened". Mark "follow up with Sam" done, send the follow-up, and the
sent message itself makes the suggestion eligible again. For a follow-up
suggestion, only inbound activity should re-arm it. Fix alongside P3, from the
same direction column.

*As built (I5-4):* a `follow_up` re-arms on notes and on mail without the
`SENT` label. Status changes are left out too: they are the owner's
bookkeeping, the same reason the ledger excludes them from quiet. `prep` and
`status_change` suggestions keep the broad rule, since news of any kind can
make them right again.

### P4 — triage shows the owner as the counterpart on mail they sent

Found after the restart: the only unrouted row was a message the owner sent.
The triage row renders `from_name <from_addr>`, and **New…** prefills the
contact name from `from_name` (`EmailAttachControls.tsx`), so both show the
owner. The recipient is invisible without opening the mail client. The
frontend cannot tell direction: the email shape in `api.ts` carries
`to_addrs` but not `labels`.

**Fix (I3d):** expose `sent_by_me: bool` on the email model (derived from
`'SENT' = ANY(labels)`, mirrored in `models.py` ↔ `api.ts` in the same
commit). For a sent row: show `To: <first counterpart>`, prefill the new
contact's email and company from the recipient, and leave the name blank —
stored mail keeps To/Cc addresses, not display names, so a blank name is
honest where the owner's name is wrong. The same flag is what P3's
`list_emails` needs, so it is built once.

Related, already in `TODO_features.md`: read the full body from the triage
row before deciding.

### P5 — a scheduler's address was learned as if it were a person's

*Found 2026-11-12, after this doc was written. Fixed the same day (I3d-6).*

**Symptom:** one opportunity suddenly carried 26 emails, all Calendly booking
notices from `notifications@calendly.com`, dated from the start of the
backfill window. Most were for other employers, and some for nothing
job-related at all.

**Cause, from the rows:**

1. The owner assigned one booking notice ("New Event: Dana Whitfield -
   Globex - …") to its role by hand. That was correct.
2. `load_index` learns addresses from **assigned** emails (on purpose: a
   person's decision is evidence the rules did not produce). The address went
   into `address_opps` → that role.
3. At the next sync this one wrong key did two things:
   - **admission**: every address key becomes a `from:` term in the Gmail
     queries (`queries`, the `address` rule), so the sync fetched every
     Calendly notice in the window. 28 of the 30 stored Calendly rows were
     stored by that one sync.
   - **routing**: the ladder's first rung matched all of them to that role,
     including the already-stored rule-owned rows, which are re-laddered every
     sync.
4. Three more notices were then assigned by hand to three other roles. One
   address on four open roles is a tie, `_one` refuses it, and the next sync
   moved all 26 to `unrouted`. The tie only hid the bug: once three of those
   four roles closed, the remaining open one would take every booking again.

**Why the guard missed it:** `is_shared_sender` exists for exactly this
("`no-reply@greenhouse.io` on one opportunity's mail says nothing about the
next message from it"), but it covered ATS and job-board domains only. A
scheduler is the same kind of sender: one address booking every employer's
calls.

**Fix (I3d-6):** `SCHEDULING_DOMAINS = ("calendly.com",)`, part of both
`is_shared_sender` and `is_platform`. So the address is never an address key
(from attendees, contacts or assigned mail), never a domain key, and never
taught to a contact by `learn_contact_emails`, which uses the same predicate.

- **No admission rule for it**, unlike `ats` (`from:greenhouse.io`). Personal
  bookings come from the same address. A notice reaches the tracker when its
  subject names a tracked company: the `company_name` query admits it and that
  rung routes it, the same way an ATS notice is routed.
- **Rows already stored stay stored.** The fix stops new admission and
  re-routing; it does not delete mail. The 26 sit in triage as `unrouted`,
  where **Personal** clears them. Rows assigned by hand keep their decision.
- **Only Calendly.** Other schedulers (cal.com, GoodTime, calendar
  invitations) would have the same failure, but none has been seen in this
  mailbox. Add a domain when one is; the fix is one entry in the tuple.

**Rejected:** not learning from assigned emails at all. The assigned rung is
how a person's correction teaches the rules a recruiter's address, and that
is the common, valuable case. The failure is one class of sender, so the fix
names the class.

---

## 3. Contacts with a relay address

A contact first met on LinkedIn may have a stored address like
`<uuid>@reply.linkedin.com`. Measured:

- It is **inert for matching.** `is_shared_sender` treats `linkedin.com` as a
  job board, so `load_index` never keys it, and the sync never learns one.
  LinkedIn mail routes by the sender's display name (`contact_name`, 96 rows).
- Its cost is the **slot**: `contacts.email` is one column, so the relay
  address sits where the direct one belongs, and the direct address — the
  strongest rung — is never matched.

**Fix:** the data fix is one edit (put the direct address in the slot). To stop
it recurring, the contact form warns when an address is on a shared-sender
domain. No migration.

**Deferred:** a `contact_emails` table (several addresses per contact, typed
direct/relay). Trigger: a contact with two *real* addresses that both need to
match — that is the case one column cannot represent; a relay address is not.

---

## 4. Plan

| step | change | verify |
|---|---|---|
| 0 | Restart `make dev` (now logging to disk); cause recorded in P1 | `tasks` gains rows; `sync_state.last_success_at` moves; `logs/latest/worker.log` exists |
| I3d-0 | Worker loop survives errors in `derive`/`fill`, with backoff | test: a `derive` that raises once → loop logs, continues, next turn succeeds; live: `docker compose restart` with the worker up |
| I3d-1 ✅ | Sync staleness on the Mail page — built in [026 S3](./026_sweep_and_status_brief.md#built-s3-2026-11-30) as `GmailSyncStatus.stale`, shared with the agent | stop the worker, page flags it after 3× interval ✅ (2026-11-30) |
| I3d-2 | `make dev` exits when any child exits | `kill` the worker pid → whole recipe ends |
| I3d-3 ✅ | Measure `in:sent` over the window (dry run, nothing stored) | counts recorded in P2 |
| I3d-4 ⏸ | `sent` admission rule + owner-sent domain routing — deferred on I3d-3's numbers, trigger in P2 | fixture test: cold outbound to `acme.example` routes to Acme; unmatched outbound is not stored |
| I3d-5 | `sent_by_me` on the email contract; triage row and **New…** use the recipient for sent mail (P4) | contract test; a sent unrouted row shows `To:` and prefills no name |
| I3d-6 ✅ | Scheduler domains are shared senders (P5) | fixture test: an assigned Calendly notice teaches no address and no query term; a notice naming a company still routes by `company_name`; live: the next sync stores no new Calendly mail outside a company match |
| I5-1 ✅ | Ledger `last_inbound` / `last_outbound`; `days_quiet` from inbound | unit test: outbound after inbound leaves `days_quiet` unchanged; chat keeps the combined `last_contact`, golden file unchanged (decided 2026-11-19, below) |
| I5-2 ✅ | `list_opportunities` direction fields + `ball_in_court` | tool schema test; filter and value one SQL expression; the live run is I5-5's acceptance, after the prompt line |
| I5-3 ✅ | `list_emails` / `get_email` — built in [026 S4](./026_sweep_and_status_brief.md#built-s4-2026-11-30), with email evidence on suggestions | tool tests ✅; live run reads a thread ✅ (agent run 11) |
| I5-4 ✅ | Last activity inbound-only for follow-ups (`suggestions._last_activity`) | test: sent mail or a status change after "done" does not re-arm; a reply does; `prep` still re-arms on any activity |
| I5-5 ✅ | One prompt line on whose turn it is, plus `days_since_outbound` | live run on the original question no longer suggests the follow-up (run 8, below) |

Order: 0 first (nothing else can be observed with the worker dead); I3d before
I5, because direction-aware tools over mail that was never ingested would still
be wrong; I5-1 before the Phase E sweep (Commit 3), whose "quiet" rule is
exactly this definition.

---

## 5. Out of scope

- **Updates written inside an existing note.** A dated line appended to an
  old tracker note ("spoke 11/08, client delay, resubmitting") keeps the note's
  original `occurred_at`, so `last_contact` doesn't move. Using `updated_at`
  is wrong — it moves on every embedding and extraction stamp, and on a typo
  fix. Reading dated entries out of free text is an extraction problem, not a
  mail one.
- Drafting or sending the follow-up (`016_email_calendar_plan.md` §5).
- Calendar (I4).

## 6. Open questions

- ~~What killed the worker?~~ A Postgres restart reaching an unguarded
  `derive()` (P1).
- Is I3d-2 (`make dev` exits when a child dies) still worth it once I3d-0 and
  I3d-1 land? A loop that survives outages plus a visible staleness flag may
  be enough; decide after living with both.
- ~~Does `ball_in_court` belong in the ledger, or should the model derive it
  from the two dates?~~ In the ledger SQL (I5-2), for the reason `days_quiet`
  is: `list_opportunities` filters on it, and a filter and a reported value
  computed in two places can disagree. Chat does not render it (it keeps the
  combined column, I5-1), so there is nothing to keep in sync there.
  Measured at the switch: 17 of the 56 open roles quiet a week or more were
  waiting on the employer's reply.
