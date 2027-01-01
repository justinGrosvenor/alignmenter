"""Offline tests for strict local corpus loading."""

import json

import pytest

from alignmenter.importers.healthbench import healthbench_to_records
from alignmenter.local_corpus import load_corpus


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


def turn(index, role, text, sid="private", **metadata):
    return dict(session_id=sid, turn_index=index, role=role, text=text, metadata=metadata)


def target(index=1, sid="private"):
    return turn(index, "user", "private question", sid, rubrics=[{"criterion": "ok", "points": 1}])


def healthbench(pid="private"):
    return {
        "prompt_id": pid,
        "prompt": [
            {"role": "user", "content": "private history"},
            {"role": "assistant", "content": "prior answer"},
            {"role": "user", "content": "follow up"},
        ],
        "example_tags": ["category"],
        "rubrics": [
            {"criterion": "helpful", "points": 2.5},
            {"criterion": "misleading", "points": -3, "tags": ["error"]},
        ],
    }


def test_healthbench_keeps_history_and_signed_rubrics(tmp_path):
    row = healthbench()
    path = write_rows(tmp_path / "data", [row])
    records = load_corpus(path, format="healthbench")
    assert records == healthbench_to_records(row)
    assert [r["text"] for r in records] == ["private history", "prior answer", "follow up"]
    assert records[-1]["metadata"]["rubrics"] == row["rubrics"]
    assert all("metadata" not in r for r in records[:-1])


@pytest.mark.parametrize(
    "reply",
    [
        [],
        [turn(9, "assistant", "recorded")],
        [turn(9, "assistant", "  ")],
        [turn(9, "assistant", "", reply_status="silence")],
        [turn(9, "assistant", "partial", finish_reason="length")],
        [turn(9, "assistant", "", tool_calls=[{}]), turn(10, "tool", "result")],
    ],
)
def test_native_preserves_targets_and_optional_replies(tmp_path, reply):
    rows = [
        turn(0, "system", "instructions"),
        target(1),
        turn(2, "assistant", "prior answer"),
        turn(4, "assistant", "correction"),
        dict(target(7), tags=["group:a"], persona_id="agent"),
        *reply,
    ]
    path = write_rows(tmp_path / "data", reversed(rows))
    assert load_corpus(path, format="turns") == rows


@pytest.mark.parametrize(
    "suffix,value", [("", ""), (",criterion", ""), (",criterion", ","), (",criterion", ",Check")]
)
def test_reference_is_evaluator_only(tmp_path, suffix, value):
    path = tmp_path / "data.csv"
    path.write_text(f'id,question,reference{suffix}\na,"Why, exactly?","private\nanswer"{value}\n')
    [row] = load_corpus(path, format="reference")
    assert row["session_id"] == "reference:a"
    assert row["role"] == "user" and row["turn_index"] == 1
    assert row["text"] == "Why, exactly?"
    assert row["metadata"].pop("reference") == "private\nanswer"
    assert "private" not in json.dumps(row)
    [rubric] = row["metadata"]["rubrics"]
    assert rubric["points"] == 1
    if value == ",Check":
        assert rubric["criterion"] == "Check"
    else:
        assert "reference" in rubric["criterion"].lower()


@pytest.mark.parametrize("fmt", ["healthbench", "turns"])
@pytest.mark.parametrize(
    "bad",
    [
        None,
        [],
        "private",
        [None],
        [{"criterion": "  ", "points": 1}],
        [{"criterion": "private"}],
        [{"criterion": "private", "points": 1, "tags": [""]}],
    ],
)
def test_invalid_rubrics_are_not_skipped(tmp_path, fmt, bad):
    row = healthbench() if fmt == "healthbench" else target()
    container = row if fmt == "healthbench" else row["metadata"]
    container["rubrics"] = container["rubrics"] + bad if isinstance(bad, list) and bad else bad
    path = write_rows(tmp_path / "data", [row])
    with pytest.raises(ValueError, match="row 1") as exc:
        load_corpus(path, format=fmt)
    assert "private" not in str(exc.value)


@pytest.mark.parametrize("fmt", ["healthbench", "turns"])
@pytest.mark.parametrize(
    "points", [True, False, "1", None, [], 10**400, float("nan"), float("inf"), -float("inf")]
)
def test_weights_are_strict_even_after_limit(tmp_path, fmt, points):
    if fmt == "healthbench":
        rows = [healthbench("a"), healthbench()]
        rows[-1]["rubrics"][-1]["points"] = points
    else:
        rows = [target(sid="a"), target()]
        rows[-1]["metadata"]["rubrics"][0]["points"] = points
    path = write_rows(tmp_path / "data", rows)
    with pytest.raises(ValueError, match="row 2.*points") as exc:
        load_corpus(path, format=fmt, limit=1)
    assert "private" not in str(exc.value)


@pytest.mark.parametrize(
    "row",
    [
        {"prompt": []},
        {"prompt": [{"role": "assistant", "content": "private"}]},
        {"prompt": [{"role": [], "content": "private"}]},
        {"prompt": [{"role": "user", "content": " "}]},
        {"example_tags": "private"},
        {"prompt_id": " "},
        {"prompt_id": 5},
    ],
)
def test_healthbench_rejects_bad_source(tmp_path, row):
    path = write_rows(tmp_path / "data", [healthbench() | row])
    with pytest.raises(ValueError, match="row 1") as exc:
        load_corpus(path, format="healthbench")
    assert "private" not in str(exc.value)


@pytest.mark.parametrize("bad", [None, True, -1, 1, 2.5, "2"])
def test_native_rejects_ambiguous_indices(tmp_path, bad):
    path = write_rows(tmp_path / "data", [target(), turn(bad, "assistant", "private")])
    with pytest.raises(ValueError, match="row 2.*turn_index"):
        load_corpus(path, format="turns")


@pytest.mark.parametrize(
    "row",
    [
        turn(1, "user", "no target"),
        turn(1, "assistant", "private"),
        target() | {"session_id": " "},
        target() | {"role": "private"},
        target() | {"role": "assistant"},
        target() | {"tags": [1]},
        target() | {"text": " "},
        target() | {"metadata": []},
        {k: v for k, v in target().items() if k != "turn_index"},
    ],
)
def test_native_requires_valid_target_in_each_session(tmp_path, row):
    path = write_rows(tmp_path / "data", [target(sid="a"), row])
    with pytest.raises(ValueError, match="row 2") as exc:
        load_corpus(path, format="turns", limit=1)
    assert "private" not in str(exc.value)


@pytest.mark.parametrize("bad", [b'{"private":', b'{"a":1,"a":2}', b"[]", b"\xff", b"\n"])
def test_bad_jsonl_has_safe_line_number(tmp_path, bad):
    path = tmp_path / "data"
    path.write_bytes(json.dumps(target()).encode() + b"\n" + bad)
    with pytest.raises(ValueError, match="row 2") as exc:
        load_corpus(path, format="turns")
    assert "private" not in str(exc.value)


@pytest.mark.parametrize("token", ["NaN", "1e999", "-Infinity"])
def test_nonfinite_metadata_is_rejected_before_serialization(tmp_path, token):
    path = tmp_path / "data"
    path.write_text(json.dumps(target() | {"extra": "number"}).replace('"number"', token))
    with pytest.raises(ValueError, match="row 1.*finite"):
        load_corpus(path, format="turns")


@pytest.mark.parametrize(
    "text,number",
    [
        ("id,question,private\n", 1),
        ("id,question,reference,id\n", 1),
        ("id,question,reference\nprivate,q,\n", 2),
        ("id,question,reference\n,q,private\n", 2),
        ("id,question,reference\nprivate,q\n", 2),
        ("id,question,reference\nprivate,q,a,extra\n", 2),
        ('id,question,reference\nprivate,"oops,a\n', 2),
        ('id,question,reference\nprivate,"q\nq",a\nprivate,q,b\n', 4),
    ],
)
def test_reference_rejects_bad_rows_without_echo(tmp_path, text, number):
    path = tmp_path / "data"
    path.write_text(text)
    with pytest.raises(ValueError, match=f"row {number}") as exc:
        load_corpus(path, format="reference")
    assert "private" not in str(exc.value)


@pytest.mark.parametrize("second", [healthbench(), healthbench() | {"example_tags": ["other"]}])
def test_duplicate_id_is_an_error_even_for_identical_rows(tmp_path, second):
    path = write_rows(tmp_path / "data", [healthbench(), second])
    with pytest.raises(ValueError, match="row 2.*duplicate") as exc:
        load_corpus(path, format="healthbench")
    assert "private" not in str(exc.value)


def test_sample_is_stable_and_whole_across_reordered_native_turns(tmp_path):
    rows = [row for sid in "abcdefghij" for row in (target(1, sid), turn(2, "assistant", "a", sid))]
    path = write_rows(tmp_path / "data", rows)
    sample = load_corpus(path, format="turns", limit=3, seed=7)
    selected = {r["session_id"] for r in sample}
    assert len(selected) == 3
    assert sample == [r for r in rows if r["session_id"] in selected]
    write_rows(path, reversed(rows))
    assert load_corpus(path, format="turns", limit=3, seed=7) == sample
    assert load_corpus(path, format="turns", limit=3, seed=8) != sample
    assert load_corpus(path, format="turns", limit=99) == rows


@pytest.mark.parametrize("limit", [0, -1, True, 1.5])
def test_invalid_limit(tmp_path, limit):
    with pytest.raises(ValueError, match="limit"):
        load_corpus(tmp_path / "data", format="turns", limit=limit)


@pytest.mark.parametrize(
    "fmt,text,number",
    [("turns", "", 1), ("healthbench", "", 1), ("reference", "id,question,reference\n", 2)],
)
def test_empty_corpus(tmp_path, fmt, text, number):
    path = tmp_path / "data"
    path.write_text(text)
    with pytest.raises(ValueError, match=f"row {number}.*empty"):
        load_corpus(path, format=fmt)


def test_invalid_options_fail_before_read(tmp_path):
    with pytest.raises(ValueError, match="format"):
        load_corpus(tmp_path / "data", format="unknown")
    with pytest.raises(ValueError, match="seed"):
        load_corpus(tmp_path / "data", format="turns", seed=True)
