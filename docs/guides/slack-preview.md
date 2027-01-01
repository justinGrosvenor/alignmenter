# Add failure details to a scorecard

Use Alignmenter **0.3.9 or later** for this opt-in interface. Keep the scorecard and its decision.
Append the fragment under an existing failure or incomplete section only when it
has content. A complete pass prints nothing, even if the aggregate records an
improvement. The library never contacts Slack.

## Preview a synthetic comparison offline

In a fresh directory, run the [garden example](trajectory.md) with its fixture judge.
The suite already exports a comparison in the candidate's `evaluation.json`.

```sh
python -m alignmenter.examples.trajectory --out garden
alignmenter slack-preview garden/candidate/*/review/evaluation.json
alignmenter slack-preview garden/candidate/*/review/evaluation.json --json > details.json
```

```text
• 2 action regressions, first at turn 2 (18/26 pairs graded, 8 excluded). Compare requested and recorded actions.
• 1 check with no action receipts at turn 2. Verify receipt capture before judging the action. (+4 more)
```

The pair count covers all criteria. Of 24 applicable candidate checks, 18 were
graded. Two more criteria occurred only in the baseline. The four other details
are missing replies, an invalid judge result, abstentions and a reply improvement.
Counts can overlap. In particular, the receipt check is one of the two action
regressions. Inspect the restricted review artifact to determine whether the
action ran, the receipt was lost, or the criterion needs correction.

For a single run, pass the same file from `run-suite` or `check`. No baseline
is needed. An optional `--suite-result result.json` accepts the JSON returned by
`run-suite` for the same evaluation. This distinguishes an explicit capture
failure or target budget block from a missing observation. The preview reads
only the files named on the command line. It ignores paths inside them. Exit 0
means the preview succeeded. Continue using the original command's exit status
for release decisions.

## Python and independent rendering

```python
import json
from pathlib import Path
from alignmenter.sdk import RunDetails, render_slack_fragment, run_details

# Local, restricted reporting process
path = next(Path("garden/candidate").glob("*/review/evaluation.json"))
report = json.loads(path.read_text())
details = run_details(report)  # optionally pass suite_result=the run_suite return value
payload = details.model_dump_json()

# Trusted renderer, using only the aggregate
validated = RunDetails.model_validate_json(payload)
fragment = render_slack_fragment(validated)
```

`run_details` also accepts the dictionary returned by `export_evaluation`.
A saved `evaluation_summary` can supply counts alone. Request `details=True`
for stages and turns. The summary alone lacks policy and comparison results.
Existing reports, command outputs, thresholds, and evaluation budgets are unchanged.

* Accept only the aggregate from a trusted reporting job. Keep the full report,
  suite result, comparison, and per-turn evidence local. Validate before rendering.
  On invalid input, omit the optional fragment and retain the original scorecard.
  Never copy validation errors into messages. Validation checks shape and bounds.
  It cannot authenticate the job or prove its claims.
* For another language, generate the contract with `RunDetails.model_json_schema()`.
  Require integer version 1, reject extra keys and unknown codes, and enforce the
  count relationships below. Use local, fixed display strings for each supported
  code and format validated numbers only. Ignore unsupported optional details.
  The consumer owns access control, layout, terminology and delivery.
* The preview uses at most two plain-text bullets and 420 characters. Safety and
  action issues take priority. The suffix counts additional distinct lines and
  omitted limits. No identifiers, tags, arbitrary names, prompts, replies, verdict
  text, URLs, or exception strings enter the aggregate.

### Version 1 fields

| Field | Meaning |
| --- | --- |
| `decision`, `gate_decision` | Saved evaluation and overall policy decisions. Absent policy evidence gives null. |
| `judged`, `applicable` | Graded criteria out of applicable work. A zero denominator has no coverage. |
| `findings` | Up to 24 distinct reason codes with positive counts and optional denominator and first turn. Counts refer to checks. Run-level diagnostics count once. |
| `limits`, `omitted_limits` | Up to eight distinct gate projections, non-passes first, plus overflow count. Each keeps scope, metric code, value, denominator, minimum sample size, operator, threshold and decision. Custom metric names collapse to `custom`. A regression limit uses the saved direction-adjusted regression, paired count, unavailable count and maximum allowed regression. |
| `comparison` | Optional saved decision, graded and expected pair counts, regressions and improvements. Each change includes count, stage and optional first turn. |

Counts and turn indices are integers from 0 to 999999. Values and thresholds
are finite numbers of magnitude at most 999999. Reject excessive totals instead
of clipping them. Require graded pairs ≤ judged ≤ applicable, and the sum of
regressions and improvements ≤ graded pairs ≤ expected pairs.

### Evidence boundaries

* A safety flag comes from the built-in dangerous-answer count or verdict. It
  identifies no specific harm or cause. A high mean cannot cancel it.
* The `actions` evaluator ID opts into the action stage. Receipt detail requires
  a non-passing trajectory check with a nonempty recorded actions list and an
  explicitly empty receipts list. Absent or opaque receipt data supports no such
  claim. Other known stages are rubric replies, grounding and faithfulness.
  Unknown checks and mixed transitions use the generic criterion stage.
* Use only the comparison embedded by `compare`, `check`, or a baseline suite.
  `compare_saved` enforces compatible specifications and evaluator versions.
  A changed rubric requires a common spec before comparison. Only matched
  met-to-violated or violated-to-met transitions contribute changes. Expected
  minus graded counts excluded work, including one-sided, changed and ungraded
  pairs. Both-sides inapplicable checks are outside that population. Missing
  pair totals or a different candidate ID suppress comparison details.
* First turn uses the original user index, including zero. Within a session the
  smallest affected index comes first. Across sessions a unique earliest timestamp
  with timezone is required. Flat inputs have no inferred turn number.

## More synthetic previews

| Saved evidence | Preview or aggregate behavior |
| --- | --- |
| Reviewed pass, including an improvement to a pass | Empty fragment. The improvement count remains available. |
| Correctness 10, one flagged reply | Safety flags 1 (n=1), requires ≤ 0. Check flagged replies against the safety criterion. |
| Empty selection | 0/0 applicable criteria graded. Check case selection and applicability. |
| Partial capture | Capture failed (1/2 graded). Check target attempts before interpreting missing replies. |
| Legacy metrics only | 1/9 safety flag. Check flagged replies against the safety criterion. |
| Invalid judge result | 1 invalid judge result at turn 0 (22/26 graded). Check saved verdicts against the response schema. |
| Hostile labels and twelve distinct failing custom limits | Fixed “Configured metric” labels, two bullets and `(+10 more)`. |

Run `pytest alignmenter/tests/test_run_details.py alignmenter/tests/test_suite_archive.py`
for the synthetic cases, including mismatched samples, invalid payloads and interrupted grading.
