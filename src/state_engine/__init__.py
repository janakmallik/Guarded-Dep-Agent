"""state_engine — a durable state machine with interrupt/resume.

Standalone. Zero dependencies on any specific workload.

Phase 2: Postgres checkpointer + run() + recover().
Phase 3: resume() with interrupt semantics.
"""

from .checkpointer import Checkpointer, ConcurrentResume, DuplicateRunId
from .executor import recover, resume, run, run_in_memory
from .types import (
    Checkpoint,
    EngineError,
    Handler,
    HandlerResult,
    RunResult,
    RunStatus,
    RunSummary,
)

__all__ = [
    "Checkpoint",
    "Checkpointer",
    "ConcurrentResume",
    "DuplicateRunId",
    "EngineError",
    "Handler",
    "HandlerResult",
    "RunResult",
    "RunStatus",
    "RunSummary",
    "recover",
    "resume",
    "run",
    "run_in_memory",
]

__version__ = "0.2.0"
