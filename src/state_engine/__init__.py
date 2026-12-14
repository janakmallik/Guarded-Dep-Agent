"""state_engine — a durable state machine with interrupt/resume.

Standalone. Zero dependencies on any specific workload.

Phase 1: run_in_memory only.
Phase 2: Postgres checkpointer + run().
Phase 3: interrupt/resume.
"""

from .executor import run_in_memory
from .types import (
    Checkpoint,
    EngineError,
    Handler,
    HandlerResult,
    RunResult,
    RunStatus,
)

__all__ = [
    "Checkpoint",
    "EngineError",
    "Handler",
    "HandlerResult",
    "RunResult",
    "RunStatus",
    "run_in_memory",
]

__version__ = "0.1.0"
