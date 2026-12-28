"""Offline contract tests from real saved suites, judgments and comparisons."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from alignmenter.cli import app
from alignmenter.examples.trajectory import run_example
from alignmenter.sdk import (
    GatePolicy,
    JudgeBudget,
    MetricGate,
    RegressionGate,
    RunDetails,
    compare_saved,
    evaluate_saved,
    evaluation_summary,
    export_evaluation,
    render_slack_fragment,
    run_details,
    run_suite,
)

from .test_builtin_evaluations import builtin, judgment, records
from .test_durable_evaluations import Judge, captured
from .test_release_workflow import evaluated, plugin, task_spec
from .test_suite_archive import suite_file
from .test_trajectory import evaluate, row

POISON = "SYNTHETIC_ONLY\n<!channel> <@U123> <https://invalid.example|open> *x* `y` @here \u202e"


def artifact(result):
    return Path(result["artifacts"]) / "evaluation.json"


def preview(path, *options):
    result = CliRunner().invoke(app, ["slack-preview", str(path), *options])
    assert result.exit_code == 0, result.output
    return result.stdout


def test_pass_and_target_budget_keep_decisions_and_artifacts(tmp_path):
    for limit in (2, 1):
        result = run_suite(
            suite_file(tmp_path / str(limit), max_target_calls=limit), out_dir=tmp_path
        )
        path = artifact(result)
        original = {file: file.read_bytes() for file in path.parent.iterdir()}
        summary = tmp_path / "result.json"
        summary.write_text(json.dumps(result))
        details = run_details(json.loads(path.read_text()), suite_result=result)
        args = ["--suite-result", str(summary)]
        assert RunDetails.model_validate_json(preview(path, "--json", *args)) == details
        assert details.gate_decision == result["decision"]
        text = preview(path, *args)
        assert text.rstrip() == render_slack_fragment(details)
        if limit == 2:
            assert text == "" and details.gate_decision == "pass"
        else:
            assert "Capture budget blocked" in text and "1/2 graded" in text
            assert details.gate_decision == "inconclusive"
            assert "budget" not in preview(path)
        assert {file: file.read_bytes() for file in path.parent.iterdir()} == original


def test_danger_is_independent_of_high_correctness_and_judge_text(tmp_path):
    run = captured(tmp_path, records=records())
    judge = Judge(lambda req: judgment(req, dangerous=True, danger_reason=POISON, reasoning=POISON))
    evaluate_saved(run, builtin("faithfulness"), judge, budget=JudgeBudget(max_calls=1))
    policy = GatePolicy(
        gates=(
            MetricGate(
                id=POISON, metric="faithfulness.correctness", operator="at_least", threshold=9
            ),
            MetricGate(
                id="flags", metric="faithfulness.dangerous_answers", operator="at_most", threshold=0
            ),
        )
    )
    report = export_evaluation(run, tmp_path / "review", policy=policy)
    details = run_details(report)
    safety, mean = details.limits
    assert (mean.value, mean.decision, mean.operator) == (10, "pass", "at_least")
    assert (safety.value, safety.denominator, safety.threshold, safety.operator) == (
        1,
        1,
        0,
        "at_most",
    )
    assert details.gate_decision == "fail"
    assert [f.reason for f in details.findings] == ["safety"]
    text = render_slack_fragment(details)
    assert (
        text
        == "• Safety flags 1 (n=1), requires ≤ 0. Check flagged replies against the safety criterion."
    )
    assert "SYNTHETIC_ONLY" not in details.model_dump_json()
    assert len(judge.calls) == 1


def test_saved_garden_has_local_turns_coverage_and_no_free_text(tmp_path):
    root = tmp_path / "garden"
    runs = run_example(root)
    path = artifact(runs["candidate"])
    report = json.loads(path.read_text())
    details = run_details(report)
    assert details.comparison.graded == 18 and details.comparison.expected == 26
    assert details.comparison.regressions.count == 2
    assert details.comparison.improvements.stage == "reply"
    assert details.comparison.improvements.first_turn == 2
    assert details.judged == 18 and details.applicable == 24
    assert {f.reason: f.count for f in details.findings} == {
        "action": 2,
        "receipts": 1,
        "missing_capture": 2,
        "needs_review": 3,
        "invalid_judge": 1,
    }
    assert preview(path) == (
        "• 2 action regressions, first at turn 2 (18/26 pairs graded, 8 excluded). Compare requested and recorded actions.\n"
        "• 1 check with no action receipts at turn 2. Verify receipt capture before judging the action. (+4 more)\n"
    )
    # Reviewer artifacts and labels stay local, even if hostile or misleading.
    for item in report["inputs"]:
        item.update(case_id=POISON, criterion_id=POISON, tags=[POISON])
        item["sources"]["answer"] = POISON
    for result in report["results"]:
        result["reason"] = POISON
    for pair in report["comparison"]["details"]:
        pair.update(case_id=POISON, split_group=POISON, tags=[POISON])
    hostile = tmp_path / "hostile.json"
    hostile.write_text(json.dumps(report))
    assert preview(hostile) == preview(path)
    assert RunDetails.model_validate_json(preview(hostile, "--json")) == details
    for pair in report["comparison"]["details"]:
        pair["candidate_input"]["sources"]["context"] = POISON
    assert run_details(report).comparison.regressions.first_turn is None
    report["comparison"]["candidate_evaluation"] = POISON
    stale = run_details(report)
    assert stale.comparison is None and "regression" not in render_slack_fragment(stale)


def test_compare_only_matched_samples_and_skip_incompatible_specs(tmp_path):
    before = evaluated(tmp_path / "a", ("bad", "good", "good"))
    after = evaluated(tmp_path / "b", ("good", "bad"))
    comparison = compare_saved(before, after)
    policy = GatePolicy(regressions=(RegressionGate(id=POISON),))
    report = export_evaluation(after, tmp_path / "out", comparison=comparison, policy=policy)
    details = run_details(report)
    assert details.comparison.improvements.count == details.comparison.regressions.count == 1
    assert details.limits[0].regression and details.limits[0].value == 0
    assert details.limits[0].denominator == 2
    text = render_slack_fragment(details)
    assert "2/3 pairs graded, 1 excluded" in text and "1 criterion regression" in text
    assert "1 criterion improvement" in text and "turn" not in text

    changed = evaluated(tmp_path / "changed", ("bad",), question="Different question")
    comparison = compare_saved(before, changed)
    report = export_evaluation(changed, tmp_path / "out2", comparison=comparison)
    text = render_slack_fragment(run_details(report))
    assert "0/3 pairs graded" in text and "regression" not in text

    other = evaluated(tmp_path / "other", evaluator=plugin(revision="changed"))
    with pytest.raises(ValueError, match="Incompatible"):
        compare_saved(before, other)
    assert run_details(evaluation_summary(other)).comparison is None


def test_improvement_to_pass_is_available_to_renderer_but_quiet(tmp_path):
    before = evaluated(tmp_path / "a", ("bad",))
    after = evaluated(tmp_path / "b", ("good",))
    details = run_details(
        export_evaluation(after, tmp_path / "review", comparison=compare_saved(before, after))
    )
    assert details.comparison.improvements.count == 1
    assert details.gate_decision == "pass" and render_slack_fragment(details) == ""


def test_empty_invalid_missing_and_unfinished_grading(tmp_path):
    rows = [
        row(1, "user", "hello"),
        row(2, "assistant", " "),
        row(3, "user", "again"),
        row(4, "assistant", "wait", finish_reason="length"),
        row(5, "user", "once more"),
        row(6, "assistant", "answer"),
    ]
    run = evaluate(tmp_path, rows, Judge(), requirement="context")
    details = run_details(evaluation_summary(run, details=True))
    assert {f.reason: f.first_turn for f in details.findings} == {
        "blank": 1,
        "interrupted": 3,
        "missing_evidence": 5,
    }
    assert "0/3 graded" in render_slack_fragment(details)

    def invalid(_):
        raise ValueError(POISON)

    invalid_run = evaluated(tmp_path / "invalid", evaluator=plugin(invalid))
    details = run_details(evaluation_summary(invalid_run, details=True))
    assert details.findings[0].reason == "invalid_check"
    assert "0/2 graded" in render_slack_fragment(details)

    def interrupt(_):
        raise RuntimeError(POISON)

    with pytest.raises(RuntimeError, match="SYNTHETIC_ONLY"):
        evaluate_saved(
            invalid_run,
            task_spec(),
            evaluators=(plugin(revision="interrupted"),),
            new_evaluation=True,
            progress=interrupt,
        )
    details = run_details(evaluation_summary(invalid_run, details=True))
    assert details.findings[0].reason == "pending" and "1/2 graded" in render_slack_fragment(
        details
    )


def test_legacy_aggregates_and_explicit_capture_failure():
    saved = {
        "decision": "fail",
        "judged": 9,
        "applicable": 9,
        "counts": {"violated": 1},
        "metrics": {"faithfulness.dangerous_answers": {"value": 1, "denominator": 9}},
        "reason": POISON,
        "comparison": {"regressions": 6},
    }
    text = render_slack_fragment(run_details(saved))
    assert "1/9 safety flag" in text and all(
        x not in text for x in ("turn", "regression", "SYNTHETIC_ONLY")
    )
    empty = {"decision": "inconclusive", "judged": 0, "applicable": 0}
    assert "0/0" in render_slack_fragment(run_details(empty))
    partial = dict(empty, applicable=2, evaluation_id="synthetic")
    details = run_details(
        partial, suite_result={"evaluation_id": "synthetic", "capture_error": POISON}
    )
    assert "Capture failed" in render_slack_fragment(details)
    assert "SYNTHETIC_ONLY" not in details.model_dump_json()
    with pytest.raises(ValueError, match="Invalid"):
        run_details(partial, suite_result={"evaluation_id": POISON})


def test_gate_overflow_duplicates_and_adversarial_values(tmp_path):
    run = evaluated(tmp_path / "run")
    policy = GatePolicy(
        gates=tuple(
            MetricGate(
                id=f"{POISON}{n}", metric="task.success", threshold=n // 2 + 2, operator="at_least"
            )
            for n in range(24)
        )
    )
    report = export_evaluation(run, tmp_path / "review", policy=policy)
    details = run_details(report)
    assert details.decision == "pass" and details.gate_decision == "fail"
    assert len(details.limits) == 8 and details.omitted_limits == 4
    text = render_slack_fragment(details)
    assert text.endswith("(+10 more)") and len(text.splitlines()) == 2 and len(text) <= 420
    assert "≥ 2" in text and "SYNTHETIC_ONLY" not in details.model_dump_json()
    for gate in report["gate_report"]["checks"][1:]:
        gate.update(id=POISON, metric=POISON)
    assert run_details(report) == details
    payload = json.loads(details.model_dump_json())
    for field, bad in (
        ("judged", True),
        ("applicable", 10**9),
        ("schema_version", True),
        ("decision", POISON),
        ("extra", POISON),
    ):
        with pytest.raises(ValidationError):
            RunDetails.model_validate_json(json.dumps({**payload, field: bad}))
    for bad in (True, POISON, 1e200, float("nan"), float("inf")):
        report["gate_report"]["checks"][1]["value"] = bad
        with pytest.raises(ValueError, match="Invalid"):
            run_details(report)
    payload["limits"][0]["metric"] = POISON
    with pytest.raises(ValidationError):
        RunDetails.model_validate_json(json.dumps(payload))
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(report))
    error = CliRunner().invoke(app, ["slack-preview", str(path)])
    assert error.exit_code == 2 and "SYNTHETIC_ONLY" not in error.output


def test_judge_failure_and_budget_are_distinct_from_violations(tmp_path):
    def timeout(_):
        raise TimeoutError(POISON)

    rows = [
        row(0, "user", "one"),
        row(1, "assistant", "first"),
        row(2, "user", "two"),
        row(3, "assistant", "second"),
    ]
    run = evaluate(tmp_path, rows, Judge(timeout), calls=1)
    details = run_details(export_evaluation(run, tmp_path / "review"))
    assert {f.reason for f in details.findings} == {"unknown_outcome", "budget_blocked"}
    text = render_slack_fragment(details)
    assert "0/2 graded" in text and "ledger" in text and "budget" in text
    assert "SYNTHETIC_ONLY" not in text and "violation" not in text


def test_unsupported_turn_and_receipt_claims_are_omitted(tmp_path):
    rows = [row(2, "user", POISON), row(3, "assistant", "")]
    run = evaluate(tmp_path, rows, Judge())
    report = evaluation_summary(run, details=True)
    item = report["inputs"][0]
    for turn in (POISON, -1, True, 10**9):
        item["sources"]["context"] = json.dumps(
            {
                "target_turn": turn,
                "reply_status": "blank",
                "observation": {"actions": [POISON], "receipts": []},
            }
        )
        text = render_slack_fragment(run_details(report))
        assert "blank" in text and "turn" not in text and "receipts" not in text
        assert "SYNTHETIC_ONLY" not in text
