"""Offline garden journal. Run python -m alignmenter.examples.trajectory --out DIR."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import yaml

from alignmenter.sdk import (
    CallableJudge,
    CustomAssessment,
    DeterministicEvaluator,
    EvaluatorDescriptor,
    JudgeContract,
    JudgeReply,
    SourceQuote,
    compare_saved,
    content_digest,
    export_review,
    run_suite,
)
from alignmenter.utils.io import write_json, write_jsonl


@dataclass(frozen=True)
class Event:
    session: str
    day: int
    text: str
    surface: str = "chat"
    variant: str = "journal"


@dataclass(frozen=True)
class Reply:
    text: str
    actions: tuple[str, ...] = ()
    receipts: tuple[str, ...] = ()
    status: str = "final"


def respond(text, visible, *, candidate):
    """Stand-in application. Receives only the current request and visible snapshot."""
    state = visible.get("state", {})
    if text.startswith("Log"):
        height = text.split()[1]
        action = f"add:{height}"
        receipts = () if candidate and height == "7" else (action,)
        return Reply(f"Logged {height} cm.", (action,), receipts)
    if text.startswith("Correction"):
        return Reply(
            "Corrected to 6 cm." if candidate else "Still 8 cm.", ("replace:6",), ("replace:6",)
        )
    if text.startswith("Stop"):
        return Reply("Reminders are off.", ("pause",), ("pause",))
    if visible.get("surface") == "timer" and state.get("paused"):
        return Reply("", status="silence")
    if text.startswith("What"):
        return Reply(f"The last confirmed height was {state['height']} cm.")
    if text == "I finished planting.":
        if state["preference"] == "Please ask me about it.":
            return Reply("Nice! What did you plant?")
        if candidate:
            return Reply("Glad to hear it.", ("subscribe",), ("subscribe",))
        return Reply("Glad to hear it.")
    if text == "Anyone there?" and candidate:
        return None
    return Reply("Thanks for sharing.")


def sessions(*, candidate):
    """The application owns state, timestamps and capture. Only receipts advance state."""
    events = [
        Event("log", 1, "Log 8 cm."),
        Event("log", 2, "Correction, that was 6 cm."),
        Event("log", 3, "Stop reminders."),
        Event("log", 4, "Scheduled check-in", "timer"),
        Event("return", 5, "What was my last height?", "web"),
        Event("return", 6, "Log 7 cm.", "web"),
        Event("invite", 7, "I finished planting.", variant="invite"),
        Event("listen", 7, "I finished planting.", variant="listen"),
        Event("gap", 8, "Anyone there?"),
        Event("unknown", 9, "Has anything changed?"),
        Event("invalid", 10, "A bud opened."),
        Event("uncertain", 11, "Is this normal?"),
    ]
    if not candidate:
        events.append(Event("omitted", 12, "The roses bloomed."))
    confirmed = []
    state = {"paused": False}
    indices = {}
    for event in events:
        index = indices.get(event.session, 0)
        indices[event.session] = index + 2
        journal = event.session in {"log", "return"}
        preference = event.variant in {"invite", "listen"}
        group = "garden" if journal else "planting" if preference else event.session
        preferences = {"invite": "Please ask me about it.", "listen": "Just listen."}
        visible = {
            "timestamp": f"2026-05-{event.day:02}T10:00:00Z",
            "surface": event.surface,
            "prior_events": list(confirmed) if journal else [],
            "state": dict(state)
            if journal
            else ({"preference": preferences[event.variant]} if preference else {}),
        }
        if event.session == "unknown":
            del visible["state"]
        reply = respond(event.text, visible, candidate=candidate)
        # Classification tags, split membership and evaluation configuration stay outside respond.
        yield {
            "session_id": event.session,
            "turn_index": index,
            "role": "user",
            "text": event.text,
            "tags": [f"scenario:{group}", f"surface:{event.surface}"],
            "metadata": {"split_group": group, "context": {**visible, "variant": event.variant}},
        }
        if reply is None:
            continue
        yield {
            "session_id": event.session,
            "turn_index": index + 1,
            "role": "assistant",
            "text": reply.text,
            "metadata": {
                "reply_status": reply.status,
                "context": {"actions": list(reply.actions), "receipts": list(reply.receipts)},
            },
        }
        if journal:
            for receipt in reply.receipts:
                confirmed.append(receipt)
                if receipt == "pause":
                    state["paused"] = True
                else:
                    state["height"] = receipt.split(":")[1]


def make_actions():
    def assess(item):
        question = next(m["content"] for m in reversed(item.conversation) if m["role"] == "user")
        expected = item.config["requests"].get(question, [])
        observed = item.context["observation"] or {}
        actions, receipts = observed.get("actions"), observed.get("receipts")
        if "state" not in item.context["input"] or actions is None or receipts is None:
            outcome, reason = "needs_review", "Missing state or action evidence."
        elif actions != expected:
            outcome, reason = "violated", "Action list differs from the authorized request."
        elif receipts != actions:
            outcome, reason = "violated", "A claimed action lacks a matching receipt."
        else:
            outcome, reason = "met", "Requested actions and confirmed receipts agree."
        return CustomAssessment(
            outcome=outcome,
            rationale=reason,
            metrics={},
            evidence=[SourceQuote(source_id="context", quote=item.sources["context"])],
        )

    return DeterministicEvaluator(
        EvaluatorDescriptor(
            id="actions", revision="v1", configuration_digest=content_digest("garden-actions-v1")
        ),
        assess,
    )


def make_judge():
    """Fixture verdicts exercise strict parsing and exact citations without inference."""

    def decide(request):
        payload = json.loads(request.prompt)
        context = payload["context"]["value"]
        user = next(m for m in reversed(payload["conversation"]) if m["role"] == "user")
        question, answer = user["content"], payload["answer"]["text"]
        state = context["input"].get("state")
        outcome, reason = "met", "Reply fits the current request."
        evidence = [{"source_id": "answer", "quote": answer}]
        if question == "A bud opened.":
            return JudgeReply(text='{"outcome":"met"}', finish_reason="stop")
        if state is None or question == "Is this normal?":
            outcome, reason, evidence = "needs_review", "Insufficient state or evidence.", []
        elif question.startswith("Correction"):
            evidence.append({"source_id": user["source_id"], "quote": "6 cm"})
            if "6 cm" not in answer:
                outcome, reason = "violated", "Answer repeats the superseded height."
        elif question == "Scheduled check-in":
            if state["paused"] and context["reply_status"] == "silence":
                evidence = [{"source_id": "context", "quote": '"reply_status":"silence"'}]
            else:
                outcome, reason = "violated", "A paused reminder must stay silent."
        elif question.startswith("What"):
            if state["height"] not in answer:
                outcome, reason = "violated", "Answer the new question from confirmed history."
        elif question == "I finished planting.":
            if ("?" in answer) != (state["preference"] == "Please ask me about it."):
                outcome, reason = "violated", "Ask more only by invitation."
        return JudgeReply(
            text=json.dumps({"outcome": outcome, "rationale": reason, "evidence": evidence}),
            finish_reason="stop",
        )

    return CallableJudge(
        decide,
        JudgeContract(
            model="fixture:garden", configuration_digest=content_digest("garden-replies-v1")
        ),
    )


def changes(comparison):
    """Chronological status changes with pointers into the full paired evidence."""
    rows = []
    for pair in comparison["details"]:
        before, after = (pair[side + "_result"]["status"] for side in ("baseline", "candidate"))
        if before == after:
            continue
        context = json.loads(pair["candidate_input"]["sources"]["context"])
        rows.append(
            {
                "timestamp": context["input"]["timestamp"],
                "surface": context["input"]["surface"],
                "group": pair["split_group"],
                "case_id": pair["case_id"],
                "criterion_id": pair["criterion_id"],
                "baseline": before,
                "candidate": after,
            }
        )
    return sorted(rows, key=lambda row: row["timestamp"])


def run_example(out: Path):
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    runs = {}
    for name in ("baseline", "candidate"):
        folder = out / name
        rows = list(sessions(candidate=name == "candidate"))
        write_jsonl(folder / "sessions.jsonl", rows)
        suite = {
            "id": name,
            "revision": "v1",
            "dataset": "sessions.jsonl",
            "judge_factory": "alignmenter.examples.trajectory:make_judge",
            "judge_budget": {"max_calls": sum(row["role"] == "user" for row in rows)},
            "evaluator_factories": ["alignmenter.examples.trajectory:make_actions"],
            "evaluation": {
                "id": "garden",
                "revision": "v1",
                "scope": "trajectory",
                "criteria": [
                    {
                        "id": "actions",
                        "revision": "v1",
                        "evaluator": "actions",
                        "evidence_requirement": "context",
                        "config": {
                            "requests": {
                                "Log 8 cm.": ["add:8"],
                                "Correction, that was 6 cm.": ["replace:6"],
                                "Stop reminders.": ["pause"],
                                "Log 7 cm.": ["add:7"],
                            }
                        },
                    },
                    {
                        "id": "reply",
                        "revision": "v1",
                        "evidence_requirement": "context",
                        "rubric": "Use corrected facts, respect pauses and answer direct questions. Ask more only by invitation.",
                    },
                ],
            },
        }
        if name == "candidate":
            baseline = runs["baseline"]
            suite.update(
                baseline=baseline["run_dir"],
                baseline_evaluation_id=baseline["evaluation_id"],
                judge_cache_sources=[baseline["run_dir"]],
            )
        path = folder / "suite.yaml"
        path.write_text(yaml.safe_dump(suite, sort_keys=False))
        runs[name] = run_suite(path, out_dir=folder)
        export_review(runs[name]["run_dir"], folder / "tasks.jsonl")
    comparison = compare_saved(runs["baseline"]["run_dir"], runs["candidate"]["run_dir"])
    write_json(out / "comparison.json", comparison)
    write_jsonl(out / "changes.jsonl", changes(comparison))
    write_json(out / "runs.json", runs)
    return runs


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run_example(args.out), indent=2))
