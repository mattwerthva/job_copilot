# Phase B — model choice and cost analysis

**Purpose:** the full working behind the model recommendation in
[`005_phase_b_plan.md`](./005_phase_b_plan.md) §"Model choice, and the cost of the whole
thing". That section states the conclusion; this one shows the arithmetic, names
every assumption, and marks which ones are measured and which are guesses.

**Written 2026-08-25.** Pricing and per-model API behaviour were checked against
current Anthropic model facts on that date. Both move — re-check before treating
any figure here as current.

**This document is for review.** §7 lists what to attack.

> **MEASURED 2026-08-26 — §7 items 1, 2 and 4 are settled.** Commit 1 shipped,
> so the guesses became measurable. The estimates below are left in place
> deliberately; what they got wrong is more useful than a clean rewrite. See
> §8. The headline conclusion survives: measured **$3.48 / $1.74 batched**
> against an estimated $3.25 / $1.63, inside 7%.

---

## 1. The workload

Phase B makes **one extraction call per note**, over the corpus measured in
`005_phase_b_plan.md` §0.

| quantity | value | source |
|---|---|---|
| notes to process | 81 | measured |
| summaries | ~44K tokens | measured (176K chars) |
| transcripts | ~273K tokens | measured (1.09M chars) |
| corpus total | ~317K tokens | measured |
| largest single note | ~21K tokens | measured |
| average note | ~3.9K tokens | measured |
| prompt + schema, per call | ~1K tokens | **estimated** |
| output, per full pass | ~50K tokens | **estimated** |

Character counts were converted at roughly 4 chars/token. `count_tokens` gives
the real figure per note and should replace the estimates before anyone relies
on them — see §7.

### Input is per-call, not per-corpus

317K is the corpus text. Each of the 81 calls also carries the extraction
instructions and the output schema. At ~1K tokens apiece that is ~80K on top:

```
317K corpus + (81 calls × ~1K prompt/schema) ≈ 400K input tokens
```

Per-call overhead is invisible in a corpus measurement and is a fifth of the
input bill. The original estimate in `005_phase_b_plan.md` omitted it.

### Output depends on a setting, not just the task

The ~50K output figure is extraction output only — six fields plus an evidence
quote each, across 81 notes. It holds **only if thinking is constrained**. See
§3, which is the more consequential of the two corrections.

---

## 2. Pricing

First-party Anthropic API, standard tier, per million tokens.

| model | input | output | context |
|---|---|---|---|
| Claude Fable 5 | $10.00 | $50.00 | 1M |
| Claude Opus 5 | $5.00 | $25.00 | 1M |
| Claude Sonnet 5 | $3.00 | $15.00 | 1M |
| Claude Haiku 4.5 | $1.00 | $5.00 | **200K** |

Sonnet 5 is on introductory pricing ($2/$10) through 2026-08-31. That is six
days from this writing, so it is noted and then ignored — nothing here should be
decided on a rate that expires inside the week.

The Batch API is 50% off on all of them.

---

## 3. Thinking is on by default on Opus 5, and thinking bills as output

This is the correction that matters. On `claude-opus-5`, omitting the `thinking`
parameter does **not** mean "no thinking" — the request runs adaptive thinking.
That is a change from Opus 4.8, where omitting it meant off, so it is a live trap
for anyone carrying the older habit forward.

Thinking tokens bill at the output rate. At the default `high` effort an
unconstrained extraction pass can produce several times the 50K of output
estimated above. Taking ×3 as a working figure, output on Opus 5 goes from $1.25
to $3.75 — the difference between a $3.25 pass and a $5.75 one.

**The ×3 is an estimate, not a measurement.** It is the single softest number in
this document. See §7.

### The fix, and the fix not to use

```python
thinking={"type": "adaptive"},
output_config={"effort": "low"},    # low | medium | high | xhigh | max
```

Reading a transcript and quoting a salary back is not a reasoning-heavy task.
`low` or `medium` recovers the whole difference, and effort is a bigger cost
lever than the model choice at this size.

Do **not** use `thinking={"type": "disabled"}` instead. Opus 5 accepts it below
`xhigh` effort, so it will not error — but disabled thinking on this model can
leak `<thinking>` tags into the visible response. Low effort with thinking on is
the same saving without the failure mode.

---

## 4. Cost per full corpus pass

400K input / 50K output, all 81 notes.

| model | standard | batched | default thinking, unbatched |
|---|---|---|---|
| Fable 5 | $6.50 | $3.25 | ~$10+ (cannot be disabled) |
| **Opus 5** | **$3.25** | **$1.63** | ~$5.75 |
| Sonnet 5 | $1.95 | $0.98 | ~$3.45 |
| Haiku 4.5 | $0.65 | $0.33 | n/a |

Worked, for Opus 5 standard:

```
input   400K × $5  / 1M = $2.00
output   50K × $25 / 1M = $1.25
                          $3.25
```

Fable 5 is listed for completeness and ruled out: thinking cannot be disabled on
it at all, and no part of this task justifies the tier.

**Use the Batch API for full-corpus passes.** 81 notes with nobody waiting is the
definition of a batch workload. It is 50% off at no quality cost, and it saves
more than dropping two model tiers would.

---

## 5. Recommendation: keep `claude-opus-5`

The conclusion in `005_phase_b_plan.md` stands. The reasoning behind it changes.

### The lifetime figure, not the per-pass figure

The prompt will be re-run over the whole corpus perhaps 10–20 times while it is
tuned. That is the number that matters:

| model | per pass (batched) | ×20 passes |
|---|---|---|
| Opus 5 | $1.63 | ~$33 |
| Sonnet 5 | $0.98 | ~$20 |
| Haiku 4.5 | $0.33 | ~$7 |

A $26 spread across the entire life of the feature is not a decision. Design
effort spent optimising it is worth more than the saving.

### What is actually scarce

Review attention. Every wrong proposal costs a rejection, and a reviewer who
stops reading is the precise failure mode `005_phase_b_plan.md` §Commit 2 is built
to avoid — it is why proposals are per-field rather than per-note, and why a
rejected value is never re-proposed.

A cheaper model does not save money in any sense that matters at this size. It
spends a scarcer budget.

### The evidence check does not fully de-risk a cheaper model

Commit 1 drops any field whose evidence quote does not appear in the source.
That mechanically catches **invented values** — the failure a weaker model is
most prone to, and a real reason cheap models are safer here than they would
otherwise be.

It does not catch **recall**. A field the model simply did not notice produces
no proposal, no rejection, and no signal: the column stays empty and nothing
indicates it should not have. Precision is verified by construction; recall is
not verified by anything. That asymmetry is why a cheaper tier needs a
measurement rather than an argument.

---

## 6. How to settle it on evidence

The mechanism already exists. `field_proposals` stamps `model` and
`prompt_version` on every row (`005_phase_b_plan.md` §Commit 2), so the comparison
is a query, not an experiment to design:

1. Run a sample of notes — 10–15 is enough to see a gap — through Opus 5,
   Sonnet 5, and Haiku 4.5 at the same `prompt_version`.
2. Review the proposals as normal.
3. Group accept rate by `model`.

Cost of the whole exercise: well under a dollar. Include Sonnet 5 rather than
treating this as a two-way choice between the extremes — it is the untested
middle and the most likely answer if Opus turns out to be overkill.

**Count the empty fields too, not just the accepted ones.** Per §5, accept rate
alone measures precision and is blind to the failure that matters for a cheap
model. A model that proposes four correct fields where another proposed six is
not winning at 100% accept rate.

### The Haiku arm needs effort unset, or it 400s

`output_config.effort` is **rejected by `claude-haiku-4-5`** — the parameter
arrived with Opus 4.5 and is not supported on that tier (Sonnet 5 is fine, so
only the Haiku arm is affected). Sending the same request shape to all three
models fails on one of them, with an error that does not obviously point at
effort as the cause.

`EXTRACTION_EFFORT` is therefore a setting whose empty value omits the
parameter entirely rather than sending an empty `output_config`. Run the Haiku
arm with it unset. That does mean the comparison is not perfectly controlled —
Haiku runs at its own default while the others run at a chosen effort — which
is a further reason to read the result as "is a cheap tier obviously worse",
not as a precise ranking.

### One constraint before standardising on Haiku

Haiku 4.5 has a 200K context window; Opus 5 and Sonnet 5 have 1M. Irrelevant
per note — the largest is ~21K — but the corpus as a whole is ~400K, so any
later feature that wants all of it in a single context rules Haiku out. Phase B
does not, being strictly per-note.

---

## 7. What to challenge in this document

Ordered by how much rests on them.

1. **The ×3 thinking multiplier (§3)** is a guess. It drives the entire "the old
   estimate was 2× low" claim. One real Opus 5 call at default effort, with
   `usage.output_tokens` recorded, replaces it with a fact. Worth doing first.
2. **The ~1K per-call prompt/schema overhead (§1)** is a guess made before the
   prompt exists. It will be wrong in a knowable direction once Commit 1 is
   written; `count_tokens` on the assembled request settles it.
3. **The 10–20 tuning passes (§5)** is the load-bearing assumption behind the
   lifetime figure. If the real number is 100, the spread is ~$130 and the
   argument weakens — though probably still does not flip.
4. **4 chars/token** was used to convert the measured character counts. Close
   enough for a comparison between models, since it biases every row equally,
   but not a substitute for `count_tokens` on absolute figures.
5. **"Extraction is not reasoning-heavy" (§3)** justifies `effort: "low"`. It is
   a claim about the task, and the accept-rate comparison in §6 tests it as a
   side effect — run one arm at `low` and one at `medium` on the same model if
   there is any doubt.
6. **Pricing and default-thinking behaviour (§2, §3)** were current on
   2026-08-25 and will not stay current. Re-check both before reusing this.

---

## 8. What the measurement said (2026-08-26)

Commit 1 shipped, so §7's guesses became measurable. Method: `count_tokens` on
the real assembled request, plus five real notes spanning the corpus size range
(1.3K to 85K characters) run live at `claude-opus-5` / `effort: medium`, with
`usage` recorded. Sample size is five — read these as calibration, not as
precision.

| §7 item | estimated | **measured** | |
|---|---|---|---|
| 2. prompt + schema per call | ~1,000 tok | **1,589 tok** | +59% |
| 4. chars per token | 4.00 | **3.20** | +25% more tokens |
| 1. output per note | ~617 tok | **401 tok** | −35% |

**Item 2 — the schema is the expensive half, and it hides.** The system prompt
is 514 tokens; the derived JSON Schema is **1,077**. Schemas tokenise badly
(they are mostly braces, quotes and colons), and `count_tokens` does not count
`output_config.format` at all — the only way to see it is to diff a real call's
`usage.input_tokens` against what `count_tokens` reported. Anything that grows
the schema is paid 83 times over.

**Item 1 — the ×3 thinking multiplier did not happen.** This was flagged as the
softest number in the document, and it was wrong in the *safe* direction:
output came in **below** the no-thinking estimate, not triple it. Thinking at
`medium` effort costs on the order of 50–100 tokens here. Setting effort
explicitly (§3) is doing exactly the job it was added for — the trap is real,
and closing it costs nothing.

**Corrected full-corpus projection** (83 notes, 1.27M chars of summary +
transcript):

```
input   ~530K tok   = 397K corpus text + 132K fixed overhead (1,589 × 83)
output   ~33K tok
```

| model | standard | batched |
|---|---|---|
| **Opus 5** | **$3.48** | **$1.74** |
| Sonnet 5 | $2.09 | $1.04 |
| Haiku 4.5 | $0.70 | $0.35 |

**Two errors that cancelled.** Overhead was 59% low and output was 35% high;
the net is a 7% error in the headline. Worth noticing that the estimate came
out right for the wrong reasons — the same arithmetic on a corpus with longer
notes and a smaller schema would have drifted much further. §5's conclusion is
unaffected: the lifetime spread is still tens of dollars, and still not a
decision.

**Item 3 (the 10–20 tuning passes) remains open**, and is now the only
load-bearing guess left in the lifetime figure.
