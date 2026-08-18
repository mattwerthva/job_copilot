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

## Usability — small, high friction

- [ ] **sync opportunity dropdown: typing should filter the list (or sort it)
- [ ] **pipeline grid: sort by column header
- [ ] JD text on the opportunity page is too large — collapse/accordion or a
      scrollable popup. Should JD text render markdown?
- [ ] handle long URLs in the UI (overflow/truncate)
- [ ] make other pipeline grid cells editable
- [ ] make the UI more stylish — less black and white
- [ ] make opp.notes "the tracker" so it accepts and displays markdown.

## Data in

- [ ] save JD **url**; tool to fetch JD text from that link
      *(3 of 40 opportunities have `jd_text` — gap analysis is impossible without it)*
- [ ] company blurb / website summary per opportunity
- [ ] resume + skills as first-class stored data *(nothing about Matt is in the DB today)*
- [ ] email integration — read email, auto-associate to an opportunity, still editable
- [ ] bootstrap/reconcile opportunities from Granola folders
      *(47 folders vs 40 opportunities — the folder tree is a near-complete list)*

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

- [ ] extract/populate Tracker notes from first screening meeting.  Skill?
- [ ] auto-detect sync items → propose matching an existing opportunity, or propose a new one with company + POC extracted *(folder name already carries both)*
- [ ] per-opportunity **prep brief** — assemble JD + transcripts + summaries + status history into one call
- [ ] ingest company + JD URL → blurb and full text
- [ ] ongoing cumulative skill-gap assessment
- [ ] follow-up email drafting, aware of what was already sent
- [ ] email monitoring — auto-assign, detect needed follow-ups, draft responses

## AI — agentic (later)

- [ ] autonomous job-board search proposing bookmarks
- [ ] agent to discover new job boards/sources and recommend adding them
- [ ] manager agent tracking skill gaps, live interviews, POCs, and a learnin roadmap — guiding focus for the next two weeks
- [ ] interview-review agent: patterns, corrections, strategy

---

## Open technical questions

- [ ] **What do we actually RAG?** See `next_steps.md` §3 — the working set
      currently fits in a context window, so retrieval may not be the first move.
- [ ] Do we need an ingest queue + worker for document processing? See §4.
- [ ] Where does a generated summary live? `ai_summary` is Granola-owned and would
      be overwritten on re-sync — a generated one needs its own column or a
      provenance-aware ownership rule (`Source.LLM` already exists).
