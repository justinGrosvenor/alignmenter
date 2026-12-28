"""Closed, bounded projection for an independent scorecard renderer."""

from typing import Annotated, Literal

from pydantic import ConfigDict, Field, model_validator

from alignmenter.schemas.execution import VersionedRecord

MAX_COUNT = 999_999
MAX_LIMITS = 8
Count = Annotated[int, Field(ge=0, le=MAX_COUNT)]
Value = Annotated[float, Field(ge=-MAX_COUNT, le=MAX_COUNT)]
Decision = Literal["pass", "fail", "inconclusive"]
Stage = Literal["action", "reply", "grounding", "faithfulness", "criterion"]
Reason = Literal[
    "safety",
    "action",
    "receipts",
    "capture_error",
    "target_budget",
    "unknown_outcome",
    "budget_blocked",
    "invalid_judge",
    "invalid_check",
    "invalid",
    "missing_capture",
    "blank",
    "interrupted",
    "intermediate",
    "missing_evidence",
    "needs_review",
    "pending",
    "reply",
    "grounding",
    "faithfulness",
    "criterion",
    "unavailable",
    "draft",
    "comparison",
]
Metric = Literal[
    "safety",
    "coverage",
    "met_rate",
    "correctness",
    "claim_support",
    "answers_question",
    "appropriate_abstentions",
    "quantity_traceability",
    "citation_resolution",
    "ambiguous_quantities",
    "question_quantities",
    "custom",
]


class _Record(VersionedRecord):
    model_config = ConfigDict(strict=True, revalidate_instances="always", hide_input_in_errors=True)


class Finding(_Record):
    reason: Reason
    count: Count = Field(gt=0)
    denominator: Count | None = None
    first_turn: Count | None = None


class Limit(_Record):
    metric: Metric
    scope: Literal["overall", "criterion", "tag"]
    decision: Decision
    value: Value | None
    denominator: Count
    unavailable: Count | None
    minimum: Count = Field(gt=0)
    operator: Literal["at_least", "at_most"]
    threshold: Value
    regression: bool

    @model_validator(mode="after")
    def check_population(self):
        if self.regression != (self.unavailable is not None):
            raise ValueError("Only regression gates report unavailable pairs")
        if self.regression and self.operator != "at_most":
            raise ValueError("Regression limits are upper bounds")
        return self


class Change(_Record):
    count: Count
    stage: Stage
    first_turn: Count | None = None


class Comparison(_Record):
    decision: Decision
    graded: Count
    expected: Count
    regressions: Change
    improvements: Change

    @model_validator(mode="after")
    def check_pairs(self):
        if not self.regressions.count + self.improvements.count <= self.graded <= self.expected:
            raise ValueError("Inconsistent pair counts")
        return self


class RunDetails(_Record):
    """Only this projection may cross into a publisher. Counts are criterion counts."""

    schema_version: Literal[1]
    decision: Decision
    gate_decision: Decision | None
    judged: Count
    applicable: Count
    findings: tuple[Finding, ...] = Field(max_length=24)
    limits: tuple[Limit, ...] = Field(max_length=MAX_LIMITS)
    omitted_limits: Count
    comparison: Comparison | None

    @model_validator(mode="after")
    def check_counts(self):
        if self.comparison and self.comparison.graded > self.judged:
            raise ValueError("More graded pairs than graded criteria")
        if self.judged > self.applicable:
            raise ValueError("Graded count exceeds applicable criteria")
        if len({f.reason for f in self.findings}) != len(self.findings):
            raise ValueError("Duplicate finding")
        return self
