"""Validate local verdicts and report over the full set of expected work."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from alignmenter.rubric_grade import CriterionVerdict, score_case

__all__ = ["compare_grades", "summarize_grades", "validate_grade"]

_GENERIC_OMISSION_WORDS = frozenset(
    "a an the it this that is was in from anywhere there here no not none nothing "
    "absent missing omitted mentioned found present provided given included addressed "
    "stated specified applicable answer reply response evidence criterion details".split()
)


class _Grade(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", str_max_length=4096, hide_input_in_errors=True
    )

    met: bool | None
    rationale: str = Field(pattern=r"\S")
    quote: str | None = None
    omission: str | None = None


def _specific_omission(text: str) -> bool:
    # The answer is the scope. Require some indication of what was expected
    # beyond a generic assertion such as "not present in the answer".
    words = re.findall(r"[^\W_]+", text.casefold())
    return len(words) >= 2 and any(
        len(word) >= 3 and word not in _GENERIC_OMISSION_WORDS for word in words
    )


def validate_grade(item: dict, answer: str, *, met_evidence: str = "quote") -> dict:
    """Return only verdict fields. An explicit null decision requests review.

    Receipt identity belongs to the caller. Check every supplied quote verbatim,
    even when the grader also describes an omission.
    """
    if not isinstance(item, dict) or not isinstance(answer, str):
        raise ValueError("Expected a grade object and answer text")
    grade = _Grade.model_validate(
        {k: v for k, v in item.items() if k not in {"task_id", "input_digest"}}
    )
    if grade.quote is not None:
        # A whole short answer such as "No" or "42" can stand on its own.
        minimum = 1 if grade.quote.strip() == answer.strip() else 3
        if grade.quote not in answer or sum(c.isalnum() for c in grade.quote) < minimum:
            raise ValueError("quote must be a meaningful exact excerpt from the answer")
    if grade.omission is not None and not _specific_omission(grade.omission):
        raise ValueError("omission must describe the specific element missing from the answer")
    if grade.met is not None and grade.quote is None and grade.omission is None:
        raise ValueError("A decided grade requires a quote or specific omission")
    if grade.met and (
        met_evidence not in ("quote", "omission") or getattr(grade, met_evidence) is None
    ):
        raise ValueError("A met verdict needs the requested evidence type")
    return grade.model_dump()


class _Row(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False, hide_input_in_errors=True)

    case_id: str = Field(pattern=r"\S")
    criterion_id: str = Field(pattern=r"\S")
    points: float
    status: Literal["graded", "pending", "missing_reply", "needs_review", "invalid"]
    met: bool | None


def _row(item: dict) -> _Row:
    row = _Row.model_validate(item)
    if row.status != "graded":
        row.met = None
    elif row.met is None:
        row.status = "needs_review"
    return row


def _totals(rows: list[_Row]) -> dict:
    counts = Counter(row.status for row in rows)
    graded = counts["graded"]
    return {
        "expected": len(rows),
        "graded": graded,
        "coverage": graded / len(rows) if rows else None,
        "complete": bool(rows) and graded == len(rows),
        "counts": dict(counts),
        "negative_hits": sum(row.points < 0 and row.met is True for row in rows),
        "raw_points": sum(row.points for row in rows if row.met),
        "possible_points": sum(row.points for row in rows if row.points > 0),
        "covered_points": sum(row.points for row in rows if row.points > 0 and row.met is not None),
    }


def _case(case_id: str, rows: list[_Row]) -> dict:
    totals = _totals(rows)
    score = None
    if totals["complete"]:
        score = score_case(
            CriterionVerdict(
                criterion="",
                criterion_id=row.criterion_id,
                points=row.points,
                met=row.met,
                confidence=None,
                evidence="",
                status=row.status,
            )
            for row in rows
        )
    return {
        "case_id": case_id,
        **totals,
        "score": score,
        "verdicts": [row.model_dump(exclude={"case_id"}) for row in rows],
    }


def summarize_grades(rows: list[dict]) -> dict:
    """Count every expected row. Average only fully decided, scoreable cases.

    Covered points are the graded part of the positive denominator. Unresolved
    penalties block a case score even when all positive points are covered.
    """
    work = [_row(item) for item in rows]
    grouped = defaultdict(list)
    for row in work:
        grouped[row.case_id].append(row)
    cases = [_case(key, group) for key, group in grouped.items()]
    scores = [case["score"] for case in cases if case["score"] is not None]
    return {
        "scoring_profile": "bounded_signed_v1",
        **_totals(work),
        "n_cases": len(cases),
        "n_graded_cases": len(scores),
        "mean_score": sum(scores) / len(scores) if scores else None,
        "cases": cases,
    }


def _index(rows: list[dict]) -> dict[tuple[str, str], _Row]:
    index = {}
    for item in rows:
        row = _row(item)
        key = (row.case_id, row.criterion_id)
        if key in index:
            raise ValueError("Duplicate case and criterion in comparison")
        index[key] = row
    return index


def compare_grades(baseline: list[dict], candidate: list[dict]) -> dict:
    """Compare one sample per case and criterion in baseline order.

    Callers must supply revision-stable IDs and compatible grading contexts.
    Headline agreement requires identical, nonempty, fully decided work with
    identical weights. Retain paired diagnostics even for incomplete comparisons.
    """
    left, right = _index(baseline), _index(candidate)
    expected = len(left.keys() | right.keys())
    counts = {
        "added": len(right.keys() - left.keys()),
        "removed": len(left.keys() - right.keys()),
        "mismatched": 0,
        "ungraded": 0,
        "agree": 0,
        "disagree": 0,
        "improvements": 0,
        "regressions": 0,
    }
    disagreements = []
    first = {}
    for key, a in left.items():
        b = right.get(key)
        if b is None:
            continue
        if a.points != b.points:
            counts["mismatched"] += 1
        elif a.met is None or b.met is None:
            counts["ungraded"] += 1
        elif a.met == b.met:
            counts["agree"] += 1
        else:
            counts["disagree"] += 1
            change = (int(b.met) - int(a.met)) * a.points
            if change:
                counts["improvements" if change > 0 else "regressions"] += 1
            difference = {
                "case_id": a.case_id,
                "criterion_id": a.criterion_id,
                "baseline_met": a.met,
                "candidate_met": b.met,
                "points_delta": change,
            }
            disagreements.append(difference)
            first.setdefault(a.case_id, difference)
    paired = counts["agree"] + counts["disagree"]
    eligible = expected > 0 and paired == expected
    return {
        "eligible": eligible,
        "expected_pairs": expected,
        "graded_pairs": paired,
        "pair_coverage": paired / expected if expected else None,
        "counts": counts,
        "agreement": counts["agree"] / paired if eligible else None,
        "disagreements": disagreements,
        "first_divergences": list(first.values()),
    }
