"""Exercise the stdio frontend against the SDK and an in-memory local run."""

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from alignmenter import mcp_server
from alignmenter.schemas.execution import canonical_json_bytes

ANSWER = {"task_id": "a", "input_digest": "one", "text": "A response"}
GRADE = {
    "task_id": "g",
    "input_digest": "two",
    "met": None,
    "rationale": "Unclear",
    "quote": None,
    "omission": None,
}


class FakeRun:
    def __init__(self, path: Path, *, stage: str):
        self.path = path
        self.stage = stage
        self.pending = []
        self.requests = []
        self.submitted = []

    def status(self):
        return {"run_id": self.path.name, "expected": 3}

    def next_tasks(self, limit, max_bytes):
        self.requests.append((limit, max_bytes))
        # Deliberately over-return to exercise the frontend's own limits.
        return self.pending

    def submit(self, items):
        self.submitted.extend(items)
        return [{"task_id": item["task_id"], "accepted": True} for item in items]

    def summary(self):
        return {"completed": len(self.submitted)}


@pytest.fixture
def launch(monkeypatch):
    sdk = pytest.importorskip("mcp.server.fastmcp")
    servers = []
    runs = []

    def open_run(path, *, stage):
        run = FakeRun(path, stage=stage)
        runs.append(run)
        return run

    def capture(server, *, transport):
        assert transport == "stdio"
        servers.append(server)

    monkeypatch.setitem(sys.modules, "alignmenter.local_run", SimpleNamespace(LocalRun=open_run))
    monkeypatch.setattr(sdk.FastMCP, "run", capture)

    def start(stage, *options):
        argv = ["alignmenter-mcp", "--run", "prepared", "--stage", stage, *options]
        monkeypatch.setattr(sys, "argv", argv)
        mcp_server.main()
        run = runs.pop()
        assert (run.path, run.stage) == (Path("prepared"), stage)
        return servers.pop(), run

    return start


def call(server, name, **arguments):
    _, structured = asyncio.run(server.call_tool(name, arguments))
    return structured


@pytest.mark.parametrize(("stage", "item"), [("answer", ANSWER), ("grade", GRADE)])
def test_stage_tools_and_submission(launch, stage, item, capsys):
    server, run = launch(stage)
    tools = {tool.name: tool.inputSchema for tool in asyncio.run(server.list_tools())}
    assert set(tools) == {"status", "next", "submit", "summary"}
    assert all(schema["additionalProperties"] is False for schema in tools.values())
    assert not tools["status"]["properties"] and not tools["summary"]["properties"]
    assert set(tools["next"]["properties"]) == {"limit"}
    assert set(tools["submit"]["properties"]) == {"items"}
    (schema,) = tools["submit"]["$defs"].values()
    assert set(schema["properties"]) == set(schema["required"]) == set(item)
    assert schema["additionalProperties"] is False
    assert call(server, "status") == {
        "run_id": "prepared",
        "stage": stage,
        "expected": 3,
        "batch": 2,
        "remaining_items": 10,
        "remaining_bytes": 32768,
    }
    assert not run.requests
    assert call(server, "submit", items=[item]) == {
        "results": [{"task_id": item["task_id"], "accepted": True}]
    }
    assert run.submitted == [item]
    assert call(server, "summary") == {"completed": 1}
    assert capsys.readouterr().out == ""


def test_grade_batch_defers_evidence_rules_to_service(launch, monkeypatch):
    server, run = launch("grade", "--batch", "3")
    items = [
        {**GRADE, "task_id": "a", "met": True, "quote": "Evidence"},
        {**GRADE, "task_id": "b", "met": False, "omission": "Missing detail"},
        {**GRADE, "task_id": "c", "met": True},
    ]
    results = [
        {"task_id": "a", "accepted": True},
        {"task_id": "b", "accepted": True},
        {"task_id": "c", "accepted": False, "reason": "missing_quote"},
    ]

    def submit(batch):
        assert batch == items
        return results

    monkeypatch.setattr(run, "submit", submit)
    assert call(server, "submit", items=items) == {"results": results}


def test_distinct_disclosure_and_restart(launch):
    server, run = launch("answer", "--max-items", "3")
    a, b, c, d = [{"task_id": key} for key in "abcd"]
    run.pending = [a, b, c, d]
    assert call(server, "next", limit=1) == {"tasks": [a]}
    assert call(server, "next") == {"tasks": [a, b]}
    assert call(server, "status")["remaining_items"] == 1
    run.pending = [c, d]
    assert call(server, "next") == {"tasks": [c]}
    assert call(server, "next") == {"tasks": []}
    size = len(canonical_json_bytes(a))
    assert run.requests == [(1, 32768), (2, 32768 - size), (1, 32768 - 2 * size)]
    new_server, _ = launch("answer", "--max-items", "3")
    assert call(new_server, "status")["remaining_items"] == 3


def test_byte_limit_counts_utf8_once_and_never_truncates(launch):
    a = {"task_id": "a", "prompt": "é"}
    b = {"task_id": "b", "prompt": "🌊"}
    size = len(canonical_json_bytes(a))
    server, run = launch("grade", "--max-bytes", str(2 * size))
    run.pending = [a, b]
    assert call(server, "next") == {"tasks": [a]}
    assert call(server, "next") == {"tasks": [a]}
    assert call(server, "status")["remaining_bytes"] == size
    run.pending = [{**a, "task_id": "c"}]
    assert call(server, "next") == {"tasks": run.pending}
    assert call(server, "status")["remaining_bytes"] == 0
    assert call(server, "next") == {"tasks": []}


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("status", {"path": "private"}),
        ("next", {"limit": 0}),
        ("next", {"limit": 3}),
        ("next", {"limit": True}),
        ("submit", {"items": []}),
        ("submit", {"items": json.dumps([GRADE])}),
        ("submit", {"items": [GRADE] * 3}),
        ("submit", {"items": [ANSWER]}),
        ("submit", {"items": [{**GRADE, "text": "private"}]}),
        ("submit", {"items": [{**GRADE, "met": "true"}]}),
        ("submit", {"items": [{**GRADE, "input_digest": 1}]}),
        ("submit", {"items": [GRADE], "stage": "answer"}),
    ],
)
def test_invalid_inputs_never_reach_service(launch, name, arguments):
    server, run = launch("grade")
    from mcp.server.fastmcp.exceptions import ToolError

    with pytest.raises(ToolError) as error:
        call(server, name, **arguments)
    assert "private" not in str(error.value)
    assert not run.requests and not run.submitted


def test_service_exception_keeps_case_text_private(launch, monkeypatch):
    server, run = launch("answer")
    from mcp.server.fastmcp.exceptions import ToolError

    def fail(items):
        raise ValueError(items[0]["text"])

    monkeypatch.setattr(run, "submit", fail)
    with pytest.raises(ToolError, match="ValueError") as error:
        call(server, "submit", items=[ANSWER])
    assert ANSWER["text"] not in str(error.value)


def test_missing_optional_sdk(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", None)
    monkeypatch.setattr(sys, "argv", ["alignmenter-mcp", "--run", "prepared", "--stage", "answer"])
    with pytest.raises(SystemExit) as error:
        mcp_server.main()
    assert error.value.code == 2
    assert "alignmenter[mcp]" in capsys.readouterr().err


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--stage", "grade"],
        ["--run", "prepared"],
        ["--run", "prepared", "--stage", "other"],
        *[
            ["--run", "prepared", "--stage", "answer", option, value]
            for option, value in [
                ("--batch", "0"),
                ("--batch", "11"),
                ("--max-items", "-1"),
                ("--max-bytes", "0"),
                ("--transport", "http"),
            ]
        ],
    ],
)
def test_invalid_launch_arguments(monkeypatch, args):
    monkeypatch.setattr(sys, "argv", ["alignmenter-mcp", *args])
    with pytest.raises(SystemExit) as error:
        mcp_server.main()
    assert error.value.code == 2
