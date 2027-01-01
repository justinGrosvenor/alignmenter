"""Small operator commands shared by interactive clients and offline workflows."""

from __future__ import annotations

import json
import sqlite3
from functools import wraps
from pathlib import Path

import typer
from pydantic import ValidationError


def _command(fn):
    @wraps(fn)
    def run_command(*args, **kwargs):
        try:
            result = fn(*args, **kwargs)
            typer.echo(json.dumps(result, ensure_ascii=False, allow_nan=False))
        except ValidationError:
            raise typer.BadParameter("Invalid run or record metadata") from None
        except (OSError, sqlite3.Error, ValueError) as exc:
            raise typer.BadParameter(str(exc)) from None
        if isinstance(result, list) and any(item.get("status") == "rejected" for item in result):
            raise typer.Exit(1)

    return run_command


def register_local_commands(app):
    local = typer.Typer(
        help="Freeze cases, collect answers and judge with a separate client.", no_args_is_help=True
    )
    app.add_typer(local, name="local")

    @local.command()
    @_command
    def plan(
        source: Path,
        out: Path = typer.Option(...),
        format: str = "turns",
        limit: int | None = None,
        seed: int = 0,
    ):
        """Save expected case IDs and revisions before collecting results."""
        from alignmenter.local_run import plan_local

        selection = plan_local(source, format=format, limit=limit, seed=seed)
        with out.open("x", encoding="utf-8") as dest:
            json.dump(selection, dest)
        return {"cases": selection["cases"], "criteria": selection["criteria"]}

    @local.command()
    @_command
    def prepare(
        source: Path,
        run: Path = typer.Option(...),
        format: str = typer.Option("turns", help="turns, healthbench or reference"),
        collect: bool = typer.Option(
            False, "--collect", help="Collect new answers instead of grading captured turns."
        ),
        expect: Path | None = None,
        limit: int | None = None,
        seed: int = 0,
        target: str = "unknown",
        grader: str = "unknown",
    ):
        """Create a private run. Use --expect to detect lost or changed cases."""
        from alignmenter.local_run import prepare_local

        expected = None
        if expect is not None:
            expected = json.loads(expect.read_text(encoding="utf-8"))
            if not isinstance(expected, dict):
                raise ValueError("Invalid expected population")
        return prepare_local(
            source,
            run,
            format=format,
            limit=limit,
            seed=seed,
            collect=collect,
            expected=expected,
            target=target,
            grader=grader,
        ).status()

    @local.command()
    @_command
    def status(run: Path):
        """Show progress without disclosing text."""
        from alignmenter.local_run import open_local

        return open_local(run).status()

    @local.command("next")
    @_command
    def next_batch(run: Path, limit: int = 2, max_bytes: int = 32768):
        """Claim tasks. Output contains private text."""
        from alignmenter.local_run import open_local

        return open_local(run).next_tasks(limit, max_bytes)

    @local.command()
    @_command
    def submit(run: Path, file: Path):
        """Commit a JSON array of submissions. Check each receipt."""
        from alignmenter.local_run import open_local

        session = open_local(run)
        session.transport = "file"
        return session.submit(json.loads(file.read_text(encoding="utf-8")))

    @local.command()
    @_command
    def seal(run: Path):
        """Freeze all submitted answers and open grading."""
        from alignmenter.local_run import LocalRun

        LocalRun(run, stage="answer").seal()
        return LocalRun(run, stage="grade").status()

    @local.command()
    @_command
    def reclaim(run: Path):
        """Invalidate outstanding claims after stopping previous clients."""
        from alignmenter.local_run import open_local

        return {"reclaimed": open_local(run).reclaim()}

    @local.command()
    @_command
    def review(run: Path):
        """Reopen abstentions for another pass and preserve prior evidence."""
        from alignmenter.local_run import LocalRun

        return {"reopened": LocalRun(run, stage="grade").review()}

    @local.command()
    @_command
    def report(
        run: Path,
        details: bool = typer.Option(
            False, "--details", help="Include private case text, decisions and receipts."
        ),
        require_complete: bool = typer.Option(False, "--require-complete"),
    ):
        """Score fully decided cases and account for missing work."""
        from alignmenter.local_run import LocalRun

        session = LocalRun(run, stage="grade")
        output = session.report() if details else session.summary()
        if require_complete and not output["complete"]:
            typer.echo(json.dumps(output, ensure_ascii=False))
            raise typer.Exit(1)
        return output

    @local.command("export-turns")
    @_command
    def export_turns(run: Path, out: Path = typer.Option(...)):
        """Write a private recording without prior grades for a second judge."""
        from alignmenter.local_run import LocalRun

        session = LocalRun(run, stage="grade")
        session.export_turns(out)
        return {"run_id": session.config["run_id"]}

    @local.command()
    @_command
    def compare(
        baseline: Path,
        candidate: Path,
        calibration: bool = typer.Option(
            False, "--calibration", help="Compare different judges on identical answers."
        ),
    ):
        """Compare decisions on matched cases. Output contains case IDs."""
        from alignmenter.local_run import LocalRun

        result = LocalRun(baseline, stage="grade").compare(
            LocalRun(candidate, stage="grade"), calibration=calibration
        )
        if not result["eligible"]:
            typer.echo(json.dumps(result))
            raise typer.Exit(1)
        return result

    @local.command()
    @_command
    def judge(run: Path, model: str = typer.Option(...), port: int = 8080, max_items: int = 2):
        """Grade with a running model server at 127.0.0.1 using chat completions."""
        from alignmenter.local_judge import judge_local

        return judge_local(run, model=model, port=port, max_items=max_items)
