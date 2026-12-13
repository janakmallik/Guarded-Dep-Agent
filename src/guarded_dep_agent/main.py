from __future__ import annotations

import atexit
import uuid

import typer
from langgraph.types import Command
from rich import print

from .checkpointer import close_pool, get_checkpointer
from .graph import build_graph
from .state import AgentState, State
from .tracing import init_tracing

atexit.register(close_pool)

app = typer.Typer(help="Guarded-Dep-Agent CLI")


@app.callback()
def _root():
    """Guarded-Dep-Agent CLI root."""
    pass


def _graph():
    init_tracing()
    return build_graph(get_checkpointer())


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
        help="Force an open_pr step into the plan (test harness for Day 6b kill test)",
    ),
):
    graph = _graph()
    run_id = str(uuid.uuid4())
    config = {"configurable": {"thread_id": run_id}}
    initial: AgentState = {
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
    final = graph.invoke(initial, config=config)
    print(f"[bold green]run_id:[/] {run_id}")
    print(f"[bold green]state:[/] {final.get('state')}")
    if "__interrupt__" in final:
        intr = final["__interrupt__"][0]
        print(f"[bold yellow]paused at:[/] {intr.value.get('kind')}")
        print(f"[bold yellow]resume with:[/] guarded-dep-agent approve {run_id}")
    else:
        print(f"[bold green]steps:[/] {final.get('step_count')}")


@app.command()
def approve(run_id: str, approver: str = "human", reason: str = "looks good"):
    graph = _graph()
    config = {"configurable": {"thread_id": run_id}}
    decision = {"approved": True, "approver": approver, "reason": reason}
    final = graph.invoke(Command(resume=decision), config=config)
    _report(final, run_id)


@app.command()
def reject(run_id: str, approver: str = "human", reason: str = "rejected"):
    graph = _graph()
    config = {"configurable": {"thread_id": run_id}}
    decision = {"approved": False, "approver": approver, "reason": reason}
    final = graph.invoke(Command(resume=decision), config=config)
    _report(final, run_id)


def _report(final: dict, run_id: str):
    print(f"[bold green]run_id:[/] {run_id}")
    print(f"[bold green]state:[/] {final.get('state')}")
    if "__interrupt__" in final:
        intr = final["__interrupt__"][0]
        print(f"[bold yellow]paused at:[/] {intr.value.get('kind')}")
        print(f"[bold yellow]resume with:[/] guarded-dep-agent approve {run_id}")
    else:
        print(f"[bold green]steps:[/] {final.get('step_count')}")


if __name__ == "__main__":
    app()
