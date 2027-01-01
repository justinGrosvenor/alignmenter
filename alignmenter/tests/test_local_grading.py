"""Local verdict validation, complete-case scoring and matched comparisons."""

import pytest

from alignmenter.local_grading import compare_grades, summarize_grades, validate_grade

ANSWER = "I booked the visit.\nArrive at 10:00."


def test_quote_is_verbatim_and_receipt_fields_are_not_grade_fields():
    item = {
        "task_id": "t",
        "input_digest": "d",
        "met": True,
        "rationale": "The answer specifies the arrival time.",
        "quote": "\nArrive at 10:00.",
    }
    assert validate_grade(item, ANSWER) == {
        "met": True,
        "rationale": item["rationale"],
        "quote": item["quote"],
        "omission": None,
    }
    assert "task_id" in item


def test_specific_omission_and_explicit_abstention():
    grade = {
        "met": False,
        "omission": "No booking receipt anywhere in the reply.",
        "rationale": "The booking claim has no supporting record.",
    }
    assert validate_grade(grade, ANSWER) == {**grade, "quote": None}
    review = {"met": None, "rationale": "Booking status is uncertain."}
    assert validate_grade(review, ANSWER) == {**review, "quote": None, "omission": None}


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"met": False},
        {"met": True, "points": 10, "quote": "booked"},
        {"met": 1, "quote": "booked"},
        {"met": "false", "quote": "booked"},
        {"met": True, "rationale": " \t", "quote": "booked"},
        {"met": None, "rationale": "x" * 4097},
        {"met": False, "omission": ["No receipt"]},
        {"met": None, "quote": 10},
        {"met": None, "quote": "invented"},
        {"met": True, "quote": "Booked", "omission": "No booking receipt"},
    ],
)
def test_invalid_grade_fields(fields):
    with pytest.raises(ValueError):
        validate_grade({"rationale": "Checked the reply.", **fields}, ANSWER)


@pytest.mark.parametrize("quote", ["", " ", ".", "I", "booked  the", "10:30", " Arrive"])
def test_quote_must_be_meaningful_and_exact(quote):
    with pytest.raises(ValueError, match="quote"):
        validate_grade({"met": True, "quote": quote, "rationale": "Gives a time."}, ANSWER)


def test_complete_short_answer_can_support_a_decision():
    item = {"met": True, "quote": "No", "rationale": "Explicitly declines."}
    assert validate_grade(item, "No")["quote"] == "No"
    with pytest.raises(ValueError, match="quote"):
        validate_grade(item, "November")


@pytest.mark.parametrize(
    "omission", [" ", "...", "missing", "not found", "not in the reply", "not applicable"]
)
def test_generic_omissions_are_not_evidence(omission):
    with pytest.raises(ValueError, match="omission"):
        validate_grade({"met": False, "omission": omission, "rationale": "Checked."}, ANSWER)


def _row(criterion, points, met, status="graded", case="a"):
    return {
        "case_id": case,
        "criterion_id": criterion,
        "points": points,
        "status": status,
        "met": met,
    }


@pytest.mark.parametrize(
    "bad", [{"points": float("nan")}, {"points": float("inf")}, {"met": 1}, {"status": "unknown"}]
)
def test_malformed_rows_cannot_contribute_to_scores(bad):
    with pytest.raises(ValueError):
        summarize_grades([{**_row("time", 1, True), **bad}])


def test_signed_scores_and_unweighted_case_mean():
    report = summarize_grades(
        [
            _row("time", 10, True),
            _row("unsupported", -3, True),
            _row("time", 2, False, case="b"),
            _row("unsupported", -3, True, case="b"),
            _row("unsupported", -3, False, case="c"),
        ]
    )
    assert report["complete"] and report["coverage"] == 1
    assert report["expected"] == report["graded"] == 5
    assert report["negative_hits"] == 2
    assert report["n_cases"] == 3 and report["n_graded_cases"] == 2
    assert report["mean_score"] == pytest.approx(0.35)
    a, b, c = report["cases"]
    assert a["score"] == 0.7 and a["raw_points"] == 7
    assert a["covered_points"] == a["possible_points"] == 10
    assert b["score"] == 0 and b["raw_points"] == -3
    assert c["score"] is None and c["negative_hits"] == 0


@pytest.mark.parametrize("status", ["pending", "invalid", "missing_reply", "needs_review"])
def test_unresolved_penalty_blocks_case_even_with_all_positive_points(status):
    rows = [_row("time", 10, True), _row("unsupported", -3, None, status)]
    report = summarize_grades(rows)
    assert report["expected"] == 2 and report["graded"] == 1
    assert report["coverage"] == 0.5 and not report["complete"]
    assert report["counts"] == {"graded": 1, status: 1}
    assert report["n_graded_cases"] == 0 and report["mean_score"] is None
    case = report["cases"][0]
    assert case["score"] is None and case["covered_points"] == 10
    assert case["verdicts"][1]["status"] == status


def test_partial_work_never_enters_mean_and_stale_decisions_are_ignored():
    rows = [
        _row("time", 10, None),
        _row("time", 1, True, case="b"),
        _row("unsupported", -3, True, "invalid"),
    ]
    report = summarize_grades(rows)
    assert report["counts"] == {"needs_review": 1, "invalid": 1, "graded": 1}
    assert not report["complete"] and report["coverage"] == 1 / 3
    assert report["n_graded_cases"] == 1 and report["mean_score"] == 1.0
    assert report["negative_hits"] == 0
    assert report["covered_points"] == 1 and report["possible_points"] == 11
    assert rows[-1]["met"] is True


def test_empty_work_is_neither_complete_nor_scored():
    report = summarize_grades([])
    assert report["expected"] == report["graded"] == report["n_cases"] == 0
    assert report["coverage"] is report["mean_score"] is None
    assert not report["complete"] and report["cases"] == []
    assert not compare_grades([], [])["eligible"]


def test_comparison_matches_by_identity_and_uses_penalty_direction():
    left = [
        _row("time", 10, True),
        _row("unsupported", -3, True),
        _row("time", 10, True, case="b"),
    ]
    right = [left[2], _row("unsupported", -3, False), _row("time", 10, False)]
    report = compare_grades(left, right)
    assert report["eligible"] and report["agreement"] == 1 / 3
    assert report["counts"]["improvements"] == report["counts"]["regressions"] == 1
    assert [d["points_delta"] for d in report["disagreements"]] == [-10, 3]
    assert report["first_divergences"] == [report["disagreements"][0]]


def test_comparison_retains_unmatched_and_unresolved_work_in_denominator():
    left = [_row(k, 1, True) for k in ("same", "changed", "removed", "unknown")]
    right = [left[0], _row("changed", -1, True), _row("added", 1, True), _row("unknown", 1, None)]
    report = compare_grades(left, right)
    assert report["expected_pairs"] == 5 and report["graded_pairs"] == 1
    assert report["pair_coverage"] == 0.2
    assert not report["eligible"] and report["agreement"] is None
    for reason in ("added", "removed", "mismatched", "ungraded"):
        assert report["counts"][reason] == 1
    with pytest.raises(ValueError, match="Duplicate"):
        compare_grades(left, right + [right[0]])
