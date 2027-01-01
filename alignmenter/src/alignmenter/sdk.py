"""Public 0.3 SDK: application adapters, frozen evaluations, review, and release checks."""

from __future__ import annotations

from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from alignmenter.evaluators.custom import DeterministicEvaluator, EvaluatorContext
    from alignmenter.execution.archive import export_archive, import_archive
    from alignmenter.execution.comparison import compare_saved
    from alignmenter.execution.evaluation import evaluate_saved, evaluation_summary
    from alignmenter.execution.recovery import resume_capture
    from alignmenter.execution.review import (
        export_review,
        import_review,
        promote_regression,
        qualification_report,
    )
    from alignmenter.execution.suite import load_suite, run_suite
    from alignmenter.local_run import LocalRun, open_local, plan_local, prepare_local
    from alignmenter.providers.base import ChatResponse
    from alignmenter.providers.callable import CallableProvider, CaptureTarget
    from alignmenter.providers.durable_judge import CallableJudge, ChatCompletionJudge
    from alignmenter.reporting.durable import export_evaluation
    from alignmenter.reporting.run_details import run_details
    from alignmenter.reporting.slack import render_slack_fragment
    from alignmenter.schemas.evaluation import (
        Criterion,
        EvaluationSpec,
        JudgeBudget,
        JudgeContract,
        JudgeReply,
        JudgeRequest,
    )
    from alignmenter.schemas.execution import RecoveryContract, content_digest
    from alignmenter.schemas.gates import GatePolicy, MetricGate, RegressionGate
    from alignmenter.schemas.metrics import EvaluatorDescriptor, MetricDescriptor, MetricSample
    from alignmenter.schemas.run_details import RunDetails
    from alignmenter.schemas.scoring import CustomAssessment, SourceQuote
    from alignmenter.schemas.suite import SuiteSpec

_MODULES = {
    "alignmenter.local_run": ("LocalRun", "open_local", "plan_local", "prepare_local"),
    "alignmenter.evaluators.custom": ("DeterministicEvaluator", "EvaluatorContext"),
    "alignmenter.execution.archive": ("export_archive", "import_archive"),
    "alignmenter.execution.comparison": ("compare_saved",),
    "alignmenter.execution.evaluation": ("evaluate_saved", "evaluation_summary"),
    "alignmenter.execution.recovery": ("resume_capture",),
    "alignmenter.execution.review": ("export_review", "import_review", "promote_regression", "qualification_report"),
    "alignmenter.execution.suite": ("load_suite", "run_suite"),
    "alignmenter.providers.base": ("ChatResponse",),
    "alignmenter.providers.callable": ("CallableProvider", "CaptureTarget"),
    "alignmenter.providers.durable_judge": ("CallableJudge", "ChatCompletionJudge"),
    "alignmenter.reporting.durable": ("export_evaluation",),
    "alignmenter.reporting.run_details": ("run_details",),
    "alignmenter.reporting.slack": ("render_slack_fragment",),
    "alignmenter.runner": ("RunConfig", "Runner"),
    "alignmenter.schemas.evaluation": ("Criterion", "EvaluationSpec", "JudgeBudget", "JudgeContract", "JudgeReply", "JudgeRequest"),
    "alignmenter.schemas.execution": ("RecoveryContract", "content_digest"),
    "alignmenter.schemas.gates": ("GatePolicy", "MetricGate", "RegressionGate"),
    "alignmenter.schemas.metrics": ("EvaluatorDescriptor", "MetricDescriptor", "MetricSample"),
    "alignmenter.schemas.run_details": ("RunDetails",),
    "alignmenter.schemas.scoring": ("CustomAssessment", "SourceQuote"),
    "alignmenter.schemas.suite": ("SuiteSpec",),
}
_EXPORTS = {name: module for module, names in _MODULES.items() for name in names}

__all__ = [
    "LocalRun", "open_local", "plan_local", "prepare_local",
    "CallableJudge", "CallableProvider", "CaptureTarget", "ChatCompletionJudge", "ChatResponse", "Criterion",
    "CustomAssessment", "DeterministicEvaluator", "EvaluationSpec", "EvaluatorContext", "EvaluatorDescriptor",
    "GatePolicy", "JudgeBudget", "JudgeContract", "JudgeReply", "JudgeRequest", "MetricDescriptor", "MetricGate",
    "MetricSample", "RecoveryContract", "RegressionGate", "SourceQuote", "SuiteSpec", "capture_run",
    "compare_saved", "content_digest", "evaluate_saved", "evaluation_summary", "export_archive", "export_evaluation",
    "export_review", "import_archive", "import_review", "load_suite", "promote_regression", "qualification_report",
    "resume_capture", "run_suite", "run_details", "render_slack_fragment", "RunDetails",
]


def __getattr__(name: str):
    if name not in _EXPORTS:
        raise AttributeError(name)
    value = getattr(import_module(_EXPORTS[name]), name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(globals().keys() | _EXPORTS.keys())


def capture_run(dataset, *, out_dir=Path("reports"), persona=None, target: CaptureTarget | None = None,
                max_target_calls=None, label="alignmenter_run"):
    """Capture a recorded dataset or an explicit application target without running scorers."""
    from alignmenter.runner import RunConfig, Runner

    return Runner(RunConfig(model=target.model if target else "recorded", dataset_path=Path(dataset),
                            persona_path=Path(persona or ""), report_out_dir=Path(out_dir), run_id=label,
                            max_target_calls=max_target_calls), scorers=[],
                  provider=target.provider if target else None).capture()
