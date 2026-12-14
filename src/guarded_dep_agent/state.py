"""Domain models for the agent.

State is a plain dict now — state_engine owns the state shape. This module
owns the domain vocabulary: State enum, Plan, PlanStep, ApprovalDecision,
DeviationNotice. All Pydantic, all JSON-serializable.
"""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class State(str, Enum):
    INGEST = "INGEST"
    BASELINE = "BASELINE"
    PLAN = "PLAN"
    AWAIT_APPROVAL = "AWAIT_APPROVAL"
    EXECUTE = "EXECUTE"
    REVIEW = "REVIEW"
    AWAIT_PR_APPROVAL = "AWAIT_PR_APPROVAL"
    DONE = "DONE"
    ABORTED = "ABORTED"
    FAILED = "FAILED"


class PlanStep(BaseModel):
    action: Literal["edit", "run_tests", "open_pr"]
    file: str | None = None
    from_version: str | None = None
    to_version: str | None = None
    scope: Literal["full", "subset"] | None = None


class Plan(BaseModel):
    files_to_change: list[str]
    expected_test_failures: list[str] = Field(default_factory=list)
    risk_notes: str = ""
    steps: list[PlanStep]


class ApprovalDecision(BaseModel):
    approved: bool
    approver: str
    reason: str = ""


class DeviationNotice(BaseModel):
    step_index: int
    action: str
    detail: dict
    reason: str
