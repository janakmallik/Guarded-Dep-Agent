"""The execution loop.

Phase 1: in-memory only. No persistence, no resume.

Public entry: run_in_memory(initial_state, handlers, run_id) -> RunResult

Phase 2 adds a checkpointer and a real run(). Phase 3 adds resume().
"""

from __future__ import annotations

import uuid
from typing import Any

from .types import (
    RESERVED_KEYS,
    EngineError,
    Handler,
    HandlerResult,
    RunResult,
)

MAX_STEPS_PER_RUN = 100  # hard bound; exceeding it is a bug, not a slow run


def run_in_memory(
    initial_state: dict,
    handlers: dict[str, Handler],
    run_id: str | None = None,
) -> RunResult:
    """Execute a run from initial_state["__entry__"] until terminal, interrupt, or failure.

    No persistence. Each handler invocation starts from the current in-memory
    state. Interrupts halt the run and return the payload in the RunResult.
    """
    if "__entry__" not in initial_state:
        raise EngineError("initial_state must contain '__entry__'")
    entry = initial_state["__entry__"]
    if entry not in handlers:
        raise EngineError(f"unknown entry state: {entry!r}")

    run_id = run_id or str(uuid.uuid4())
    state = dict(initial_state)  # copy
    current = entry
    version = 0
    steps = 0

    while True:
        steps += 1
        if steps > MAX_STEPS_PER_RUN:
            return RunResult(
                run_id=run_id,
                state=state,
                status="failed",
                interrupt_payload=None,
                failed_reason=f"step_budget_exhausted: {MAX_STEPS_PER_RUN} steps",
                version=version,
            )

        if current not in handlers:
            state = {**state, "__failed__": f"unknown state: {current!r}"}
            return RunResult(
                run_id=run_id,
                state=state,
                status="failed",
                interrupt_payload=None,
                failed_reason=state["__failed__"],
                version=version,
            )

        handler = handlers[current]
        try:
            result = handler(dict(state))
        except Exception as e:
            state = dict(state)
            state["__failed__"] = f"{type(e).__name__}: {e}"
            return RunResult(
                run_id=run_id,
                state=state,
                status="failed",
                interrupt_payload=None,
                failed_reason=state["__failed__"],
                version=version,
            )

        # Validate reserved-key contract BEFORE applying updates.
        violation = _reserved_key_violation(result.state_updates)
        if violation:
            state = dict(state)
            state["__failed__"] = f"reserved_key_violation: {violation}"
            return RunResult(
                run_id=run_id,
                state=state,
                status="failed",
                interrupt_payload=None,
                failed_reason=state["__failed__"],
                version=version,
            )

        # Apply updates.
        state = {**state, **result.state_updates}
        version += 1

        # Interrupt? Halt.
        if result.interrupt is not None:
            return RunResult(
                run_id=run_id,
                state=state,
                status="interrupted",
                interrupt_payload=result.interrupt,
                failed_reason=None,
                version=version,
            )

        # Terminal?
        if result.next_state == "__end__":
            state = {**state, "__terminal__": True}
            return RunResult(
                run_id=run_id,
                state=state,
                status="completed",
                interrupt_payload=None,
                failed_reason=None,
                version=version,
            )

        current = result.next_state


def _reserved_key_violation(updates: dict) -> str | None:
    """Returns the first reserved key found in updates, or None."""
    for key in updates:
        if key in RESERVED_KEYS:
            return key
    return None
