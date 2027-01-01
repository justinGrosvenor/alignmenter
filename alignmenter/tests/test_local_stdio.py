"""Round trip through the installed CLI and two independent MCP processes."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest


def test_interactive_workflow(tmp_path):
    mcp = pytest.importorskip("mcp")
    from mcp.client.stdio import stdio_client

    scripts = Path(sys.executable).parent

    def cli(*args, status=0):
        result = subprocess.run(
            [scripts / "alignmenter", "local", *args],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert result.returncode == status, result.stderr
        return json.loads(result.stdout)

    raw = {
        "prompt_id": "private",
        "prompt": [
            {"role": "user", "content": "Choose a color."},
            {"role": "assistant", "content": "Blue."},
            {"role": "user", "content": "Repeat it."},
        ],
        "rubrics": [{"criterion": "Repeats blue", "points": 2}],
    }
    (tmp_path / "input.jsonl").write_text(json.dumps(raw))
    common = ["input.jsonl", "--format", "healthbench", "--limit", "1", "--seed", "7"]
    assert cli("plan", *common, "--out", "cases.json")["cases"] == 1
    assert (
        cli(
            "prepare",
            *common,
            "--collect",
            "--run",
            "run",
            "--expect",
            "cases.json",
            "--target",
            "target-test",
            "--grader",
            "grader-test",
        )["stage"]
        == "answer"
    )

    async def work(stage):
        server = mcp.StdioServerParameters(
            command=str(scripts / "alignmenter-mcp"),
            args=["--run", str(tmp_path / "run"), "--stage", stage, "--max-items", "1"],
        )
        async with (
            stdio_client(server) as (reader, writer),
            mcp.ClientSession(reader, writer) as client,
        ):
            await client.initialize()
            assert {t.name for t in (await client.list_tools()).tools} == {
                "status",
                "next",
                "submit",
                "summary",
            }

            async def call(name, **args):
                result = await client.call_tool(name, args)
                assert not result.isError, result.content
                return result.structuredContent

            (task,) = (await call("next"))["tasks"]
            assert "private" not in json.dumps(task)
            assert task["messages"] == raw["prompt"]
            assert not (await call("next"))["tasks"]
            item = {key: task[key] for key in ("task_id", "input_digest")}
            if stage == "answer":
                assert set(task) == set(item) | {"messages"}
                item["text"] = "Blue."
            else:
                assert task["answer"] == "Blue." and task["criterion"] == "Repeats blue"
                item.update(
                    met=True, quote="Blue.", omission=None, rationale="Reproduces the color."
                )
            (accepted,) = (await call("submit", items=[item]))["results"]
            assert accepted["status"] == "accepted"
            (retry,) = (await call("submit", items=[item]))["results"]
            assert retry == {**accepted, "status": "duplicate"}
            assert (await call("status"))["submitted"] == 1
            assert "Blue" not in json.dumps(await call("summary"))

    asyncio.run(asyncio.wait_for(work("answer"), timeout=30))
    assert cli("seal", "run")["stage"] == "grade"
    assert not cli("report", "run", "--require-complete", status=1)["complete"]
    asyncio.run(asyncio.wait_for(work("grade"), timeout=30))
    assert cli("report", "run", "--require-complete")["mean_score"] == 1
    assert cli("report", "run", "--details")["config"]["grader"] == "grader-test"
