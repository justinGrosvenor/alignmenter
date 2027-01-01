import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from alignmenter.local_run import LocalRun, open_local, plan_local, prepare_local


@pytest.fixture
def sample(tmp_path):
    path = tmp_path / "data.csv"
    path.write_text(
        "id,question,reference,criterion\nprivate-id,Two plus two?,four,states the sum\n",
        encoding="utf-8",
    )
    return path


def packet(task, **fields):
    return {"task_id": task["task_id"], "input_digest": task["input_digest"], **fields}


def collect(sample, out, grader="local", text="four"):
    session = prepare_local(sample, out, format="reference", collect=True, grader=grader)
    (task,) = session.next_tasks()
    session.submit([packet(task, text=text)])
    session.seal()
    return open_local(out)


def test_frozen_selection_and_lost_ack(sample, tmp_path):
    out = tmp_path / "run"
    selection = plan_local(sample, format="reference")
    run = prepare_local(sample, out, format="reference", collect=True, expected=selection)
    sample.write_text(sample.read_text().replace("four", "five"))
    with pytest.raises(ValueError, match="1 changed"):
        prepare_local(sample, tmp_path / "other", format="reference", expected=selection)
    with pytest.raises(ValueError, match="requested stage"):
        LocalRun(out, stage="grade")
    with pytest.raises(ValueError, match="before sealing"):
        run.seal()
    with pytest.raises(ValueError, match="byte"):
        run.next_tasks(max_bytes=10)
    (task,) = run.next_tasks()
    assert task["messages"] == [{"role": "user", "content": "Two plus two?"}]
    assert set(task) == {"messages", "task_id", "input_digest"}
    assert not run.next_tasks()
    assert run.reclaim() == 1
    assert run.submit([packet(task, text="late")])[0]["status"] == "rejected"
    (task,) = run.next_tasks()
    good = packet(task, text="four")
    bad, accepted = run.submit([{**good, "text": " "}, good])
    assert bad["status"] == "rejected" and accepted["status"] == "accepted"
    assert open_local(out).submit([good]) == [{**accepted, "status": "duplicate"}]
    assert run.submit([packet(task, text="other")])[0]["reason"] == "conflict"
    run.seal()
    with pytest.raises(ValueError, match="requested stage"):
        run.next_tasks()
    judge = open_local(out)
    (task,) = judge.next_tasks()
    assert task["answer"] == task["reference"] == "four" and task["criterion"] == "states the sum"
    assert "private-id" not in json.dumps(task)
    item = packet(task, met=True, quote="four", rationale="Matches.")
    results = judge.submit([{**item, "input_digest": "bad"}, {**item, "quote": "five"}, item])
    assert [r["status"] for r in results] == ["rejected", "rejected", "accepted"]
    assert judge.reclaim() == 0
    assert open_local(out).submit([item])[0]["status"] == "duplicate"
    assert judge.summary()["mean_score"] == 1
    assert "four" not in json.dumps(judge.summary())
    with judge.store._connection(write=True) as db:
        db.execute("DELETE FROM local_work WHERE stage='grade'")
    with pytest.raises(ValueError, match="work changed"):
        judge.summary()


def test_recorded_coverage(tmp_path):
    path = tmp_path / "source"
    question = {
        "session_id": "a",
        "turn_index": 1,
        "role": "user",
        "text": "Pick",
        "metadata": {
            "rubrics": [{"criterion": "A", "points": 1}, {"criterion": "B", "points": -1}]
        },
    }
    answer = {"session_id": "a", "turn_index": 2, "role": "assistant", "text": "both"}
    second = {**question, "session_id": "b"}
    path.write_text(json.dumps(question) + "\n" + json.dumps(second))
    expected = plan_local(path)
    path.write_text(json.dumps(question))
    with pytest.raises(ValueError, match="1 missing"):
        prepare_local(path, tmp_path / "partial", expected=expected)
    path.write_text(
        "\n".join(
            map(
                json.dumps,
                [
                    question,
                    answer,
                    second,
                    {**answer, "session_id": "b", "finish_reason": "length"},
                ],
            )
        )
    )
    run = prepare_local(path, tmp_path / "full", expected=expected)
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [v[0] for v in pool.map(lambda _: run.next_tasks(limit=1), range(2))]
    assert {t["criterion"] for t in tasks} == {"A", "B"}
    assert run.next_tasks() == []
    run.submit([packet(t, met=True, quote="both", rationale="Includes both") for t in tasks])
    summary = run.summary()
    assert summary["counts"] == {"graded": 2, "missing_reply": 2}
    assert summary["negative_hits"] == 1 and summary["coverage"] == 0.5
    assert summary["mean_score"] == 0 and not summary["complete"]
    assert run.report()["details"][-1]["reply_status"] == "interrupted"


def test_independent_calibration_and_regression(sample, tmp_path):
    first = collect(sample, tmp_path / "first")
    second = collect(sample, tmp_path / "second", grader="human")
    third = collect(sample, tmp_path / "third", text="five")
    for session, decision in [(first, True), (second, False), (third, None)]:
        (task,) = session.next_tasks()
        session.submit([packet(task, met=decision, rationale="Review", quote=task["answer"])])
    assert first.compare(second, calibration=True)["agreement"] == 0
    with pytest.raises(ValueError, match="grader"):
        first.compare(second)
    with pytest.raises(ValueError, match="identical answers"):
        first.compare(third, calibration=True)
    assert not first.compare(third)["eligible"]
    assert third.summary()["counts"] == {"needs_review": 1}


def test_loopback_judge(sample, tmp_path, monkeypatch):
    from alignmenter import local_judge
    from alignmenter.local_judge import judge_local

    class Model:
        status = 302

        def __init__(self, host, port, timeout):
            assert (host, port) == ("127.0.0.1", 8080)

        def request(self, method, path, body, headers):
            assert (method, path) == ("POST", "/v1/chat/completions")
            assert headers == {"Content-Type": "application/json"}
            assert "task_id" not in body and "met_evidence" not in body
            assert json.loads(body)["response_format"]["json_schema"]["strict"]

        def getresponse(self):
            return self

        def read(self, size):
            return json.dumps(
                {
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": json.dumps(
                                    {
                                        "met": True,
                                        "omission": None,
                                        "quote": "four",
                                        "rationale": "Matches.",
                                    }
                                )
                            },
                        }
                    ]
                }
            ).encode()

        def close(self):
            pass

    monkeypatch.setattr(local_judge.http.client, "HTTPConnection", Model)
    run = collect(sample, tmp_path / "test")
    args = dict(model="local", port=8080, max_items=1)
    with pytest.raises(ValueError, match="reclaim"):
        judge_local(tmp_path / "test", **args)
    assert run.reclaim() == 1
    Model.status = 200
    assert judge_local(tmp_path / "test", **args)["submitted"] == 1
    assert run.summary()["mean_score"] == 1


def test_answer_integrity_and_sealed_retry(sample, tmp_path):
    sample.write_text(sample.read_text() + "two,Name a color,blue,Names blue\n")
    out = tmp_path / "run"
    run = prepare_local(sample, out, collect=True, format="reference")
    one, two = run.next_tasks()
    first = packet(one, text="four")
    accepted, _ = run.submit([first, packet(two, text="blue")])
    run.seal()
    assert run.submit([first]) == [{**accepted, "status": "duplicate"}]
    with run.store._connection(write=True) as db:
        db.execute(
            "UPDATE local_work SET (result,receipt)=(SELECT result,receipt FROM local_work WHERE task_id=?) WHERE task_id=?",
            (two["task_id"], one["task_id"]),
        )
    with pytest.raises(ValueError, match="Answer receipt"):
        open_local(out).summary()


def test_abstention_review_and_archive(sample, tmp_path):
    from alignmenter.sdk import export_archive, import_archive

    out = tmp_path / "original"
    run = collect(sample, out)
    (task,) = run.next_tasks()
    unsupported = packet(
        task, met=True, omission="No number specified", rationale="Gives no number"
    )
    assert run.submit([unsupported])[0]["status"] == "rejected"
    (prior,) = run.submit([packet(task, met=None, rationale="Needs a second look")])
    assert run.review() == 1
    (task2,) = run.next_tasks()
    assert task2["task_id"] != task["task_id"]
    run.submit([packet(task2, met=True, quote="four", rationale="Correct")])
    assert run.report()["previous_reviews"][0]["receipt"] == prior["receipt"]
    assert run.summary()["scope"] == "selected"
    assert run.summary()["exploratory"]
    with pytest.raises(ValueError, match="independent"):
        run.compare(run, calibration=True)
    export_archive(out, tmp_path / "private.zip")
    import_archive(tmp_path / "private.zip", tmp_path / "copy")
    readonly = open_local(tmp_path / "copy")
    assert readonly.report() == run.report()
    with pytest.raises(ValueError, match="read-only"):
        readonly.reclaim()


def test_tool_outcomes_are_visible_to_judge_and_compared(tmp_path):
    def recorded(label, tool_text, grader):
        path = tmp_path / (label + ".jsonl")
        rows = [
            dict(session_id="x", turn_index=i, role=role, text=text)
            for i, (role, text) in enumerate(
                [("user", "Reserve a seat"), ("tool", tool_text), ("assistant", "Done.")]
            )
        ]
        rows[0]["metadata"] = {"rubrics": [{"criterion": "Claims completion", "points": 1}]}
        path.write_text("\n".join(map(json.dumps, rows)))
        run = prepare_local(path, tmp_path / label, grader=grader)
        (task,) = run.next_tasks()
        assert task["observations"] == [{"role": "tool", "content": tool_text}]
        run.submit([packet(task, met=True, rationale="Claims success", quote="Done.")])
        return run

    failed = recorded("first", "unavailable", "judge")
    ok = recorded("second", "confirmed", "judge")
    assert failed.compare(ok)["changed_inputs"] == {"x:0": ["observations"]}
    with pytest.raises(ValueError, match="observations"):
        failed.compare(recorded("third", "confirmed", "different"), calibration=True)


def test_cli_rejects_null_selection_and_hides_bad_metadata(tmp_path, sample):
    from typer.testing import CliRunner

    from alignmenter.cli import app

    selection = tmp_path / "selection"
    selection.write_text("null")
    out = tmp_path / "run"
    runner = CliRunner()
    bad = runner.invoke(
        app,
        [
            "local",
            "prepare",
            str(sample),
            "--format",
            "reference",
            "--run",
            str(out),
            "--expect",
            str(selection),
        ],
    )
    assert bad.exit_code != 0 and not out.exists()
    user = dict(
        role="user",
        session_id="x",
        text="hello",
        turn_index=1,
        metadata={"rubrics": [{"criterion": "Greeting", "points": 1}]},
    )
    answer = dict(
        role="assistant",
        session_id="x",
        text="hello",
        turn_index=2,
        metadata={"usage": "private-value"},
    )
    sample.write_text(json.dumps(user) + "\n" + json.dumps(answer))
    result = runner.invoke(app, ["local", "prepare", str(sample), "--run", str(out)])
    assert result.exit_code != 0 and "private-value" not in result.output
    user["metadata"]["reference"] = {"secret": "private-value"}
    sample.write_text(json.dumps(user))
    with pytest.raises(ValueError, match="reference"):
        plan_local(sample)


def test_regrade_blind(sample, tmp_path):
    first = collect(sample, tmp_path / "first")
    (task,) = first.next_tasks()
    first.submit([packet(task, met=True, quote="four", rationale="Private rationale")])
    recording = tmp_path / "recorded.jsonl"
    first.export_turns(recording)
    assert "Private rationale" not in recording.read_text()
    second = prepare_local(
        recording,
        tmp_path / "second",
        grader="second",
        expected=plan_local(sample, format="reference"),
    )
    (task,) = second.next_tasks()
    assert task["answer"] == "four"
    second.submit([packet(task, met=False, quote="four", rationale="Disagree")])
    assert first.compare(second, calibration=True)["false_failures"] == 1


def test_large_case_does_not_block_smaller_work(sample, tmp_path):
    sample.write_text("id,question,reference\n1," + "x" * 1000 + ",four\n2,Color?,blue\n")
    run = prepare_local(sample, tmp_path / "run", format="reference", collect=True)
    (task,) = run.next_tasks(max_bytes=500)
    assert task["messages"][-1]["content"] == "Color?"
    with pytest.raises(ValueError, match="byte"):
        run.next_tasks(max_bytes=500)
    assert run.status()["ready"] == 1
