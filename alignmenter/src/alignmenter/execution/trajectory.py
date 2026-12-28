"""Project recorded, session-local exchanges to the shared saved evaluator."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import groupby

from alignmenter.schemas.execution import (
    Observation,
    PlannedTurn,
    canonical_json_bytes,
    content_digest,
)
from alignmenter.trajectory import exchanges, metadata, ordered_session, reply_status

USER_FIELDS = ("timestamp", "surface", "variant", "prior_events", "state")
REPLY_FIELDS = ("actions", "receipts")


def _context(row, fields):
    value = metadata(row).get("context")
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("Trajectory context must be an object")
    return {key: value[key] for key in fields if key in value}


@dataclass(frozen=True)
class Target:
    user: PlannedTurn
    terminal: PlannedTurn
    observation: Observation | None
    history: list[dict]
    context: dict
    identity: dict

    @property
    def sources(self):
        return {
            **{row["source_id"]: row["content"] for row in self.history},
            "context": canonical_json_bytes(self.context).decode(),
        }


def trajectory_targets(plan, records, observations) -> Iterator[Target]:
    for sid, session in groupby(plan, key=lambda t: t.session_id):
        turns = list(session)
        rows = ordered_session([t.record for t in turns])
        if rows[0].get("role") != "user" or any(
            r.get("role") not in ("user", "assistant", "tool") for r in rows
        ):
            raise ValueError(
                "Trajectories start with a user and accept user, assistant and tool rows"
            )
        if rows != [t.record for t in turns]:
            raise ValueError("Trajectory capture plan is out of order")
        scenario, history = [], []
        for start, end in exchanges(rows):
            user, terminal = turns[start], turns[end - 1]
            question, last = user.record, terminal.record
            index = question["turn_index"]
            supplied = _context(question, USER_FIELDS)
            group = metadata(question).get("split_group")
            if group is None:
                group = sid
            scenario.append(
                {
                    "turn": index,
                    "question": question.get("text", ""),
                    "input": supplied,
                    "revision": question.get("case_revision"),
                }
            )
            status = reply_status(last)
            observed = observations.get((terminal.stream, terminal.ordinal))
            if status not in {"final", "silence"} or user.ordinal not in records:
                observed = None
            if observed is None and status in {"final", "silence"}:
                status = "missing"
            context = {
                "session_id": sid,
                "target_turn": index,
                "split_group": group,
                "response_turn": last["turn_index"] if terminal.role == "assistant" else None,
                "reply_status": status,
                "input": supplied,
                "observation": _context(last, REPLY_FIELDS) if observed else None,
            }
            # Cite committed text by original turn index. The final reply has its
            # own 'answer' source and only enters history for subsequent targets.
            for turn in turns[start:end]:
                if turn.ordinal not in records:
                    continue
                row = records[turn.ordinal]
                history.append(
                    {
                        "source_id": f"turn:{row['turn_index']}",
                        "role": turn.role,
                        "content": row.get("text", ""),
                    }
                )
                if turn.role == "user":
                    history[-1]["input"] = supplied
                elif turn.role == "assistant":
                    history[-1]["reply_status"] = reply_status(row)
                    history[-1]["observation"] = _context(row, REPLY_FIELDS)
            prefix = history[:-1] if observed else history.copy()
            yield Target(
                user,
                terminal,
                observed,
                prefix,
                context,
                {
                    "case_id": f"{sid}:{index}",
                    "case_revision": content_digest(scenario),
                    "split_group": group,
                },
            )
