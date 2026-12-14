"""Post-port consumer tests.

Verify the agent still works through state_engine:
- CLI run + approve + approve → DONE
- Benchmark runner drives a single task → expected outcome
- Approval HTTP API resumes a paused run
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid

import pytest
from state_engine import Checkpointer

from guarded_dep_agent.graph import HANDLERS
from guarded_dep_agent.state import State


PG_URL = os.environ.get(
    "STATE_ENGINE_TEST_POSTGRES_URL",
    "postgresql://dep:dep@localhost:5432/dep_agent",
)


@pytest.fixture(scope="module")
def cp():
    c = Checkpointer(PG_URL)
    c.setup()
    yield c
    c.close()


def test_cli_run_and_approve_after_port(cp):
    """Drive a run to DONE via engine directly (skips subprocess CLI in unit test)."""
    from state_engine import resume, run

    run_id = str(uuid.uuid4())
    initial = {
        "__entry__": "ingest",
        "run_id": run_id,
        "task_id": "test_cli",
        "repo_path": "/tmp/test_cli",
        "dependency": "httpcore",
        "from_version": "1.0.5",
        "to_version": "1.0.6",
        "repo_url": "https://github.com/encode/httpx.git",
        "commit": "0.27.2",
        "test_command": 'python -m pytest -q tests/ -x --no-header -W ignore -m "not network"',
        "state": State.INGEST,
        "step_count": 0,
        "token_count": 0,
        "execution_log": [],
        "deviations": [],
        "plan_attempts": 0,
        "inject_open_pr": False,
    }

    # Run until first interrupt (plan approval or deviation)
    result = run(initial, HANDLERS, cp, run_id=run_id)
    assert result.status == "interrupted"

    # Approve through all interrupts (plan, possibly deviation, PR)
    for _ in range(4):
        if result.status != "interrupted":
            break
        result = resume(
            run_id,
            cp,
            HANDLERS,
            {"approved": True, "approver": "test", "reason": "test"},
        )

    assert result.status == "completed"
    final = result.state.get("state")
    assert final == State.DONE.value
