"""Strict, offline normalization of local evaluation corpora."""

from __future__ import annotations

import csv
import json
import math
import random
from collections.abc import Iterator
from pathlib import Path

from alignmenter.importers.healthbench import healthbench_to_records


def _nonblank(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _tags(value: object, number: int) -> None:
    if not isinstance(value, list) or not all(_nonblank(tag) for tag in value):
        raise ValueError(f"row {number}: tags must be a list of nonblank strings")


def _rubrics(value: object, number: int) -> None:
    if not isinstance(value, list) or not value:
        raise ValueError(f"row {number}: rubrics must be a nonempty list")
    for i, rubric in enumerate(value, 1):
        location = f"row {number}, rubric {i}"
        if not isinstance(rubric, dict) or not _nonblank(rubric.get("criterion")):
            raise ValueError(f"{location}: expected a nonblank criterion")
        if rubric.get("met_evidence", "quote") not in ("quote", "omission"):
            raise ValueError(f"{location}: expected quote or omission for met_evidence")
        points = rubric.get("points")
        try:
            valid = type(points) in (int, float) and math.isfinite(points)
        except OverflowError:
            valid = False
        if not valid:
            raise ValueError(f"{location}: points must be a finite number")
        _tags(rubric.get("tags", []), number)


def _lines(path: Path) -> Iterator[str]:
    # Decode one physical line at a time so even encoding errors have a location.
    with path.open("rb") as data:
        for number, line in enumerate(data, 1):
            try:
                yield line.decode("utf-8-sig" if number == 1 else "utf-8")
            except UnicodeDecodeError:
                raise ValueError(f"row {number}: invalid UTF-8") from None


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def _finite_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ArithmeticError("nonfinite number")
    return value


def _json_rows(path: Path) -> Iterator[tuple[int, dict]]:
    for number, line in enumerate(_lines(path), 1):
        try:
            row = json.loads(
                line,
                object_pairs_hook=_unique_object,
                parse_float=_finite_float,
                parse_constant=_finite_float,
            )
        except ArithmeticError:
            raise ValueError(f"row {number}: all numbers including points must be finite") from None
        except (ValueError, RecursionError):
            raise ValueError(f"row {number}: invalid JSON or duplicate key") from None
        if not isinstance(row, dict):
            raise ValueError(f"row {number}: expected a JSON object")
        yield number, row


def _reference(row: dict, number: int) -> dict:
    for field in ("id", "question", "reference"):
        if not _nonblank(row[field]):
            raise ValueError(f"row {number}: missing or blank {field}")
    criterion = row.get("criterion", "").strip() or (
        "The answer agrees with the reference answer and covers its key points."
    )
    return {
        "session_id": f"reference:{row['id']}",
        "turn_index": 1,
        "role": "user",
        "text": row["question"],
        "persona_id": "reference",
        "tags": ["source:reference", "group:reference"],
        "metadata": {
            "reference": row["reference"],
            "rubrics": [{"criterion": criterion, "points": 1}],
        },
    }


def _reference_rows(path: Path) -> Iterator[tuple[int, dict]]:
    reader = csv.reader(_lines(path), strict=True)
    required = {"id", "question", "reference"}
    number = 1
    try:
        header = next(reader, [])
        columns = set(header)
        if len(columns) != len(header) or columns not in (required, required | {"criterion"}):
            raise ValueError(
                "row 1: expected CSV columns id, question, reference and optional criterion"
            )
        number = reader.line_num + 1
        for fields in reader:
            if header[-1] == "criterion" and len(fields) == len(header) - 1:
                fields.append("")
            if len(fields) != len(header):
                raise ValueError(f"row {number}: incorrect CSV column count")
            yield number, _reference(dict(zip(header, fields, strict=True)), number)
            number = reader.line_num + 1
    except csv.Error:
        raise ValueError(f"row {number}: invalid CSV") from None


def _healthbench(row: dict, number: int) -> list[dict]:
    # Check the original fields before the legacy mapper can filter malformed items.
    if "prompt_id" in row and not _nonblank(row["prompt_id"]):
        raise ValueError(f"row {number}: invalid prompt_id")
    _tags(row.get("example_tags", []), number)
    _rubrics(row.get("rubrics"), number)
    prompt = row.get("prompt")
    if not isinstance(prompt, list) or not all(
        isinstance(msg, dict) and msg.get("role") in ("user", "assistant") for msg in prompt
    ):
        raise ValueError(f"row {number}: invalid prompt or role")
    records = healthbench_to_records(row)
    if not records or records[0]["role"] != "user":
        raise ValueError(f"row {number}: expected nonblank messages starting and ending with user")
    return records


def _validate_turn(row: dict, number: int) -> None:
    role = row.get("role")
    if not _nonblank(row.get("session_id")):
        raise ValueError(f"row {number}: expected a nonblank session_id")
    index = row.get("turn_index")
    if type(index) is not int or index < 0:
        raise ValueError(f"row {number}: turn_index must be a nonnegative integer")
    if role not in ("system", "user", "assistant", "tool"):
        raise ValueError(f"row {number}: invalid role")
    text = row.get("text")
    if not isinstance(text, str) or (role == "user" and not text.strip()):
        raise ValueError(f"row {number}: expected string text and a nonblank user question")
    _tags(row.get("tags", []), number)
    metadata = row.get("metadata", {})
    if not isinstance(metadata, dict):
        raise ValueError(f"row {number}: metadata must be an object")
    if "reference" in metadata and not _nonblank(metadata["reference"]):
        raise ValueError(f"row {number}: reference must be nonblank text")
    if "rubrics" in metadata:
        if role != "user":
            raise ValueError(f"row {number}: only user turns may carry rubrics")
        _rubrics(metadata["rubrics"], number)


def _turn_sessions(path: Path) -> dict[str, list[dict]]:
    grouped: dict[str, dict[int, tuple[int, dict]]] = {}
    for number, row in _json_rows(path):
        _validate_turn(row, number)
        turns = grouped.setdefault(row["session_id"], {})
        if row["turn_index"] in turns:
            raise ValueError(f"row {number}: duplicate turn_index within session")
        turns[row["turn_index"]] = (number, row)

    sessions = {}
    for sid, turns in grouped.items():
        records = []
        seen_user = False
        for index in sorted(turns):
            number, row = turns[index]
            if row["role"] == "user":
                seen_user = True
            elif row["role"] != "system" and not seen_user:
                raise ValueError(f"row {number}: expected a user before assistant or tool")
            records.append(row)
        if not any("rubrics" in r.get("metadata", {}) for r in records):
            first, _ = next(iter(turns.values()))
            raise ValueError(f"row {first}: session needs a target user with metadata.rubrics")
        sessions[sid] = records
    return sessions


def load_corpus(path: Path, *, format: str, limit: int | None = None, seed: int = 0) -> list[dict]:
    """Validate the entire file, then sample complete sessions in stable ID order.

    Native turns retain their original indices, metadata and optional recorded replies.
    JSON rubrics require explicit numeric points. CSV reference checks carry one point.
    """
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("limit must be a positive integer")
    if type(seed) is not int:
        raise ValueError("seed must be an integer")
    if format == "turns":
        sessions = _turn_sessions(path)
    elif format in ("reference", "healthbench"):
        sessions = {}
        rows = _reference_rows(path) if format == "reference" else _json_rows(path)
        for number, row in rows:
            records = [row] if format == "reference" else _healthbench(row, number)
            sid = records[0]["session_id"]
            if sid in sessions:
                raise ValueError(f"row {number}: duplicate session ID")
            sessions[sid] = records
    else:
        raise ValueError("format must be turns, healthbench or reference")
    if not sessions:
        start = 2 if format == "reference" else 1
        raise ValueError(f"row {start}: empty corpus, expected at least one session")

    ids = sorted(sessions)
    if limit is not None and limit < len(ids):
        random.Random(seed).shuffle(ids)
        ids = sorted(ids[:limit])
    return [record for sid in ids for record in sessions[sid]]
