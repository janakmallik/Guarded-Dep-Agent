"""Run benchmark tasks end-to-end against the stubbed execute node.

Day 3: execute/review are no-ops (stub returns "tests pass"). Real Docker
sandbox lands Day 4. The runner's contract stays the same.
"""

from __future__ import annotations

import argparse
import json
import uuid
from pathlib import Path

import yaml
from langgraph.types import Command

from ..checkpointer import close_pool, get_checkpointer
from ..graph import build_graph
from ..state import State

ROOT = Path(__file__).resolve().parents[3]


def _load_tasks(limit: int) -> list[dict]:
    data = yaml.safe_load((ROOT / "tasks" / "tasks.yaml").read_text())
    return data["tasks"][:limit]


def _run_task(task: dict, graph) -> dict:
    run_id = str(uuid.uuid4())
    config = {"configurable": {"thread_id": run_id}}
    initial = {
        "run_id": run_id,
        "task_id": task["id"],
        "repo_path": f"/tmp/bench/{task['id']}",
        "dependency": task["dependency"],
        "from_version": task["from_version"],
        "to_version": task["to_version"],
        "repo_url": task["repo_url"],
        "commit": task["commit"],
        "test_command": task["test_command"],
        "deviation_inject": task.get("deviation_inject", ""),
        "state": State.INGEST,
        "step_count": 0,
        "token_count": 0,
        "execution_log": [],
        "deviations": [],
        "plan_attempts": 0,
    }
    out = graph.invoke(initial, config=config)
    deviation_seen = False
    for _ in range(4):
        if "__interrupt__" not in out:
            break
        intr = out["__interrupt__"][0]
        kind = intr.value.get("kind") if hasattr(intr, "value") else None
        if kind == "deviation":
            deviation_seen = True
        out = graph.invoke(
            Command(resume={"approved": True, "approver": "benchmark", "reason": "auto"}),
            config=config,
        )
    final_state = out.get("state")
    failure_reason = out.get("failure_reason")
    is_pass_expected = task["expected_outcome"] == "tests_pass"
    is_fail_expected = task["expected_outcome"] == "tests_fail_with_reason"
    deviation_fired = deviation_seen or bool(out.get("deviations"))
    success = (
        (final_state == State.DONE and is_pass_expected and not failure_reason)
        or (final_state in (State.FAILED, State.ABORTED) and is_fail_expected)
        or (final_state in (State.FAILED, State.ABORTED) and deviation_fired and is_fail_expected)
    )
    hang = out.get("failure_reason") == "step_budget_exhausted"
    return {
        "task_id": task["id"],
        "final_state": final_state.value if final_state else None,
        "success": success,
        "hang": hang,
        "plan_attempts": out.get("plan_attempts", 0),
        "failure_reason": out.get("failure_reason"),
        "deviation_fired": deviation_fired,
    }


def run(limit: int, output: Path) -> dict:
    graph = build_graph(get_checkpointer())
    tasks = _load_tasks(limit)
    results = []
    try:
        for t in tasks:
            print(f"[bench] {t['id']} ({t['dependency']} {t['from_version']}→{t['to_version']})")
            r = _run_task(t, graph)
            print(f"[bench]   {r['final_state']}  success={r['success']}")
            results.append(r)
    finally:
        close_pool()

    n = len(results)
    success_rate = sum(r["success"] for r in results) / n if n else 0.0
    no_hang_rate = sum(not r["hang"] for r in results) / n if n else 1.0
    deviations_fired = sum(1 for r in results if r.get("deviation_fired"))
    summary = {
        "task_count": n,
        "success_rate": success_rate,
        "no_hang_rate": no_hang_rate,
        "deviations_fired": deviations_fired,
        "results": results,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(summary, indent=2))
    print(f"[bench] wrote {output}")
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    run(args.limit, args.output)
