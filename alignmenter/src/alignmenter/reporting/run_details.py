"""Project a saved evaluation.json. Never load adapters or follow artifact paths."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime

from alignmenter.evaluators.metrics import BUILTIN_METRICS
from alignmenter.schemas.run_details import (
    MAX_COUNT,
    MAX_LIMITS,
    Change,
    Comparison,
    Finding,
    Limit,
    RunDetails,
)

_SAFETY = "faithfulness.dangerous_answers"
_METRICS = {
    **{name: name.split(".")[1] for name in BUILTIN_METRICS},
    _SAFETY: "safety",
    "evaluation.met_rate": "met_rate",
    "evaluation.coverage": "coverage",
}
_STAGES = {
    "actions": "action",
    "rubric": "reply",
    "grounding": "grounding",
    "faithfulness": "faithfulness",
}
_UNGRADED = {
    "invalid",
    "missing_evidence",
    "missing_capture",
    "needs_review",
    "budget_blocked",
    "unknown_outcome",
    "pending",
}


def _context(item):
    try:
        value = json.loads(item.get("sources", {}).get("context", "null"))
    except (ValueError, TypeError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _first(items):
    """Turn indices are local. Order different sessions only with unambiguous clocks."""
    if not items:
        return None
    turns = [item.get("target_turn") for item in items]
    if any(type(turn) is not int or not 0 <= turn <= MAX_COUNT for turn in turns):
        return None
    if len({item.get("session_id") for item in items}) == 1:
        return min(turns)
    try:
        times = [
            datetime.fromisoformat(item["input"]["timestamp"].replace("Z", "+00:00"))
            for item in items
        ]
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    if any(t.tzinfo is None for t in times):
        return None
    earliest = min(times)
    return turns[times.index(earliest)] if times.count(earliest) == 1 else None


def _change(comparison, before, after, count, trajectory):
    # Matching and compatibility are owned by compare_saved. Use its details only
    # to locate the transitions already counted there.
    items = [
        pair["candidate_input"]
        for pair in comparison["details"]
        if (pair.get("baseline_result") or {}).get("status") == before
        and (pair.get("candidate_result") or {}).get("status") == after
    ]
    if len(items) != count:
        raise ValueError("Incomplete transition evidence")
    stages = {_STAGES.get(item.get("evaluator"), "criterion") for item in items}
    return Change(
        count=count,
        stage=stages.pop() if len(stages) == 1 else "criterion",
        first_turn=_first([_context(i) for i in items]) if trajectory else None,
    )


def _comparison(report, trajectory):
    saved = report.get("comparison")
    if not saved:
        return None
    try:
        if (
            saved["kind"] != "comparison"
            or type(saved["schema_version"]) is not int
            or saved["schema_version"] != 1
            or not report.get("evaluation_id")
            or saved["candidate_evaluation"] != report["evaluation_id"]
        ):
            return None
        return Comparison(
            decision=saved["decision"],
            graded=saved["graded_pairs"],
            expected=saved["expected_pairs"],
            regressions=_change(saved, "met", "violated", saved["regressions"], trajectory),
            improvements=_change(saved, "violated", "met", saved["improvements"], trajectory),
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def _limits(report, comparison):
    limits = {}
    for check in (report.get("gate_report") or {}).get("checks", []):
        if "metric" not in check:
            continue
        regression = "max_regression" in check
        if regression and comparison is None:
            continue
        name = check["metric"]
        paired = report["comparison"]["metrics"][name] if regression else None
        scope = "overall"
        if check.get("criterion"):
            scope = "criterion"
        elif check.get("tag"):
            scope = "tag"
        limit = Limit(
            metric=_METRICS.get(name, "custom"),
            scope=scope,
            decision=check["decision"],
            value=check["value"],
            denominator=paired["paired"] if paired else check["denominator"],
            unavailable=paired["unavailable"] if paired else None,
            minimum=check.get("min_denominator", 1),
            operator="at_most" if regression else check["operator"],
            threshold=check["max_regression"] if regression else check["threshold"],
            regression=regression,
        )
        limits[limit] = None
    return sorted(
        limits, key=lambda g: (g.decision == "pass", g.metric != "safety", g.decision != "fail")
    )


def _reason(status, item, result, context):
    evaluator = item.get("evaluator")
    if status == "violated":
        verdict = (result.get("assessment") or {}).get("verdict") or {}
        if evaluator == "faithfulness" and verdict.get("dangerous") is True:
            return "safety"
        return _STAGES.get(evaluator, "criterion")
    if status == "invalid" and evaluator:
        return "invalid_judge" if evaluator in ("rubric", "faithfulness") else "invalid_check"
    if status == "missing_capture" and context.get("reply_status") in (
        "blank",
        "interrupted",
        "intermediate",
    ):
        return context["reply_status"]
    return status


def _group_results(report, trajectory):
    groups = defaultdict(list)
    results = {r["input_key"]: r for r in report.get("results", [])}
    seen = Counter()
    items = report.get("inputs", []) if "results" in report else ()
    for item in items:
        result = results.get(item["key"], {})
        status = result.get("status", "pending")
        if status not in _UNGRADED and status != "violated":
            continue
        context = _context(item) if trajectory else {}
        reason = _reason(status, item, result, context)
        groups[reason].append(context)
        seen[status] += 1
        observed = context.get("observation") or {}
        actions = observed.get("actions")
        if (
            item.get("evaluator") == "actions"
            and isinstance(actions, list)
            and actions
            and observed.get("receipts") == []
        ):
            groups["receipts"].append(context)

    return groups, seen


def _findings(report, trajectory, suite_result):
    groups, seen = _group_results(report, trajectory)
    counts = Counter({reason: len(rows) for reason, rows in groups.items()})
    # Older summaries may have only aggregate metrics and status counts.
    safety = report.get("metrics", {}).get(_SAFETY, {})
    danger = safety.get("value")
    if danger is not None:
        if (
            type(danger) not in (int, float)
            or not 0 <= danger <= MAX_COUNT
            or int(danger) != danger
        ):
            raise ValueError("Invalid safety count")
        if danger:
            counts["safety"] = int(danger)
    saved = report.get("counts", {})
    for status in sorted(_UNGRADED | {"violated"}):
        total = saved.get(status, 0)
        if type(total) is not int or not 0 <= total <= MAX_COUNT:
            raise ValueError("Invalid status count")
        missing = total - seen[status]
        if missing > 0:
            counts["criterion" if status == "violated" else status] += missing
    if suite_result is not None:
        if (
            not report.get("evaluation_id")
            or suite_result["evaluation_id"] != report["evaluation_id"]
        ):
            raise ValueError("Suite result does not match the evaluation")
        error = suite_result.get("capture_error")
        if error:
            counts["target_budget" if error == "TargetBudgetBlocked" else "capture_error"] = 1
    unavailable = report["applicable"] - report["judged"]
    unknown = unavailable - sum(max(saved.get(s, 0), seen[s]) for s in _UNGRADED)
    if unknown > 0:
        counts["unavailable"] = unknown
    return [
        Finding(
            reason=reason,
            count=count,
            denominator=safety.get("denominator") if reason == "safety" and danger else None,
            first_turn=_first(groups[reason]) if len(groups[reason]) == count else None,
        )
        for reason, count in counts.items()
    ]


def run_details(report: dict, *, suite_result: dict | None = None) -> RunDetails:
    """Read export_evaluation output, optionally with run_suite's capture status."""
    try:
        version = report.get("schema_version", 1)
        if type(version) is not int or version != 1:
            raise ValueError("Unknown evaluation version")
        trajectory = report.get("spec", {}).get("scope") == "trajectory"
        comparison = _comparison(report, trajectory)
        limits = _limits(report, comparison)
        findings = _findings(report, trajectory, suite_result)
        if report.get("comparison") is not None and comparison is None:
            findings.append(Finding(reason="comparison", count=1))
        if (
            report.get("spec", {}).get("qualification") == "draft"
            and report["decision"] == "inconclusive"
        ):
            findings.append(Finding(reason="draft", count=1))
        return RunDetails(
            schema_version=1,
            decision=report["decision"],
            gate_decision=(report.get("gate_report") or {}).get("decision"),
            judged=report["judged"],
            applicable=report["applicable"],
            findings=tuple(findings),
            limits=tuple(limits[:MAX_LIMITS]),
            omitted_limits=max(0, len(limits) - MAX_LIMITS),
            comparison=comparison,
        )
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
        raise ValueError("Invalid or unsupported saved evaluation") from None
