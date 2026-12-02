# Backlog — features, requests and ideas

The one list of what this app might do. Requests from daily use land here too
(they had their own file until 2026-11-25). Grouped by what each item is,
ordered roughly by value within a group; **bold** = flagged important by the
user.

How an item moves:

- **Sequenced** → it gets a line under "Sequenced" pointing to its
  [`ROADMAP.md`](./ROADMAP.md) entry, and its detail moves to that plan.
- **Shipped** → one line under "Shipped", with where it landed.
- Strategy and order live in `ROADMAP.md`, not here.

---

## Sequenced — tracked in the roadmap

- [ ] **The pipeline sweep: one list of follow-ups and status changes, each
      with a one-click accept** → Phase E 3,
      [`026_sweep_and_status_brief.md`](./026_sweep_and_status_brief.md).
      Started as the "stale-opportunity nudge" (open roles with no activity
      for N days, raised 2026-09-02); since grown into `applied` →
      `no_response`, bookmarks promoted on evidence, and roles applied to
      directly, which have no contact to email. "Quiet" now counts from the
      employer's side only (`017_mail_direction_fix.md` P3).
      → **Kept as a counter-example in Phase C's evaluation.** Ranging across
      all opportunities is not a retrieval question: "which open roles have no
      note newer than 21 days" is `max(occurred_at) GROUP BY opportunity_id`,
      exact and cheap, and an embedding search would answer it worse and
      slower. Some of what this app gets asked is SQL wearing a
      natural-language coat. Scoring RAG on questions that are really
      structured queries makes retrieval look bad and teaches nothing, so a
      few stay in the question set deliberately, labelled.
- [ ] **A status brief: summarize every opportunity in one status**, most
      detail for `interviewing` (last step, next steps, prep items, whether a
      follow-up is owed), less for earlier stages, then the top priorities
      across the group → `026`. An agent run for this hit the model-call cap,
      which points at a one-read tool rather than a prompt change.
- [ ] **Mail triage: read the whole message before deciding** → ROADMAP
      "Next up". A triage row shows the sender, subject and a two-line
      snippet, which often isn't enough to tell which role (or whether it's a
      pass); finding out means leaving the app. Expand a row, or open a
      popup, to the full body, the recipient, perhaps the thread. Bodies are
      fetched lazily (`fetch_email_body`) and may not be there yet for an
      unrouted row; the timeline's "(fetching the full message…)" state is
      the precedent.
- [ ] **Revisit companies for new roles** → proposed E3b demo. Roles marked
      `not_selected` or `no_response`: is the role still open, has the
      company posted new ones that fit better? Suggest which to apply to and
      draft a note to the recruiter from before.
- [ ] **Draft → approve → send** → Phase E "draft → approve → send". Merges
      three requests: follow-up drafting aware of what was already sent;
      suggestions that *do* their task (asked for 2026-10-19: a
      `status_change` already does, so for the other kinds "do" means a draft
      the person reviews — a follow-up email from the thread, a prep document
      for an upcoming interview); and email monitoring that drafts responses.
      The follow-up list matters more than the draft.
      → Asked again 2026-11-30, after the first sweep (026 run 12) filed five
      follow-ups: "accept" does not fit a nudge, because acting on one means
      leaving the app to draft and send it, then updating the tracker by
      hand. A list of suggested emails with draft → review/edit → send in
      the app removes both steps: mail sent through Gmail comes back through
      sync as outbound, so `ball_in_court` and `days_since_outbound` update
      themselves and sending marks the follow-up's work done. Needs the
      send-capable token this item already calls for.
      → **Sequenced 2026-11-30:** next after 026 S6 (ROADMAP "Next up" 2).
      → **Decided 2026-11-30** in `027_draft_send.md` § Decisions (S1):
      `follow_up` only, drafted on demand from a button, sent from the app.
      Attachments and Gmail-side drafts deferred (see there).
- [ ] Opportunity summaries kept current, and where a generated summary lives
      (`ai_summary` is Granola-owned and overwritten on re-sync) → Phase E 2.5,
      `opportunity_summaries`.
- [ ] Calendar: upcoming meetings and interviews, so prep knows when the next
      one is → Phase E I4.
- [ ] An MCP server exposing the read tools → after Phase F.

---

## Shipped

- [x] display `{company} - {primary contact}` in pipeline and sync dropdown
- [x] sync fixes: cursor from the local clock (PRD Amendment C), upsert +
      column ownership, folder cached by id, transcripts paged, markdown
      summaries, folder + "Open in Granola" on the sync card
- [x] the user's own documents (resume, skills, projects) as a
      `kind='reference'` opportunity → migration 0004, PRD Amendment D
- [x] Granola's raw typed text (`private_notes_text`) as `notes.body`, in every
      assembled context
- [x] save the JD URL and fetch its text; `companies` table; company blurb →
      Phase A, Phase B
- [x] opportunities proposed from Granola folders, matched or created →
      Phase A
- [x] LLM field extraction with evidence quotes behind a human gate → Phase B
- [x] per-opportunity prep brief, streamed → Phase C 2
- [x] chat over the pipeline, scoped, with history → Phase C 3
- [x] "prepare me for the next interview", "prepare me for the week" →
      Phase C brief, Phase E 1 agent runs
- [x] email ingest: synced, matched to opportunities, editable → Phase E I1–I3
- [x] an autonomous multi-step feature that fits the app → chosen: the sweep
      (E3), then orchestrator and sub-agents (E3b)

---

## Blocked — not fixable from our side

- [ ] ~~ingest hand-typed Tracker notes~~ — **Granola's public API does not expose
      notes that were never recorded.** Verified 2026-08-16: the folder
      `Contoso Consulting - Jordan Ellis` exists in the API and lists **zero**
      notes; 58 of 59 exposed notes have transcripts. The one Tracker note that
      does sync (`sam ortiz Tracker`) has a recording.
      → *This is what job_copilot's opportunity page is meant to replace (PRD §1).*
      Re-check if Granola ever exposes typed content.
      → 2026-11-30: the hand-kept Tracker line "emailed the recruiter on
      11/23" is now a fact Gmail sync records on its own (outbound mail,
      `017_mail_direction_fix.md`). Of run 12's five evidence quotes, four came
      from email. The case for keeping a hand-typed tracker in Granola is
      shrinking to what mail cannot see: phone calls and LinkedIn messages.
      → **Decided 2026-11-30:** the Granola Tracker note is demoted to
      optional first-triage notes. The record is the app: synced mail and
      the opportunity brief. Adding a sent email to a Tracker note by hand
      is allowed, never required, and nothing in the app depends on it.

---

## Profile documents — no UI at all

The `kind='reference'` notes (resume, skills, projects) go into the stable
prefix of EVERY brief and EVERY chat turn via `services.brief.load_profile`.
Two things were missing, and `app/profile.py` + `make profile` now covers both
from the terminal. The UI equivalents are worth having; the CLI is not a
placeholder for them so much as the half that can be scripted.

- [ ] **A profile page: show what the model is reading about the candidate.**
      Nothing in the UI lists the reference notes, so the prefix was unobservable
      — and it drifts silently, because every document in it is maintained
      somewhere else (a local markdown file, pasted into Granola, synced here).
      Measured 2026-11-06: five documents, **~16,465 tokens on every call** —
      76% past the ~9,333 `load_profile`'s docstring records, which was the last
      time anyone looked. Three were resume variants last touched 2026-08-18
      while the current resume was two revisions newer, so the model held four
      documents disagreeing about the same person with no signal which was
      current. They also disagreed on a biographical figure the short and
      detailed resumes state differently on purpose, so the model would emit
      whichever one it reached for.
      → Show per-document char/token cost and the running total, because the
      cost is per-call and invisible: the page's job is to make growth in the
      prefix noticeable before a bill or a contradiction does it.
      → `make profile` prints exactly this, and `--full` prints the rendered
      text. The page should render the same `_render_notes` output, not the rows
      — a profile document's content usually lives in `typed_notes` (pasted into
      Granola) while `summary` is Granola's rewrite of it and `transcript` is a
      few seconds of incidental audio.

- [ ] **Dismiss a note after it has synced.** `POST /api/notes/{id}/dismiss`
      exists and the inbox uses it pre-attach, but once a note is attached there
      is no way to retire it from the UI — which is the case that actually
      arises, since a resume is superseded *after* it has been in the profile
      for weeks. Needed on the profile page above, and on the opportunity
      timeline for the same reason.
      → Dismissal is the right mechanism rather than delete: `granola.sync`
      cannot clear `dismissed_at` ("re-fetching cannot un-attach or un-dismiss"),
      so it survives every later sync without editing the Granola note, and
      `attach_note` clears it, so undo already exists. Rows, bodies and chunks
      all stay.
      → Needs an **undo affordance**, which the CLI has only as "re-attach it":
      show dismissed documents collapsed on the page with a restore button,
      rather than making a mistake unrecoverable from the UI that made it.
      → Rewriting the upstream Granola note to point at a newer one is the
      alternative and it is worse: a pointer still costs the prefix on every
      call while carrying nothing the newer document does not.

- [ ] **Profile notes are rendered twice — but it is cheaper than it looks, and
      dropping the summary is not safe yet.** *(medium, not urgent)* Each
      `kind='reference'` note renders both `summary` and `typed_notes`, and for
      a profile document the summary is Granola's condensation of the very text
      already present verbatim. Measured 2026-11-06: 12,467 of 38,991 prefix
      chars, ~32%. `build_context` already has the mechanism — it blanks
      `transcript` the same way for the retrieval arm — so the change is small.
      Four reasons it was NOT done on sight:
      → **Those are cached tokens.** The profile sits inside the `stable` system
      block, which carries `cache_control: ephemeral` (`anthropic_client.py`),
      so after the first turn they read at a fraction of base input. Only the
      retrieval arm pays full price, because a per-question context is a
      per-question prefix — the same structural reason retrieval cost more
      despite sending 85% less. Retrieval is chosen per question, not globally,
      so this is a cost on some turns rather than all.
      → **The summary is not a copy, it is a condensation — and right now it is
      the CLEANER copy.** Content pasted into an upstream note arrives
      markdown-escaped (`\-` for list items, `**## Heading**`, bold doubled to
      `**\*\*4.57x\*\***`), while the generated summary is well-formed
      markdown. Dropping it today trades quality for cached tokens. Fix the
      escaping first; it is the precondition, not a separate nicety.
      → **A blanket drop silently empties a thin document.** Note 111's typed
      body is 18 characters — a filename left as a pointer after its content
      moved — with a 3,426-char summary still carrying the real text. A rule
      keyed only on `kind` would delete that document from the prefix and
      report nothing. `AssembledNote.transcript_dropped` exists because *"an
      answer built on a silently shortened context looks exactly like a
      correct answer"*; any rule here needs the same reporting.
      → **It changes the prefix of every brief and chat turn**, which is the
      one change this project does not make without running the harness that
      scores it. Groundedness and blind scoring already exist; use them.
      → Trigger: the escaping is fixed AND a measured turn shows the uncached
      retrieval path paying for it. Then the rule is "prefer typed over summary
      when typed is substantive", with a reported fallback — not "skip summary
      for reference notes".

- [ ] Editing a profile document in the UI is deliberately NOT on this list.
      These documents originate as markdown outside this repo (git-versioned)
      and are pasted into Granola on purpose, so that Granola's own assistant
      sees them too — one origin, two consumers. An edit form here would make a
      third copy that can disagree with both. If this ever needs tooling, the
      useful tool is a **drift check** — does the synced note still match the
      file it came from — not an editor.

---

## Usability — small, high friction

- [ ] **agent answers cite by date, not id** (2026-11-30) — the status brief
      and sweep answers say "note 657", "email 696", but no page takes a
      note or email id, so the id means nothing to the reader; the date
      (and kind: "the 11/10 call", "your 11/23 email") is what places it.
      Opportunity ids are fine — they have a page. A prompt change
      (`agent.SYSTEM_PROMPT` says "Cite notes by note_id"; evidence rows
      keep the ids, which the gate needs). Linking ids to the timeline entry
      is the other way round, and is bigger.

- [ ] **sync opportunity dropdown: typing should filter the list** — sorting
      alphabetically, with closed roles in their own group, done in I3c
- [ ] **pipeline grid: sort by column header**
- [ ] **opportunity history: summaries in the list, detail in a popup**
      *(med-high)* — the timeline is an accordion of full cards, so a busy
      opportunity (dozens of emails, long meeting notes) is a long scroll. Show
      one line per event (who, what, when; a summary for meetings and threads)
      and open the full content in a popup. Related: the JD text item below,
      and a collapsed-per-thread view for mail.
- [ ] JD text on the opportunity page is too large — collapse/accordion or a
      scrollable popup. Should JD text render markdown?
- [ ] handle long URLs in the UI (overflow/truncate)
- [ ] make other pipeline grid cells editable
- [ ] make the UI more stylish — less black and white
- [ ] `opportunity.notes` as "the tracker": accept and render markdown
- [ ] a Sync button on the opportunity page

---

## Mail and data in

- [ ] ~~**Granola backfill chores**~~ — **not needed (decided 2026-11-30):**
      Granola folders group a role's meetings and keep the "active" view
      short; they do not record the stage, so a status change in the app
      owes nothing in Granola. Tidying folders stays optional and by hand.
      Kept for the reasoning. Original: every state change the app
      makes that Granola mirrors by hand (a status change → the note moves
      to another folder; a new opportunity → a new folder) is a chore for the
      owner, and grows with each writer the app gains. The app's Granola
      API is read-only, so first: the sweep, or accepting a status change,
      lists the Granola moves owed ("move the 11/10 call to the
      no-response folder"). Worth checking first: Claude's Granola
      connector lists folder-write tools (`add_note_to_folder`,
      `create_folder`); if they work on these notes, the chore list could
      become something an assistant session clears, outside the app.
      Unverified.

- [ ] "direct apply" is a lead source, not a person. A folder like
      `{company} - direct apply` prefills it as the POC, the Granola Sync
      create form requires one, and contacts are found by name, so every such
      opportunity shares one placeholder contact (renaming it once renamed it
      on 21). Fix: the folder parser treats `direct apply` / `direct` as no POC
      and sets `source` (`job_board`, or a new `direct` member: decide
      then), and the Sync form allows an empty POC (the Add form's
      rule can stay). Already-created placeholders stay until removed by hand.
- [ ] **Route a scheduler booking by its invitee, read from the body.** A
      Calendly notice's subject names only the booker ("New Event: Sam Ortiz -
      11:00am …"), so since `017_mail_direction_fix.md` P5 it routes only when the
      subject also names a tracked company, and the rest wait in triage. The
      body has what the subject lacks: `Invitee Email: sam.ortiz@acme.example`,
      and often the role in the booking's description. Parsing the invitee
      address and running it through the existing `address` rung would route
      most bookings with no new rung. Costs: a parser for one vendor's
      format, and it runs only after `fetch_email_body`, so routing becomes a
      second pass rather than part of the header-only ladder. Trigger: triage
      collecting enough unrouted bookings to be a chore (26 in one backfill,
      routed by hand on 2026-11-13).

- [ ] **`review_pipeline` shows mail, not only mail dates** (026 § Found:
      run 13). A role whose newest notes are older than its newest mail was
      judged from the notes, and the sweep never called `list_emails`. Add
      the newest ~3 emails per role as headers (date, direction, subject,
      ~200-char snippet), so "the mail is newer than the notes" is visible
      in the batch row. Measure the row size before and after.
- [x] **Gmail drafts are stored and read as inbound** (026 § Found: run 13).
      Direction is "`SENT` = outbound, otherwise inbound", so a `DRAFT`-only
      row looks like the employer replying. Skip `DRAFT` at sync; a
      migration deletes the 14 stored ones (the sent copy is its own row).
      Small, and it corrupts the ledger the sweep is built on, so it goes first.
      → **Done 2026-11-30** (027 S2, migration 0017): skipped at sync,
      including in thread expansion; the stored rows deleted.
- [ ] **LinkedIn recruiter messages can be filtered for good** (026 § Found:
      run 13). A "Message replied" notification whose subject names no
      tracked company is bulk and unmatched at sync, so it is `filtered`;
      a filtered row is tombstoned and never re-evaluated when the
      opportunity is created later. Options: keep LinkedIn message
      notifications `unrouted` instead of `filtered` (they are person-to-person,
      even from a bulk sender), or re-evaluate filtered rows of a thread when
      a later message in it routes.

---

## Finding roles

- [ ] which JDs match the user's goals — a tool that reads the JD, not every
      note (see "is this a good fit" below)
- [ ] autonomous job-board search proposing bookmarks; existing job-search
      tools were not a good fit
- [ ] an agent that discovers new job boards and sources and recommends adding
      them
- [ ] a watch list of company career sites, checked for relevant new roles
      (the careers-page tool "revisit companies" needs)

---

## AI — questions the system should answer

*These are the product. Features below exist to serve them.*

- [x] prepare me for the next interview for this opportunity → Shipped
- [x] prepare me for the week → Shipped
- [ ] what does this JD want that I don't have — gap analysis
- [ ] is this a good fit for what I'm seeking, or good skills fit but wrong direction?
- [ ] assess my last interview: what went well, what to correct
- [ ] top skills to focus on learning, based on this week + the roadmap
- [ ] rank opportunities by relevance (skills, salary, goals, attainability)
- [ ] cross-opportunity patterns — recurring gaps, repeated questions, where I keep stalling
- [ ] full-time vs contract: what does the evidence say
- [ ] how selective to be, given a target timeline

---

## AI — features

- [ ] **sweep: offer closing as the alternative to a nudge** (2026-11-30) —
      run 12 filed follow-ups on three `screening` roles where a recruiter
      opened a conversation and never sent the JD; the better move may be
      `no_response`, not a third nudge. Today the sweep prompt gives
      `screening` only a follow-up path (`sweep.build_prompt`). Either let
      the model choose between follow-up and status change per role, or
      file both and let the person pick. Ties to `026` decision 1's table.
      A separate feature from draft → send (decided 2026-11-30): one closes
      a role, the other writes to someone.

- [ ] **prefill "Attach new" from the email body** — company, role, location,
      onsite/hybrid/remote and pay read off a recruiter's message, and a hint
      when it fails the owner's criteria (onsite, low pay) that "Pass" fits.
      The same propose-don't-write pattern as field extraction. Not routing:
      the I3c misroutes were missing data and one wrong rule, not ambiguity a
      model resolves, and the triage queue is minutes of clicking
      (`016_email_calendar_plan.md` "I3c").
      → Also asked for 2026-11-19: mail often shows interest in a role that
      has no opportunity yet, and the opportunity and contact should be
      created so there is something to follow up on or close. "Attach new"
      does that today, by hand; this item is what would make it smart.
- [ ] **merge competing `company_blurb` proposals into one** — several notes about
      one role each describe the employer, and today each becomes its own pending
      proposal. Accepting one discards the others; accepting two silently
      overwrites. A merge would compose the essence of all of them into a single
      blurb to accept or reject once.
      → **The hard half is not the summarising, it is deciding they describe the
      SAME employer.** Measured on the 2026-09-02 rehearsal: one opportunity
      produced three blurb proposals, and they described *two different
      organisations* — the staffing firm that placed the role, and the end client
      doing the work. Merging those "coherently" yields a fluent, confident,
      wrong blurb, and it writes it onto the employer record shared by every role
      at that company. A naive merge is worse than the current N-proposals mess,
      because the mess is at least visibly a mess.
      → So this needs entity resolution before summarisation, and it is
      supersession-shaped: it reasons over every note of one opportunity at once,
      which is the per-opportunity assembly parked in `strategy.md` §7 and
      built for Phase C's prep brief. Do it after that machinery exists, not
      before — and keep the human gate: merge produces a *proposal*, not a write.
- [ ] **proposal review: keep both, not just replace** *(med-high)* — when an
      extraction proposes a value for a field that already has one, the choice
      is accept (replace) or reject. Often both are true and useful (two
      salary figures from two conversations, a location plus a remote note), so
      add "combine": concatenate, or edit the merged text before accepting.
      Human-composed, so none of the same-entity risk of the automatic blurb
      merge above; still one accepted write through the same gate.
- [ ] **source authority as a precedence rule** — a value read from a pasted JD or
      a JD URL is stronger evidence than one heard in conversation, and a stronger
      source should win over a weaker one already in the column instead of asking
      the human to arbitrate. Raised 2026-09-02 while reviewing the first bulk run.
      → **This is NOT the confidence score `005_phase_b_plan.md` Commit 1 rejected.**
      That was the MODEL scoring its own certainty — unfalsifiable, which is why
      a checkable evidence quote replaced it. This is provenance: an objective
      property of where the text came from, known before the model runs. The
      earlier rejection does not apply to it and should not be cited against it.
      → Deferred on purpose, and the reason is the interesting part: it only pays
      off once one field is populated from two different SOURCE KINDS, and today
      every extracted value comes from the same kind (a Granola conversation). A
      ranking with one rank in it is a config file pretending to be a decision.
      Revisit when JD ingest and extraction actually compete for the same column.
- [ ] **interview prep from the opportunity page** (was Phase E 1d). Today the
      agent finds the opportunity from a name in the prompt, which is
      ambiguous: of 92 pipeline rows (2026-10-15), 9 have no company, 18 have
      no title or a TBD one, and one employer can hold two open roles. Started
      from the page, the id is given, not resolved. Sketch: `opportunity_id`
      on `AgentRunRequest` and on `agent_runs` (nullable, SET NULL), a scope
      line in the first user message (not the system prompt, which must stay
      byte-identical across runs for caching), and the page lists its own past
      runs next to its stored briefs. The `company` filter on
      `list_opportunities` covers the name lookup until then.
- [ ] **chat at every level, with history and "new" on each page** — a chat
      thread scoped to the whole pipeline (top), to one opportunity, or to one
      note / email / calendar event. Each of those detail pages lists its own
      past threads and starts a new one already scoped to what you are
      looking at. `chat_threads` already carries `scope_opportunity_ids` and
      `scope_note_ids`; email and calendar scopes are new, and calendar waits
      for I4.
- [ ] a running skill-gap list drawn from the open roles: each new JD or
      opportunity is checked against it, and each gap counts how often it
      comes up
- [ ] tailor a resume or cover letter to a JD: from a JD URL or note, written
      to Google Drive
- [ ] extract and populate tracker notes from the first screening meeting. Skill?
- [ ] meeting prep on demand, not stored — a popup before a meeting; where and
      when is open

---

## AI — agentic (later)

- [ ] manager agent tracking skill gaps, live interviews, contacts and a
      learning roadmap — guiding focus for the next two weeks
- [ ] interview-review agent: patterns, corrections, strategy

---

## Longer term

- [ ] **Multi-user** — login, per-user config and data, security, scale. Not
      needed for one user; required before this could serve anyone else. Also
      the trigger for the terminology sweep below.

---

## Housekeeping

- [ ] **Terminology sweep — one dedicated commit, not smeared across features.**
      Going forward: code identifiers are always generic (`reference`, not a
      person's name); doc prose says "the user" when describing behaviour, and
      keeps a name only where it's biographical (decision records, the PRD
      author line). The sweep back-fills older prose. Deliberately deferred —
      it's mechanical, low-risk, and would bury real changes in rename noise.
      Trigger: a second user, or sharing the repo more widely.

- [ ] **back up on data growth, not just migrations.** The auto-dump fires on
      DDL; 21 notes + 21 attach decisions accrued over three days with no
      backup. `dbsafety.dump()` exists — it needs a trigger tied to sync.

- [ ] **A frontend test runner, when frontend logic earns one.** Deferred
      2026-09-02 during Phase C Commit 2, with a trigger rather than a shrug.
      The project's frontend verification is `npm run build` (tsc + vite) and
      there is deliberately no test runner — until Commit 2 nothing on that side
      had algorithmic content worth testing. `lib/stream.ts` is the first piece
      that does: it reassembles SSE frames across network chunk boundaries, and
      the failure mode (a frame split mid-way by a slow connection) is invisible
      in local development, where responses arrive fast enough to look atomic.
      → The backend covers the *protocol* — `tests/test_stream.py` asserts the
      frames the server emits — but nothing covers the *parser*.
      → Trigger: the next piece of non-trivial frontend logic, or the first
      streaming bug that only reproduces off localhost. Adding vitest is one dev
      dependency and a script; it was held back because a toolchain addition is
      its own decision, not a rider on a feature commit.

---

## Technical questions, answered

- [x] **What do we actually RAG?** → measured in Phase C: retrieval halves
      latency but costs more than the cached full context
      (`strategy.md` §3, `007_phase_c_plan.md`)
- [x] Do we need an ingest queue + worker? → yes, a `tasks` table and a
      polling worker, Phase E 0c (`013_processing_pipeline.md` §7)
- [x] Where does a generated summary live? → its own table, Phase E 2.5
      (see Sequenced)
