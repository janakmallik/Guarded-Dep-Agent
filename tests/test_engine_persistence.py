"""Phase 2 tests: durability.

Requires a live Postgres at POSTGRES_URL or the default.
Each test uses a fresh run_id. The engine_runs table grows across tests; no cleanup.
"""

from __future__ import annotations

import multiprocessing
import os
import signal
import sys
import time
import uuid
from pathlib import Path

import pytest

from state_engine import (
    Checkpointer,
    ConcurrentResume,
    DuplicateRunId,
    EngineError,
    HandlerResult,
    recover,
    run,
)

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


# ---- helpers ----


def _three_step_handlers():
    return {
        "a": lambda s: HandlerResult(next_state="b", state_updates={"a": 1}),
        "b": lambda s: HandlerResult(next_state="c", state_updates={"b": 2}),
        "c": lambda s: HandlerResult(next_state="__end__", state_updates={"c": 3}),
    }


# ---- tests ----


def test_run_persists_checkpoints(cp):
    """3-step run → 1 row at version 4 (initial insert + 3 updates)."""
    run_id = str(uuid.uuid4())
    result = run({"__entry__": "a"}, _three_step_handlers(), cp, run_id=run_id)
    assert result.status == "completed"
    assert result.version == 4  # insert(v1) + a(v2) + b(v3) + c(v4 → terminal)
    stored = cp.get(run_id)
    assert stored is not None
    assert stored.state["a"] == 1
    assert stored.state["b"] == 2
    assert stored.state["c"] == 3
    assert stored.state["__terminal__"] is True
    assert stored.version == 4


def test_run_duplicate_id_returns_duplicate_status(cp):
    """Same run_id twice → second returns duplicate_run_id."""
    run_id = str(uuid.uuid4())
    r1 = run({"__entry__": "a"}, _three_step_handlers(), cp, run_id=run_id)
    assert r1.status == "completed"
    r2 = run({"__entry__": "a"}, _three_step_handlers(), cp, run_id=run_id)
    assert r2.status == "duplicate_run_id"
    assert r2.version == 0


def test_recover_unknown_run_id_returns_not_found(cp):
    r = recover(str(uuid.uuid4()), cp, _three_step_handlers())
    assert r.status == "not_found"


def test_recover_terminal_run_returns_completed(cp):
    """recover on a completed run returns the stored status without advancing."""
    run_id = str(uuid.uuid4())
    run({"__entry__": "a"}, _three_step_handlers(), cp, run_id=run_id)
    r = recover(run_id, cp, _three_step_handlers())
    assert r.status == "completed"
    assert r.version == 4


def test_recover_failed_run_returns_failed(cp):
    """A handler exception writes __failed__; recover returns failed."""

    def boom(s):
        raise ValueError("nope")

    handlers = {"a": boom}
    run_id = str(uuid.uuid4())
    r = run({"__entry__": "a"}, handlers, cp, run_id=run_id)
    assert r.status == "failed"
    r2 = recover(run_id, cp, handlers)
    assert r2.status == "failed"
    assert "nope" in r2.failed_reason


def test_get_state_reads_row(cp):
    run_id = str(uuid.uuid4())
    run({"__entry__": "a"}, _three_step_handlers(), cp, run_id=run_id)
    stored = cp.get(run_id)
    assert stored is not None
    assert stored.run_id == run_id
    assert stored.current_node == "c"  # last node reached before terminal
    assert stored.pending_interrupt is None


def test_list_runs_orders_by_updated_at_desc(cp):
    ids = []
    for _ in range(3):
        rid = str(uuid.uuid4())
        run({"__entry__": "a"}, _three_step_handlers(), cp, run_id=rid)
        ids.append(rid)
        time.sleep(0.01)  # ensure updated_at differs
    runs = cp.list(limit=3)
    # First three should be the three we just made, in reverse order
    top3 = [r.run_id for r in runs[:3]]
    assert top3[0] == ids[2]
    assert top3[1] == ids[1]
    assert top3[2] == ids[0]


def test_optimistic_lock_rejects_stale_write(cp):
    """Write with a stale expected_version raises ConcurrentResume."""
    run_id = str(uuid.uuid4())
    run({"__entry__": "a"}, _three_step_handlers(), cp, run_id=run_id)
    stored = cp.get(run_id)
    assert stored is not None
    # Try to update with version - 1 → fails
    with pytest.raises(ConcurrentResume):
        cp.update(run_id, stored.version - 1, {"cheat": True}, "a", interrupt=None)


def _concurrent_run_worker(queue, run_id):
    """Module-level so multiprocessing can pickle it (Python 3.14 forkserver)."""
    try:
        result = run(
            {"__entry__": "a"},
            _three_step_handlers(),
            Checkpointer(PG_URL),
            run_id=run_id,
        )
        queue.put(result.status)
    except Exception as e:
        queue.put(f"exception:{type(e).__name__}:{e}")


def test_concurrent_run_same_id_one_wins_one_duplicate(cp):
    """Two processes call run() with the same run_id simultaneously.

    Exactly one gets completed/interrupted, the other gets duplicate_run_id.
    """
    run_id = str(uuid.uuid4())

    q = multiprocessing.Queue()
    procs = [
        multiprocessing.Process(target=_concurrent_run_worker, args=(q, run_id))
        for _ in range(2)
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=30)

    results = [q.get(timeout=5) for _ in range(2)]
    completed = [r for r in results if r == "completed"]
    dup = [r for r in results if r == "duplicate_run_id"]
    assert len(completed) == 1, f"expected 1 completed, got {results}"
    assert len(dup) == 1, f"expected 1 duplicate, got {results}"
