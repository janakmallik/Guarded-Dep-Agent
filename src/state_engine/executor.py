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


def run(
    initial_state: dict,
    handlers: dict[str, Handler],
    checkpointer: "Checkpointer",
    run_id: str | None = None,
) -> RunResult:
    """Start a run with persistence. Every handler return commits a checkpoint.

    Uses plain INSERT for the initial row. Duplicate run_id → status="duplicate_run_id".

    No interrupt handling beyond persisting the pending_interrupt field on commit.
    Real resume semantics land in Phase 3 via resume().
    """
    from .checkpointer import DuplicateRunId

    if "__entry__" not in initial_state:
        raise EngineError("initial_state must contain '__entry__'")
    entry = initial_state["__entry__"]
    if entry not in handlers:
        raise EngineError(f"unknown entry state: {entry!r}")

    run_id = run_id or str(uuid.uuid4())
    state = dict(initial_state)

    # Initial insert commits the starting state at version 1.
    try:
        version = checkpointer.insert(run_id, state, current_node=entry)
    except DuplicateRunId:
        return RunResult(
            run_id=run_id,
            state=state,
            status="duplicate_run_id",
            interrupt_payload=None,
            failed_reason=None,
            version=0,
        )

    return _advance(
        run_id=run_id,
        state=state,
        current_node=entry,
        version=version,
        handlers=handlers,
        checkpointer=checkpointer,
    )


def recover(
    run_id: str,
    checkpointer: "Checkpointer",
    handlers: dict[str, Handler],
    resume_value: dict | None = None,
) -> RunResult:
    """Continue a run from its last committed checkpoint.

    No interrupt-specific logic. Passes resume_value into state as __resume_value__
    if provided (Phase 3 uses this). Phase 2 passes None.

    If the run has a pending interrupt, resumes by re-dispatching the current node.
    If the run is already terminal, returns status from stored state.
    """
    cp = checkpointer.get(run_id)
    if cp is None:
        return RunResult(
            run_id=run_id,
            state={},
            status="not_found",
            interrupt_payload=None,
            failed_reason=None,
            version=0,
        )

    # Already terminal or failed → return stored status, no advance.
    if cp.state.get("__failed__"):
        return RunResult(
            run_id=run_id,
            state=cp.state,
            status="failed",
            interrupt_payload=None,
            failed_reason=cp.state["__failed__"],
            version=cp.version,
        )
    if cp.state.get("__terminal__"):
        return RunResult(
            run_id=run_id,
            state=cp.state,
            status="completed",
            interrupt_payload=None,
            failed_reason=None,
            version=cp.version,
        )

    state = dict(cp.state)
    if resume_value is not None:
        state["__resume_value__"] = resume_value
    return _advance(
        run_id=run_id,
        state=state,
        current_node=cp.current_node,
        version=cp.version,
        handlers=handlers,
        checkpointer=checkpointer,
    )


def resume(
    run_id: str,
    checkpointer: "Checkpointer",
    handlers: dict[str, Handler],
    resume_value: dict,
) -> RunResult:
    """Continue a run from a pending interrupt with a human decision.

    Requires the run to have a pending_interrupt. If it doesn't, returns
    status='failed' with reason 'no_pending_interrupt' — the caller passed
    a decision for a run that wasn't waiting on anything.

    The resume_value is placed in state['__resume_value__'] before the
    interrupting handler is re-dispatched. The handler sees this and decides
    what to do. The engine does not validate the resume_value's shape.

    Idempotency invariant: any handler that returns interrupt=... must be
    idempotent up to the interrupt point. Side effects before interrupt
    will fire twice — once on the original pass, once on resume. Use
    action_log or equivalent for deduplication (the engine does not
    dedupe; see docs/engine.md and Incident 3).
    """
    cp = checkpointer.get(run_id)
    if cp is None:
        return RunResult(
            run_id=run_id,
            state={},
            status="not_found",
            interrupt_payload=None,
            failed_reason=None,
            version=0,
        )

    if cp.pending_interrupt is None:
        return RunResult(
            run_id=run_id,
            state=cp.state,
            status="failed",
            interrupt_payload=None,
            failed_reason="no_pending_interrupt",
            version=cp.version,
        )

    if cp.state.get("__failed__"):
        return RunResult(
            run_id=run_id,
            state=cp.state,
            status="failed",
            interrupt_payload=None,
            failed_reason=cp.state["__failed__"],
            version=cp.version,
        )

    if cp.state.get("__terminal__"):
        return RunResult(
            run_id=run_id,
            state=cp.state,
            status="completed",
            interrupt_payload=None,
            failed_reason=None,
            version=cp.version,
        )

    state = dict(cp.state)
    state["__resume_value__"] = resume_value
    return _advance(
        run_id=run_id,
        state=state,
        current_node=cp.current_node,
        version=cp.version,
        handlers=handlers,
        checkpointer=checkpointer,
    )


def _advance(
    *,
    run_id: str,
    state: dict,
    current_node: str,
    version: int,
    handlers: dict[str, Handler],
    checkpointer: "Checkpointer",
) -> RunResult:
    """Shared loop body for run() and recover(). Dispatches handlers, commits after each."""
    from .checkpointer import ConcurrentResume

    steps = 0
    current = current_node

    while True:
        steps += 1
        if steps > MAX_STEPS_PER_RUN:
            state = {**state, "__failed__": f"step_budget_exhausted: {MAX_STEPS_PER_RUN} steps"}
            try:
                version = checkpointer.update(run_id, version, state, current, interrupt=None)
            except ConcurrentResume:
                pass
            return RunResult(
                run_id=run_id,
                state=state,
                status="failed",
                interrupt_payload=None,
                failed_reason=state["__failed__"],
                version=version,
            )

        if current not in handlers:
            state = {**state, "__failed__": f"unknown state: {current!r}"}
            try:
                version = checkpointer.update(run_id, version, state, current, interrupt=None)
            except ConcurrentResume:
                pass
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
            state = {**state, "__failed__": f"{type(e).__name__}: {e}"}
            try:
                version = checkpointer.update(run_id, version, state, current, interrupt=None)
            except ConcurrentResume:
                pass
            return RunResult(
                run_id=run_id,
                state=state,
                status="failed",
                interrupt_payload=None,
                failed_reason=state["__failed__"],
                version=version,
            )

        violation = _reserved_key_violation(result.state_updates)
        if violation:
            state = {**state, "__failed__": f"reserved_key_violation: {violation}"}
            try:
                version = checkpointer.update(run_id, version, state, current, interrupt=None)
            except ConcurrentResume:
                pass
            return RunResult(
                run_id=run_id,
                state=state,
                status="failed",
                interrupt_payload=None,
                failed_reason=state["__failed__"],
                version=version,
            )

        # Apply updates, clear one-shot resume value.
        next_state = {**state, **result.state_updates}
        next_state.pop("__resume_value__", None)

        # Interrupt: halt, persist pending.
        if result.interrupt is not None:
            try:
                version = checkpointer.update(
                    run_id, version, next_state, current, interrupt=result.interrupt
                )
            except ConcurrentResume:
                return RunResult(
                    run_id=run_id,
                    state=next_state,
                    status="failed",
                    interrupt_payload=None,
                    failed_reason="concurrent_resume",
                    version=version,
                )
            return RunResult(
                run_id=run_id,
                state=next_state,
                status="interrupted",
                interrupt_payload=result.interrupt,
                failed_reason=None,
                version=version,
            )

        # Terminal.
        if result.next_state == "__end__":
            next_state = {**next_state, "__terminal__": True}
            try:
                version = checkpointer.update(run_id, version, next_state, current, interrupt=None)
            except ConcurrentResume:
                return RunResult(
                    run_id=run_id,
                    state=next_state,
                    status="failed",
                    interrupt_payload=None,
                    failed_reason="concurrent_resume",
                    version=version,
                )
            return RunResult(
                run_id=run_id,
                state=next_state,
                status="completed",
                interrupt_payload=None,
                failed_reason=None,
                version=version,
            )

        # Advance.
        try:
            version = checkpointer.update(
                run_id, version, next_state, result.next_state, interrupt=None
            )
        except ConcurrentResume:
            return RunResult(
                run_id=run_id,
                state=next_state,
                status="failed",
                interrupt_payload=None,
                failed_reason="concurrent_resume",
                version=version,
            )
        state = next_state
        current = result.next_state
