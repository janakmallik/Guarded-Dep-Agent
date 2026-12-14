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
from state_engine import Checkpointer

from ..config import get_settings
from ..graph import HANDLERS
from ..state import State

ROOT = Path(__file__).resolve().parents[3]


def _load_tasks(limit: int) -> list[dict]:
    data = yaml.safe_load((ROOT / "tasks" / "tasks.yaml").read_text())
    return data["tasks"][:limit]


def _run_task(task: dict, cp) -> dict:
    from state_engine import resume as engine_resume, run as engine_run

    run_id = str(uuid.uuid4())
    initial = {
        "__entry__": "ingest",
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
        "inject_open_pr": task.get("inject_open_pr", False),
    }

    result = engine_run(initial, HANDLERS, cp, run_id=run_id)
    deviation_seen = False
    for _ in range(4):
        if result.status != "interrupted":
            break
        payload = result.interrupt_payload or {}
        if payload.get("kind") == "deviation":
            deviation_seen = True
        result = engine_resume(
            run_id,
            cp,
            HANDLERS,
            {"approved": True, "approver": "benchmark", "reason": "auto"},
        )

    final_state_str = result.state.get("state")
    if isinstance(final_state_str, str):
        final_state = State(final_state_str)
    else:
        final_state = final_state_str

    failure_reason = result.state.get("failure_reason")
    is_pass_expected = task["expected_outcome"] == "tests_pass"
    is_fail_expected = task["expected_outcome"] == "tests_fail_with_reason"
    deviation_fired = deviation_seen or bool(result.state.get("deviations"))
    success = (
        (final_state == State.DONE and is_pass_expected and not failure_reason)
        or (final_state in (State.FAILED, State.ABORTED) and is_fail_expected)
        or (final_state in (State.FAILED, State.ABORTED) and deviation_fired and is_fail_expected)
    )
    hang = failure_reason == "step_budget_exhausted"
    return {
        "task_id": task["id"],
        "final_state": final_state.value if final_state else None,
        "success": success,
        "hang": hang,
        "plan_attempts": result.state.get("plan_attempts", 0),
        "failure_reason": failure_reason,
        "deviation_fired": deviation_fired,
    }


def run(limit: int, output: Path) -> dict:
    cp = Checkpointer(get_settings().postgres_url)
    cp.setup()
    tasks = _load_tasks(limit)
    results = []
    try:
        for t in tasks:
            print(f"[bench] {t['id']} ({t['dependency']} {t['from_version']}→{t['to_version']})")
            r = _run_task(t, cp)
            print(f"[bench]   {r['final_state']}  success={r['success']}")
            results.append(r)
    finally:
        cp.close()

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
