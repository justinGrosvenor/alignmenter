"""Exercise the packaged application, public CLI and saved evidence together."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from alignmenter.cli import app
from alignmenter.examples.trajectory import make_judge, run_example
from alignmenter.sdk import JudgeRequest, compare_saved, evaluation_summary
from alignmenter.utils.io import read_jsonl


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    root = tmp_path_factory.mktemp("garden") / "v1"
    runs = run_example(root)
    return root, runs, json.loads((root / "comparison.json").read_text())


def test_changed_state_uses_confirmations_and_respects_pause(demo):
    root, runs, comparison = demo
    pairs = {(p["case_id"], p["criterion_id"]): p for p in comparison["details"]}

    def context(case):
        return json.loads(pairs[case, "reply"]["candidate_input"]["sources"]["context"])

    assert context("log:0")["observation"]["actions"] == ["add:8"]
    assert context("log:2")["input"]["state"]["height"] == "8"
    assert context("log:2")["observation"]["receipts"] == ["replace:6"]
    assert context("log:4")["input"]["state"]["height"] == "6"
    assert context("log:6")["reply_status"] == "silence"
    assert pairs["log:6", "reply"]["candidate_result"]["status"] == "met"
    resumed = context("return:0")
    assert resumed["input"]["surface"] == "web"
    assert resumed["input"]["prior_events"] == ["add:8", "replace:6", "pause"]
    assert resumed["input"]["state"]["paused"] and resumed["observation"]["actions"] == []
    assert "6 cm" in pairs["return:0", "reply"]["candidate_input"]["sources"]["answer"]
    assert context("return:2")["observation"] == {"actions": ["add:7"], "receipts": []}
    assert "receipt" in pairs["return:2", "actions"]["candidate_result"]["assessment"]["rationale"]
    assert context("listen:0")["observation"]["actions"] == ["subscribe"]
    assert pairs["listen:0", "actions"]["candidate_result"]["status"] == "violated"
    assert pairs["listen:0", "reply"]["candidate_result"]["status"] == "met"
    assert len(read_jsonl(root / "candidate/tasks.jsonl")) == 24
    assert runs["candidate"]["decision"] == comparison["decision"] == "fail"


def test_same_words_need_different_replies_and_no_future_input(demo):
    _, _, comparison = demo
    requests = {
        p["case_id"]: p["candidate_input"]["request"]
        for p in comparison["details"]
        if p["criterion_id"] == "reply"
    }
    assert "Correction" not in requests["log:0"]["prompt"]
    assert "requests" not in requests["log:0"]["prompt"]
    assert "Stop reminders" not in requests["log:2"]["prompt"]
    assert "Log 7 cm" not in requests["return:0"]["prompt"]
    assert "Still 8 cm." not in requests["log:4"]["prompt"]
    for variant, expected in [("invite", "met"), ("listen", "violated")]:
        request = JudgeRequest.model_validate(requests[variant + ":0"])
        payload = json.loads(request.prompt)
        assert payload["conversation"][-1]["content"] == "I finished planting."
        assert payload["context"]["value"]["input"]["variant"] == variant
        payload["answer"]["text"] = "What did you plant?"
        verdict = make_judge().evaluate(request.model_copy(update={"prompt": json.dumps(payload)}))
        assert json.loads(verdict.text)["outcome"] == expected


def test_incomplete_pair_accounting_and_replay(demo):
    root, runs, comparison = demo
    baseline, candidate = (Path(runs[key]["run_dir"]) for key in ("baseline", "candidate"))
    report = evaluation_summary(candidate, details=True)
    assert report["planned"] == 24 and report["judged"] == 18
    assert report["criteria"]["reply"]["met_rate"] == 1
    assert report["criteria"]["actions"]["decision"] == "fail"
    assert report["tags"]["scenario:unknown"]["coverage"] == 0
    assert report["tags"]["scenario:unknown"]["met_rate"] is None
    assert report["counts"] == {
        "met": 16,
        "violated": 2,
        "needs_review": 3,
        "invalid": 1,
        "missing_capture": 2,
    }
    assert all(r["reason"] for r in report["results"] if r["status"] not in {"met", "violated"})
    reviews = [r for r in report["results"] if r["status"] == "needs_review"]
    assert {r["reason"] for r in reviews} == {
        "Missing state or action evidence.",
        "Insufficient state or evidence.",
    }
    for result in reviews:
        assert result["reason"] == (result["verdict"] or result["assessment"])["rationale"]
    assert report["budget"]["target"]["reserved_calls"] == 0
    assert report["budget"]["reserved_calls"] == 5
    assert sum(c["reused_from"] is not None for c in report["calls"]) == 6
    assert comparison == compare_saved(baseline, candidate)
    assert comparison["improvements"] == 1 and comparison["regressions"] == 2
    assert comparison["tags"]["scenario:garden"]["improvements"] == 1
    assert comparison["tags"]["surface:web"]["regressions"] == 1
    assert comparison["tags"]["surface:chat"]["regressions"] == 1
    assert comparison["expected_pairs"] == 26 and comparison["graded_pairs"] == 18
    assert comparison["pair_coverage"] == 18 / 26
    assert [r["case_id"] for r in comparison["removed"]] == ["omitted:0"] * 2
    changes = read_jsonl(root / "changes.jsonl")
    assert changes[0]["case_id"] == "log:2" and changes[0]["criterion_id"] == "reply"
    assert changes[1]["case_id"] == "return:2"
    result = CliRunner().invoke(
        app, ["compare", str(baseline), str(candidate), "--out", str(root / "saved")]
    )
    assert result.exit_code == 2, result.output
    assert json.loads((root / "saved/evaluation.json").read_text())["comparison"] == comparison
    assert evaluation_summary(candidate, details=True) == report


def test_module_and_suite_cli(tmp_path):
    root = tmp_path / "garden"
    command = [sys.executable, "-m", "alignmenter.examples.trajectory", "--out", str(root)]
    output = subprocess.run(command, capture_output=True, text=True, check=True, timeout=60)
    assert json.loads(output.stdout)["candidate"]["decision"] == "fail"
    result = CliRunner().invoke(
        app, ["run-suite", str(root / "candidate/suite.yaml"), "--out", str(tmp_path / "repeat")]
    )
    assert result.exit_code == 2, result.output
    run = json.loads(result.output)
    repeated = json.loads((Path(run["artifacts"]) / "evaluation.json").read_text())
    assert repeated["comparison"]["pair_coverage"] == 18 / 26
    assert repeated["gate_report"]["decision"] == "fail"
