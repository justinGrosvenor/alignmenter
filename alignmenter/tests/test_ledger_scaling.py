"""Reservation accounting across transactions, writers, and saved capture retries."""

import json
import multiprocessing
import sqlite3
from uuid import uuid4

import pytest

from alignmenter.execution.evaluation import evaluate_saved
from alignmenter.execution.recovery import ResumeError, resume_capture
from alignmenter.providers.base import ChatResponse
from alignmenter.schemas.evaluation import (
    EvaluationManifest,
    JudgeBudget,
    JudgeCall,
    JudgeReply,
    JudgeRequest,
)
from alignmenter.schemas.execution import content_digest
from alignmenter.storage import evaluations
from alignmenter.storage.evaluations import BudgetBlocked, EvaluationStore
from alignmenter.storage.runs import RunStore

from .test_capture_recovery import adapter, target
from .test_durable_evaluations import Judge, captured, spec
from .test_durable_execution import make_runner


def ledger(root, *, calls=5, cost=30):
    root.mkdir(exist_ok=True)
    store = EvaluationStore(captured(root))
    contract = Judge(upper=10).contract
    manifest = EvaluationManifest(
        run_id=store.manifest().id, identity=content_digest("fixture"), spec=spec(),
        judge=contract, inputs_digest=content_digest([]), package_version="fixture",
    )
    store.initialize(manifest, [], JudgeBudget(max_calls=calls, max_cost_micros=cost))
    return store, contract


def request(prompt):
    return JudgeRequest(system="fixture", prompt=prompt)


def reply(cost):
    return JudgeReply(text="saved", finish_reason="stop", actual_cost_micros=cost)


def compete(run_dir, contract, barrier, name):
    store = EvaluationStore(run_dir)
    assert store.reserve(request(name), contract)[1]
    barrier.wait(timeout=30)
    try:
        assert store.reserve(request(name + "-last"), contract)[1]
    except BudgetBlocked:
        pass


@pytest.mark.parametrize(("calls", "cost"), [(3, None), (5, 30)])
def test_warm_processes_cannot_both_spend_last_reservation(tmp_path, calls, cost):
    store, contract = ledger(tmp_path, calls=calls, cost=cost)
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(2)
    child = ctx.Process(target=compete, args=(store.run_dir, contract, barrier, "child"))
    child.start()
    try:
        compete(store.run_dir, contract, barrier, "parent")
        child.join(timeout=30)
        assert child.exitcode == 0
    finally:
        if child.is_alive():
            child.kill()
            child.join()
    saved = store.calls()
    assert len(saved) == 3
    assert sum(c.request.prompt.endswith("-last") for c in saved) == 1
    assert store.budget_summary()["accounted_cost_micros"] == 30


def test_external_finish_releases_only_known_cost_and_retry_stays_charged(tmp_path):
    store, contract = ledger(tmp_path, cost=20)
    other = EvaluationStore(store.run_dir)
    first, _ = store.reserve(request("first"), contract)
    second, _ = store.reserve(request("second"), contract)
    with pytest.raises(BudgetBlocked, match="cost budget"):
        store.reserve(request("third"), contract)
    other.finish_call(first.id, reply=reply(0))
    third, fresh = store.reserve(request("third"), contract)
    assert fresh
    store.finish_call(second.id, invalid=True, exception_type="ValueError")
    other.abandon_calls()
    saved, fresh = store.reserve(third.request, contract)
    assert not fresh and saved.id == third.id and saved.status == "unknown_outcome"
    with pytest.raises(BudgetBlocked, match="cost budget"):
        store.reserve(request("fourth"), contract)
    summary = store.budget_summary()
    assert summary["reserved_calls"] == 3
    assert summary["calls_with_unknown_actual_cost"] == 2
    assert summary["accounted_cost_micros"] == 20


def test_failed_commit_does_not_spend_last_call(tmp_path):
    store, contract = ledger(tmp_path, calls=1)
    # Force a failure at COMMIT, after both the call and its event were inserted.
    with store.transaction(write=True) as db:
        db.execute("CREATE TABLE probe (id TEXT REFERENCES judge_calls(id) DEFERRABLE INITIALLY DEFERRED)")
        db.execute("""
            CREATE TRIGGER reject_call AFTER INSERT ON judge_calls
            WHEN NEW.payload LIKE '%reject-me%'
            BEGIN INSERT INTO probe VALUES ('missing'); END
        """)
    with pytest.raises(sqlite3.IntegrityError):
        store.reserve(request("reject-me"), contract)
    assert store.calls() == []
    assert store.reserve(request("allowed"), contract)[1]
    assert store.budget_summary()["reserved_calls"] == 1


def test_warm_writer_respects_read_only_archive_marker(tmp_path):
    store, contract = ledger(tmp_path)
    store.reserve(request("first"), contract)
    with store.transaction(write=True) as db:
        db.execute("CREATE TABLE imported_archive (id TEXT)")
    with pytest.raises(ValueError, match="read-only"):
        store.reserve(request("second"), contract)
    assert len(store.calls()) == 1


def test_imported_bound_violation_blocks_fresh_calls_without_spending_budget(tmp_path):
    source, contract = ledger(tmp_path / "source")
    call, _ = source.reserve(request("over"), contract)
    source.finish_call(call.id, reply=reply(11))
    store, _ = ledger(tmp_path / "destination")
    store.reserve(request("local"), contract)
    store.reuse_judge_calls(source.run_dir)
    assert not store.reserve(call.request, contract)[1]
    with pytest.raises(BudgetBlocked, match="declared cost bound"):
        store.reserve(request("new"), contract)
    summary = store.budget_summary()
    assert summary["cost_bound_violations"] == summary["imported_cache_calls"] == 1
    assert summary["reserved_calls"] == 1 and summary["accounted_cost_micros"] == 10

    with store.transaction(write=True) as db:
        raw = db.execute("SELECT payload FROM judge_cache_imports").fetchone()[0]
        certificate = json.loads(raw)
        certificate["source_calls_digest"] = "0" * 64
        db.execute("UPDATE judge_cache_imports SET payload=?,digest=?",
                   (json.dumps(certificate), content_digest(certificate)))
    with pytest.raises(ValueError, match="provenance"):
        store.reserve(request("new"), contract)


@pytest.mark.parametrize("table", ["judge_calls", "judge_budget"])
def test_warm_reservation_rejects_changed_digest(tmp_path, table):
    store, contract = ledger(tmp_path)
    store.reserve(request("first"), contract)
    with store.transaction(write=True) as db:
        db.execute(f"UPDATE {table} SET digest=?", ("0" * 64,))
    before = store.path.read_bytes()
    with pytest.raises(ValueError, match="digest mismatch"):
        store.reserve(request("second"), contract)
    assert store.path.read_bytes() == before


def test_unique_grading_decodes_linear_number_of_calls(tmp_path, monkeypatch):
    count = 40
    run = captured(tmp_path, records=[
        {"session_id": str(i), "role": "assistant", "text": f"answer {i}"} for i in range(count)
    ])
    decoded = 0
    decode = evaluations._decode

    def count_rows(model, row):
        nonlocal decoded
        decoded += model is JudgeCall
        return decode(model, row)

    monkeypatch.setattr(evaluations, "_decode", count_rows)
    judge = Judge()
    evaluate_saved(run, spec(), judge, budget=JudgeBudget(max_calls=count))
    assert len(judge.calls) == count
    assert decoded <= 3 * count


def test_recovery_checks_earlier_retry_identity_before_dispatch(tmp_path):
    calls = []

    def chat(messages, *, request_id):
        calls.append(request_id)
        if len(calls) == 1:
            return ChatResponse(text="first")
        raise TimeoutError()

    provider = adapter(chat)
    runner = make_runner(tmp_path, provider)
    with pytest.raises(TimeoutError):
        runner.capture()
    with pytest.raises(TimeoutError):
        resume_capture(runner.run_dir, targets=target(provider))
    store = RunStore(runner.run_dir)
    previous = store.attempts()[1].model_dump(mode="json")
    previous["request_id"] = str(uuid4())
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE attempts SET payload=? WHERE id=?", (json.dumps(previous), previous["id"]))
    before = store.path.read_bytes()
    with pytest.raises(ResumeError, match="request identity"):
        resume_capture(runner.run_dir, targets=target(provider))
    assert len(calls) == 3 and store.path.read_bytes() == before
