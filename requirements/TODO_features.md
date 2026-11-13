# TODO — features & ideas

Working list. Grouped by what it is, ordered roughly by value within each group.
`**` = Matt flagged it as important. Strategy and sequencing live in
[`next_steps.md`](./next_steps.md); this file is the backlog.

---

## Done

- [x] display `{company} - {primary contact}` in pipeline and sync dropdown
- [x] sync isn't finding notes → cursor was derived from the local clock (PRD Amendment C)
- [x] sync should update existing → ingest upsert + column-ownership split
- [x] sync should bring in the folder → leaf folder cached by id
- [x] sync should bring in transcript → inline, paged 413 fallback
- [x] sync import formatting / markdown → we store `summary_markdown` and render it
- [x] show the Granola folder on the sync card + "Open in Granola" link
- [x] ingest the user's own data (resume, skills, projects) — arrives via Granola
      as a `kind='reference'` opportunity (migration 0004, PRD Amendment D)

---

## Blocked — not fixable from our side

- [ ] ~~ingest hand-typed Tracker notes~~ — **Granola's public API does not expose
      notes that were never recorded.** Verified 2026-08-16: the folder
      `Contoso Consulting - Jordan Ellis` exists in the API and lists **zero**
      notes; 58 of 59 exposed notes have transcripts. The one Tracker note that
      does sync (`sam ortiz Tracker`) has a recording.
      → *This is what job_copilot's opportunity page is meant to replace (PRD §1).*
      Re-check if Granola ever exposes typed content.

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
      body is 18 characters — the string `matt_tech_projects`, a pointer left
      after its content moved — with a 3,426-char summary still carrying the
      real text. A rule keyed only on `kind` would delete that document from
      the prefix and report nothing. `AssembledNote.transcript_dropped` exists
      because *"an answer built on a silently shortened context looks exactly
      like a correct answer"*; any rule here needs the same reporting.
      → **It changes the prefix of every brief and chat turn**, which is the
      one change this project does not make without running the harness that
      scores it. Groundedness and blind scoring already exist; use them.
      → Trigger: the escaping is fixed AND a measured turn shows the uncached
      retrieval path paying for it. Then the rule is "prefer typed over summary
      when typed is substantive", with a reported fallback — not "skip summary
      for reference notes".

- [ ] Editing a profile document in the UI is deliberately NOT on this list.
      These documents originate as markdown in `ai_learning/` (git-versioned)
      and are pasted into Granola on purpose, so that Granola's own assistant
      sees them too — one origin, two consumers. An edit form here would make a
      third copy that can disagree with both. If this ever needs tooling, the
      useful tool is a **drift check** — does the synced note still match the
      file it came from — not an editor.

## Usability — small, high friction

- [ ] **sync opportunity dropdown: typing should filter the list — sorting
      alphabetically, with closed roles in their own group, done in I3c
- [ ] **pipeline grid: sort by column header
- [ ] **Mail triage: read the whole message before deciding** — a triage row
      shows the sender, subject and a two-line snippet, which often isn't
      enough to tell which role (or whether it's a pass). Expand a row, or open
      a popup, to the full body. Bodies are fetched lazily (`fetch_email_body`)
      and may not be there yet for an unrouted row; the timeline's "(fetching
      the full message…)" state is the precedent.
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
- [ ] make opp.notes "the tracker" so it accepts and displays markdown.
- [ ] Have opportunity.notes UI render markdown
- [ ] Add a Sync button to opportunity page
- [x] Read the raw text from granola as well `private_notes_text` — ingested
      as `notes.body` and rendered into every assembled context. 22 notes
      carried a URL the AI summary had dropped.

## Data in

*Phase A build plan: [`phase_a_plan.md`](./phase_a_plan.md).*

- [ ] save JD **url**; tool to fetch JD text from that link
      *(5 of 43 pipeline rows have `jd_text` — gap analysis is impossible without it)*
- [ ] `companies` table — company-level facts shared across roles at the same
      company. **Decide before extraction writes anything** (next_steps.md §4d)
- [ ] company blurb / website summary — lands on the company, not the role
- [ ] email integration — read email, auto-associate to an opportunity, still editable
- [ ] "direct apply" is a lead source, not a person. A folder like
      `{company} - direct apply` prefills it as the POC, the Granola Sync
      create form requires one, and contacts are found by name, so every such
      opportunity shares one placeholder contact (renaming it once renamed it
      on 21). Fix: the folder parser treats `direct apply` / `direct` as no POC
      and sets `source` (`job_board`, or a new `direct` member: decide
      then), and the Sync form allows an empty POC (the Add form's
      rule can stay). Already-created placeholders stay until removed by hand.
- [ ] bootstrap/reconcile opportunities from Granola folders
      *(47 Granola folders vs 43 pipeline rows — the folder tree is a near-complete list)*
- [ ] **Route a scheduler booking by its invitee, read from the body.** A
      Calendly notice's subject names only the booker ("New Event: Sam Ortiz -
      11:00am …"), so since `mail_direction_fix.md` P5 it routes only when the
      subject also names a tracked company, and the rest wait in triage. The
      body has what the subject lacks: `Invitee Email: sam.ortiz@acme.example`,
      and often the role in the booking's description. Parsing the invitee
      address and running it through the existing `address` rung would route
      most bookings with no new rung. Costs: a parser for one vendor's
      format, and it runs only after `fetch_email_body`, so routing becomes a
      second pass rather than part of the header-only ladder. Trigger: triage
      collecting enough unrouted bookings to be a chore (26 in one backfill,
      routed by hand on 2026-11-13).

---

## AI — questions the system should answer

*These are the product. Features below exist to serve them.*

- [ ] prepare me for the next interview for this opportunity
- [ ] prepare me for the week
- [ ] what does this JD want that I don't have — gap analysis
- [ ] is this a good fit for what I'm seeking, or good skills fit but wrong direction?
- [ ] assess my last interview: what went well, what to correct
- [ ] top skills to focus on learning, based on this week + the roadmap
- [ ] rank opportunities by relevance (skills, salary, goals, attainability)
- [ ] cross-opportunity patterns — recurring gaps, repeated questions, where I keep stalling
- [ ] full-time vs contract: what does the evidence say
- [ ] calibrate selectivity against timeline pressure

## AI — features

- [ ] **prefill "Attach new" from the email body** — company, role, location,
      onsite/hybrid/remote and pay read off a recruiter's message, and a hint
      when it fails the owner's criteria (onsite, low pay) that "Pass" fits.
      The same propose-don't-write pattern as field extraction. Not routing:
      the I3c misroutes were missing data and one wrong rule, not ambiguity a
      model resolves, and the triage queue is minutes of clicking
      (`email_calendar_plan.md` "I3c").

- [ ] **LLM field extraction** over note content → company, title, salary, work mode,
      JD url. Fill when empty, propose when the stored value is `TBD`, never silently
      overwrite. **Backfills all 80 existing transcripts.** NOT a template parser — Granola
      rewrites what you type, so a fixed layout can't be relied on (next_steps.md §4c)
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
      which is the per-opportunity assembly parked in `next_steps.md` §7 and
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
      → **This is NOT the confidence score `phase_b_plan.md` Commit 1 rejected.**
      That was the MODEL scoring its own certainty — unfalsifiable, which is why
      a checkable evidence quote replaced it. This is provenance: an objective
      property of where the text came from, known before the model runs. The
      earlier rejection does not apply to it and should not be cited against it.
      → Deferred on purpose, and the reason is the interesting part: it only pays
      off once one field is populated from two different SOURCE KINDS, and today
      every extracted value comes from the same kind (a Granola conversation). A
      ranking with one rank in it is a config file pretending to be a decision.
      Revisit when JD ingest and extraction actually compete for the same column.
- [ ] extract/populate Tracker notes from first screening meeting.  Skill?
- [ ] auto-detect sync items → propose matching an existing opportunity, or propose a new one with company + POC extracted *(folder name already carries both)*
- [ ] per-opportunity **prep brief** — assemble JD + transcripts + summaries + status history into one call
- [ ] ingest company + JD URL → blurb and full text
- [ ] **stale-opportunity nudge** — open roles with no activity for N days, so a
      follow-up email asking about feedback or progress can be sent. Raised
      2026-09-02.
      → **Worth noting WHY this is not the Phase C prep brief:** the brief
      assembles one opportunity's history; this ranges across all of them. But
      it is also not a retrieval question — "which open roles have no note newer
      than 21 days" is `max(occurred_at) GROUP BY opportunity_id`, exact and
      cheap, and an embedding search would answer it worse and slower.
      → That makes it useful as a **counter-example in Phase C's evaluation**:
      some of what this app gets asked is SQL wearing a natural-language coat.
      Scoring RAG on questions that are really structured queries makes
      retrieval look bad and teaches nothing. Keep a few of these in the
      question set deliberately, labelled, so the comparison in §5 item 6
      measures retrieval on the questions retrieval is for.
      → **Where it is actually heading, and when.** The nudge is the narrow case
      of a broader idea: a tool that sweeps for state that has gone stale and
      proposes what to do about it — open roles with no recent contact, a status
      that no longer matches the newest note, a thread that needs a follow-up.
      That is tool use over the pipeline, not a report: the model decides what
      to look at and what to propose, and every proposal still goes through the
      human gate Phase B built. **Deliberately sequenced AFTER Phase D**
      (2026-09-02) — it is the first thing here that genuinely wants an agent
      loop, and building it before the framework pass would mean building it
      twice or building it badly.
- [ ] ongoing cumulative skill-gap assessment
- [ ] follow-up email drafting, aware of what was already sent
- [ ] email monitoring — auto-assign, detect needed follow-ups, draft responses
- [ ] **chat at every level, with history and "new" on each page** — a chat
      thread scoped to the whole pipeline (top), to one opportunity, or to one
      note / email / calendar event. Each of those detail pages lists its own
      past threads and starts a new one already scoped to what you are
      looking at. `chat_threads` already carries `scope_opportunity_ids` and
      `scope_note_ids`; email and calendar scopes are new, and calendar waits
      for I4.
- [ ] AI chatbot to ask questions about opps.  streaming, history,etc
- [ ] automatic meeting prep, not stored anywhere, just sorta popup prep - not sure where or when though


## AI — agentic (later)

- [ ] find an autonomous multi-step (possibly multi-agent) feature that fits this app without being bolted on — one that exercises the interesting parts of agent design and is genuinely useful (usefulness is the lowest priority of the three here).
- [ ] autonomous job-board search proposing bookmarks
- [ ] agent to discover new job boards/sources and recommend adding them
- [ ] manager agent tracking skill gaps, live interviews, POCs, and a learnin roadmap — guiding focus for the next two weeks
- [ ] interview-review agent: patterns, corrections, strategy
- [ ] suggestions that do their task (asked for after the first live write runs, 2026-10-19). A `status_change` already does: accepting writes it. For the other kinds, "do" means a draft the person reviews, never a send: a follow-up email drafted from the thread, or a prep document for an upcoming interview. Same gate as today, a new output kind (a stored draft) instead of a new authority. After email ingest, since a follow-up draft without the thread is guesswork; sending stays out (Phase E "not in this phase").
- [ ] interview prep from the opportunity page (was Phase E 1d). Today the agent finds the opportunity from a name in the prompt, which is ambiguous: of 92 pipeline rows (2026-10-15), 9 have no company, 18 have no title or a TBD one, and one employer can hold two open roles. Started from the page, the id is given, not resolved. Sketch: `opportunity_id` on `AgentRunRequest` and on `agent_runs` (nullable, SET NULL), a scope line in the first user message (not the system prompt, which must stay byte-identical across runs for caching), and the page lists its own past runs next to its stored briefs. The `company` filter on `list_opportunities` covers the name lookup until then.

---

## Housekeeping

- [ ] **Terminology sweep — one dedicated commit, not smeared across features.**
      Going forward: code identifiers are always generic (`reference`, not
      `matt_data`); doc prose says "the user" when describing behaviour, and
      keeps "Matt" only where it's biographical (decision records, the PRD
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

## Open technical questions

- [ ] **What do we actually RAG?** See `next_steps.md` §3 — the working set
      currently fits in a context window, so retrieval may not be the first move.
- [ ] Do we need an ingest queue + worker for document processing? See §4.
- [ ] Where does a generated summary live? `ai_summary` is Granola-owned and would
      be overwritten on re-sync — a generated one needs its own column or a
      provenance-aware ownership rule (`Source.LLM` already exists).
