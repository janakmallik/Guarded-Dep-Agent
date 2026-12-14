"""Phase 1 tests: run_in_memory.

Eight tests. Each maps to one or more of the spec's 20 acceptance criteria
(relevant subset for Phase 1: criteria 2, 3, 9, 11, 18, 20).
"""

from __future__ import annotations

import pytest

from state_engine import EngineError, HandlerResult, run_in_memory

# ---- helpers ----


def _setter(name: str, value):
    """Handler that sets state[name]=value and advances to next node."""

    def h(state):
        return HandlerResult(
            next_state=state["__test_next__"],
            state_updates={name: value},
        )

    return h


def _terminal(state):
    return HandlerResult(next_state="__end__", state_updates={"done": True})


# ---- tests ----


def test_linear_run_completes():
    """Three-node linear graph, no interrupts."""
    handlers = {
        "a": lambda s: HandlerResult(next_state="b", state_updates={"a": 1}),
        "b": lambda s: HandlerResult(next_state="c", state_updates={"b": 2}),
        "c": _terminal,
    }
    result = run_in_memory({"__entry__": "a"}, handlers)
    assert result.status == "completed"
    assert result.state["a"] == 1
    assert result.state["b"] == 2
    assert result.state["done"] is True
    assert result.state["__terminal__"] is True
    assert result.interrupt_payload is None
    assert result.failed_reason is None
    assert result.version == 3


def test_missing_entry_raises():
    with pytest.raises(EngineError, match="__entry__"):
        run_in_memory({}, handlers={})


def test_unknown_entry_raises():
    with pytest.raises(EngineError, match="unknown entry"):
        run_in_memory({"__entry__": "nope"}, handlers={})


def test_unknown_next_state_fails():
    """A handler returns a next_state that isn't registered."""
    handlers = {
        "a": lambda s: HandlerResult(next_state="ghost", state_updates={}),
    }
    result = run_in_memory({"__entry__": "a"}, handlers)
    assert result.status == "failed"
    assert "unknown state" in result.failed_reason
    assert result.state["__failed__"]


def test_handler_exception_fails_durably():
    """Handler raises — run fails, exception is recorded in state."""

    def boom(state):
        raise ValueError("kaboom")

    handlers = {"a": boom}
    result = run_in_memory({"__entry__": "a"}, handlers)
    assert result.status == "failed"
    assert "kaboom" in result.failed_reason
    assert "ValueError" in result.failed_reason
    assert "kaboom" in result.state["__failed__"]


def test_interrupt_halts_run():
    """Handler returns interrupt — run stops, payload preserved."""

    def interrupt_handler(state):
        return HandlerResult(
            next_state="b",
            state_updates={"reached": "a"},
            interrupt={"kind": "approval", "msg": "ok?"},
        )

    handlers = {
        "a": interrupt_handler,
        "b": _terminal,
    }
    result = run_in_memory({"__entry__": "a"}, handlers)
    assert result.status == "interrupted"
    assert result.interrupt_payload == {"kind": "approval", "msg": "ok?"}
    assert result.state["reached"] == "a"
    assert result.state.get("__terminal__") is None


def test_step_budget_exhausted():
    """A handler cycles forever — bounded by MAX_STEPS_PER_RUN."""

    def loop(state):
        return HandlerResult(next_state="a", state_updates={"n": state.get("n", 0) + 1})

    handlers = {"a": loop}
    result = run_in_memory({"__entry__": "a"}, handlers)
    assert result.status == "failed"
    assert "step_budget_exhausted" in result.failed_reason


def test_reserved_key_violation_fails():
    """A handler tries to set __terminal__ — engine rejects (criterion 20)."""

    def bad(state):
        return HandlerResult(next_state="__end__", state_updates={"__terminal__": True})

    handlers = {"a": bad}
    result = run_in_memory({"__entry__": "a"}, handlers)
    assert result.status == "failed"
    assert "reserved_key_violation" in result.failed_reason
    assert result.state["__failed__"].endswith("__terminal__")


def test_empty_next_state_raises_at_construction():
    """HandlerResult with empty next_state raises before reaching the engine."""
    with pytest.raises(EngineError, match="next_state"):
        HandlerResult(next_state="", state_updates={})


def test_handler_receives_copy_of_state():
    """Handler mutating its input dict does not corrupt engine state."""

    def mutator(state):
        state["cheat"] = True  # mutate in place
        return HandlerResult(next_state="__end__", state_updates={})

    handlers = {"a": mutator}
    result = run_in_memory({"__entry__": "a"}, handlers)
    assert result.status == "completed"
    assert "cheat" not in result.state
