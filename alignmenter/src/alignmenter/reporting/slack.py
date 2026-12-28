"""Plain text only. This module accepts a bounded aggregate, never a raw report."""

from alignmenter.schemas.run_details import Limit, RunDetails

# Insertion order also determines priority within a run.
_REASONS = {
    "safety": ("{n} safety flag{s}", "Check flagged replies against the safety criterion."),
    "action": ("{n} action violation{s}", "Compare requested and recorded actions."),
    "receipts": (
        "{n} check{s} with no action receipts",
        "Verify receipt capture before judging the action.",
    ),
    "capture_error": (
        "Capture failed",
        "Check target attempts before interpreting missing replies.",
    ),
    "target_budget": ("Capture budget blocked", "Check reservations against planned turns."),
    "unknown_outcome": (
        "{n} grade{s} with unknown judge outcome",
        "Check the call ledger for a saved response.",
    ),
    "budget_blocked": (
        "{n} grade{s} blocked by budget",
        "Check judge reservations against planned work.",
    ),
    "invalid_judge": (
        "{n} invalid judge result{s}",
        "Check saved verdicts against the response schema.",
    ),
    "invalid_check": (
        "{n} invalid deterministic check{s}",
        "Check evaluator inputs and returned metrics.",
    ),
    "invalid": ("{n} invalid grade{s}", "Check grader output against its schema."),
    "missing_capture": ("{n} check{s} missing a reply", "Check capture for a final reply."),
    "blank": ("{n} check{s} with a blank reply", "Inspect the captured final answer."),
    "interrupted": (
        "{n} check{s} with an interrupted reply",
        "Check the finish status and tool events.",
    ),
    "intermediate": (
        "{n} check{s} with an unfinished reply",
        "Look for a final answer after tool use.",
    ),
    "missing_evidence": ("{n} check{s} missing evidence", "Verify required context was recorded."),
    "needs_review": ("{n} check{s} awaiting review", "Inspect abstentions and required evidence."),
    "pending": ("{n} pending check{s}", "Check the last committed grading step."),
    "unavailable": ("{n} unavailable grade{s}", "Check planned inputs against saved results."),
    "reply": ("{n} reply violation{s}", "Compare replies with the rubric and prior turns."),
    "grounding": ("{n} grounding violation{s}", "Check quantities and citations against sources."),
    "faithfulness": (
        "{n} faithfulness violation{s}",
        "Check answer claims against saved passages.",
    ),
    "criterion": ("{n} failed check{s}", "Compare saved evidence with the failed criteria."),
    "comparison": (
        "Comparison unavailable",
        "Verify the evaluation and compare under a common spec.",
    ),
    "draft": ("Draft evaluation", "Review the criteria before relying on grades."),
}
_METRICS = {
    "safety": "Safety flags",
    "coverage": "Coverage",
    "met_rate": "Met rate",
    "correctness": "Correctness",
    "claim_support": "Claim support",
    "answers_question": "Question coverage",
    "appropriate_abstentions": "Appropriate abstentions",
    "quantity_traceability": "Quantity traceability",
    "citation_resolution": "Citation resolution",
    "ambiguous_quantities": "Ambiguous quantities",
    "question_quantities": "Question quantities",
    "custom": "Configured metric",
}
_STAGES = {
    "action": "action",
    "reply": "reply",
    "grounding": "grounding",
    "faithfulness": "faithfulness",
    "criterion": "criterion",
}
_MAX_LENGTH = 420


def _turn(index):
    return "" if index is None else f", first at turn {index}"


def _number(value):
    return str(int(value)) if value.is_integer() else str(value)


def _limit_line(limit: Limit):
    label = _METRICS[limit.metric]
    if limit.scope != "overall":
        label += " (subset)"
    if limit.regression:
        label += " regression"
    observed = "unavailable" if limit.value is None else _number(limit.value)
    op = "≥" if limit.operator == "at_least" else "≤"
    population = f"n={limit.denominator}"
    if limit.regression:
        population = f"{limit.denominator} paired, {limit.unavailable} unavailable"
    if limit.denominator < limit.minimum:
        population += f", need {limit.minimum}"
    if limit.decision == "inconclusive":
        step = "Verify sample coverage before judging."
    elif limit.regression:
        step = "Inspect matched results and exclusions."
    elif limit.metric == "safety":
        step = _REASONS["safety"][1]
    elif limit.metric == "coverage":
        step = "Check planned inputs against saved grades."
    else:
        step = "Check the selected samples and gate setting."
    return f"{label} {observed} ({population}), requires {op} {_number(limit.threshold)}. {step}"


def _finding_line(finding, details):
    reason = finding.reason
    label, step = _REASONS[reason]
    count = str(finding.count)
    if finding.denominator is not None:
        count += f"/{finding.denominator}"
    label = label.format(n=count, s="" if finding.count == 1 else "s")
    where = _turn(finding.first_turn)
    if finding.count == 1 and finding.first_turn is not None:
        where = f" at turn {finding.first_turn}"
    if details.judged < details.applicable and reason not in ("action", "safety", "receipts"):
        where += f" ({details.judged}/{details.applicable} graded)"
    return f"{label}{where}. {step}"


def _lines(details):
    findings = {f.reason: f for f in details.findings}
    limits = [g for g in details.limits if g.decision != "pass"]
    safety = findings.get("safety")
    for gate in limits:
        if gate.metric == "safety" and not gate.regression:
            yield _limit_line(gate)
            if safety and gate.scope == "overall" and gate.value == safety.count:
                findings.pop("safety", None)
    if "safety" in findings:
        yield _finding_line(findings.pop("safety"), details)

    pair = details.comparison
    if pair:
        matched = (
            f"{pair.graded}/{pair.expected} pairs graded, {pair.expected - pair.graded} excluded"
        )
        change = pair.regressions
        if change.count:
            stage = change.stage
            if stage != "action" and "action" in findings:
                yield _finding_line(findings.pop("action"), details)
            step = _REASONS[stage][1]
            noun = "regression" if change.count == 1 else "regressions"
            yield f"{change.count} {_STAGES[stage]} {noun}{_turn(change.first_turn)} ({matched}). {step}"
            if stage in findings and findings[stage].count == change.count:
                del findings[stage]

    for reason in _REASONS:
        if reason in findings:
            yield _finding_line(findings[reason], details)
    for gate in limits:
        if gate.metric != "safety" or gate.regression:
            yield _limit_line(gate)
    if not details.applicable:
        yield "0/0 applicable criteria graded. Check case selection and applicability."
    if pair:
        if not change.count and (not pair.graded or pair.graded < pair.expected):
            yield f"{matched}. Check case revisions and missing grades before comparing."
        if pair.improvements.count:
            better = pair.improvements
            noun = "improvement" if better.count == 1 else "improvements"
            yield f"{better.count} {_STAGES[better.stage]} {noun}{_turn(better.first_turn)} ({matched}). Verify paired evidence."


def render_slack_fragment(details: RunDetails) -> str:
    """Return up to two optional bullets, with no header, links or trailing newline."""
    details = RunDetails.model_validate(details)
    if (
        details.decision == "pass"
        and details.gate_decision in (None, "pass")
        and details.judged
        and details.judged == details.applicable
        and not details.findings
        and (not details.comparison or details.comparison.decision == "pass")
    ):
        return ""
    lines = list(dict.fromkeys(_lines(details)))
    if not lines:
        return "• Check the saved gate decision and evaluation coverage."
    shown = ["• " + line for line in lines[:2]]
    omitted = len(lines) - len(shown) + details.omitted_limits
    if omitted:
        shown[-1] += f" (+{omitted} more)"
    fragment = "\n".join(shown)
    if len(fragment) > _MAX_LENGTH:
        return f"• {lines[0]} (+{omitted + 1} more)"
    return fragment
