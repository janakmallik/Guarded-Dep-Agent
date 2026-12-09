from __future__ import annotations

import uuid

import typer
from rich import print

from .graph import build_stub_graph
from .state import AgentState, State
from .tracing import init_tracing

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
    stub: bool = typer.Option(False, "--stub", help="Run stubbed graph (no LLM, no sandbox)"),
):
    if not stub:
        raise typer.BadParameter("Only --stub is supported in Day 1")

    init_tracing()
    graph = build_stub_graph()

    initial: AgentState = {
        "run_id": str(uuid.uuid4()),
        "task_id": "manual",
        "repo_path": repo_path,
        "dependency": dependency,
        "from_version": from_version,
        "to_version": to_version,
        "state": State.INGEST,
        "step_count": 0,
        "token_count": 0,
        "execution_log": [],
        "deviations": [],
    }
    final = graph.invoke(initial)
    print(f"[bold green]run_id:[/] {final['run_id']}")
    print(f"[bold green]final state:[/] {final['state']}")
    print(f"[bold green]steps:[/] {final['step_count']}")
    print(f"[bold green]log:[/] {final['execution_log']}")


if __name__ == "__main__":
    app()
