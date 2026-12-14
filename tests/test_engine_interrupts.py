"""Phase 3 tests: interrupt/resume.

Proves:
- An interrupt halts the run and persists pending_interrupt.
- resume() re-dispatches the interrupting handler with __resume_value__.
- The handler can branch on the resume value (approve → continue; reject → end).
- resume() on a non-pending run fails with 'no_pending_interrupt'.
- Handler idempotency is the handler's responsibility (a documented, tested
  invariant — a handler that does non-idempotent work before interrupting
  will do it twice on resume).
"""

from __future__ import annotations

import os
import uuid

import pytest

from state_engine import (
    Checkpointer,
    EngineError,
    HandlerResult,
    resume,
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


def _approval_flow():
    """A handler that interrupts for approval, then continues or aborts.

    The invariant: it must detect __resume_value__ and branch accordingly.
    Before the interrupt, it appends "asked" to state["log"] — this WILL
    duplicate on resume (documented idempotency violation, tested below).
    """

    def ask(state):
        log = list(state.get("log", []))
        if "__resume_value__" in state:
            rv = state["__resume_value__"]
            if rv.get("approved"):
                log.append("approved")
                return HandlerResult(next_state="done", state_updates={"log": log})
            log.append("rejected")
            return HandlerResult(next_state="__end__", state_updates={"log": log})
        log.append("asked")
        return HandlerResult(
            next_state="done",
            state_updates={"log": log},
            interrupt={"kind": "approval", "prompt": "ok?"},
        )

    def done(state):
        return HandlerResult(next_state="__end__", state_updates={"finished": True})

    return {"ask": ask, "done": done}


def test_interrupt_persists_pending(cp):
    """Interrupt → status='interrupted', pending_interrupt stored."""
    run_id = str(uuid.uuid4())
    r = run({"__entry__": "ask"}, _approval_flow(), cp, run_id=run_id)
    assert r.status == "interrupted"
    assert r.interrupt_payload == {"kind": "approval", "prompt": "ok?"}

    cp.get(run_id)
    stored = cp.get(run_id)
    assert stored.pending_interrupt == {"kind": "approval", "prompt": "ok?"}
    assert stored.current_node == "ask"
    assert "asked" in stored.state["log"]


def test_resume_approve_continues(cp):
    """resume with approved=True → guarded handler continues correctly.

    The handler guards with `if "__resume_value__" in state:` and does NOT
    re-append "asked" on resume. This is the correct handler pattern.
    """
    run_id = str(uuid.uuid4())
    run({"__entry__": "ask"}, _approval_flow(), cp, run_id=run_id)

    r = resume(run_id, cp, _approval_flow(), {"approved": True})
    assert r.status == "completed"
    assert r.state["finished"] is True
    assert "approved" in r.state["log"]
    # Guarded handler: "asked" appears once (only the initial pass).
    assert r.state["log"].count("asked") == 1
    assert r.state["log"] == ["asked", "approved"]


def _naive_approval_flow():
    """A handler that violates the idempotency invariant.

    It appends "asked" BEFORE checking __resume_value__. On resume, the
    handler runs from the top, appends "asked" again, then sees the resume
    value and continues. Side effect fires twice — this is the documented
    invariant violation, not a bug in the engine.
    """
    def ask(state):
        log = list(state.get("log", []))
        log.append("asked")  # UNSAFE: runs on both passes
        if "__resume_value__" in state:
            rv = state["__resume_value__"]
            if rv.get("approved"):
                log.append("approved")
                return HandlerResult(next_state="done", state_updates={"log": log})
            log.append("rejected")
            return HandlerResult(next_state="__end__", state_updates={"log": log})
        return HandlerResult(
            next_state="done",
            state_updates={"log": log},
            interrupt={"kind": "approval", "prompt": "ok?"},
        )

    def done(state):
        return HandlerResult(next_state="__end__", state_updates={"finished": True})

    return {"ask": ask, "done": done}


def test_idempotency_violation_is_loud(cp):
    """A handler that ignores __resume_value__ guard performs side effects twice.

    This is the documented, tested behavior from spec §3.3. The engine does
    NOT dedupe. The test asserts the *violation*, so any change to
    re-execution semantics breaks loudly here.
    """
    run_id = str(uuid.uuid4())
    run({"__entry__": "ask"}, _naive_approval_flow(), cp, run_id=run_id)

    r = resume(run_id, cp, _naive_approval_flow(), {"approved": True})
    assert r.status == "completed"
    assert r.state["finished"] is True
    # Naive handler: "asked" appears TWICE — once pre-interrupt, once on resume.
    assert r.state["log"].count("asked") == 2
    assert r.state["log"] == ["asked", "asked", "approved"]


def test_resume_reject_aborts(cp):
    """resume with approved=False → handler re-dispatches, returns __end__."""
    run_id = str(uuid.uuid4())
    run({"__entry__": "ask"}, _approval_flow(), cp, run_id=run_id)

    r = resume(run_id, cp, _approval_flow(), {"approved": False})
    assert r.status == "completed"
    assert r.state.get("finished") is None  # never reached 'done'
    assert "rejected" in r.state["log"]
    assert "approved" not in r.state["log"]


def test_resume_without_pending_interrupt_fails(cp):
    """resume on a completed run → failed/no_pending_interrupt."""
    run_id = str(uuid.uuid4())
    # No-interrupt run
    handlers = {"a": lambda s: HandlerResult(next_state="__end__", state_updates={"x": 1})}
    run({"__entry__": "a"}, handlers, cp, run_id=run_id)

    r = resume(run_id, cp, handlers, {"approved": True})
    assert r.status == "failed"
    assert r.failed_reason == "no_pending_interrupt"


def test_resume_unknown_run_id_returns_not_found(cp):
    r = resume(str(uuid.uuid4()), cp, {}, {"approved": True})
    assert r.status == "not_found"


def test_resume_twice_second_fails(cp):
    """After resume clears the interrupt, a second resume fails loudly."""
    run_id = str(uuid.uuid4())
    run({"__entry__": "ask"}, _approval_flow(), cp, run_id=run_id)

    r1 = resume(run_id, cp, _approval_flow(), {"approved": True})
    assert r1.status == "completed"

    r2 = resume(run_id, cp, _approval_flow(), {"approved": True})
    assert r2.status == "failed"
    assert r2.failed_reason == "no_pending_interrupt"
