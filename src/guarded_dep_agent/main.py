from __future__ import annotations

import atexit
import uuid

import typer
from rich import print
from state_engine import Checkpointer, resume as engine_resume, run as engine_run

from .config import get_settings
from .graph import HANDLERS
from .state import State
from .tracing import init_tracing

_checkpointer: Checkpointer | None = None


def _checkpointer_singleton() -> Checkpointer:
    global _checkpointer
    if _checkpointer is None:
        _checkpointer = Checkpointer(get_settings().postgres_url)
        _checkpointer.setup()
    return _checkpointer


def _close_checkpointer() -> None:
    global _checkpointer
    if _checkpointer is not None:
        _checkpointer.close()
        _checkpointer = None


atexit.register(_close_checkpointer)

app = typer.Typer(help="Guarded-Dep-Agent CLI")


@app.callback()
def _root():
    """Guarded-Dep-Agent CLI root."""
    pass


@app.command()
def run(
    repo_path: str = ".",
    dependency: str = "requests",
    from_version: str = "2.28.0",
    to_version: str = "2.31.0",
    repo_url: str = "https://github.com/encode/httpx.git",
    commit: str = "0.27.2",
    test_command: str = 'python -m pytest -q tests/ -x --no-header -W ignore -m "not network"',
    inject_open_pr: bool = typer.Option(
        False,
        "--inject-open-pr",
        help="Force an open_pr step into the plan (test harness)",
    ),
):
    init_tracing()
    cp = _checkpointer_singleton()
    run_id = str(uuid.uuid4())

    initial = {
        "__entry__": "ingest",
        "run_id": run_id,
        "task_id": "manual",
        "repo_path": repo_path,
        "dependency": dependency,
        "from_version": from_version,
        "to_version": to_version,
        "repo_url": repo_url,
        "commit": commit,
        "test_command": test_command,
        "state": State.INGEST,
        "step_count": 0,
        "token_count": 0,
        "execution_log": [],
        "deviations": [],
        "plan_attempts": 0,
        "inject_open_pr": inject_open_pr,
    }

    result = engine_run(initial, HANDLERS, cp, run_id=run_id)
    _report(result, run_id)


@app.command()
def approve(run_id: str, approver: str = "human", reason: str = "looks good"):
    init_tracing()
    cp = _checkpointer_singleton()
    decision = {"approved": True, "approver": approver, "reason": reason}
    result = engine_resume(run_id, cp, HANDLERS, decision)
    _report(result, run_id)


@app.command()
def reject(run_id: str, approver: str = "human", reason: str = "rejected"):
    init_tracing()
    cp = _checkpointer_singleton()
    decision = {"approved": False, "approver": approver, "reason": reason}
    result = engine_resume(run_id, cp, HANDLERS, decision)
    _report(result, run_id)


def _report(result, run_id: str):
    print(f"[bold green]run_id:[/] {run_id}")
    print(f"[bold green]state:[/] {result.state.get('state')}")
    if result.status == "interrupted":
        payload = result.interrupt_payload or {}
        print(f"[bold yellow]paused at:[/] {payload.get('kind')}")
        print(f"[bold yellow]resume with:[/] guarded-dep-agent approve {run_id}")
    else:
        print(f"[bold green]status:[/] {result.status}")
        print(f"[bold green]steps:[/] {result.state.get('step_count')}")


if __name__ == "__main__":
    app()
