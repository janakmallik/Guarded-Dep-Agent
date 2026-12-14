"""Core types for state_engine.

Zero dependencies outside stdlib + pydantic. No knowledge of agents,
LLMs, sandboxes, or any specific workload.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Literal

from pydantic import BaseModel

RESERVED_KEYS = frozenset({"__terminal__", "__resume_value__", "__failed__", "__entry__"})


class EngineError(RuntimeError):
    """Raised for engine contract violations (unknown state, reserved key, etc.)."""


RunStatus = Literal[
    "completed",
    "interrupted",
    "failed",
    "not_found",
    "duplicate_run_id",
]


@dataclass(frozen=True)
class HandlerResult:
    """What a handler returns.

    next_state == "__end__" terminates the run.
    interrupt is not None iff the handler wants to pause.
    state_updates is merged into state before the next commit.
    """

    next_state: str
    state_updates: dict = field(default_factory=dict)
    interrupt: dict | None = None

    def __post_init__(self) -> None:
        if not self.next_state:
            raise EngineError("HandlerResult.next_state must be non-empty")
        if self.interrupt is not None and not isinstance(self.interrupt, dict):
            raise EngineError("HandlerResult.interrupt must be a dict or None")


Handler = Callable[[dict], HandlerResult]


@dataclass(frozen=True)
class RunResult:
    run_id: str
    state: dict
    status: RunStatus
    interrupt_payload: dict | None
    failed_reason: str | None
    version: int

    def __post_init__(self) -> None:
        if self.status == "interrupted" and self.interrupt_payload is None:
            raise EngineError("interrupted status requires interrupt_payload")
        if self.status != "interrupted" and self.interrupt_payload is not None:
            raise EngineError("non-interrupted status must have interrupt_payload=None")
        if self.status == "failed" and not self.failed_reason:
            raise EngineError("failed status requires failed_reason")
        if self.status != "failed" and self.failed_reason is not None:
            raise EngineError("non-failed status must have failed_reason=None")


class Checkpoint(BaseModel):
    """The durable record of a run at a commit boundary. Phase 2 populates this."""

    run_id: str
    state: dict
    current_node: str
    pending_interrupt: dict | None
    version: int
    updated_at: datetime


@dataclass(frozen=True)
class RunSummary:
    """Lightweight row for list_runs. Omits full state for brevity."""

    run_id: str
    current_node: str
    status: str
    created_at: datetime
    updated_at: datetime