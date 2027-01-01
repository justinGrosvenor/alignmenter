"""Session-local reply boundaries shared by flat rubric and saved trajectory grading."""

from __future__ import annotations

from collections.abc import Iterator


def metadata(row: dict) -> dict:
    value = row.get("metadata") or {}
    if not isinstance(value, dict):
        raise ValueError("Turn metadata must be an object")
    return value


def ordered_session(rows: list[dict], *, legacy: bool = False) -> list[dict]:
    """Never resolve ties by file position. Keep the old unindexed two-row input."""
    indices = [row.get("turn_index") for row in rows]
    if any(type(i) is not int or i < 0 for i in indices):
        if legacy and [r.get("role") for r in rows] == ["user", "assistant"]:
            # Some earlier two-row captures omitted IDs or serialized them as digits.
            normalized = [int(i) if isinstance(i, str) and i.isdecimal() else i for i in indices]
            if all(i is None or (type(i) is int and i >= 0) for i in normalized):
                if None in normalized or normalized[0] < normalized[1]:
                    return rows
        raise ValueError("Each trajectory turn_index must be a nonnegative integer")
    if len(set(indices)) != len(rows):
        raise ValueError("Duplicate turn_index within session")
    return sorted(rows, key=lambda row: row["turn_index"])


def exchanges(rows: list[dict]) -> Iterator[tuple[int, int]]:
    """Yield [user, next user) windows within an ordered session."""
    start = None
    for i, row in enumerate(rows):
        if row.get("role") == "user":
            if start is not None:
                yield start, i
            start = i
    if start is not None:
        yield start, len(rows)


def reply_status(row: dict) -> str:
    """Only the terminal record may supply a reply. Never scan backwards for text."""
    if row.get("role") != "assistant":
        return "missing"
    meta = metadata(row)
    status = meta.get("reply_status", "final")
    if status not in ("final", "intermediate", "interrupted", "silence"):
        raise ValueError("Unknown assistant reply_status")
    if (
        row.get("tool_calls")
        or meta.get("tool_calls")
        or row.get("finish_reason") not in (None, "stop")
        or meta.get("finish_reason") not in (None, "stop")
    ):
        return "interrupted"
    text = row.get("text")
    if status == "silence":
        if not isinstance(text, str) or text.strip():
            raise ValueError("Explicit silence requires an empty assistant text")
        return "silence"
    if status != "final":
        return status
    return "final" if isinstance(text, str) and text.strip() else "blank"
