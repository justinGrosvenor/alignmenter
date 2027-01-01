"""Local, externally answered rubric work over a frozen RunStore snapshot.

The server never calls an inference provider. Work is claimed transactionally,
then committed by receipt. The operator alone can reopen uncommitted claims.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections import defaultdict
from pathlib import Path
from uuid import uuid4

from alignmenter._version import __version__
from alignmenter.execution.legacy import recorded_observation
from alignmenter.local_corpus import load_corpus
from alignmenter.local_grading import summarize_grades, validate_grade
from alignmenter.schemas.execution import (
    ExecutionStatus,
    PlannedTurn,
    RunManifest,
    TargetSnapshot,
    canonical_json_bytes,
    content_digest,
    utc_now,
)
from alignmenter.storage.runs import RunStore
from alignmenter.trajectory import exchanges, metadata, ordered_session, reply_status

PROFILE = "signed-rubric-v1"


def _targets(records, collect):
    sessions = defaultdict(list)
    for row in records:
        sessions[row["session_id"]].append(row)
    for sid, rows in sessions.items():
        rows = ordered_session(rows)
        for start, end in exchanges(rows):
            user = rows[start]
            meta = metadata(user)
            criteria = meta.get("rubrics")
            if not criteria:
                continue
            if collect and (end != len(rows) or end != start + 1):
                raise ValueError(
                    "Answer collection requires one unanswered final target per session"
                )
            # Only role and text cross the answer boundary. No labels or expected effects.
            messages = [{"role": r["role"], "content": r["text"]} for r in rows[: start + 1]]
            last = rows[end - 1]
            status = reply_status(last)
            observations = [
                {"role": r["role"], "content": r["text"]}
                for r in rows[start + 1 : end - 1]
                if r["role"] in ("tool", "assistant")
            ]
            yield {
                "observations": observations,
                "case_id": f"{sid}:{user['turn_index']}",
                "messages": messages,
                "reference": meta.get("reference"),
                "criteria": criteria,
                "revision": content_digest(
                    [user.get("case_revision"), messages, meta.get("reference"), criteria]
                ),
                "answer": last["text"] if status == "final" else None,
                "reply_status": status,
            }


def _population(targets):
    return {t["case_id"]: t["revision"] for t in targets}


def plan_local(path, *, format="turns", limit=None, seed=0):
    """Pin the expected population independently of any submitted answers."""
    records = load_corpus(Path(path), format=format, limit=limit, seed=seed)
    targets = list(_targets(records, False))
    if not targets:
        raise ValueError("No rubric targets")
    return {
        "schema_version": 1,
        "sampling": {
            "algorithm": "sorted-session-shuffle-v1",
            "seed": seed,
            "limit": limit,
            "format": format,
        },
        "population": _population(targets),
        "cases": len(targets),
        "criteria": sum(len(t["criteria"]) for t in targets),
    }


def _snapshot(path, records, target):
    plan = [
        PlannedTurn(
            stream="primary",
            ordinal=i,
            session_id=r["session_id"],
            role=r["role"],
            generate=False,
            record=r,
        )
        for i, r in enumerate(records)
    ]
    manifest = RunManifest(
        label="local",
        dataset_path="local",
        dataset_digest=content_digest(records),
        plan_digest=content_digest([p.model_dump(mode="json") for p in plan]),
        persona_path="",
        targets=(TargetSnapshot(stream="primary", model=target, mode="recorded"),),
        scorer_ids={},
        thresholds={},
        include_raw=False,
        package_version=__version__,
    )
    store = RunStore.create(path, manifest, plan, dataset=records, persona=None)
    store.commit_recorded((turn, recorded_observation(turn)) for turn in plan)
    store.set_run_state(status=ExecutionStatus.CAPTURED)
    return store


def prepare_local(
    path,
    out,
    *,
    format="turns",
    limit=None,
    seed=0,
    collect=False,
    expected=None,
    target="unknown",
    grader="unknown",
):
    """Create a new run atomically. Source edits after preparation never change this run."""
    path, out = Path(path), Path(out)
    if out.exists():
        raise ValueError("Choose a new run directory")
    records = load_corpus(path, format=format, limit=limit, seed=seed)
    targets = list(_targets(records, collect))
    if not targets:
        raise ValueError("No rubric targets")
    population = _population(targets)
    if len(population) != len(targets):
        raise ValueError("Duplicate case identity")
    if expected is not None:
        if (
            not isinstance(expected, dict)
            or type(expected.get("schema_version")) is not int
            or expected.get("schema_version") != 1
            or not isinstance(expected.get("population"), dict)
        ):
            raise ValueError("Invalid expected population")
        required = expected["population"]
        missing = len(required.keys() - population.keys())
        extra = len(population.keys() - required.keys())
        changed = sum(required[k] != population[k] for k in required.keys() & population.keys())
        if missing or extra or changed:
            raise ValueError(
                f"Population mismatch: {missing} missing, {extra} extra, {changed} changed"
            )
        if expected.get("cases") != len(targets) or expected.get("criteria") != sum(
            len(t["criteria"]) for t in targets
        ):
            raise ValueError("Expected counts disagree with population")
    if any(not isinstance(s, str) or not s.strip() or len(s) > 200 for s in (target, grader)):
        raise ValueError("Target and grader labels must be 1–200 characters")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".prepare-") as tmp:
        root = Path(tmp) / "run"
        root.mkdir(mode=0o700)
        store = _snapshot(root, records, target)
        manifest = store.manifest()
        config = {
            "schema_version": 1,
            "profile": PROFILE,
            "run_id": str(manifest.id),
            "dataset_digest": manifest.dataset_digest,
            "population_digest": content_digest(population),
            "scope": "declared" if expected is not None else "selected",
            "format": format,
            "seed": seed,
            "limit": limit,
            "target": target,
            "package_version": __version__,
            "grader": grader,
            "origin": "interactive" if collect else "recorded",
        }
        with store._connection(write=True) as db:
            db.execute("CREATE TABLE local_run (config TEXT, digest TEXT, stage TEXT)")
            db.execute(
                "INSERT INTO local_run VALUES (?,?,?)",
                (json.dumps(config), content_digest(config), "answer" if collect else "grade"),
            )
            db.execute("""CREATE TABLE local_review (
                case_id TEXT, position INTEGER, result TEXT, receipt TEXT PRIMARY KEY,
                submitted TEXT, session_id TEXT, transport TEXT)""")
            db.execute("CREATE TABLE local_cases (id TEXT PRIMARY KEY, payload TEXT, digest TEXT)")
            db.execute("""CREATE TABLE local_work (
                case_id TEXT REFERENCES local_cases(id), position INTEGER, stage TEXT, available INTEGER,
                task_id TEXT UNIQUE, input_digest TEXT, result TEXT, receipt TEXT, submitted TEXT, session_id TEXT, transport TEXT,
                PRIMARY KEY(case_id,position))""")
            db.execute(
                "CREATE INDEX work_queue ON local_work(stage,task_id) WHERE result IS NULL AND available=1"
            )
            for entry in targets:
                db.execute(
                    "INSERT INTO local_cases VALUES (?,?,?)",
                    (entry["case_id"], json.dumps(entry), content_digest(entry)),
                )
                # Position -1 is the single answer slot. All expected checks exist from day one.
                db.executemany(
                    "INSERT INTO local_work(case_id,position,stage,available) VALUES (?,?,?,?)",
                    [
                        (
                            entry["case_id"],
                            i,
                            "answer" if i < 0 else "grade",
                            collect or entry["answer"] is not None,
                        )
                        for i in range(-1 if collect else 0, len(entry["criteria"]))
                    ],
                )
            store._event(db, "local_prepared", content_digest(config))
        if out.exists():
            raise ValueError("Choose a new run directory")
        os.rename(root, out)
    return LocalRun(out, stage="answer" if collect else "grade")


def _case(row):
    data = json.loads(row["payload"])
    if content_digest(data) != row["digest"] or data["case_id"] != row["case_id"]:
        raise ValueError("Local case integrity check failed")
    return data


def _answer(row, case, config):
    if config["origin"] == "recorded" and row["answer_result"] is not None:
        raise ValueError("Unexpected collected answer")
    if row["answer_result"] is None:
        return case["answer"]
    answer = json.loads(row["answer_result"])
    task = {"task_id": row["answer_id"], "messages": case["messages"]}
    digest = content_digest([config, case["revision"], -1, task])
    if (
        content_digest(answer) != row["answer_receipt"]
        or answer.get("task_id") != row["answer_id"]
        or answer.get("input_digest") != digest
        or digest != row["answer_input"]
    ):
        raise ValueError("Answer receipt mismatch")
    return answer["text"]


_JOIN = """ FROM local_work w JOIN local_cases c ON w.case_id=c.id
    LEFT JOIN local_work a ON a.case_id=c.id AND a.position=-1 """
_SELECT = (
    """SELECT w.*, c.payload, c.digest, a.result AS answer_result,
    a.task_id AS answer_id, a.input_digest AS answer_input, a.receipt AS answer_receipt"""
    + _JOIN
)


class LocalRun:
    """A role-scoped view. The CLI controls sealing and reclaiming pending work."""

    def __init__(self, path: Path, *, stage: str):
        self.store = RunStore(Path(path).resolve())
        self.stage = stage
        self.session_id = uuid4().hex
        self.transport = "sdk"
        with self.store._connection() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='local_run'").fetchone():
                raise ValueError("Not a prepared local run")
            row = db.execute("SELECT * FROM local_run").fetchone()
            config = json.loads(row["config"])
            if (
                content_digest(config) != row["digest"]
                or config["profile"] != PROFILE
                or config["schema_version"] != 1
            ):
                raise ValueError("Unknown or invalid local run")
            self._check_stage(db)
        manifest = self.store.manifest()
        if (
            str(manifest.id) != config["run_id"]
            or manifest.dataset_digest != config["dataset_digest"]
        ):
            raise ValueError("Local run does not match its capture")
        self.config = config

    def _check_stage(self, db):
        active, digest = db.execute("SELECT stage,digest FROM local_run").fetchone()
        if hasattr(self, "config") and digest != content_digest(self.config):
            raise ValueError("Run changed since opening")
        if self.stage not in ("answer", "grade") or self.stage != active:
            raise ValueError("This run is not open for the requested stage")

    def status(self):
        with self.store._connection() as db:
            self._check_stage(db)
            n, submitted, claimed, unavailable = db.execute(
                "SELECT count(*),count(result),count(task_id),sum(1-available) FROM local_work WHERE stage=?",
                (self.stage,),
            ).fetchone()
        return {
            "run_id": self.config["run_id"],
            "stage": self.stage,
            "origin": self.config["origin"],
            "scope": self.config["scope"],
            "expected": n,
            "submitted": submitted,
            "claimed": claimed - submitted,
            "remaining": n - submitted,
            "unavailable": unavailable,
            "ready": n - claimed - unavailable,
        }

    def _task(self, row, task_id):
        case = _case(row)
        task = {"task_id": task_id, "messages": case["messages"]}
        if self.stage == "grade":
            if self.config["origin"] == "interactive" and row["answer_result"] is None:
                raise ValueError("Missing sealed answer")
            answer = _answer(row, case, self.config)
            if answer is None:
                return None
            criterion = case["criteria"][row["position"]]
            task.update(
                answer=answer,
                criterion=criterion["criterion"],
                met_evidence=criterion.get("met_evidence", "quote"),
            )
            if case["observations"]:
                task["observations"] = case["observations"]
            if case["reference"] is not None:
                task["reference"] = case["reference"]
        task["input_digest"] = content_digest(
            [self.config, case["revision"], row["position"], task]
        )
        return task

    def next_tasks(self, limit=2, max_bytes=32768):
        if (
            type(limit) is not int
            or not 1 <= limit <= 100
            or type(max_bytes) is not int
            or max_bytes <= 0
        ):
            raise ValueError("Invalid batch limit")
        tasks = []
        used = 0
        oversized = False
        with self.store._connection(write=True) as db:
            self._check_stage(db)
            cursor = db.execute(
                _SELECT
                + """
                WHERE w.stage=? AND w.result IS NULL AND w.task_id IS NULL AND w.available=1 ORDER BY w.rowid""",
                (self.stage,),
            )
            for row in cursor:
                task = self._task(row, uuid4().hex)
                if task is None:
                    continue
                size = len(canonical_json_bytes(task))
                if size > max_bytes:
                    oversized = True
                    continue
                if used + size > max_bytes:
                    break
                used += size
                db.execute(
                    "UPDATE local_work SET task_id=?,input_digest=? WHERE case_id=? AND position=?",
                    (task["task_id"], task["input_digest"], row["case_id"], row["position"]),
                )
                tasks.append(task)
                if len(tasks) == limit:
                    break
        if not tasks and oversized:
            raise ValueError("Task exceeds the configured byte limit")
        return tasks

    def reclaim(self):
        """Explicitly invalidate outstanding tokens, never completed submissions."""
        with self.store._connection(write=True) as db:
            self._check_stage(db)
            count = db.execute(
                """UPDATE local_work SET task_id=NULL,input_digest=NULL
                WHERE stage=? AND result IS NULL AND task_id IS NOT NULL""",
                (self.stage,),
            ).rowcount
            self.store._event(db, "local_reclaimed", str(count))
            return count

    def review(self):
        """Reopen abstentions without erasing the original verdicts."""
        if self.stage != "grade":
            raise ValueError("Review requires a sealed capture")
        with self.store._connection(write=True) as db:
            self._check_stage(db)
            count = 0
            for row in db.execute(_SELECT + " WHERE w.stage='grade' AND w.result IS NOT NULL"):
                entry = json.loads(row["result"])
                if entry["met"] is not None:
                    continue
                if content_digest(entry) != row["receipt"]:
                    raise ValueError("Grade receipt mismatch")
                db.execute(
                    """INSERT INTO local_review SELECT case_id,position,result,receipt,
                    submitted,session_id,transport FROM local_work WHERE task_id=?""",
                    (row["task_id"],),
                )
                db.execute(
                    """UPDATE local_work SET task_id=NULL,input_digest=NULL,result=NULL,receipt=NULL,
                        submitted=NULL, session_id=NULL,transport=NULL WHERE task_id=?""",
                    (row["task_id"],),
                )
                count += 1
            self.store._event(db, "local_review", str(count))
            return count

    def seal(self):
        with self.store._connection(write=True) as db:
            self._check_stage(db)
            if (
                self.stage != "answer"
                or db.execute(
                    "SELECT 1 FROM local_work WHERE stage='answer' AND result IS NULL"
                ).fetchone()
            ):
                raise ValueError("All answers must be submitted before sealing")
            for row in db.execute(_SELECT + " WHERE w.stage='answer'"):
                _answer(row, _case(row), self.config)
            db.execute("UPDATE local_run SET stage='grade'")
            self.store._event(db, "local_answers_sealed", self.config["run_id"])

    def submit(self, items: list[dict]):
        """Commit valid work together. A retry of a committed verdict returns its receipt."""
        if not isinstance(items, list) or not 1 <= len(items) <= 100:
            raise ValueError("Submit between 1 and 100 items")
        results = []
        with self.store._connection(write=True) as db:
            # A sealed answer session can only look up a matching existing receipt.
            sealed = (
                self.stage == "answer"
                and db.execute("SELECT stage FROM local_run").fetchone()[0] == "grade"
            )
            if not sealed:
                self._check_stage(db)
            for item in items:
                task_id = item.get("task_id") if isinstance(item, dict) else None
                rejected = {"status": "rejected", "reason": "unknown_task"}
                if not isinstance(task_id, str) or len(task_id) != 32 or not task_id.isascii():
                    results.append(rejected)
                    continue
                row = db.execute(
                    _SELECT + " WHERE w.task_id=? AND w.stage=?", (task_id, self.stage)
                ).fetchone()
                if row is None or (sealed and row["result"] is None):
                    results.append(rejected)
                    continue
                rejected["task_id"] = task_id
                task = self._task(row, task_id)
                if task is None or row["input_digest"] != task["input_digest"]:
                    raise ValueError("Claimed input changed")
                if item.get("input_digest") != row["input_digest"]:
                    results.append({**rejected, "reason": "wrong_input"})
                    continue
                try:
                    if self.stage == "answer":
                        text = item.get("text")
                        if (
                            set(item) != {"task_id", "input_digest", "text"}
                            or not isinstance(text, str)
                            or not text.strip()
                            or len(text) > 65536
                        ):
                            raise ValueError("Invalid answer")
                        fields = {"text": text}
                    else:
                        fields = validate_grade(
                            item, task["answer"], met_evidence=task["met_evidence"]
                        )
                    entry = {"task_id": task_id, "input_digest": task["input_digest"], **fields}
                    receipt = content_digest(entry)
                except ValueError:
                    results.append(
                        {
                            **rejected,
                            "reason": "invalid_answer"
                            if self.stage == "answer"
                            else "invalid_grade_or_evidence",
                        }
                    )
                    continue
                if row["result"] is not None and row["receipt"] != receipt:
                    results.append({**rejected, "reason": "conflict"})
                    continue
                if row["result"] is None:
                    db.execute(
                        "UPDATE local_work SET result=?,receipt=?,submitted=?,session_id=?,transport=? WHERE task_id=?",
                        (
                            json.dumps(entry),
                            receipt,
                            utc_now().isoformat(),
                            self.session_id,
                            self.transport,
                            task_id,
                        ),
                    )
                    self.store._event(db, "local_submitted", receipt)
                results.append(
                    {
                        "task_id": task_id,
                        "status": "duplicate" if row["result"] else "accepted",
                        "receipt": receipt,
                    }
                )
        return results

    def _rows(self):
        if self.stage != "grade":
            raise ValueError("Seal answers before reporting")
        rows = []
        with self.store._connection() as db:
            self._check_stage(db)
            population = {}
            for row in db.execute("SELECT id AS case_id,payload,digest FROM local_cases"):
                case = _case(row)
                population[case["case_id"]] = (case["revision"], len(case["criteria"]))
            if (
                content_digest({k: v[0] for k, v in population.items()})
                != self.config["population_digest"]
            ):
                raise ValueError("Expected population changed")
            for row in db.execute(_SELECT + " WHERE w.stage='grade' ORDER BY w.rowid"):
                case = _case(row)
                position = row["position"]
                if not 0 <= position < len(case["criteria"]):
                    raise ValueError("Unexpected grade position")
                criterion = case["criteria"][position]
                answer = _answer(row, case, self.config)
                if self.config["origin"] == "interactive" and answer is None:
                    raise ValueError("Missing sealed answer")
                status = "missing_reply" if answer is None else "pending"
                result = {}
                if row["result"] is not None:
                    result = json.loads(row["result"])
                    task = self._task(row, row["task_id"])
                    if (
                        content_digest(result) != row["receipt"]
                        or task is None
                        or task["input_digest"] != row["input_digest"]
                        or task["input_digest"] != result["input_digest"]
                        or result["task_id"] != row["task_id"]
                    ):
                        raise ValueError("Grade receipt mismatch")
                    validate_grade(result, answer, met_evidence=task["met_evidence"])
                    status = "needs_review" if result["met"] is None else "graded"
                rows.append(
                    {
                        "case_id": case["case_id"],
                        "criterion_id": content_digest([case["revision"], position]),
                        "criterion": criterion["criterion"],
                        "points": criterion["points"],
                        "status": status,
                        "met": result.get("met"),
                        "answer": answer,
                        "messages": case["messages"],
                        "reference": case["reference"],
                        "reply_status": "final" if answer is not None else case["reply_status"],
                        "observations": case["observations"],
                        "submission": result,
                        "session_id": row["session_id"],
                        "transport": row["transport"],
                        "receipt": row["receipt"],
                        "submitted": row["submitted"],
                    }
                )
            if len(rows) != sum(v[1] for v in population.values()):
                raise ValueError("Expected grade work changed")
        return rows

    def summary(self):
        """Expose only aggregate numeric results and fixed vocabulary to a client."""
        if self.stage == "answer":
            return self.status()
        totals = summarize_grades(self._rows())
        totals.update(
            scope=self.config["scope"], origin=self.config["origin"], exploratory=self.exploratory
        )
        del totals["cases"]
        return totals

    @property
    def exploratory(self):
        target, grader = self.config["target"], self.config["grader"]
        return "unknown" in (target, grader) or target == grader

    def report(self):
        rows = self._rows()
        with self.store._connection() as db:
            previous = [dict(r) for r in db.execute("SELECT * FROM local_review ORDER BY rowid")]
        for item in previous:
            item["result"] = json.loads(item["result"])
            if content_digest(item["result"]) != item["receipt"]:
                raise ValueError("Review receipt mismatch")
        return {
            "config": self.config,
            "exploratory": self.exploratory,
            **summarize_grades(rows),
            "details": rows,
            "previous_reviews": previous,
        }

    def verify(self):
        """Reconcile the local view with the immutable capture on archive boundaries."""
        records = self.store.transcripts()
        collected = self.config["origin"] == "interactive"
        expected = {case["case_id"]: case for case in _targets(records, collected)}
        if content_digest(_population(expected.values())) != self.config["population_digest"]:
            raise ValueError("Local population differs from the capture")
        with self.store._connection() as db:
            self._check_stage(db)
            for row in db.execute("SELECT id AS case_id,payload,digest FROM local_cases"):
                if _case(row) != expected.pop(row["case_id"], None):
                    raise ValueError("Local case differs from the capture")
            if expected:
                raise ValueError("Missing local cases")
            for row in db.execute(_SELECT + " WHERE w.position=-1"):
                case = _case(row)
                if self.stage == "grade" and not row["result"]:
                    raise ValueError("Unsealed answer")
                _answer(row, case, self.config)
        if self.stage == "grade":
            self.report()

    def export_turns(self, destination):
        """Write a private recording for an independent grader, with no prior grades."""
        if self.stage != "grade":
            raise ValueError("Seal answers before export")
        self.verify()
        replies = {}
        if self.config["origin"] == "interactive":
            with self.store._connection() as db:
                for row in db.execute(_SELECT + " WHERE w.stage='answer'"):
                    replies[row["case_id"]] = _answer(row, _case(row), self.config)
        with Path(destination).open("x", encoding="utf-8") as dest:
            for record in self.store.transcripts():
                dest.write(json.dumps(record) + "\n")
                key = f"{record['session_id']}:{record['turn_index']}"
                if key in replies:
                    dest.write(
                        json.dumps(
                            {
                                "session_id": record["session_id"],
                                "turn_index": record["turn_index"] + 1,
                                "role": "assistant",
                                "text": replies[key],
                            }
                        )
                        + "\n"
                    )

    def compare(self, other, *, calibration=False):
        """Calibration fixes the answers. Regression testing fixes the grader."""
        from alignmenter.local_grading import compare_grades

        left, right = self._rows(), other._rows()
        if self.config["run_id"] == other.config["run_id"]:
            raise ValueError("Choose two independent runs")
        if calibration:

            def answers(rows):
                return {r["case_id"]: (r["answer"], r["observations"]) for r in rows}

            if answers(left) != answers(right):
                raise ValueError("Calibration requires identical answers and observations")
            if self.config["grader"] == other.config["grader"] or "unknown" in (
                self.config["grader"],
                other.config["grader"],
            ):
                raise ValueError("Use distinct named graders for calibration")
        elif self.config["grader"] == "unknown" or self.config["grader"] != other.config["grader"]:
            raise ValueError("Regression comparisons require the same named grader")
        changes = {}
        previous = {r["case_id"]: r for r in left}
        for item in right:
            key = item["case_id"]
            if key in previous and key not in changes:
                fields = [
                    field
                    for field in ("messages", "answer", "observations", "reply_status")
                    if item[field] != previous[key][field]
                ]
                if fields:
                    changes[key] = fields
        result = compare_grades(left, right)
        if calibration:
            # Use signed changes, so missing an adverse finding is a false pass.
            result["false_passes"] = result["counts"]["improvements"]
            result["false_failures"] = result["counts"]["regressions"]
        return {
            "changed_inputs": changes,
            "exploratory": self.exploratory or other.exploratory,
            "mode": "calibration" if calibration else "regression",
            **result,
        }


def open_local(path):
    """Open the active stage for operator commands."""
    with RunStore(path)._connection() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='local_run'").fetchone():
            raise ValueError("Not a prepared local run")
        stage = db.execute("SELECT stage FROM local_run").fetchone()[0]
    return LocalRun(path, stage=stage)
