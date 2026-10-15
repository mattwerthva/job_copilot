This is a list of some possible ideas on how the app does, could, should flow.  Its an open discussion.

**Resolved 2026-10-06.** The problems below were measured and the processing ones
are now sequenced: [`processing_pipeline.md`](./processing_pipeline.md) holds the
findings and the task-queue design, [`phase_e_plan.md`](./phase_e_plan.md) holds
the build order. Per-item outcomes are noted inline. The tool ideas that are not
yet sequenced stay here as the open half.

Problem:  
1. right now we are not inserting embeddings or extractions when there are new notes ingested. — **confirmed.** The only caller of either pass is a human-run CLI; sync triggers nothing. 47 notes needed embedding, 57 were never extracted. `processing_pipeline.md` §4.
2. We are not updating embeddings when a granola note is updated — **confirmed**, same cause. Detection was already correct (`needing_embedding` covers it); nothing acted on it.
3. Extraction costs money. — **$0.021/note measured.** Bounded by a configured daily ceiling on completed extract tasks; over the cap tasks stay pending rather than fail. §7.
4. We need a backfill fix, and moving forward solution — **both, in that order.** Backfill stays the existing resumable commands, run by hand once (E 0b); forward-looking is the queue (E 0c).

Ideas:
1. Insert embeddings when we insert a Note. — **yes, via a task**, not inline in the request. Embedding is network-bound, rate-limited and bursty; inline would make sync take minutes and fail halfway.
2. Perform Extraction when we Insert a Note.  After Insert, we have the manual extraction button in the UI is use chooses to re-extract, but that is an uncommon path. — **yes.** `proposals.extract_note(note_id)` already exists and is exactly the per-unit shape; the UI button keeps working unchanged.
3. Update embeddings when we Update a Note. — **yes**, same path.
4. I'm gravitating to putting these operations on a queue and doing the work in a worker or Agent that is trigger by the queue.  That isnt a heavy lift and is a good pattern.  The sync should pull in the data and update the DB, the extra extraction and embedding cam be done asyn in a worker.  Maybe the worker can be done as Autonomous Agent triggered by queue? — **queue and worker: yes.** `tasks` table + `FOR UPDATE SKIP LOCKED`, Postgres rather than a broker, because that avoids dual-write. *(Revised 2026-10-06: the worker derives tasks from `notes` instead of sync enqueuing them — `processing_pipeline.md` §7.)* **Worker as an agent: no.** Embedding and extraction are deterministic steps with no judgement to exercise — an agent would add nondeterminism and cost to work that needs neither. Autonomy belongs where there is a decision (#6, #7, #8).
5. If we do the above then we are kept up to date moving forward.  Then all we need is a manual backfill task to update the embeddings — **agreed**, and the reconciler stays as the backstop: the queue can drop work, a reconciling query cannot miss it. *(Revised 2026-10-06: the reconciling query moved inside the worker and is now the only way tasks are created.)*
6. I am unclear that the scheduled extractions topic is about.  Why would we do that?  Staleness seems like a DB op, not embeddings or extraction.  I am missing something here.  I thought staleness would be a Tool to find Opps that havent moved and then make a recomendation for follow up email or status change etc. — **you were right; two different things had been conflated.** *Pipeline* staleness (opportunities that have not moved) is a DB query feeding a tool — no LLM, no schedule, and it is Phase E Commit 3. *Processing* staleness (notes behind on embedding/extraction) is fixed at the write by the queue, so there is nothing left to schedule. The only residual scheduled thing is a reconciliation check that alerts rather than spends.
7. I would also like a tool to evaluate if a role is a good match or waste of time. — **sequenced after E Commit 1**, since it is a prompt over the three tools that commit builds. Caveat worth keeping: "is this worth my time" has no ground truth, so it cannot be evaluated the way retrieval was.
8. I would like a tool to look at Top Opportunities thise week, or something like that, and sugguest actions like send follow up email, changed status, focus on preparing for XYZ — **this is E Commit 1's first real task.** Chosen because it cannot be answered by one tool: it needs the ledger, `get_opportunity`, and `search_notes` together.
9.  Maybe a tool or agent to "Characterize" or "Brief" a summary of the Opp, 1 bullet summary of company and role, good match, next steps, suggestions etc.  Maybe queue that up on Insert or Update? — **partly exists already**: `services/brief.py` is the streamed prep brief from Phase C Commit 2. The new part is persisting it and refreshing on change, which is a caching-and-cost question rather than a new feature. Still open.
10. Is it time to circle back to email integration ingesting Opp related emails, ability to write drafts the user can review and send.  Not sure.  Automatically tracking emails ascociated to an Opp seems helpful — **not in Phase E.** The `emails` table, `services/emails.py` and `SOURCE.GMAIL` already exist, so the ingest half has a foundation — but a new ingest source is its own phase, and *writing drafts a human sends* is the first outward-facing side effect in this app. That deserves its own gate discussion. Still open. **Revised 2026-10-15:** read-only ingest (email and calendar) is sequenced before Phase E Commit 3 — see [`email_calendar_ingest.md`](./email_calendar_ingest.md). Drafts and sending remain open.
11. What are some recomendations for next steps.  Helpful features that use agent loops, tools, and autonomous agents — **answered as `phase_e_plan.md`**: tool loop (3 read-only tools) → write tool behind the existing human gate → autonomous sweep on `cron`.
12. We still are not extracting JD URL or JD content from tracker notes and JD notes.  Is this a hole in extraction?  Are we getting the raw hand typed text yet? — **two holes, and they compound.** (a) `extract.build_source_text` assembles title + summary + transcript and omits `body`, so extraction is the one reader still blind to the typed text — 150 of 152 notes have it. (b) `ExtractableField` has no `JD_URL` or `JD_TEXT` to propose into. Adding the fields alone would change nothing, because the text extraction reads still excludes where URLs live. Fixed in that order as E Commit 0a. Measured damage: `jd_url` populated on 9 of 72 opportunities, `jd_text` on 8.

---

## Still open

- **#9** — persisting and refreshing the per-opportunity brief (cost/caching).
- **#10** — email ingest, and the separate question of drafts the user sends.
- **#7** — match scoring, and how to have any confidence in it without ground truth.
- A **post-sync data dump** (`next_steps.md` §4's other half): 21 notes once
  landed with no migration and therefore no backup. Unchanged by any of this.
