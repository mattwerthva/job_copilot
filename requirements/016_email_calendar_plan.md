# Email and calendar ingest — build plan

**Status: decided 2026-10-20** (D1 one Google account for mail and calendar; D2
rules plus a hand-applied label; D6 backfill from the oldest open opportunity). The why and the scope are in
[`015_email_calendar_ingest.md`](./015_email_calendar_ingest.md); this doc is the how.
Sequenced after Phase E Commit 2 and before Commit 3 (`ROADMAP.md`).

Read-only throughout. Nothing here drafts, sends, labels, archives or creates
anything in the mailbox or the calendar.

---

## 0. The starting point, measured (2026-10-20)

| | |
|---|---|
| `emails` rows | 11, all `source='manual'` |
| contacts with an email address | **0 of 72** |
| companies with a URL (a domain to match on) | **10 of 85** |
| distinct attendee addresses on Granola notes (other than the owner's) | 57 across 41 domains, on 39 opportunities |
| …of those domains, shared by more than one opportunity | 2: a consumer mail domain, and a staffing agency working two roles |
| open opportunities* | 34 |
| …with a counterpart's address on any note | **6** |

\* `bookmark`, `applied`, `screening`, `interviewing`, `on_hold`.

**What this changes in the design doc's leaning (§3.4).** "An exact contact
address or a single-company domain attaches directly" assumed the addresses
existed. They mostly don't where they matter. Most open rows are `applied`,
with only a solo tracker note, so no counterpart has ever been in a meeting.
The mail those rows are waiting on comes from an applicant tracking system
(ATS) sender shared by many companies, or from a company domain the tracker
doesn't hold. Address and domain matching will attach mail for the six rows
that have had meetings. Everything else depends on the company name in the
sender's display name or the subject, which ATS mail nearly always carries.

That makes measurement the first step after auth (I2), before anything is
stored.

---

## 1. Decisions

### D1 — Provider and auth: Google, OAuth installed-app flow, read-only scopes
`gmail.readonly` and `calendar.readonly`, one consent, one refresh token stored
in a gitignored file beside `backend/.env`. A `make google-auth` target runs
the browser consent once; the sync code only ever refreshes.

- **Rejected: IMAP with an app password.** Simpler, but the credential can
  read, delete and move mail. §3.2's principle is that authority is what the
  credential can do, and IMAP has no read-only credential.
- **Rejected: the claude.ai Gmail/Calendar connectors.** They belong to the
  chat client, not to this app, and the worker can't call them.
- **Known setup cost:** a Google Cloud project and an OAuth client of type
  "Desktop app", created by hand. A project in "Testing" status issues refresh
  tokens that expire after **7 days**. To verify in I1: whether moving the
  project to "In production" (unverified, owner-only use) lifts that for these
  scopes. If not, weekly re-consent is the cost, and a sync that hits an
  expired token must say so plainly rather than read as "no new mail".

**As built (I1, 2026-10-21).**
- **The flow is written out (`app/google_auth.py`), not Google's library.**
  `google-auth-oauthlib` pulls `cryptography` 50.x, which would not build on
  the dev machine's Rust toolchain, and pinning an older one would be a
  permanent workaround. The protocol is small: RFC 8252 loopback redirect on
  `127.0.0.1` with a random port, PKCE S256, a `state` check before the code
  is exchanged, and the granted scopes checked at login (the consent screen
  lets a person untick one). The token file is written 0600 from creation,
  through a rename. API calls are plain `httpx` with a bearer token.
- **Verified live:** consent granted both scopes; `make google-whoami` read
  the Gmail profile and the primary calendar. The mailbox holds about 220K
  messages, which is the scale D2's prefilter is there for.
- **Still open, the 7-day question.** The token records `obtained_at`. If
  the project stays in Testing, refresh fails with `invalid_grant` around
  2026-10-28 and the app says to run `make google-auth`. Whether publishing
  the project (unverified, owner only) lifts the expiry for a restricted
  scope is to be recorded here once tried.
  **Answered in part (2026-10-29): it expires.** The token obtained
  2026-10-21 21:20 UTC refreshed for the last time on 2026-10-28 21:14; the
  next sync failed with `GoogleAuthExpired` and recorded the reason in
  `sync_state.last_error`, which the Mail page shows. So in Testing the cost
  is a weekly `make google-auth`. Still to try: publishing the project, then
  re-consenting (a token issued under Testing keeps the Testing expiry).
  **Published 2026-12-01; the token test is still running.**
  - *Publishing needs public homepage and privacy-policy URLs.* With them
    missing, the console greys out Publish ("Valid app name, support email,
    homepage url, and privacy policy url are required for switching the app
    to external production mode"), and it refuses `localhost`. A static page
    on a free GitHub Pages site, with its domain added as an authorized
    domain, was enough. No logo, so there's no brand verification.
  - *Verification is requested, not enforced.* The project went to *In
    production* unverified. It keeps an "Your app requires verification"
    banner, consent shows the "Google hasn't verified this app" screen, and
    the lifetime cap is 100 users. None of that matters for one user, and
    no review was submitted (for `gmail.readonly` that means a paid security
    assessment).
  - *The "Personal" audience* that Google's docs describe (no verification,
    no 7-day expiry, creator-only) was not offered to a gmail.com account in
    a new project: only External, and Internal greyed out. An existing
    External app can't switch to it anyway.
  - *`gmail.send` is declared* under Data access next to the two read
    scopes, ahead of 027 S3. Saving it changed nothing else.
  - *Re-consented:* `token_obtained_at` 2026-12-02T03:37Z. Under Testing it
    would expire around 2026-12-09. **Re-check with `make google-whoami` on
    or after 2026-12-10** and record the answer here.
- **Sharing.** Three levels, cheapest first: each person creates their own
  client (today); the owner adds them as test users (up to 100, an
  "unverified app" warning, the 7-day expiry); or Google verification, which
  for `gmail.readonly` as a restricted scope means a yearly third-party
  security assessment. Moving between the first two is a config change,
  because the client file path is a setting. A hosted multi-user version is
  a different project (deployment, accounts, per-user data) and not planned.

### D2 — Which mail is fetched: a job-signal prefilter, before anything is stored
Personal mail is never stored and never sent to a model. A message is job
mail if any of these holds, checked on headers only (from, to, subject, date):

1. it carries a Gmail label the owner applies by hand (`job-search`), the
   override for anything the rules miss;
2. a party's address is a known counterpart address (Granola attendees,
   contacts);
3. a party's domain is a known company domain (company URL, counterpart
   addresses), excluding consumer mail domains;
4. the sender is a known ATS domain (a short list in code: Greenhouse, Lever,
   Ashby, Workday, …).

Mail that passes gets a **thin record**: from, to, subject, date, Gmail's
snippet, thread id and threading headers. It does not get the body (D3).
Mail that fails gets no record at all. A thin record for every message
would still store the sender and subject of all personal mail, and a subject
is content. The prefilter is the privacy boundary, so it is a pure function
with its own tests.

### D3 — Matching to an opportunity: a deterministic ladder, first hit wins
Each stored email records `match_method`, so the ladder's coverage is
measured from data rather than guessed:

1. **thread** — another message in the same Gmail thread is already attached;
2. **address** — a counterpart address seen on exactly one opportunity's notes;
3. **domain** — a company domain belonging to exactly one opportunity;
4. **company name** — the sender display name or subject contains exactly one
   company name in the tracker, and that company has exactly one open
   opportunity.

Anything ambiguous (two open roles at one company, a staffing agency, no name
found) stays a thin record with `opportunity_id` NULL, in a **triage** list
for a person to assign.

**The lifecycle**, as `emails.triage_status`:

```
  passes D2 ──► thin record ──► rules match ──► MATCHED   (match_method = rule)
                     │                              │
                     ├── no match / ambiguous ──► UNROUTED ── person assigns ──► ASSIGNED
                     │                                                           (match_method = human)
                     └── person marks personal ──► PERSONAL (tombstone)

  MATCHED / ASSIGNED ──► fetch_email_body task ──► full record: timeline,
                                                   activity rule, agent tools
```

- **The body comes only after a match.** Gmail's `format=metadata` returns
  headers and a snippet, which is enough to match on and enough for a person
  to triage by. A `fetch_email_body` task kind is derived for "attached to an
  opportunity, body not fetched", the same derive pattern as embedding. Most
  unrouted mail never has its body stored.
- **Personal is a tombstone, not a delete.** Deleting the row would let the
  next sync recreate it. Marking personal erases sender, recipients, subject,
  snippet and body and keeps only the Gmail message id and the status, so the
  sync skips it for good. "Ignore this sender" adds the address to an
  `ignored_senders` list that D2 checks first.
- **The person's decision wins.** The rules never overwrite `assigned` or
  `personal`, the same rule as a rejected proposal not being proposed again.
  Assigning or reassigning one message moves the rest of its thread with it,
  except messages a person placed individually.
- **Unrouted and personal rows are invisible downstream.** The activity rule,
  the timeline and the agent tools read only rows attached to an
  opportunity. So the model sees bodies of matched or assigned mail, never
  the triage list.
- **One table, not a staging table.** The 11 manual rows become `assigned`.

**No model in the sync path, at first.** The ladder is cheap, explainable and
testable from fixtures. A model router is added only if I2's measurement or
the unrouted list shows the ladder failing often enough to matter. Then it
runs only on mail that already passed D2, as a proposal through the existing
gate, never as a direct write.

### D4 — Upcoming meetings: their own table, `calendar_events`
Not future-dated `notes` rows. A note is the record of a conversation, and
every process in the app treats it that way: the worker derives embedding and
extraction for it, `build_context` and the brief read it, and the activity rule
counts it as contact. An empty future note would trigger all of them wrongly.
An event also has a different lifecycle (rescheduled, cancelled) that notes
don't model.

`calendar_events`: `id, external_id (unique), opportunity_id, title,
starts_at, ends_at, attendees JSONB, status (confirmed|cancelled), html_link,
note_id (NULL until the meeting is recorded), source_updated_at, created_at`.

**Linking an event to its recording.** Granola's payload carries
`calendar_event.calendar_event_id`, which the mapper drops today. Store it as
`notes.calendar_event_id` (a Granola `force_refresh` backfills it). If it
equals Google's event id (to verify in I4), the link is a join; if not, fall
back to the same start time ± 15 minutes with an overlapping attendee.

The activity rule (`ledger`, `suggestions._LAST_ACTIVITY`) does **not** count
a future event as contact. A scheduled interview is not a reply, and counting
it would hide a quiet thread behind a meeting next month.

### D5 — Sync mechanics: cursors, as worker task kinds
- **Gmail:** the first sync is a `messages.list` query bounded by D6. After
  that, `history.list` from the stored `historyId` returns only what changed.
  An expired history id (Gmail keeps about a week) falls back to a bounded
  query, which is safe because the upsert key is the message id.
- **Calendar:** `events.list` with a `syncToken`. A 410 response means the
  token expired, so do a full resync of the window.
- **Both** are task kinds on the 0c worker (`sync_gmail`, `sync_calendar`),
  derived when the stored cursor is older than an interval. That's the same
  derive pattern as embedding, so leases, retries and the error column come for
  free. A `sync_state` table holds one row per source: cursor, last success,
  last error.

### D6 — Backfill depth: from the oldest open opportunity's `created_at`
Enough to make "last contact" true for everything still open, and no older
than that. Closed rows don't need their mail for anything planned.

### D7 — Not embedded, not in `search_notes`
Emails get their own read tools (I5). Whether to chunk and embed them for
retrieval is a later question, settled on evidence from agent runs that needed
to search mail.

---

## 2. Commits

| | | spends? |
|---|---|---|
| **I1** | Google auth: Cloud setup steps in the README, `make google-auth`, token store (gitignored), a `whoami` check that reads the profile and nothing else. Verify the 7-day token question. | no |
| **I2** ✅ | **Measure, store nothing.** `python -m app.mail_dryrun`: fetch headers for the D6 window, apply D2 and D3, print counts per rule, per match method and per lifecycle state (matched / unrouted), plus open opportunities with no match. Decides whether D3 needs a model step. | no (Gmail API is free at this volume) |
| **I3** | Gmail sync: migration (`emails.thread_id`, `message_id_header`, `references_header`, `to_addrs`, `snippet`, `triage_status`, `match_method`, `labels`, unique `(source, external_id)`, `sync_state`, `ignored_senders`), the `sync_gmail` and `fetch_email_body` task kinds, a triage page (assign, reassign, mark personal, ignore sender), emails on the opportunity timeline. Fixture-driven tests: no network. | no |
| **I4** | Calendar: `calendar_events`, `notes.calendar_event_id` + Granola backfill, the `sync_calendar` task kind, upcoming meetings on the opportunity page and the pipeline. | no |
| **I5** | Agent read tools on the Commit 1 ladder: `list_emails(opportunity_id)` (an index), `get_email(id)`, `upcoming_meetings(days)`. Interview prep can find the next interview itself. | live runs only |

I3 and I4 are independent once I1 is in.

**I3 stores the threading headers now, for a reply later.** `Message-ID` and
`References` are what make a reply land in the existing conversation, in this
mailbox and the recipient's. They cost nothing to capture during sync. Getting
them after the fact means re-fetching every message, so they go in with I3
even though nothing reads them until drafting (§5).

---

## I2 — measured (2026-10-21)

`make mail-dryrun`, window from 2026-08-16 (D6), headers only, nothing
stored. About two minutes a run: Gmail's per-user, per-minute quota answers
with a 403 `rateLimitExceeded` after about 250 metadata reads, which the
client now retries (`gmail_client.py`). Three runs, each changing one thing:

| | run 1 | run 3 (as committed) |
|---|---|---|
| admitted | 704 | 668 (100 of them sent by the owner) |
| matched by address | 101 | 101 |
| matched by domain | 426 | 80 |
| matched by company name | 115 | 76 |
| matched by thread | 0 | 23 |
| unrouted, ambiguous | 17 | 17 |
| unrouted, no match | 45 | 371 |
| open opportunities with matched mail | 21 of 35 | 19 of 35 |

**Run 1 looked like 91% routed, and much of it was false matches.** The
report's sender-domain breakdown per method showed why:

- **A platform domain counted as a company domain.** One tracked company's
  URL was a LinkedIn page, so every LinkedIn notification matched that
  opportunity by domain. Fixed: ATS, job-board and consumer domains are never
  company domains, wherever they were learned (`is_platform`).
- **Companies the owner is also a customer of.** A product's marketing mail,
  a newsletter that mentions companies, and LinkedIn posts by someone at a
  tracked company all matched by name. Fixed: the company-name rule ignores
  bulk mail (a `List-Unsubscribe` or `List-Id` header) unless the sender is
  an ATS, and never applies to job-board senders.
- **Short names were skipped**, which left an "{acronym} Application
  Received" message unrouted. Fixed: names under four characters are matched
  case-sensitively instead of skipped.

Run 3's matches are clean by inspection: address and domain matches are
recruiting firms and company domains, and company-name matches are ATS
senders and recruiters. The 23 thread matches were checked one by one: they
are recruiter conversations that began as LinkedIn messages and continued by
email, where the owner's reply matched by name and the thread pulled in the
LinkedIn notifications around it.

**What is left unrouted, and what it means for I3:**

- **Job-board mail is 286 of the 388 unrouted**: invitations, profile views,
  alerts. Admitting it as its own rule stores noise to recover a few recruiter
  threads, and the thread rule already recovers those once a reply matches.
  **Change for I3:** drop `job_board` as an admission rule. Instead, when a
  message matches, fetch its whole Gmail thread (`threads.get`), so the
  LinkedIn side of a conversation comes in because the person engaged, not
  because LinkedIn sent it.
- **Unmatched bulk mail from non-ATS senders** (marketing that names a
  tracked company) would fill the triage list with things no person needs
  to assign. **Change for I3:** such mail is not admitted at all.
- **The real triage queue is small.** The 17 ambiguous messages are one
  employer with two open roles: true ambiguity, a person's call. The rest
  is mostly ATS receipts that name a role but not the employer. That is a
  few dozen messages over two months. **D3 stays model-free:** nothing
  here is a job a model would do better than one click.
- **16 open opportunities have no matched mail.** Several have a role title
  where the company name should be, or no company, so the rules have nothing
  to search for. That is tracker data quality, not a mail rule. Others were
  applied to through a portal that has not written back yet.
- **The label rule admitted nothing:** the `job-search` label does not exist
  yet. It is the override for anything above, once the owner creates it.

## I3a — as built (2026-10-22)

Backend only; the page is I3b. Migration 0016, `services/gmail_sync.py`, the
triage operations in `services/emails.py`, two task kinds.

**Changed from D5: no `history.list` cursor.** Every sync re-runs the D2
queries over the whole D6 window and reads headers only for ids not already
stored. Listing ids is cheap (no headers, 500 a page), and re-asking catches
what a mailbox cursor cannot: mail that became job mail because the TRACKER
changed (a company or contact added today, a label applied to an old
message). `sync_state` keeps no cursor, only when a sync last started (which
decides when the next is owed), its last success, error and counts. If the
window grows enough that listing is slow, a cursor for new mail plus a
re-query on tracker change is the fallback.

**The rules keep routing.** Each sync runs the ladder over new messages and
every stored `matched`/`unrouted` row, so a message unrouted last week is
routed this week once its sender is known. Rows a person placed (`assigned`)
or erased (`personal`) are never touched. A thread a person placed pulls its
rule-owned messages with it, even against an address match.

**A feedback loop, closed before it opened.** `load_index` learns counterpart
addresses from stored emails. Learning from rule-matched rows would let one
wrong match become an address key and repeat itself as fact, and an ATS
no-reply address attached to one opportunity would route every later receipt
there. So the index learns only from `assigned` rows, and never treats an ATS
or job-board address as a person.

**Thread expansion** (`threads.get`, metadata) runs for threads in which a NEW
message matched by rule. A thread message that is still unmatched becomes a
`filtered` tombstone: it never passed D2, so it gets no triage row.

**Tombstones** (`personal`, `filtered`) keep `source`, `external_id` and the
status; every other column is erased. A CHECK makes "matched or assigned"
and "has an opportunity" one fact, so neither the sync nor a PATCH can leave
them disagreeing.

**The queue grew a second subject.** `tasks.email_id` joins `note_id`, and the
one-live-task index is `(kind, note_id, email_id) NULLS NOT DISTINCT`: one
live task per note, per email, and one per subject-less kind (`sync_gmail`).
`derive` takes a `Subject` naming the table its predicate is written over.

**First real sync (2026-10-22), on the worker, 144 s:**

| | I2 run 3 (dry run) | I3 first sync (stored) |
|---|---|---|
| matched: address / domain / company_name / thread | 101 / 80 / 76 / 23 | 107 / 80 / 76 / 23 |
| unrouted (the triage list) | 388 | 28 |
| filtered tombstones | — | 101 |
| open opportunities with matched mail | 19 of 35 | 19 of 35 |

The ladder routes the same when it stores as when it only counted; address
is up 6, which is mail that arrived after the dry run. Triage fell from 388
to 28 because job-board mail is no longer admitted and unmatched bulk mail is
filtered. Thread expansion read 6 messages no rule admitted. The worker then
derived 286 `fetch_email_body` tasks, one per attached message.

## I3b — as built (2026-10-29)

The page side. A **Mail** page (`/mail`, `MailPage.tsx`) and the opportunity
timeline; no new routes, the I3a API was enough.

- **Sync status is read, not awaited.** "Sync now" only marks a sync owed
  (`last_started_at = NULL`); the worker runs it. The page polls the
  `sync_state` row every 3 s while it is queued or running and stops when it is
  idle or failed. Its phase is derived from the row alone: queued (no start),
  running (started after the last success), failed (`last_error`), idle. For
  "failed" to mean the latest run, a sync now clears `last_error` when it
  starts. Without that, a retry after a failure read as failed until it ended.
- **Triage list:** sender, subject, snippet, a "bulk" and an "N in thread"
  tag, and three ways out: attach (the thread follows), personal, ignore
  sender. The two that erase ask twice, inline, and the ignore button says how
  many waiting messages it will erase. The list is invalidated after every
  action, never edited in the cache, because one action can remove several
  rows and only the server knows which. The nav shows the unrouted count.
- **Timeline:** a synced email shows its sender's name, Gmail's snippet until
  the worker has fetched the body ("no text body" after, for a message with
  none), and, when a rule placed it, which rule. Move and Personal correct a
  wrong match; Move is an assign, so it also teaches the index the sender.
  Manual emails render as before.
- **Open:** the busiest opportunity has 36 synced messages on its timeline,
  each a full card. If that buries the notes, a thread-collapsed view is next.

## I3c — matching fixes and the tools to finish triage by hand (2026-10-29)

Found by using I3b on the real pipeline. The owner fixes the data by hand
(no scripts); this makes the rules stop causing it and the page able to fix it.

**What was wrong, measured on the dev database:**

- **The domain rule learned an agency's domain.** An opportunity with no
  company URL took its domain key from a meeting attendee at a staffing
  agency. Every other recruiter at that agency, pitching unrelated roles,
  then matched it by domain: 32 of its 36 messages, from 13 senders. A domain
  identifies an employer; an agency is one domain with dozens of recruiters.
- **A duplicate opportunity hid a whole thread.** Fourteen messages named
  their company in the subject, but two (closed) opportunities carried that
  name, and `_one` wants exactly one, or exactly one open. Not a rule fault:
  deleting the duplicate fixes it, and the next sync routes the rows (stored
  rule-owned rows are re-laddered every sync).
- **Contacts had no email,** so a recruiter known by name on the opportunity
  but never by address could only be matched by the weaker rungs.
- **The picker** listed by last update and left out closed opportunities, so
  the role a "not selected" email belonged to could not be picked.

**Changes:**

- **An address teaches its domain only if the domain reads as the
  employer's** (`mail_rules.domain_resembles`): a label equal to the squashed
  company name, or for names of four or more characters one a prefix of the
  other. In `"Agency/Client"` only the client counts. The address itself is
  still learned. Domains from a company URL are unchanged.
- **A new rung, `contact_name`, after `address`:** a sender's display name
  equal to a contact's full name (two or more words, case and spacing
  ignored) routes to that contact's opportunity. Never for mail the owner
  sent. Admitted by `from:"First Last"`, which Gmail matches against display
  names.
- **The sync saves the sender's address on a contact whose full name it
  carries,** on the same opportunity, when the contact has no email
  (`gmail_sync.learn_contact_emails`). Never replaces an email; never an ATS
  or job-board address, since an ATS sends as the recruiter's name. This is
  the one contact field the sync writes. It is safe from the rules teaching
  themselves because the name match is evidence they did not produce. After
  it, the next sync matches that person by address.
- **Attach new and Pass,** on the triage list and on the timeline: create an
  opportunity from the message and attach it, the POC prefilled from the
  sender (whose address is then saved by the name match). Pass is the same
  with status `not_interested` and the subject in its notes: a role never
  pursued is on record, and the recruiter's next message about it lands there
  instead of in triage. `EmailAssign` takes `new_opportunity`, as
  `NoteAttachRequest` does; the router checks the email is placeable before
  creating anything.
- **The picker** is alphabetical, shows the job title, and lists every
  opportunity, active first and parked or closed in their own group.
- **Delete** on the opportunity page, for a duplicate; the armed button says
  how many notes and emails go with it. Merge is not built.

**Replayed over the stored rows (read-only, the sync's own routing):**

| | before | domain fix | + contact_name |
|---|---|---|---|
| address | 108 | 108 | 108 |
| contact_name | — | — | 54 |
| domain | 81 | 42 | 34 |
| company_name | 97 | 97 | 83 |
| thread | 23 | 23 | 12 |
| unrouted | 14 | 53 | 32 |

`contact_name` mostly takes rows the weaker rungs already had right. Moves:
the agency case loses its 16 other recruiters' messages and keeps its own
recruiter's thread; two more agency domains lose 7; 5 unrouted messages from
a contact writing from a new address are now routed. The next live sync will
also save 19 contacts' addresses, each a contact's own name on their own
opportunity's mail.

**Not a model.** None of these were ambiguity a model resolves; they were
missing data and one wrong assumption in a rule. A model's place is
prefilling Attach new from the body (`TODO_features.md`).

## 3. Measured, to decide Commit 3

- **Match coverage**, per `match_method`, and the unrouted share. That decides
  whether D3 grows a model step.
- **Open opportunities with an email in the last 30 days**, before and after.
- **False quiet:** rerun the follow-up prompt from Phase E runs 3–4. Count the
  suggestions it files that an email already answers, before ingest and after.
  That is the error Commit 3's sweep would make every night, and it is the
  reason this work comes first.

---

## 4. Out of scope (unchanged)

Drafting or sending mail, creating or editing events, applying labels. A
drafted follow-up is in `TODO_features.md` ("suggestions that do their task")
and comes after this, because a draft needs the thread this work brings in.

---

## 5. Next, not in this plan: draft, approve, send

Sequenced (2026-10-20) right after I5, alongside or just before Phase E
Commit 3, so the sweep's follow-up suggestions can carry a draft. It gets its
own plan. It is the first outward-facing side effect in the app, and a sent
email cannot be taken back. That is why it is not part of this plan, which
only reads. What is settled now:

- **Drafts live in the app, not in Gmail.** The agent files a draft as a
  suggestion with a payload (Commit 2's inbox). The person edits it, then
  approves it. Nothing exists in the mailbox until then.
- **Two credentials.** Google has no scope that can create drafts but not
  send them: `gmail.compose` and `gmail.send` can both send. So the read-only
  token from D1 stays the only one the worker and the agent hold. A second,
  send-capable token is used by exactly one code path: the endpoint the
  person's "Approve & send" calls. The agent cannot send because nothing that
  runs unattended holds the credential, not because it is told not to. Same
  guarantee as the suggestion gate.
- **Adding the scope later is one re-consent**, so leaving it out of I1 costs
  nothing.
- **Replies thread correctly** because I3 already stores `thread_id`,
  `Message-ID` and `References`.
