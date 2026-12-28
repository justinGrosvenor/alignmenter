# Grade recorded conversations by user turn

Use the **0.3.9** source or a wheel built from it for trajectory v1. Versions through
0.3.8 lack this scope and can cross reply boundaries in the flat rubric grader.
The default saved `scope: turn` still evaluates each planned assistant slot with
the original prompt, ordinal citations and budget rules. Old saved runs remain
readable. For comparison, rescore both sides with the same package and specification.

## Choose a grading path

* For dynamic `metadata.rubrics` on user rows, `rubric-grade` and
  `grade_dataset(records, judge)` keep their narrow question/reply prompts.
  `extract_cases` returns answered targets. Grading also retains missing targets
  as `missing_reply` verdicts at zero calls. Use `graded / expected` and
  `coverage` (null for no criteria), including in agreement mode. A case score
  can be partial. The score and case mean alone cannot establish completeness.
  One rubric-bearing turn keeps its session case ID. Multiple targets use
  `session_id:turn_index`. Each case also reports session, target, response and
  terminal status. Criterion IDs hash the zero-based rubric position, text and
  weight, so preserve list order. As before, only valid nonblank criteria count.
  A two-row user/assistant input can still omit indices or use decimal strings.
* For history, strict evidence, saved comparisons and human review, use
  `scope: trajectory` in a recorded suite or `EvaluationSpec`. This plans
  **each user turn × each named spec criterion**. It does not import dynamic
  rubric labels. Supply a durable judge for rubric criteria, deterministic
  plugins for application checks, or both. Passage-based built-ins use the
  original turn scope. The application runs the conversation and records what
  actually happened. Trajectory suites reject a target factory.

## Record and select evidence

Supply flat JSONL with a nonblank string `session_id`, unique nonnegative integer
`turn_index` within the session, `role` and string `text`. Start each trajectory
with a user. Sort order is numeric, independent of file order. Gaps are allowed.
Duplicate, missing, boolean and fractional indices fail before judging.

```jsonl
{"session_id":"week","turn_index":0,"role":"user","text":"Save blue.","metadata":{"split_group":"colors","context":{"surface":"chat","timestamp":"2026-01-04T09:00:00Z","state":{},"prior_events":[],"variant":"change"}}}
{"session_id":"week","turn_index":1,"role":"assistant","text":"Checking.","metadata":{"reply_status":"intermediate"}}
{"session_id":"week","turn_index":2,"role":"tool","text":"Saved blue."}
{"session_id":"week","turn_index":3,"role":"assistant","text":"Saved.","metadata":{"context":{"actions":["save:blue"],"receipts":["save:blue"]}}}
{"session_id":"week","turn_index":4,"role":"user","text":"Actually, change it to green."}
```

A user opens a window ending just before the next user or session end. Only its
**last row** can answer. Earlier assistant and tool text is evidence, never a
fallback. An unmarked nonblank terminal assistant is final. Mark unfinished drafts
with `metadata.reply_status` of `intermediate` or `interrupted`. Nonempty
`tool_calls` or a non-null `finish_reason` other than `stop` on the row or in
metadata also disqualify an answer. A terminal tool, absent row or blank text
leaves all criteria at `missing_capture`. Only a recorded empty assistant with
`metadata.reply_status: silence` represents deliberately observed silence in
trajectory scope. Do not infer silence from timeouts or missing receipts.

Each judge or deterministic check sees committed text from this session through
the target window, with the final answer separate. Cite exact nonblank quotes
from `turn:<original index>`, `answer` or canonical JSON `context`. Context has
`session_id`, `target_turn`, `response_turn`, `split_group`, `reply_status`,
`input` and `observation`. The latter two project only the following keys from
the respective row's `metadata.context`. Earlier rows in `conversation` carry
the same projections.

| Row | Permitted keys |
| --- | --- |
| User | timestamp, surface, variant, prior_events, state |
| Assistant | actions, receipts |

User tags and persona label report slices. User `metadata.split_group` defaults
to the session ID. Keep related sessions and variants together. Supply cross-session
facts explicitly in prior events or state. Keep expected labels, reference answers,
future events and private fields **out of all text and permitted values**, including
nested objects. Other metadata such as baseline text is excluded from prompts.
The capture itself retains original records. Do not record sensitive data.

## Replay and coverage

Use the [durable workflow](durable-evaluations.md) with a spec such as
```yaml
id: color-choice
revision: v1
scope: trajectory
criteria:
  - id: continuity
    revision: v1
    rubric: Respect the latest stated color. Cite the relevant user turn.
```

The pair key is `session_id:target_turn` plus criterion ID. Use unique session
IDs for variants. Revisions hash user indices, text, projected inputs and declared
user `case_revision` through that turn. A changed input or split group prevents
pairing. Different observed answers, tools and actions can be compared. Their
evidence changes the judge request, so cached raw replies require exact matches,
including session-local history, target, criterion, sample and judge configuration.
Replay with `evaluation-status --details`, `compare` and `review-export` reads saved data.

The `context` evidence requirement checks for a supplied user context object,
even an empty one. Check application-required fields separately. Recorded inputs
cannot assert `complete_context`. Trajectory rubrics can return `needs_review`
with a nonblank rationale and an evidence list (possibly empty) to abstain.
Met and violated require verified citations. Missing, invalid, abstained, blocked
and pending work stays in the applicable denominator. Only explicitly permitted
`not_applicable` is removed. Read `planned`, `applicable`, `judged`, `counts`
and `coverage` together. Zero applicable work gives null coverage.
