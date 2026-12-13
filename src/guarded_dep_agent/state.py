from __future__ import annotations

from enum import Enum
from typing import Annotated, Literal, TypedDict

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


TERMINAL_STATES = {State.DONE, State.ABORTED, State.FAILED}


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


def _append(left: list, right: list) -> list:
    return left + right


class AgentState(TypedDict, total=False):
    # identity
    run_id: str
    task_id: str
    repo_path: str
    dependency: str
    from_version: str
    to_version: str
    repo_url: str
    commit: str
    test_command: str
    deviation_inject: str
    inject_open_pr: bool

    # control
    state: State
    step_count: int
    token_count: int

    # artifacts
    baseline_test_output: str
    plan: dict | None
    plan_approved: ApprovalDecision | None
    pr_approved: ApprovalDecision | None
    deviations: Annotated[list[DeviationNotice], _append]
    execution_log: Annotated[list[dict], _append]

    # failure
    failure_reason: str | None
    plan_attempts: int
