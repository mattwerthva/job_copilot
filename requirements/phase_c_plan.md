# Phase C — brief, chat, and retrieval

**Purpose:** a self-contained build plan for the phase that turns the corpus into
answers. Phase B filled the structured columns; this phase reads them, first by
assembling one opportunity into a single streamed call, then by asking questions
of everything at once, then by building retrieval and **measuring it against the
first two rather than assuming it helps**.

**Strategy lives in [`next_steps.md`](./next_steps.md)** — §3 (when RAG becomes
the right tool), §5 items 4/5/6 (the sequence), §6 (build the mechanism before
the abstraction), §7 (open decisions). This file is the *how*. Phase B's build
plan is [`phase_b_plan.md`](./phase_b_plan.md); the version history is
[`CHANGELOG.md`](../CHANGELOG.md).

**Ships as `v0.5.0`.**

Written 2026-09-02, from a live measurement of the database and a check of
current model facts.

---

## 0. State this plan assumes

**Measured 2026-09-02**, the day Phase B was tagged `v0.4.0`. Left as written
when it goes stale: these figures are the argument the plan was made on, and
rewriting them in place destroys the record of what was assumed.

| | 2026-08-23 (Phase B) | **2026-09-02 (now)** |
|---|---|---|
| opportunities | 43 pipeline + 1 reference | **53 pipeline** + 1 reference |
| companies | 35 | **44** |
| notes | 81 | **101** (94 attached, 100 with a transcript) |
| contacts | — | **54** |
| status changes | — | **114** across 54 rows (avg 2.1, max 5) |
| emails | 4 | **4** (still manual-entry only) |
| migrations | at `0006` | at **`0007`** |
| tests | 219 passing | **278 passing** |

```bash
docker exec -i job_copilot_pg psql -U dev -d job_copilot <<'SQL'
SELECT 'opportunities (pipeline)' AS metric, count(*)::text AS v FROM opportunities WHERE kind='pipeline'
UNION ALL SELECT 'companies',            count(*)::text FROM companies
UNION ALL SELECT 'notes',                count(*)::text FROM notes
UNION ALL SELECT 'notes attached',       count(*)::text FROM notes WHERE opportunity_id IS NOT NULL
UNION ALL SELECT 'notes w/ transcript',  count(*)::text FROM notes WHERE coalesce(transcript,'') <> ''
UNION ALL SELECT 'status_changes',       count(*)::text FROM status_changes
UNION ALL SELECT 'field_proposals pending', count(*)::text FROM field_proposals WHERE status='pending';
SQL
```

### The columns Phase C reads, which Phase B filled

| column | before Phase B | **now** |
|---|---|---|
| `source` | 18 of 51 | **45 of 53** |
| `job_title` | 22 of 51 | **44 of 53** |
| `work_mode` | 16 of 51 | **41 of 53** |
| `salary` | 10 of 51 | **34 of 53** |
| `companies.blurb` | **0 of 42** | **31 of 44** |
| `location` | 3 of 51 | **16 of 53** |
| `jd_text` | 6 of 51 | **6 of 53** |

This is the premise of the phase: an assembled brief that says *"Staff engineer,
remote (US), $X–$Y, sourced by a recruiter"* is only possible because those
columns stopped being empty. `jd_text` did **not** move and is the one input the
brief will most often be missing — see Commit 1.

### The measurement this whole phase turns on

**How big is one opportunity, really?** Counted with
`client.messages.count_tokens` against `claude-opus-5` — real tokens, not an
estimate:

| scope | notes | chars | **real tokens** | `chars/4` estimate |
|---|---|---|---|---|
| largest opportunity, everything | 7 | 153,516 | **48,051** | 38,379 |
| 2nd largest, everything | 5 | 140,881 | **45,450** | 35,220 |
| **median opportunity**, everything | 2 | 15,956 | **5,260** | 3,989 |
| largest opportunity, summaries + JD only | 7 | 17,724 | **6,678** | 4,431 |
| profile documents (`kind='reference'`) | 5 | 21,927 | **9,333** | 5,481 |
| every summary in the corpus | 101 | 209,766 | **82,223** | 52,441 |
| **every transcript in the corpus** | 100 | 1,333,103 | **411,895** | 333,275 |

Two conclusions, and they set up the whole phase:

1. **Item 4 needs no retrieval and no truncation, and that is now measured
   rather than argued.** The largest opportunity plus the entire profile is
   ~57K tokens against a 1M-token window — 6% of it. The median is ~15K. There
   is nothing to search for; there is a `JOIN` to write.
2. **Item 5 is where the cost argument becomes real.** The whole corpus is
   ~494K tokens. At `claude-opus-5` input pricing ($5/1M) that is **$2.47 a
   question**, every question, before a word of output. `next_steps.md` §3
   trigger 3 predicted this and put the figure at ~$1.37; the real number is
   **1.8× higher**, because the corpus grew and because of the tokenizer below.

### `chars ÷ 4` undercounts this corpus by ~25%, consistently

Every prior estimate in this repo divided characters by four. Measured against
the real tokenizer the ratio is **0.313 tokens per character**, not 0.25 — so
every historical token figure here is about a quarter low. The ratio held to
within a percent across all seven scopes above, which makes it a usable
shortcut, but the number to use is 0.31.

This is not pedantry: it moves the largest brief from 38K to 48K tokens and the
corpus from 333K to 412K. **Use `count_tokens` for anything a decision rests
on** — it is free, and `phase_b_plan.md` Commit 1 already said so about
`tiktoken` for a different reason.

### The population the prep brief actually serves

```
interviewing 3 | applying 5 | applied 4 | on_hold 1
not_selected 14 | not_interested 10 | bookmark 10 | no_response 6
```

**Three opportunities are `interviewing` today.** That is the honest scope of
"prepare me for the next interview" — and it is not an argument against
building it, because those three are the ones where being unprepared is
expensive. Worth recording so nobody later reads low usage as low value.

### Prerequisites this phase does not have yet

- **`voyageai` is not a dependency**, and no embedding key is configured.
  `backend/pyproject.toml` explicitly holds it out as "the embedding
  dependency, and embedding is Phase C". This is that phase; Commit 5 adds it.
- **`pgvector` is installed and unused.** `CREATE EXTENSION vector` already ran
  (`schema.sql:25`, marked "unused in MVP"); the live database reports **v0.8.5**.
  There is no `docker` change and no new image — the table is a migration.
- **8 of 101 notes have never been extracted** — they arrived after Phase B's
  bulk run. They have summaries and transcripts, so the brief reads them fine;
  their *columns* are unfilled. Run `python -m app.extract_all` before judging
  any brief that looks thin. This is now a standing chore after every sync, not
  a one-off.

**Working agreement:** unchanged from Phase B — commit locally after each step,
never push, draft the message to `_commit_msgs/` at the workspace root and wait
for approval.

**How this phase gets built: sequentially, in one session, not fanned out to
parallel worktree agents.** Decided 2026-09-02, and the reason is structural
rather than a preference: the commits below are a dependency chain, not a
fan-out. Commit 4 measures the control group *before* Commits 5–6 exist, which
is the only thing that makes "we defined quality before seeing the results"
true; and Commit 3's caching baseline determines what Commit 6 is scored
against. Splitting Commit 2 along the frontend/backend line would also split it
straight through the concept — streaming only exists *at* that boundary (§2).
The rejected alternative is worth naming because it is otherwise re-argued
every commit: an architect/backend/frontend/integrator fleet in isolated
worktrees. It remains a good fit for the *unrelated* frontend backlog in
[`TODO_features.md`](./TODO_features.md), which is well-specified, concept-free,
and should not consume this phase either way.

---

## 1. What changed while this was being planned

### Phase B's premise held, and one of its limits is now this phase's problem

Commit 3 recorded that *"a column being empty and its answer being in a
transcript are different claims."* The same distinction reappears here in a new
costume: **the brief can only say what somebody said.** A brief for an
opportunity whose only note is a 1.5K-char intro call will be thin, and that is
the correct output, not a bug. Phase B's stage-tracks-yield finding is the same
lesson and it will be misread the same way — see Commit 4, which is where it
would otherwise contaminate the scores.

### Retrieval's real competitor is prompt caching, not naive stuffing

This is the fact that most changes the shape of item 6, and it was not visible
when `next_steps.md` §5 was written.

A cached prefix costs **1.25× on write and 0.1× on read**. So the corpus-stuffing
baseline is not "$2.47 per question forever" — it is $3.09 for the first
question of a session and **$0.25 for every follow-up**, provided the corpus
sits in a stable prefix and the question goes after it.

| arm | input tokens | first question | follow-up |
|---|---|---|---|
| stuff everything, no cache | 494,118 | $2.47 | $2.47 |
| stuff everything, cached prefix | 494,118 | $3.09 | **$0.25** |
| stuff summaries only | 82,223 | $0.41 | $0.04 |
| summaries + ~10 retrieved chunks | ~87,000 | $0.43 | $0.04 |

**Item 6 must be scored against the cached baseline.** Scored against the
uncached one it wins by 10× on cost and the number means nothing, because
nobody would ship the uncached version. Recording this now, before any code
exists, is the point — it is exactly the sort of favourable comparison that gets
chosen accidentally after the fact.

### Model facts that changed since Phase B, and bite here

Phase B ran extraction on `claude-opus-5` at `effort: medium`. Two properties of
that model matter more for streaming than they did for extraction:

- **`max_tokens` caps thinking *plus* response text.** Extraction's answers were
  a few hundred tokens; a brief is a page of prose over 50K tokens of input with
  adaptive thinking on by default. A `max_tokens` sized for the visible answer
  truncates mid-brief, and on a *stream* the user watches it happen.
- **Thinking is on by default and `disabled` is capped at `effort: high`.**
  Do not reach for disabled thinking to make briefs cheaper — on this model that
  path can emit tool calls as plain text and leak `<thinking>` tags into the
  response. Lower the effort instead; it is the same saving without the failure
  mode. This is the same conclusion `anthropic_client.py` already reached for
  extraction, and for the same reason.

---

## 2. Three mechanisms, in order, and why that order

Phase B was one concept: structured output. Phase C is three, and the sequence
is the argument:

> **streaming (item 4) → scope (item 5) → embeddings and retrieval (item 6)**

Item 4 introduces exactly one new mechanism — **streaming** — over a context
assembly that is a SQL join. Item 5 keeps the mechanism and changes only the
scope, which is what fires §3's retrieval triggers. Item 6 introduces the second
new mechanism, retrieval, with a control group already measured. Nothing in
items 4 or 5 requires retrieval, and building retrieval first would mean having
nothing to compare it to — `next_steps.md` §6, applied.

### What SSE is, and why it is the right tool here

A normal request/response call computes the whole answer and then sends it. A
model generating a page of prose over 50K tokens of input takes tens of seconds
to do that, and the user sees a spinner for all of it.

**Server-Sent Events** is the smallest possible fix: one ordinary HTTP response
whose body never ends. The server holds the connection open and writes frames as
they become available:

```
event: token
data: {"text": "Round 3 with this company; the first two"}

event: token
data: {"text": " circled systems-design depth."}

event: done
data: {"input_tokens": 57412, "output_tokens": 1204, "cache_read_input_tokens": 9333}
```

Each frame is `event:` + `data:` + a blank line. That is the entire protocol.

**Why not WebSockets.** Bidirectional, a protocol upgrade, its own connection
lifecycle and its own reconnect logic. We need exactly one direction —
server → client — for the duration of one request. SSE is plain HTTP, so it
passes through the existing Vite dev proxy, the existing CORS config, and the
existing FastAPI stack with no new infrastructure. Reach for WebSockets when the
client needs to *interrupt* mid-generation; that is not this phase.

**Why not polling.** The answer does not exist in pieces server-side to be
polled for — it is being generated. Polling would mean buffering it somewhere
and handing out prefixes, which is strictly more moving parts than not
buffering it at all.

### The one thing streaming breaks, and the design that answers it

**Once the first byte is flushed, the HTTP status is already `200`.** An
exception thirty seconds into generation cannot become a `500` — the client has
been told everything is fine. Without a design for this, a failed brief is
indistinguishable from a brief that simply stopped early, which is the same
class of failure `ExtractionUnavailable` exists to prevent in Phase B: *"this
conversation stated nothing" and "we could not read the reply" are different
answers, and conflating them costs a human their trust in the feature.*

So the stream is **typed, not raw text**: `token`, `done`, `error`. A stream
that ends without a `done` frame is a failure by construction, and the frontend
renders it as one. Raw text streaming — just writing the model's tokens to the
body — is the rejected alternative; it is fewer lines and it makes truncation
silent.

### What the frontend has to do differently, and why

Three frontend decisions here are easy to get wrong, and each has a tempting
default that does not work.

**1. Not `EventSource`.** The browser has a built-in SSE client, and it looks
like exactly the right tool. It is **GET-only**: it cannot send a request body
and cannot set headers. Our request is a POST carrying the opportunity id and
(in item 5) the conversation. So we read the stream by hand:

```ts
const res = await fetch("/api/opportunities/42/brief", { method: "POST", ... });
const reader = res.body!.getReader();
const decoder = new TextDecoder();
let buffer = "";
for (;;) {
  const { done, value } = await reader.read();
  if (done) break;
  buffer += decoder.decode(value, { stream: true });
  // frames are separated by a blank line; the last piece may be partial
  const frames = buffer.split("\n\n");
  buffer = frames.pop() ?? "";
  for (const frame of frames) handleFrame(frame);
}
```

That is the whole client, about thirty lines with the frame parser. The
alternative is a dependency (`@microsoft/fetch-event-source`) that exists
precisely because `EventSource` is GET-only. We are not taking it: the parsing
*is* the mechanism being learned, and thirty lines we understand beats a
dependency we would adopt without having felt the problem. Revisit if
reconnection-with-resume is ever wanted, which is what that library actually
buys.

**Keeping the buffer across reads is the part that bites.** A network chunk has
no relationship to a frame boundary — a single `read()` can deliver half a
frame, or three and a half. The `frames.pop()` line above is what holds the
trailing partial frame back until the rest of it arrives. Getting this wrong
produces a bug that only appears under real network conditions and never in
local development, where responses arrive fast enough to look atomic.

**2. Not TanStack Query — for the stream only.** TanStack Query's model is
request → one final value, cached under a key. A stream has no single value
until it ends, and the thing we want to render is the *partial* value, changing
sixty times a second. Fighting this (calling `setQueryData` per token) turns the
query cache into a re-render bus and gets slower as the answer grows.

So the split is explicit, and it is a split rather than a replacement:

- **TanStack Query keeps everything it already owns** — the opportunity, its
  notes, its proposals, the timeline. Nothing about those changes.
- **The streamed text lives in local `useState`** in the component that owns the
  stream, appended per `token` frame. When the stream ends, the accumulated
  string is the answer.

This is the frontend decision most likely to be got wrong by reaching for the
tool already in the project, so it is written down rather than left to taste.

**3. The dev proxy must not buffer.** Vite proxies `/api/*` to `:8002`
([vite.config.ts](../frontend/vite.config.ts)). If tokens arrive in one lump at
the end instead of trickling, the proxy or an intermediary is buffering, and
that is the first thing to check — not the backend. Setting
`X-Accel-Buffering: no` on the response covers the common proxy case and costs
nothing.

---

## 3. The question set — written before anything is built

**This is the first thing Phase C produces, and it is deliberately written
before any of the three features exist.** It is what items 4 and 6 are both
scored on, and a question set written after seeing a system's output is a
description of that output, not a test of it.

### Four categories, with fixed counts agreed up front

| category | n | what it tests | expected winner |
|---|---|---|---|
| **A — per-opportunity** | 6 | one opportunity's own history | item 4; retrieval must not *lose* here |
| **B — cross-corpus detail** | 6 | a specific thing said once, somewhere | item 6 (this is §3's trigger 1) |
| **C — cross-opportunity synthesis** | 4 | patterns across many opportunities | genuinely open |
| **D — structured queries in disguise** | 4 | facts that are SQL | **neither — see below** |

Shapes, with the fictional cast (`CLAUDE.md`) standing in for the real values:

- **A.** "Prepare me for the next interview at Acme." · "What is the gap between
  my background and the Globex JD?" · "How did the last Initech conversation
  go, and what should I correct?" · "What has Acme told me about compensation?"
- **B.** "Who asked about Kafka?" · "Where did anyone mention an equity
  refresh?" · "Which conversations raised on-call expectations?" · "Has anyone
  asked about my fintech experience?"
- **C.** "Which skill gap comes up most across all my conversations?" · "Am I
  stalling at a particular interview stage?" · "What does the evidence say about
  full-time versus contract?"
- **D.** "Which open roles have had no activity in 21 days?" · "How many
  opportunities are at `interviewing`?" · "Which company have I had the most
  conversations with?" · "What is the median time from first contact to
  rejection?"

### Category D is a control on the evaluation, not on the systems

Every D question is a query. "Which open roles have had no activity in 21 days"
is `max(occurred_at) GROUP BY opportunity_id` — exact, instant, and free. An
embedding search answers it worse and slower, and so does a 494K-token stuffed
context.

They are in the set on purpose, and [`TODO_features.md`](./TODO_features.md)
already says why: *"some of what this app gets asked is SQL wearing a
natural-language coat. Scoring RAG on questions that are really structured
queries makes retrieval look bad and teaches nothing."*

**So D questions are scored and then excluded from the headline comparison.**
Their function is to catch a specific way the evaluation could be wrong: if the
harness reports retrieval losing badly and the losses are concentrated in D,
the harness is working and the finding is *"this class of question needs a tool
call, not a retriever"* — which is a Phase E conclusion, not a Phase C one. If
D questions were left out entirely, that conclusion would never surface.

### Where the question set lives, given that this repo is shared

The real questions name real companies. The repo does not get them.

```
requirements/../backend/evals/questions.example.json   # committed — fictional cast
backend/evals/questions.local.json                     # gitignored — the real set
```

The harness reads `questions.local.json` when present and falls back to the
example. Tests run against the example only, so the suite never needs the live
database or a real name — the same rule the Granola and extraction fixtures
already follow. **The committed file carries the structure; the gitignored one
carries the values**, which is `CLAUDE.md`'s rule applied to an eval set rather
than to prose.

Each entry:

```json
{
  "id": "B-03",
  "category": "B",
  "question": "Who asked about Kafka?",
  "expected_note_ids": [412],
  "expected_answer": "…written from the database, before any model runs…",
  "notes": "the question and the answer are adjacent turns by different speakers"
}
```

`expected_note_ids` is what makes retrieval recall computable without a human or
a judge. It is populated by hand — `grep` the transcripts — which is an hour of
work and the reason the whole comparison is falsifiable.

---

## 4. What "quality" means — defined here, before any of it is measured

A number defined after seeing results is not a measurement. So: **three scores
and two recorded facts**, fixed now.

### 1. Retrieval recall@k — deterministic, no model involved

For each **category B** question, does at least one chunk from
`expected_note_ids` appear in the top *k*? Binary per question; report recall@5
and recall@10.

This applies to item 6 only, and it is the cheap gate that runs on every
chunking or embedding change. The precedent is `job_copilot_legacy`'s
`evals/run_evals.py`, which put the reasoning well: retrieval and generation
fail differently and you have to localise which one broke — *"no amount of
clever prompting saves you; the model literally can't cite what it wasn't
given."*

### 2. Groundedness — reusing Phase B's evidence check, not inventing a metric

**Every claim in an answer must carry a verbatim quote from the supplied
context, and code asserts the quote is really there.**

This is Phase B's mechanism, unchanged and in a new place. The argument is
identical and it is the strongest one in that plan: *a quote is checkable by
code and a number is not.* `extract.verify()` already does exactly this
assertion — it drops any extracted value whose evidence quote is not in the
source text — and normalisation (`extract.normalise`) is already written and
tested.

So groundedness is `supported_claims / total_claims`, computed, per answer, per
arm. Not judged. A brief that invents a plausible salary scores 0.8 instead of
1.0 automatically, and the specific unsupported sentence is named.

The cost is that both the brief and the chat answer must be *asked* for
citations, which shapes the output format. That is a real constraint on the
feature and it is worth it: an interview prep brief you cannot trace back to
what was actually said is worse than no brief.

### 3. Answer correctness — human, 3-point, blind

`correct` / `partially correct` / `wrong or missing`, against the
`expected_answer` written before the run.

**Scored blind.** The harness writes both arms' answers to a file with the arm
labels stripped and the order shuffled; scores are joined back afterwards. This
costs one function and removes the single largest bias in the exercise — that
the person scoring built one of the two arms and wants it to win.

**Deliberately not an LLM judge, yet.** A judge is itself a component that has
to be validated against human labels before its output means anything. Using an
unvalidated judge to settle this phase's central comparison would put an
unmeasured instrument inside the measurement. Twenty questions × two arms is
forty judgments — an evening, not a project. An LLM judge is a good Phase D/E
build precisely *because* Phase C will have produced the human labels to
validate it against.

### And two facts that are recorded, not scored

- **Cost** — `input_tokens`, `output_tokens`, `cache_read_input_tokens`,
  `cache_creation_input_tokens`, straight from `usage` on every call. Not
  estimated; the API reports it.
- **Latency** — **time to first token** and time to complete, separately.
  Streaming makes these different numbers and the first one is what a user
  actually experiences. A retrieval arm that halves total time but adds an
  embedding round-trip before the first token can feel *slower*. Reporting one
  combined number would hide that.

---

## Commit 1 — the assembly seam, and the question set

### The decision
`services/brief.py: assemble(opportunity_id) -> AssembledContext`. A pure
function of the database — **no LLM, no streaming, no route, no UI.** It can
then be tested against fixtures, and its output can be counted, diffed and
eyeballed before a single token is spent.

Same shape as Phase B Commit 1, and for the same reason: the seam exists so the
expensive, non-deterministic part is the *only* untested part.

### What goes into the context, and what is left out

Measured above: the largest opportunity is 48,051 tokens and the profile is
9,333, against a 1M window. **Nothing needs to be dropped for size**, so every
inclusion decision below is about relevance, not budget.

**In:**

| | why |
|---|---|
| the opportunity row — title, salary, work mode, location, source, status, excitement | the Phase B payoff; these are the facts a brief opens with |
| the company — name, blurb, url | `blurb` went 0 → 31 of 44; it is what "who am I talking to" is answered from |
| `jd_text` when present | **6 of 53.** The brief must degrade gracefully and say the JD is missing rather than inventing the role's requirements |
| every attached note: title, `occurred_at`, `meeting_type`, `ai_summary`, **and full transcript**, ordered by `occurred_at` | the transcript is where the answer to "what did they actually ask" lives; summaries lose it |
| `status_changes` | 114 rows, avg 2.1 per opportunity — free, and it is the only record of *when* things moved |
| contacts on the opportunity | who will be in the room |
| emails when present | 4 rows corpus-wide; costs nothing and the table will grow |
| **the profile documents** (`kind='reference'`, 9,333 tokens) | half of every interesting question is *"…that I don't have"* or *"…what I'm seeking"*. Without this the brief cannot do gap analysis at all |

**Out, each for a stated reason:**

- **Every other opportunity.** The brief is per-opportunity *by construction*,
  and that is what makes it a clean control group: when item 6 wins a
  cross-corpus question, it is because the brief was never scoped to the corpus,
  not because the brief was starved of it. Blurring the scope to make the
  baseline stronger would destroy the comparison it exists for.
- **Sibling roles at the same company.** Two roles share a `company_id`, and it
  is tempting to pool their notes. Rejected: **status is per-role**
  (`next_steps.md` §4d), so a rejection on role A is not context for an
  interview for role B — it is a distraction with an emotional charge. The
  genuinely company-level part is the blurb, and that is already in.
- **`field_proposals`.** These are the model's own prior guesses. Feeding them
  back is a loop, and a *rejected* proposal is a human decision to disbelieve
  something — replaying it is precisely the trained-to-stop-reading failure that
  Phase B's suppression rules exist to prevent.
- **Dismissed notes.** Dismissal is a human judgment that the note is noise.

### Ordering, because the order is a cost decision

The context is assembled in **stability order**, not narrative order:

```
[ system prompt ] [ profile documents ]  ← stable across every call, cached
--------------------------------------- cache breakpoint
[ this opportunity ] [ its notes ] [ the question ]  ← volatile
```

Prompt caching is a **prefix match**: one changed byte invalidates everything
after it. The profile is 9,333 tokens and is byte-identical on every brief and
every chat turn in the app, so it belongs in front of the breakpoint. Opus 5's
minimum cacheable prefix is 512 tokens, so this qualifies with room to spare.

Cache reads cost 0.1×, writes 1.25× — break-even is two calls. And the claim is
**checkable, not assumed**: if `usage.cache_read_input_tokens` is zero across
repeated briefs, something is invalidating the prefix (a timestamp in the system
prompt is the classic) and it is a bug, not a tuning question.

### Oversize is a loud warning, never a silent truncation

Nothing today comes close, but the guard is written now because the failure is
invisible later. Above a threshold set well over the measured maximum —
**200K tokens**, four times the largest real opportunity — the assembler drops
**transcripts oldest-first, keeping their summaries**, and returns what it
dropped so the caller can print it.

Transcripts first because summaries are roughly eight times denser: dropping a
transcript loses the phrasing and keeps the fact. And the drop is *reported* —
an answer built on a silently truncated context is the one failure mode that
looks exactly like a correct answer.

### Work
- `models.py`: `AssembledContext` (the parts, plus `token_estimate` and
  `dropped`), mirrored into `api.ts` in the same commit
- `services/brief.py`: `assemble()`, plus `render()` producing the final prompt
  string with the cache breakpoint marked
- `backend/evals/questions.example.json` + the loader that prefers
  `questions.local.json`; `.gitignore` for the local file
- a `python -m app.brief_dump <id>` that prints the assembled context and its
  real token count — the cheap way to look at what the model will see, before
  paying to find out
- tests: fixture-driven; assert the profile is present, assert dismissed notes
  are absent, assert ordering is by `occurred_at`, assert oversize reports
  rather than silently truncates

---

## Commit 2 — the streamed brief

### The decision
`POST /api/opportunities/{id}/brief` returns `text/event-stream`. The frontend
renders tokens as they arrive, on the opportunity detail page.

This is the phase's one new mechanism and the commit exists to isolate it: the
context assembly is already built and tested (Commit 1), so anything that goes
wrong here is streaming.

### Backend
FastAPI `StreamingResponse` over a generator that wraps the SDK's
`client.messages.stream(...)`, yielding a typed frame per text delta. `stream`
rather than `create` is not optional at this size — the SDK refuses
non-streaming requests it estimates will exceed the HTTP timeout, and a brief
over 50K tokens of input with adaptive thinking is exactly that request.

Three settings, explicit rather than defaulted, for reasons §1 records:

- `max_tokens = 16_000` — caps thinking **plus** visible text
- `output_config={"effort": ...}` — a settings value, like `extraction_effort`,
  so re-measuring cost is a config change and not a code change
- thinking left **on**; effort is the lever

The `done` frame carries the full `usage` object. That is what makes cost per
brief a measured number from day one rather than something reconstructed later
from a console log.

`anthropic_client.py` gains the streaming call and nothing else moves — the
module's existing split holds: *everything about how a request is made lives
here; everything about what to ask for lives in the service.*

### Frontend
A `useBriefStream(opportunityId)` hook owning the `fetch` + reader loop from §2,
the partial-frame buffer, and `useState` for the accumulated text. A
`BriefPanel` component on the opportunity detail page: a button, streamed prose,
a footer with tokens and elapsed time, and a distinct error state driven by the
`error` frame or by a stream that ended without `done`.

Nothing in the existing TanStack Query setup changes.

### The brief is not persisted, and that is a decision

`next_steps.md` §7 asks where a generated summary lives. **For the brief, in
v0.5.0: nowhere.** It is a read-model, regenerated on demand.

- Its inputs change. A note lands and yesterday's brief is quietly wrong — a
  stored brief with no fingerprint of what it was built from is a fact with no
  provenance, in an app whose whole discipline is provenance.
- It must not go in `ai_summary`, which is Granola-owned and overwritten on
  re-sync by design.
- The regeneration cost is $0.07 median, $0.29 worst case.

Revisit when either fires: the user wants a brief available without a working
API key (on a plane, before an interview), or wants to compare a brief against
one from two weeks ago. Either one makes it a real table — with the input
fingerprint, which is the part that makes it honest.

### Work
- `anthropic_client.stream_brief(...)`; `services/brief.py` gains the prompt
- route with the `token`/`done`/`error` framing and `X-Accel-Buffering: no`
- `frontend/src/lib/stream.ts` (frame parser), `useBriefStream`, `BriefPanel`
- mirrors: `models.py` ↔ `api.ts` in the same commit
- tests: the frame parser against split-mid-frame input (the bug that never
  reproduces locally); the route against a mocked stream via `MockTransport`,
  same no-network rule as everything else; an assertion that a mid-stream
  exception produces an `error` frame and not a truncated `token` sequence

---

## Commit 3 — corpus chat, and the caching baseline

### The decision
A chat page that asks questions of the whole corpus, multi-turn, streamed by the
same mechanism, with the corpus in a cached prefix.

Same mechanism as Commit 2; only the scope and the turn count change. That is
what makes this a small commit despite being a whole feature.

### Scope is a first-class column, not a two-valued enum

**Design input, 2026-09-02, and it improves three things at once.** The first
draft of this table had `scope ('global' | 'opportunity')` plus a nullable
`opportunity_id`. That shape cannot express "these three roles" or "this one
conversation", which are both things a person actually asks about. Replaced
with:

```
chat_threads.scope_opportunity_ids  integer[]  NOT NULL DEFAULT '{}'
chat_threads.scope_note_ids         integer[]  NOT NULL DEFAULT '{}'
```

Empty on both means the whole corpus. **The two are a union, not an
intersection** — "this opportunity, plus that unattached note" is the natural
reading and the intersection reading would silently return almost nothing.

What it buys, in ascending order of how much it matters:

1. **Retrieval pre-filter (recall).** Commit 6's vector search takes the same
   arrays and narrows the candidate set *before* the search — from ~951 chunks
   to the few dozen belonging to the scoped opportunities. On a scoped
   question the top-k then comes from the right place by construction rather
   than by similarity being lucky.
2. **Evaluation.** The harness's arms become one field apart rather than three
   code paths: *stuff everything* is the empty scope, *stuff this scope* is a
   populated one, *retrieve within this scope* is the same arrays handed to the
   retriever. Fewer code paths in the measuring instrument is worth more than
   it sounds.
3. **Caching — and this is the real reason.** A cached prefix is a *prefix
   match*: it survives only while the bytes ahead of the breakpoint are
   identical. **Scope recorded on the thread is what makes that prefix stable
   for the thread's lifetime.** A conversation that silently widened its own
   context as it wandered would rebuild the prefix every turn and never read
   the cache once — paying the 1.25× write premium on every question and never
   the 0.1× read. Fixing the scope at creation is what turns caching from a
   hopeful annotation into a property.

**Arrays rather than a join table, and the reason is the ordering.** A join
table (`chat_thread_scope`) would give foreign-key integrity, which is the
usual argument and normally the right one — migration `0002` did exactly that
for contacts. It loses here because **the prefix must be byte-identical between
turns**, so the scope needs a deterministic order. An array preserves insertion
order for free; a join table needs an explicit ordinal column to be
deterministic at all, and a `SELECT` without `ORDER BY` that happens to be
stable today is a cache that breaks on a vacuum. The integrity we give up is
small and partly desirable: a scope naming a since-deleted opportunity is a
true record of what was asked, so ids are resolved at send time and anything
missing is skipped and reported.

**Scope is fixed at thread creation.** Widening mid-thread would invalidate the
prefix exactly when the conversation is longest and the cache is worth most.
"Ask about something else" starts a new thread, which is a normal interaction
and costs one row.

### What gets stuffed at global scope: everything, cached

Of the three options — summaries only (82K), everything (494K), or
route-by-question — **everything, with caching.**

Summaries-only is cheaper and loses exactly the detail §3 trigger 1 is about;
answering "who asked about Kafka" from summaries is answering it from the wrong
source. Routing by question is retrieval with a hand-written retriever, which is
item 6 built early, badly, and without a control group.

So: everything, ordered stable-first (profile + corpus before the breakpoint,
conversation after it), which makes follow-up turns **$0.25** instead of $2.47.
Conversation history appended *after* the breakpoint is what keeps the cache
valid across turns — a detail that is easy to get backwards and expensive when
it is.

A *scoped* thread stuffs only its scope, which is why scope is also the cheap
answer to the cost problem: three opportunities is ~60K tokens and $0.30 a
question uncached, against $2.47 for the corpus. **That is not retrieval** — it
is the user telling us what to load, which is a different thing and needs no
embeddings. Worth stating plainly, because it means Commit 6 has to beat
scoping too, not just corpus-stuffing.

### Chat history persists, in its own tables

Migration `0008`:

```
chat_threads
  id, title, scope_opportunity_ids integer[], scope_note_ids integer[],
  created_at
chat_messages
  id, thread_id, role, content, model, prompt_version,
  input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens,
  created_at
```

Three reasons, and the third is the one that decides it:

1. `TODO_features.md` already wants "AI chat history per opportunity and global".
2. The app DB is the source of truth (`CLAUDE.md`); `localStorage` does not
   survive a browser and is not queryable.
3. **The per-message token columns make the item-4-vs-6 comparison a `GROUP BY`
   rather than a scraped terminal log.** Phase B learned this the expensive way
   in Commit 3: information that is not persisted has to be recovered by
   re-downloading a batch, and a summary line that does not name its field
   cannot distinguish opposite diagnoses. Cost per arm per question is exactly
   that kind of information.

Rejected: in-memory only. The questions asked are themselves data — *what keeps
getting asked* is a Phase E signal, and it costs nothing to keep.

### Work
- migration `0008` including the two scope arrays; `services/chat.py`
  (threads, messages, scope resolution, the cached prefix)
- `POST /api/chat/threads`, `POST /api/chat/threads/{id}/messages` (streamed),
  `GET /api/chat/threads`
- `ChatPage` reusing `stream.ts` and the hook from Commit 2 unchanged — if it
  needs changing, Commit 2's seam was drawn in the wrong place
- **back up first.** This is the first commit that writes new rows in volume;
  `next_steps.md` §4 wants a data-growth backup trigger and this is the second
  commit in a row to need it manually
- tests: a stable prefix across turns (assert the rendered prefix is
  byte-identical between turn 1 and turn 2 — the property caching depends on,
  asserted directly rather than inferred from a cache-hit number); scope is a
  union not an intersection; a scope naming a deleted row is skipped and
  reported rather than raising

---

## Commit 4 — the eval harness, and the control run

### Why this is its own commit, and why it comes before retrieval exists

**This is the commit that makes Phase C falsifiable.** Running the question set
through the stuffing arm *before* any retrieval code exists means:

- the control group numbers are recorded without knowing what they will be
  compared against;
- "quality" cannot be redefined after seeing which arm won, because there is
  only one arm;
- and if the baseline turns out to be good enough on categories B and C, that is
  a real finding about this corpus — one worth having before spending a commit
  on embeddings.

`next_steps.md` §6 states the principle; this commit is where it costs something
to honour, which is the only place principles get tested.

### The harness
`python -m evals.run --arm stuff` iterates the question set, runs each question,
and appends one JSONL row per (run, question, arm) with: the answer, the
citations, the computed groundedness, `usage`, time-to-first-token, total time,
and the retrieved chunk ids (empty for this arm).

`evals/results/*.jsonl` is **gitignored** — it contains real answers about real
companies. The harness and the schema are committed.

Then: `python -m evals.score` emits the blind scoring sheet (arms stripped,
order shuffled), and re-joins the labels afterwards.

### Read the results by category, or this review will go wrong

The same trap as Phase B Commit 3, one level up. A thin brief on an opportunity
with one short note is **correct output**, and it will look like a broken
feature. Score against the `expected_answer`, which was written from the same
database and therefore knows the note is thin — not against what a good brief
would look like if the corpus were richer.

Phase B recorded this misreading happening *twice inside one hour*. Recording it
here is cheaper than making it a third time.

### Work
- `evals/run.py`, `evals/score.py`, the JSONL schema, `.gitignore`
- `evals/groundedness.py` — reusing `extract.verify` / `extract.normalise`
- the control run over the full question set, and its numbers written into this
  file as a measured section
- tests: the harness end-to-end against the fictional question set and a mocked
  model; groundedness scoring against a known-ungrounded answer

---

## Commit 5 — chunking and embedding

### The measurement that kills the obvious strategy

`next_steps.md` §3 recommends *"turn-boundary splits — the stored `Me:` / `Them:`
format already gives natural boundaries."* Measured against the real corpus,
**one chunk per turn is wrong in both directions:**

```sql
WITH turns AS (
  SELECT unnest(string_to_array(transcript, E'\n\n')) AS turn
  FROM notes WHERE coalesce(transcript,'') <> ''
)
SELECT count(*), round(avg(length(turn))) AS avg,
       percentile_disc(0.5)  WITHIN GROUP (ORDER BY length(turn)) AS median,
       percentile_disc(0.95) WITHIN GROUP (ORDER BY length(turn)) AS p95,
       max(length(turn)) AS max,
       count(*) FILTER (WHERE length(turn) < 40) AS tiny
FROM turns;
```

| turns | avg | median | p95 | max | under 40 chars |
|---|---|---|---|---|---|
| **4,009** | 331 | **90** | 1,230 | **30,326** | **1,272** |

The median turn is 90 characters. Nearly a third of all turns are under 40 —
*"Yeah, exactly."* — and embedding those produces vectors that match everything
and mean nothing. Meanwhile a single turn runs to **30,326 characters**, larger
than most whole notes in the corpus.

Transcript lengths say the same thing from the other side: median 7,146, p90
33,477, max 80,552, and **30 of 100 transcripts are under 1,000 characters** —
test recordings and abandoned calls.

### The strategy, and the reason for each number

**Pack turns into a target window; split the oversized ones; overlap by one turn.**

| decision | value | why |
|---|---|---|
| target chunk | ~1,500 chars (~470 tokens) | measured: yields ~951 chunks corpus-wide, big enough to carry a complete exchange, small enough that the vector is not a blurry average |
| hard maximum | 2,000 chars | above this, split on sentence boundaries |
| never span notes | — | a chunk mixing two conversations is retrievable and useless |
| **overlap: one turn** | — | see below — this is the corpus-specific decision |
| floor | skip transcripts < 500 chars | 30 of 100 are under 1,000; their summaries stay in context regardless |
| keep the `Me:` / `Them:` labels in the chunk text | — | attribution is all Granola gives us; the API carries no names |

**The overlap is the decision that matters here**, and it is specific to this
corpus. In an interview transcript the *question* and the *answer* are adjacent
turns by different speakers. Chunked without overlap, "what's the comp range?"
and the number can land either side of a boundary — and the chunk containing the
number will not match a query about compensation, because the word never appears
in it. One turn of carry-over is the minimum that keeps a question with its
answer.

**Chunk counts by target**, measured, so the target is a choice and not a guess:

| target chars | 1,000 | **1,500** | 2,000 | 3,000 | 4,000 |
|---|---|---|---|---|---|
| chunks | 1,396 | **951** | 733 | 510 | 397 |

### What gets embedded

**Transcripts and `jd_text`. Not summaries, not blurbs.**

`next_steps.md` §3 already ranks summaries as low-value to embed because they fit
in context verbatim — and the measurement backs it: all 101 summaries are 82,223
tokens, comfortably stuffable. So the retrieval arm is a **hybrid, and it should
be described as one**: *all summaries always in context, transcript chunks
retrieved*. That is the strongest honest form of RAG on this corpus, and stating
it now stops the comparison from quietly testing a weaker one.

### How we will know the chunking was wrong

Five checks, each falsifiable, and the second is the one that makes failures
attributable:

1. **Recall@k on category B** falls below the bar. The gate; says something is
   wrong, not what.
2. **Note-level versus span-level hit, recorded separately.** If the right *note*
   is retrieved but not the chunk containing the answer, **chunking** is wrong —
   the span is being cut badly. If no chunk from the right note comes back at
   all, **embedding or the query** is wrong. One number cannot distinguish
   these; two can, and it is the same lesson as Phase B's `dropped` versus
   `skipped` counts, which had to be separated for exactly this reason.
3. **Post-chunking length distribution.** If p95 chunk length sits at the cap,
   packing is fighting the content. If many chunks are single sub-40-char turns,
   the floor is not doing its job.
4. **Adjacent chunks in the same top-k, repeatedly.** The answer is spanning the
   boundary: the target is too small or the overlap too thin.
5. **The tripwire question.** For "who asked about Kafka", does the retrieved
   chunk contain the *question* turn or only the answer? If only the answer,
   overlap is too small — the failure the overlap exists to prevent, tested
   directly.

### Embedding provider
Voyage, following `job_copilot_legacy`, which used `voyage-3-lite` at **512
dimensions** with the `input_type` document/query distinction and exponential
backoff on rate limits. That module is worth reading before rewriting — it also
documents the constraint that decides the migration:

> *a query and a document must be embedded by the SAME model to be comparable,
> AND the model's output dimension must equal the column width.*

**Confirm the current model list and its dimension at build time** rather than
trusting a note from an earlier project — models change and the dimension is
fixed in DDL. Volume is ~470K tokens including overlap, which is cents at any
current embedding rate; confirm the rate before the run rather than assuming it.

`notes.embedded_at` / `chunks.embedding_version` make "what still needs
embedding?" a query rather than a guess — §4's processing-state column, and the
identical lesson to `extraction_version`: the gate cannot see our own pipeline
changing, so version the pipeline.

### No ANN index, and the reason is not just size

~951 chunks. An exact scan is sub-millisecond; HNSW or IVFFlat would be a
default-decision rather than an evidence-based one.

But the better reason is **exact search returns the true nearest neighbours by
definition**, so any recall failure during Commit 6 is attributable to chunking
or embedding and never to the index. Adding an approximate index while the
chunking strategy is still being tuned would put an approximation inside the
measuring instrument. Revisit past ~100K chunks, which at the current growth
rate is a long way off.

### Work
- `voyageai` dependency + key in `.env.example` (the example only)
- migration `0009`: `chunks` (id, note_id, opportunity_id, ordinal,
  content, `embedding vector(N)`, embedding_model, embedding_version,
  created_at) + `notes.embedded_at`
- `services/chunking.py` (pure, no I/O — testable on fixture transcripts),
  `services/embeddings.py` (the provider seam)
- `python -m app.embed_all` — idempotent, resumable, stamped per note **after**
  its chunks commit, exactly the shape `extract_all` established
- tests: chunking against fixtures — an oversized turn, a tiny-turn run, a
  boundary that must carry overlap; no network

---

## Commit 6 — retrieval, and the scored comparison

### The decision
`services/retrieval.py: retrieve(query, k, scope) -> list[Chunk]` — embed the
query, `ORDER BY embedding <=> :qvec LIMIT k`, with `scope` (Commit 3's two id
arrays) as a **metadata pre-filter** that narrows the candidate set before the
vector search. Same scope object the chat thread already stores, so a scoped
thread and a scoped retrieval cannot disagree about what they are looking at.
Then the second arm of the harness, and the numbers.

### Designed for Phase D, deliberately

Phase D re-implements this on LangChain (`next_steps.md` §6), and that
comparison is the entire point of Phase D. So three things are built now to be
reused rather than rewritten:

1. **The harness takes a retriever, not a hard-coded query.** One protocol —
   `retrieve(query, k, scope) -> list[Chunk]` — and the arm is a parameter. Phase D supplies a LangChain-backed implementation satisfying the
   same protocol and **the harness does not change**. `job_copilot_legacy`'s
   retrieval module already named this seam: *"a later LangChain variant would
   replace `retrieve()` behind the SAME signature — so the agent code above it
   never changes."*
2. **The question set and expected answers are one file across all phases.** D
   scores against the same 20 questions and the same pre-written answers, or the
   comparison is between two different exams.
3. **Results are keyed by `(run_id, question_id, arm)`** in one append-only
   JSONL. Phase D's comparison is then a join over runs, not a re-run of Phase C
   — which matters, because re-running Phase C's arm months later measures a
   different corpus.

The temptation this resists: wiring retrieval directly into the chat route and
calling the eval "run some questions and read the answers". That produces a
feeling about which is better and nothing Phase D can build on.

### Measured 2026-09-03 — both arms run, and retrieval LOSES on cost

20 questions, both arms, `k=5`. Correctness is still unscored (blind sheet
pending); everything below is computed or reported by the API.

| | context sent | cost | groundedness | first token | total |
|---|---|---|---|---|---|
| **stuff** | 1,069,908 chars avg | **$8.61** | 0.74 | 26.1s | 42.9s |
| **rag** | 162,345 chars avg | **$8.91** | 0.73 | **12.4s** | **26.5s** |

**RETRIEVAL SENT 85% LESS CONTEXT AND COST MORE.** That is the headline, it
is the opposite of the naive expectation, and the mechanism is exact:

| arm | cache written | cache read | questions that hit the cache |
|---|---|---|---|
| stuff | 629,742 | **6,265,380** | **14 of 20** |
| rag | 1,285,496 | **0** | **0 of 20** |

**Retrieval defeats prompt caching, and that is not a tuning problem.** The
stuffing arm sends a byte-identical corpus prefix to all fourteen corpus
questions, so it writes the cache once and reads it thirteen times at 0.1x.
The retrieval arm assembles a DIFFERENT prefix for every question — that is
what retrieval *is* — so no two requests share a prefix and every single one
is a cache write at 1.25x. Sending a fifth of the tokens at ten times the
unit price is a net loss.

§1 predicted the direction ("retrieval's real competitor is prompt caching,
not naive stuffing") and understated it. The prediction was that retrieval
would have to beat $0.25 per cached follow-up rather than $2.47. What
actually happens is worse than that: retrieval cannot *reach* the cached
regime at all, because per-question context and a shared cached prefix are
mutually exclusive by construction.

**What retrieval does win is latency, and it is not close** — 12.4s to first
token against 26.1s, and 26.5s total against 42.9s. For a feature a human
waits on, halving time-to-first-token is worth real money. That is the
trade this corpus actually offers: **latency, not cost.**

**Groundedness is a wash** (0.73 vs 0.74), which is itself informative: the
retrieval arm is not less faithful for having seen less.

**Where this leaves the case for retrieval on this corpus.** On cost, at this
size, it loses — and it loses for a structural reason that a bigger corpus
does not fix, only rebalances (the crossover is where the stuffed prefix stops
fitting or stops being reused). On latency it wins clearly. The honest summary
is that at ~500K tokens with a stable prefix and repeated questions, caching
is the stronger tool, and retrieval earns its place on responsiveness and on
the questions a cached prefix cannot answer — not on the token bill.

Correctness may still change this. It is the metric that decides whether a
fifth of the context costs anything in answer quality, and it is deliberately
the one a human scores blind.

### What gets reported, including the losses

Per category, per arm: recall@5/@10 (retrieval arm), groundedness, correctness,
cost, time-to-first-token, total time.

**And explicitly: the questions where retrieval loses.** Two are expected, and
naming them in advance is what stops them being explained away afterwards:

- **Category A.** The brief has the whole opportunity; retrieval has *k* chunks
  of it. Retrieval should not win here and if it does, the brief's assembly is
  wrong.
- **Category D.** Both arms should do badly. If retrieval loses these worse, the
  finding is *"this needs a tool call"* — the Phase E conclusion §3 and
  `TODO_features.md` both point at, arrived at by evidence rather than by
  assertion.

The number retrieval must actually beat is **$0.25 per cached follow-up**, not
$2.47. If it wins on cost against the uncached figure and loses against the
cached one, the honest write-up says so.

### Measured 2026-09-03 — retrieval recall, before any generation ran

**Recall needs no model call**, which makes it the one quality number available
before spending anything on the arms. 1,122 chunks over 71 notes; the 13
questions carrying an `expected_note_ids`:

| | |
|---|---|
| **recall@5** | **12 of 13 — 92%** |
| **recall@10** | **12 of 13 — 92%** |

Four things in that table are worth more than the headline.

**1. `recall@10` buys nothing over `recall@5`.** Identical, question for
question: nothing new arrives between rank 5 and rank 10. On this corpus `k=10`
is paying for context that never changes an answer, and `k=5` is the setting to
measure the arms at unless the generation numbers say otherwise.

**2. The Kafka tripwire passes retrieval outright.** B-01 returned all three
notes (25, 43, 103). Whether the *answer* also avoids inventing an asker — the
harder half of that question — is a generation result, not a retrieval one.

**3. B-03 and C-03 retrieve identically**, both returning the full contract-to-
hire set. They were written to share an expected set for exactly this reason: if
the synthesis question's ANSWER is worse than the narrow one's, the failure is
attributable to synthesis rather than to retrieval, with no further
instrumentation.

**4. The single miss is the interesting one, and no chunking change fixes it.**
B-05 — *"which role would require me to learn a language I do not already
use?"* — returned nothing from the expected note, while reporting a confident
0.480 top similarity. The source says the role uses Go and that it must be
learned from day one; the question never says "Go". Answering it requires
knowing which languages the candidate already uses, which lives in the PROFILE,
not in the query. Dense retrieval over the corpus cannot bridge that on its own:
it is a query-formulation problem, not a chunking or embedding one. That is a
real limit of this architecture and the strongest Phase D/E question the
evaluation has produced so far.

**One honest caveat on the metric itself.** Recall is note-level and binary, so
a question can score HIT while missing most of its sources — A-04 (compensation
over time) retrieved 3 of its 5 notes, and a supersession answer built on 3 of 5
can be confidently wrong while the metric reports success. Read recall as a
floor, not a verdict; that is what groundedness and correctness are for.

### Work
- `services/retrieval.py`; the retriever protocol and `ChatScope` in `models.py`
- the RAG arm in chat (a mode flag, so both arms are reachable from the UI and
  a question can be asked both ways by hand)
- `python -m evals.run --arm rag`; the comparison written into this file as a
  measured section, losses included
- tests: retrieval against a seeded fixture index; the scope pre-filter narrows
  the candidate set; recall computed correctly on a known answer

---

## Not in this phase

- **Supersession and the blurb merge.** Both need the per-opportunity assembly
  Commit 1 builds, and the blurb merge additionally needs **entity resolution** —
  the 2026-09-02 rehearsal produced three blurb proposals describing *two
  different organisations* (a staffing firm and its end client), and merging
  those yields a fluent, confident, wrong blurb written onto a shared employer
  record. Phase C unblocks both by shipping the assembly; neither is a Phase C
  commit, because the sequence is items 4, 5, 6.
- **The stale-opportunity nudge.** It is category D — SQL, not retrieval — and
  the broader "sweep for stale state and propose what to do" idea is sequenced
  after Phase D on purpose: it is the first thing here that genuinely wants an
  agent loop.
- **Source authority as a precedence rule.** Still deferred, still for the
  reason recorded: every extracted value comes from one source kind, and a
  ranking with one rank in it is a config file pretending to be a decision.
  Unchanged by this phase — the brief *reads* `jd_text`, it does not extract
  from it.
- **An LLM judge.** Phase C produces the human labels that would validate one.
- **LangChain.** Phase D. That is the whole design.

---

## Already decided — do not re-litigate

- **Items 4, 5, 6, in that order, all three** (2026-09-02). Item 5 is not an
  optimisation to skip: it is what fires §3's triggers, and its cached baseline
  is what item 6 is scored against.
- **The stuffing baseline before retrieval** — you cannot claim retrieval helped
  without a control (`next_steps.md` §6).
- **Raw before the framework** — Phase C owns its chunking, embedding and
  retrieval; Phase D rebuilds it one level up.
- **No queue** (§4). The embedding backfill is a one-shot resumable command,
  same shape and same reasoning as `extract_all`.
- **Quality is defined in §4, before anything is measured.** A metric chosen
  after seeing results is a description of those results.
- **Retrieval is scored against the *cached* baseline** (§1). The uncached
  comparison flatters it by 10× and nobody would ship the uncached version.
- **Category D questions stay in the set, labelled.**
- **This phase is built sequentially, in one session** (§0).

---

## Open decisions carried forward

- **Where a generated brief would live if persisted** — still open, now with
  triggers (Commit 2): offline access, or comparing briefs over time. Needs an
  input fingerprint if it happens.
- **`ai_summary` ownership** (`next_steps.md` §7) — untouched. The brief does not
  write it, which is why this phase does not have to settle it.
- **A dev/prod split** (§8). Two commits here write in volume (chat messages,
  chunks) and both need a manual `dbsafety.dump()` first. That is the fourth
  time a commit has needed the data-growth backup trigger §4 asks for; the next
  one should probably build it instead of remembering it.
- **HNSW/IVFFlat index** — deferred with a trigger (~100K chunks), and with the
  measurement-integrity reason recorded in Commit 5.
- **Note stage** (§7) — still unbuilt. The brief orders notes by `occurred_at`
  within an opportunity, which is the free approximation §7 already identified
  and is enough for a chronological brief.

---

## Verification (every commit)

```bash
cd backend && uv run pytest -q && uv run ruff check && uv run ruff format --check app tests
cd ../frontend && npm run build
```

Tests must never hit the Anthropic or Voyage APIs. Streaming is exercised
against a mocked transport; retrieval against a seeded fixture index; the eval
harness against the fictional question set. The rule is unchanged and the reason
is unchanged: a suite that needs a network and two paid API keys is a suite that
gets skipped.

Manual backup before Commits 3, 5 and 6:

```bash
cd backend && uv run python -c "from app import dbsafety; print(dbsafety.dump('postgresql://dev:devpass@localhost:5435/job_copilot', label='manual'))"
```

Before the first paid run of any commit, re-run the §0 measurements — the corpus
moved 20 notes between Phase B's planning and its execution, and those tables
are the argument.

---

## Suggested prompt for the new session

**Phase C shipped as `v0.5.0`.** The next session **PLANS Phase D** — it writes
`requirements/phase_d_plan.md` and does not build. Same shape as this file:
decisions with their rejected alternatives, and figures that were measured
rather than assumed.

```
Plan Phase D for job_copilot and write requirements/phase_d_plan.md. Do
not build anything this session — the deliverable is the plan.

WHERE THINGS STAND
Phase C shipped and is tagged v0.5.0: a streamed per-opportunity brief,
scoped corpus chat with a cached prefix, an eval harness, chunking,
embeddings, and raw pgvector retrieval — all measured against a fixed
20-question set written before any arm ran.

THE RESULT PHASE D EXISTS TO INTERROGATE, and it is not the expected one:

              context sent      cost   ground   1st token   total
  stuff    1,069,908 chars     $8.61     0.74       26.1s   42.9s
  rag        162,345 chars     $8.91     0.73       12.4s   26.5s

  arm      cache written   cache read   questions hitting cache
  stuff          629,742    6,265,380                 14 of 20
  rag          1,285,496            0                  0 of 20

Retrieval sent 85% less context and COST MORE. A per-question context is
a per-question prefix, so every retrieval request is a cache write at
1.25x where stuffing writes once and reads thirteen times at 0.1x.
Retrieval defeats prompt caching BY CONSTRUCTION. What it wins is
latency: half the time to first token.

Recall was 92% @5, and @10 was identical — k=5 is settled. The single
miss needs the PROFILE to formulate the query, which no chunking change
fixes.

READ FIRST
- requirements/ROADMAP.md — status and the document map. Start here.
- requirements/phase_c_plan.md — especially §1 (caching is retrieval's
  real competitor), Commit 5 (the chunking the corpus overruled) and
  Commit 6's measured sections. The useful part is not the retrieval
  detail, it is how a phase plan is written here.
- requirements/next_steps.md §6 — build the mechanism before the
  abstraction. This phase is that rule's whole point.
- backend/app/services/retrieval.py — the Retriever protocol is the seam
  Phase D drops into. Read it before proposing anything wider.
- backend/evals/ — run.py, score.py, questions.py. The harness takes a
  Retriever and keys results by (run_id, question_id, arm) SPECIFICALLY
  so D is a join over runs rather than a re-run.

DECIDED, DO NOT RE-LITIGATE
- LangChain, not LlamaIndex. Not because it is better at retrieval —
  LlamaIndex probably is — but because Phase E is agents, and a framework
  carried forward gives a second data point on the same abstraction
  rather than a one-off. Record the trade; do not re-open it.
- NARROW FIRST. Swap only retrieve() behind the existing Retriever
  protocol. Our chunking, our prompt assembly, our question set, our
  harness — all unchanged. Widen only if the narrow answer turns out to
  be "it bought nothing", and make that a later commit with its own
  measurement rather than a bigger first one.
- Same question set and the same expected answers. A comparison across
  two different exams is not a comparison.
- Do not re-run Phase C's arms. Their rows are on disk; D adds a third
  arm and joins.

DECIDE THESE EXPLICITLY IN THE PLAN
- THE CACHING QUESTION, which is the most interesting thing D can ask.
  Does LangChain's retriever abstraction let a caller keep a stable
  cached prefix, or does it assume per-question context the way ours
  does? Phase C's headline finding is structural, so if the framework
  cannot express a cached prefix either, that is a real limitation of
  the abstraction and worth naming. If it CAN, that is the strongest
  thing the framework buys and Phase C did not know to look for it.
- What LangChain actually replaces, concretely. retrieval.py is ~12 lines
  of SQL plus a scope pre-filter. Name what PGVector.as_retriever()
  takes over and what it does not — the chunking strategy is still ours,
  and the corpus already proved the obvious version of it wrong.
- Whether the scope PRE-filter survives the abstraction. Ours narrows in
  the WHERE clause before ordering; a framework that post-filters returns
  fewer than k for a narrow scope. If it cannot pre-filter, say so — that
  is a correctness difference, not a style one.
- Dependency cost, measured not guessed. Count what `uv add langchain
  langchain-postgres` actually pulls in, against the current backend
  dependency list. "Frameworks are heavy" is an assertion; a number is
  not.
- What "the framework got in the way" would look like BEFORE running it,
  so the write-up is not just a list of things that happened to annoy us.

CONSTRAINTS
- Do not build. If a decision needs a fact, MEASURE it and record the
  command, the way phase_c_plan.md §0 does.
- No real company or human names in the plan or in commit messages — the
  repo is shared. The real question set lives in the gitignored
  evals/questions.local.json and stays there.
- Docs here are engineering decision records for maintainers. Anything
  written for another audience goes in the sibling job_copilot_learning
  folder — which now has a per-phase walkthrough
  (WHAT_I_LEARNED_phase_c.md); Phase D should get one too.
- Update requirements/ROADMAP.md in the same commit that changes a
  status. It holds status only — no reasoning.
- Commit locally after each step with an approved message; never push.

STILL OPEN FROM PHASE C, and it affects D's write-up
Blind correctness scoring has not been done. The sheet is generated at
job_copilot_learning/phase_c_scoring_sheet.md — 40 answers, arms hidden.
Until it is scored, Phase C has cost, latency and groundedness but no
quality dimension, so "retrieval wins on latency" is not yet safe to
state as a recommendation. D can proceed regardless; the comparison write
-up cannot close without it.

I am a senior backend engineer, new to Applied AI; explain frontend
choices a bit more than backend ones.
```
