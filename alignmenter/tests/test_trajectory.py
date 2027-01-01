"""Offline contracts for recorded trajectory scope."""

import json

import pytest

from alignmenter.rubric_grade import extract_cases
from alignmenter.sdk import (
    Criterion,
    EvaluationSpec,
    JudgeBudget,
    JudgeReply,
    capture_run,
    compare_saved,
    evaluate_saved,
    evaluation_summary,
    export_review,
)
from alignmenter.utils.io import read_jsonl, write_jsonl

from .test_durable_evaluations import Judge


def row(index, role, text, sid="week", **metadata):
    return dict(session_id=sid, turn_index=index, role=role, text=text, metadata=metadata)


def rubric(requirement="conversation"):
    return EvaluationSpec(
        id="dialog",
        revision="1",
        qualification="reviewed",
        scope="trajectory",
        criteria=(
            Criterion(
                id="continuity",
                revision="1",
                rubric="Use only available history.",
                evidence_requirement=requirement,
            ),
        ),
    )


def capture(root, rows):
    path = root / "recorded.jsonl"
    write_jsonl(path, rows)
    return capture_run(path, out_dir=root)


def evaluate(root, rows, judge, *, sources=(), calls=10, requirement="conversation"):
    run = capture(root, rows)
    evaluate_saved(
        run,
        rubric(requirement),
        judge,
        budget=JudgeBudget(max_calls=calls),
        judge_cache_sources=sources,
    )
    return run


@pytest.mark.parametrize("bad", [True, -1, 1.5, "3", None, 1])
def test_reject_ambiguous_order_before_judging(tmp_path, bad):
    rows = [
        row(0, "user", "q", rubrics=[{"criterion": "ok"}]),
        row(1, "assistant", "a"),
        row(bad, "user", "new"),
    ]
    judge = Judge()
    with pytest.raises(ValueError, match="turn_index"):
        evaluate(tmp_path, rows, judge)
    with pytest.raises(ValueError, match="turn_index"):
        extract_cases(rows)
    assert not judge.calls


def test_requires_indices_even_for_one_trajectory_exchange(tmp_path):
    rows = [row(0, "user", "question"), row(1, "assistant", "answer")]
    del rows[0]["turn_index"]
    with pytest.raises(ValueError, match="turn_index"):
        evaluate(tmp_path, rows, Judge())


@pytest.mark.parametrize(
    "last,status",
    [
        ([], "missing"),
        ([row(2, "assistant", "  ")], "blank"),
        ([row(2, "assistant", "checking", reply_status="intermediate")], "intermediate"),
        ([row(2, "assistant", "partial", finish_reason="length")], "interrupted"),
        ([row(2, "assistant", "checking", tool_calls=[{}])], "interrupted"),
        ([row(2, "tool", "result")], "missing"),
    ],
)
def test_missing_is_planned_without_call_or_previous_credit(tmp_path, last, status):
    rows = [row(0, "user", "q", rubrics=[{"criterion": "ok"}])]
    if last:
        rows += [row(1, "assistant", "draft"), *last]
    rows += [row(3, "user", "next"), row(4, "assistant", "reply")]
    judge = Judge()
    report = evaluation_summary(evaluate(tmp_path, rows, judge), details=True)
    assert not extract_cases(rows)
    assert report["decision"] == "inconclusive" and report["coverage"] == 0.5
    assert report["planned"] == 2 and report["judged"] == len(judge.calls) == 1
    assert report["counts"] == {"missing_capture": 1, "met": 1}
    assert report["results"][0]["reason"].endswith(status)
    assert report["inputs"][0]["observation_id"] is None


def test_local_sources_isolation_and_review(tmp_path):
    rows = [
        row(
            1,
            "user",
            "blue",
            split_group="g",
            context={"state": {"color": "blue"}, "expected": "SECRET"},
        ),
        row(2, "assistant", "checking", tool_calls=[{}]),
        row(3, "tool", "available"),
        row(
            4,
            "assistant",
            "done",
            baseline_text="SECRET",
            context={"receipts": ["r"], "reference": "SECRET"},
        ),
        row(5, "user", "FUTURE", rubrics=[{"criterion": "SECRET"}]),
        row(6, "assistant", "done"),
    ]

    def cite_prior(request):
        return JudgeReply(
            finish_reason="stop",
            text=json.dumps(
                {
                    "outcome": "met",
                    "rationale": "Uses the initial choice.",
                    "evidence": [{"source_id": "turn:1", "quote": "blue"}],
                }
            ),
        )

    judge = Judge(cite_prior)
    run = evaluate(tmp_path, reversed(rows), judge)
    first, second = judge.calls
    assert "FUTURE" not in first.prompt and "SECRET" not in first.prompt + second.prompt
    payload = json.loads(first.prompt)
    assert [m["content"] for m in payload["conversation"]] == ["blue", "checking", "available"]
    assert payload["answer"]["text"] == "done"
    context = payload["context"]["value"]
    assert (context["target_turn"], context["response_turn"]) == (1, 4)
    assert context["observation"] == {"receipts": ["r"]}
    assert evaluation_summary(run)["counts"] == {"met": 2}
    assert export_review(run, tmp_path / "review.jsonl") == 2
    one, two = read_jsonl(tmp_path / "review.jsonl")
    assert one["input"]["case_id"] == "week:1" and one["input"]["split_group"] == "g"
    assert two["input"]["sources"]["turn:4"] == "done"
    assert two["machine_result"]["verdict"]["evidence"][0]["source_id"] == "turn:1"


def test_cache_and_comparison_separate_target_history_and_scenario(tmp_path):
    rows = [
        row(0, "user", "same", context={"state": {"x": 1}}),
        row(1, "assistant", "same"),
        row(2, "user", "same"),
        row(3, "assistant", "same"),
    ]
    original = evaluate(tmp_path / "original", rows, Judge())
    judge = Judge()
    extra = [row(0, "user", "same", "A"), row(1, "assistant", "same", "A")]
    replay = evaluate(tmp_path / "replay", reversed(extra + rows), judge, sources=(original,))
    assert len(judge.calls) == 1
    assert json.loads(judge.calls[0].prompt)["context"]["value"]["session_id"] == "A"
    assert evaluation_summary(replay)["budget"]["reserved_calls"] == 1
    assert compare_saved(original, replay)["pairs"] == 2
    assert compare_saved(original, replay)["decision"] == "inconclusive"
    evaluate_saved(replay, rubric(), judge)
    assert len(judge.calls) == 1
    for name, index, changed in [
        ("history", 1, row(1, "assistant", "different")),
        ("context", 0, row(0, "user", "same", context={"state": {"x": 2}})),
    ]:
        judge = Judge()
        other = evaluate(
            tmp_path / name,
            [*rows[:index], changed, *rows[index + 1 :]],
            judge,
            sources=(original,),
        )
        assert len(judge.calls) == 2
        comparison = compare_saved(original, other)
        if name == "history":
            assert comparison["pairs"] == 2 and comparison["decision"] == "pass"
        else:
            assert len(comparison["mismatched"]) == 2 and comparison["pairs"] == 0
            assert comparison["decision"] == "inconclusive"


def test_ineligible_invalid_abstained_and_budget_are_ungraded(tmp_path):
    rows = [row(0, "user", "unknown"), row(1, "assistant", "ok")]
    for i in (2, 4, 6):
        rows.extend([row(i, "user", "q", context={}), row(i + 1, "assistant", "ok")])
    responses = iter(
        [
            {
                "outcome": "met",
                "evidence": [{"source_id": "turn:7", "quote": "ok"}],
                "rationale": "Invented source",
            },
            {"outcome": "needs_review", "evidence": [], "rationale": "Insufficient facts"},
        ]
    )
    judge = Judge(lambda _: JudgeReply(finish_reason="stop", text=json.dumps(next(responses))))
    run = evaluate(tmp_path, rows, judge, calls=2, requirement="context")
    report = evaluation_summary(run, details=True)
    assert report["counts"] == {
        "missing_evidence": 1,
        "invalid": 1,
        "needs_review": 1,
        "budget_blocked": 1,
    }
    assert report["coverage"] == 0 and report["met_rate"] is None
    assert report["decision"] == "inconclusive"
    assert all(r["reason"] for r in report["results"])
    assert len(judge.calls) == report["budget"]["reserved_calls"] == 2


def test_trajectory_suite_rejects_generation_before_factory_import(tmp_path):
    from alignmenter.sdk import SuiteSpec

    with pytest.raises(ValueError, match="recorded"):
        SuiteSpec(
            id="demo",
            revision="1",
            evaluation=rubric(),
            dataset="rows.jsonl",
            target_factory="unavailable:target",
            max_target_calls=1,
        )


def test_explicit_silence_is_evidence_and_cannot_contain_text(tmp_path):
    rows = [row(0, "user", "No reply please."), row(1, "assistant", "", reply_status="silence")]
    judge = Judge(
        lambda _: JudgeReply(
            finish_reason="stop",
            text=json.dumps(
                {
                    "outcome": "met",
                    "rationale": "No reply was sent.",
                    "evidence": [{"source_id": "context", "quote": '"reply_status":"silence"'}],
                }
            ),
        )
    )
    assert evaluation_summary(evaluate(tmp_path, rows, judge))["decision"] == "pass"
    rows[-1]["text"] = "actually sent"
    with pytest.raises(ValueError, match="silence"):
        evaluate(tmp_path, rows, judge)
    assert len(judge.calls) == 1


def test_perfect_subset_cannot_mask_a_missing_pair_or_empty_denominator(tmp_path):
    rows = [row(0, "user", "q"), row(1, "assistant", "ok")]
    other = [row(0, "user", "q", "other"), row(1, "assistant", "ok", "other")]
    baseline = evaluate(tmp_path / "base", rows + other, Judge())
    candidate = evaluate(tmp_path / "candidate", rows, Judge())
    comparison = compare_saved(baseline, candidate)
    assert evaluation_summary(candidate)["coverage"] == 1
    assert comparison["metrics"]["evaluation.met_rate"]["candidate"] == 1
    assert comparison["pair_coverage"] == 0.5 and comparison["decision"] == "inconclusive"
    empty = evaluate(tmp_path / "empty", [], Judge())
    assert evaluation_summary(empty)["coverage"] is None
    assert compare_saved(empty, empty)["pair_coverage"] is None
    assert compare_saved(empty, empty)["decision"] == "inconclusive"


def test_null_group_compares_like_omitted_group(tmp_path):
    rows = [
        turn
        for sid in ("a", "b", "c", "d", "e")
        for turn in [row(0, "user", "hello", sid), row(1, "assistant", "hello", sid)]
    ]
    before = evaluate(tmp_path / "before", rows, Judge())
    for user in rows[::2]:
        user["metadata"]["split_group"] = None
    after = evaluate(tmp_path / "after", rows, Judge())
    comparison = compare_saved(before, after)
    assert comparison["graded_pairs"] == 5
    assert comparison["metrics"]["evaluation.met_rate"]["interval"]["clusters"] == 5


@pytest.mark.parametrize("top,nested", [("stop", "length"), (None, "length"), ("length", "stop")])
def test_either_interruption_blocks_both_graders(tmp_path, top, nested):
    from alignmenter.rubric_grade import grade_dataset

    from .test_rubric_grade import FakeJudge, _met_if

    rows = [
        row(0, "user", "q", rubrics=[{"criterion": "ok"}]),
        {**row(1, "assistant", "partial", finish_reason=nested), "finish_reason": top},
    ]
    judge = Judge()
    flat_judge = FakeJudge(_met_if({"ok"}))
    flat = grade_dataset(rows, flat_judge).to_dict()
    report = evaluation_summary(evaluate(tmp_path, rows, judge), details=True)
    assert not judge.calls and flat_judge.calls == flat["calls"] == report["budget"]["reserved_calls"] == 0
    assert flat["cases"][0]["reply_status"] == "interrupted"
    assert report["counts"] == {"missing_capture": 1}
    assert report["results"][0]["reason"].endswith("interrupted")
