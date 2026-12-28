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
  `session_id:turn_index`, appending colons if needed to avoid literal session
  IDs. Each case also reports session, target, response and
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
to the session ID when absent or null. Keep related sessions and variants together. Supply cross-session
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

## Offline garden journal v1

From a core install, choose a new output directory. The packaged example uses
a local application, deterministic checks and a fake judge. It runs no model,
requires no credentials and sets no release thresholds.

```sh
python -m alignmenter.examples.trajectory --out garden
```

The module prints paths and exits successfully after writing both runs. Both
saved decisions deliberately **fail**. The baseline repeats a superseded height.
The candidate corrects it, but claims a new entry without a matching receipt and
subscribes a listener without permission. Its eight graded reply judgments all
pass. The separate action criterion still fails. The example is a draft fixture
for testing the integration, with no judge qualification claim.

| Where to look | What to verify |
| --- | --- |
| `baseline/sessions.jsonl`, `candidate/sessions.jsonl` | Log 8 cm, replace it with 6 cm, pause reminders and record silent handling of a timer event. The timer uses a synthetic user input to open the window. A later web question gets the confirmed height without restarting reminders. |
| `changes.jsonl` | Chronological status changes on matched turns. The first is the correction at `log:2`. The first regression is the unconfirmed new measurement at `return:2`. |
| `comparison.json` | Follow case and criterion into `details` for paired sources, verdicts and assessments. Inspect `tags` by scenario or surface. `removed` has both criteria for the omitted baseline session. |
| `runs.json` and each run's `review/evaluation.json` | The candidate grades 18 of 24 planned criteria. A missed reply, unavailable state, malformed verdict and abstention explain the six gaps. Five fresh fake calls and six reused replies cover eleven observed target windows. Imported cache size counts the entire source cohort. |
| Each side's `tasks.jsonl` | Review or annotate individual criteria against frozen evidence. Review labels stay outside the target conversation. |

Overall `pair_coverage` is 18/26. `expected_pairs` counts the union of case and
criterion keys, including changed revisions and one-sided cases. Only matched
pairs explicitly inapplicable on both sides are excluded. `graded_pairs` counts
matched met/violated results on both sides. Empty denominators produce null.
A missing pair precludes a passing comparison even with perfect matched scores.

To repeat the recorded suite or compare saved runs from the CLI, use the paths
printed by the module. Both commands below exit 2 for these intentional failures.
Keep the original directories in place for the baseline and cache references.

```sh
alignmenter run-suite garden/candidate/suite.yaml --out repeat
alignmenter compare <baseline-run-dir> <candidate-run-dir> --out saved-review
```

For Python integration, replace the application's `sessions` generator and the
two factories in `alignmenter.examples.trajectory`. The application passes only
the current text and visible snapshot into `respond`. It records actions separately
from receipts, applies confirmed updates, and supplies only permitted state when
starting another session. Its user rows carry variant, group and reporting tags.
The authorization map lives in deterministic criterion config. The rubric judge
gets only its own criterion and projected evidence. Give each fact a single owner
and revise the evaluator and judge contracts when their logic changes.

```python
from pathlib import Path
from alignmenter.sdk import compare_saved, evaluation_summary, export_review, run_suite

baseline = run_suite(Path("garden/baseline/suite.yaml"), out_dir=Path("more"))
candidate = run_suite(Path("garden/candidate/suite.yaml"), out_dir=Path("more"))
report = evaluation_summary(candidate["run_dir"], details=True)
comparison = compare_saved(baseline["run_dir"], candidate["run_dir"])
export_review(candidate["run_dir"], Path("more/tasks.jsonl"))
```
