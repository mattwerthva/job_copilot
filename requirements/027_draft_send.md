# 027 — draft, approve, send

**Phase E, after Commit 3.** A follow-up suggestion becomes an email the
owner reviews, edits and sends from the app. The sent mail comes back
through Gmail sync as outbound, so the tracker updates itself and the
suggestion's work is done.

This is the first feature in the app with an **outward-facing side effect**:
a sent email cannot be taken back. Everything before it either reads or
writes rows a person can undo.

## Resume here

**Next step: S1 — talk the flow through with the maintainer, then record
the decisions.** No code. Walk the flow end to end (suggestion → draft →
edit → approve → send → sync back), teach the parts that are new, recommend
an answer to each question in [§ Open questions for S1](#open-questions-for-s1),
and write the agreed answers under a `## Decisions (S1, <date>)` section.
Then fill in the step table and stop for review.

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
| what is already settled | [`email_calendar_plan.md`](./email_calendar_plan.md) §5, and D1 (the read-only credential, the 7-day token in "Testing") |
| the suggestion gate and its statuses | `backend/app/services/suggestions.py`, `agent_tools.py` (`suggest_action`) |
| what the drafting model must read | [`026_sweep_and_status_brief.md`](./026_sweep_and_status_brief.md) § Found: run 13; `list_emails` / `get_email` (026 S4) |
| threading data already stored | `emails.thread_id`, `message_id_header`, `references_header` (I3) |
| the requests this merges | [`TODO_features.md`](./TODO_features.md) "Draft → approve → send" |

## Already settled (`email_calendar_plan.md` §5, 2026-10-20)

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

## Steps

`✅ done · 🔶 in progress · ⬜ not started · ⏸ deferred`

| step | what | acceptance |
|---|---|---|
| ⬜ S1 | Talk the flow through with the maintainer; decide questions 1–8; write the steps below | decisions recorded here and approved by the maintainer; no code |

S1 adds the rest of the steps.

## Not in this doc

The three run-13 mail findings, except where S1 makes one a prerequisite
(`TODO_features.md` § Mail and data in). Closing a role instead of nudging
it, which is a separate feature (`TODO_features.md`). Email monitoring that
drafts replies to inbound mail. Phase F.
