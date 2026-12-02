# 027 — draft, approve, send

**Phase E, after Commit 3.** A follow-up suggestion becomes an email the
owner reviews, edits and sends from the app. The sent mail comes back
through Gmail sync as outbound, so the tracker updates itself and the
suggestion's work is done.

This is the first feature in the app with an **outward-facing side effect**:
a sent email cannot be taken back. Everything before it either reads or
writes rows a person can undo.

## Resume here

**Next step: S3 — the send credential.** Read
[§ Decisions (S1)](#decisions-s1-2026-11-30) items 4 and 5, and D1 in
`016_email_calendar_plan.md` (the read-only consent flow `make google-auth-send`
copies, and its 7-day token). Build the `gmail.send` consent target, its
token file, and a send module that builds a threaded MIME reply; add the
import-boundary test. The live spike (one email to self, in an existing
thread) is the maintainer's to run; S3 is not done until it has.

S1 decided the flow; S2 stopped storing Gmail drafts
([§ Built: S2](#built-s2-2026-11-30)).

Update this section in the commit that finishes a step.

A new session starts with the prompt below. It does not change from step to
step, because this doc holds the state.

```text
Read requirements/027_draft_send.md and follow it. Do the step
named under "Resume here", and only that step: read the docs it points to,
do the work, run /verify if code changed, draft the commit message to
_commit_msgs/, update "Resume here" and the step table, then stop for review.
```

## Why now

The first sweep (026 run 12) filed five follow-ups, and all five were right.
None of them could be acted on in the app: "accept" does not fit a nudge.
Acting on one meant leaving the app to write and send the mail, then coming
back to resolve the suggestion by hand. Run 13 filed seven more. They wait
as `pending` until the mail goes out, so the backlog grows with each sweep.
Draft → send removes both manual steps.

## Read first

| | |
|---|---|
| what is already settled | [`016_email_calendar_plan.md`](./016_email_calendar_plan.md) §5, and D1 (the read-only credential, the 7-day token in "Testing") |
| the suggestion gate and its statuses | `backend/app/services/suggestions.py`, `agent_tools.py` (`suggest_action`) |
| what the drafting model must read | [`026_sweep_and_status_brief.md`](./026_sweep_and_status_brief.md) § Found: run 13; `list_emails` / `get_email` (026 S4) |
| threading data already stored | `emails.thread_id`, `message_id_header`, `references_header` (I3) |
| the requests this merges | [`TODO_features.md`](./TODO_features.md) "Draft → approve → send" |

## Already settled (`016_email_calendar_plan.md` §5, 2026-10-20)

- **Drafts live in the app, not in Gmail.** Nothing exists in the mailbox
  until the owner approves.
- **Two credentials.** Google has no scope that can create drafts without
  also being able to send. So the read-only token stays the only one the
  worker and the agent hold. A second, send-capable token is used by
  exactly one code path: the endpoint that "Approve & send" calls. The agent
  cannot send because nothing that runs unattended holds that credential,
  not because a prompt tells it not to.
- **Replies thread correctly**, from the stored `thread_id`, `Message-ID`
  and `References`.

S1 confirms these or reopens them with a reason.

## Open questions for S1

1. **What writes the draft, and when.** Options: the sweep writes it at
   filing time (paid on every follow-up, including dismissed ones, and stale
   by the time it is read), or a **Draft** button on the suggestion writes it
   on demand (interactive, reads the thread at that moment). Or both.
2. **Where a draft lives.** A field on the suggestion row, or its own table
   with edits and the sent message's id.
3. **What the drafting model must read before it writes.** Run 13's lesson:
   the newest note is not always the newest event. Whether the draft step
   must call `list_emails` on the role, and whether that is enforced by the
   tool or only asked for in the prompt.
4. **The send credential.** The scope (`gmail.send` versus `gmail.compose`),
   a separate consent target beside `make google-auth`, where the token is
   stored, and what the page shows when it has expired (D1's 7-day limit
   applies to it too).
5. **Sending safely.** One click must send one email: double-click and
   retry behaviour (an idempotency key on the draft). Recipient and subject
   rules (reply in the thread, or start a new one). Whether there is an
   app-side "undo" delay, since the Gmail API has none.
6. **What closes the suggestion.** The send call's success (immediate), or
   sync seeing the `SENT` message (proof it went out, but delayed). How the
   sent message is linked back to the suggestion.
7. **The first cut's scope.** `follow_up` only, or also the other kinds the
   backlog asks for (a prep document for `prep`).
8. **Prerequisites.** The `DRAFT`-label fix from run 13 (Gmail drafts are
   stored and counted as inbound) touches the same direction rule this
   feature depends on. Decide whether it goes first.

## Acceptance case (from 026 run 13)

A role in `interviewing` whose newest notes, all from one day's meetings,
end with "send the longer scheduling links". After that, in mail only: an
assessment invite, a missed deadline, and two emails from the owner asking
the employer to reset the assessment, both unanswered. The sweep filed a
"nudge them to schedule" follow-up from the notes.

**A correct draft for this role is about the reset request**, written as a
reply in the owner's latest thread, not about scheduling. A draft step that
only reads the suggestion's rationale fails this case. (The real suggestion
is in the maintainer's private notes, not here.)

## Decisions (S1, 2026-11-30)

The three points under "Already settled" stand. The open questions are
answered below.

### The flow

```
sweep files follow_up ──► [Draft follow-up] ──► one streamed model call
                                                (context built in code)
                                                        │
                              email_drafts row (draft) ◄┘
                                        │  owner edits; each save is kept
                                        ▼
                   [Review & send]: the final To, Subject and thread shown
                                        │  POST send, the only holder of the send token
                                        ▼
        draft → sending (conditional UPDATE) → Gmail messages.send → sent
                                        │                              │
                          suggestion marked done            gmail_message_id stored
                                                                       │
                     the next sync_gmail stores the SENT message, attached via the
                     draft → ball_in_court / days_since_outbound update on their own
```

### Answers

1. **A Draft button, on demand.** The sweep only flags (it files a
   `follow_up` as today) and never writes a draft. The button runs **one
   model call with no tools**, streamed into the editor from the request.
   This is a workflow, not an agent: code already knows what the model must
   read (item 3), so there is no choice left for a tool loop to make, and
   run 13's failure was exactly a model choosing not to read. Not a worker
   task, for the same reason: it is one interactive call, not a run. Its
   spend is still counted under the daily ceiling; how it is recorded next
   to `agent_runs` is settled in S4.
   *Rejected:* drafting at sweep time (paid on dismissed suggestions, and
   stale by the time it is read).
2. **Its own table, `email_drafts`.** Columns: opportunity, suggestion
   (nullable, because drafting replies to inbound mail later will not have
   one), the email it replies to, To/Cc, subject, `body_generated` and
   `body` (as edited), status `draft → sending → sent | failed | discarded`,
   `gmail_message_id`, `sent_at`. Why a table rather than keeping the draft
   in the browser until send:
   - **One click sends one email.** The send endpoint moves the row from
     `draft` to `sending` with a conditional `UPDATE … WHERE status =
     'draft'`. Exactly one request wins, so a double-click, a retry or a
     second tab gets "already sending". Gmail's send call has no idempotency
     key, so this guarantee has to be ours.
   - **Edits survive** a reload, and an expired send token found at send
     time loses nothing.
   - **Draft quality is measurable for free:** how far `body` moved from
     `body_generated`.
   - **The sent message links back** through `gmail_message_id` (item 6).
   *Rejected:* no storage until send, with a browser-made idempotency key.
   It is lighter, but loses edits on reload and has the same table in the
   end (a record of sends).
3. **Code builds the context; the model only writes.** Before the call:
   the opportunity's mail index, the full bodies of its newest thread, its
   newest notes, its status history, and the suggestion. **The reply target
   is computed** (the newest thread on the opportunity), not chosen by the
   model. *Rejected:* read tools with a prompt telling the model to use
   them. That is what run 13 had, and it missed the mail one time in eight.
   The acceptance case becomes a test on the context assembly.
4. **`gmail.send` only.** It is narrower than `gmail.compose`, which can
   also read mail and create drafts in the mailbox. A separate token file
   and a `make google-auth-send` target, beside D1's read-only one. The
   draft panel test-refreshes the token **when it opens**, so an expired
   token shows before anything is written, not after. D1's 7-day expiry
   applies here too. S3 is the moment to try D1's open question
   (publishing the project, then re-consenting).
   **Enforced, not just stated:** a test asserts that nothing the worker or
   the agent imports reaches the send module.
5. **Sending safely.**
   - **No automatic retry from `sending`.** A crash after Gmail accepted the
     message but before the row says `sent` leaves it in `sending`. The fix
     is to reconcile, never resend: we set our own `Message-ID` header
     before sending and look it up in Gmail. If it is there, mark the row
     `sent`; if not, the owner decides. A duplicate email is worse than a
     stuck row. *To verify in S3:* that Gmail keeps a client-set
     `Message-ID`.
   - **Threading** needs three things: the `threadId` on the API call,
     `In-Reply-To` and `References` set to the parent's `Message-ID`, and a
     matching subject (`Re: …`). I3 stores all of them.
   - **Recipients.** A reply goes to the thread's counterpart. When the last
     message in the thread was the owner's (the acceptance case), it goes to
     that message's recipients. The model may only propose addresses already
     seen on this opportunity's mail or contacts; the owner can type any
     address.
   - **No undo delay.** A delayed send means something sends later
     unattended (a timer or the worker), which would have to hold the send
     token. That breaks the guarantee in "Already settled". The confirm step
     shows the final To, Subject and thread instead.
6. **A successful send closes the suggestion.** When Gmail returns a
   message id, the draft is `sent` and its suggestion `done`, immediately.
   Waiting for sync would leave it pending for a minute for no added proof.
   Sync stays the ledger's source: a new **first step on D3's ladder** says
   that a Gmail id held by a sent draft attaches to that draft's
   opportunity. Replies would match by thread anyway, but a message that
   starts a new thread might match nothing and land in triage. P3b already
   keeps the owner's own sent mail from re-filing the follow-up.
7. **`follow_up` only.** A prep document is not an email: no send, no
   credential, no threading. It is a separate feature.
   **Attachments are deferred**, and so is creating a Gmail-side draft to
   attach files to. Links (a scheduling page, for example) are plain text
   and need neither. Attachments are rarely needed, and copying the draft
   into Gmail covers those cases. A Gmail-side draft would also need
   `gmail.compose`, which item 4 rejects.
8. **The `DRAFT`-label fix goes first** (S2). The draft step reads
   direction from the ledger, so a draft saved in Gmail must not read as
   the employer replying. **The `review_pipeline` mail-headers fix is not a
   prerequisite**: it improves which follow-ups the sweep files, and item 3
   already covers what the draft step reads. It stays in
   `TODO_features.md`.

## Built: S2 (2026-11-30)

**The sync stores no Gmail draft.** `gmail_sync.is_draft` (the `DRAFT`
label) drops one at both places a message is read: the headers of an
admitted id, and thread expansion. The second is the one that matters,
because `threads.get` returns a thread's drafts and has no query to filter
them. The admission queries also carry `-in:drafts`, so an unsent draft is
not re-read on every sync while it waits. A dropped draft gets no row, not
even a tombstone: if Gmail ever kept the id when the draft is sent, a
tombstone would hide the sent message for good.

**Migration 0017 deletes the stored ones,** cascading to their
`fetch_email_body` tasks. One case needed care. A draft a person attached
by hand can be the only `assigned` row in its thread, and the sync routes
the thread's other rows through it (`match_method = 'thread'`). Deleting it
alone would let the next sync detach them. So in such a thread, the rows
already on the draft's opportunity first become `assigned` / `human`. That
is the placement the person made. Downgrade is a no-op.

**Measured on dev before applying,** in a transaction that was rolled back:

| | |
|---|---|
| draft rows deleted | 14 (13 `matched`, 1 `assigned`), on 13 opportunities |
| rows promoted to `assigned` | 1: a sent reply attached only through the hand-placed draft |
| `ball_in_court` changed | 0 of 13, the run-13 role included |
| `last_inbound` moved earlier | 4: the draft was the newest "inbound" |

`ball_in_court` did not change because every draft was followed by its own
sent copy. The real harm was the one 026 run 13 described: a draft saved
and *not* sent. The four earlier `last_inbound` values also make
`days_quiet` longer on those roles, which is the correct reading.

**Apply:** `make migrate` (or `make dev`, which migrates on start).

## Steps

`✅ done · 🔶 in progress · ⬜ not started · ⏸ deferred`

| step | what | acceptance |
|---|---|---|
| ✅ S1 | Talk the flow through with the maintainer; decide questions 1–8; write the steps below | decisions recorded here and approved by the maintainer; no code |
| ✅ S2 | `DRAFT` label: skip at sync; a migration deletes the stored draft rows | tests: a `DRAFT`-only message is not stored; live: draft rows gone, the run-13 role's `ball_in_court` unchanged or corrected |
| ⬜ S3 | Send credential: `gmail.send` consent (`make google-auth-send`), its token file, a send module that builds a threaded MIME message; the import-boundary test | tests: the worker and agent import graphs do not reach the send module; MIME headers for a reply. **Live spike (maintainer runs it):** one email to self, replying in an existing thread. Check that it threads, and that Gmail keeps our `Message-ID` |
| ⬜ S4 | `email_drafts` (migration ↔ `models.py` ↔ `api.ts`); context assembly; the streamed draft endpoint; spend counted | tests: the acceptance case: the context holds the owner's newest unanswered thread, and the reply target is that thread; live: a draft for the run-13 role is about the reset request |
| ⬜ S5 | Send endpoint: `draft → sending` compare-and-set, recipient rule, threading headers, reconcile from `sending`, suggestion closes; the first step on D3's ladder | tests against a fake Gmail: double send → one call; a crash in `sending` → no resend; a sent draft's message attaches at sync |
| ⬜ S6 | UI on `/agent`: Draft follow-up, the editor (saved on edit), review & send, the expired-token banner | live: one real follow-up sent from the app, synced back as outbound, and the suggestion done |

## Not in this doc

The three run-13 mail findings, except where S1 makes one a prerequisite
(`TODO_features.md` § Mail and data in). Closing a role instead of nudging
it, which is a separate feature (`TODO_features.md`). Email monitoring that
drafts replies to inbound mail. Phase F.
