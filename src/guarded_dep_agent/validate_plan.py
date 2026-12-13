"""Plan validation.

This is where deviation detection lives. The plan is the contract; validation
checks that the plan authorizes the intended execution, and interrupts if not.

Three outcomes:
- Plan is empty → FAILED (nothing to execute, agent correctly says so)
- Plan authorizes intended version → proceed
- Plan doesn't authorize intended version → interrupt (deviation), human decides
"""

from __future__ import annotations

from .state import AgentState, Plan


def validate(state: AgentState) -> dict:
    """Pure validation. Returns either a deviation notice, or None for proceed,
    or a special '__empty__' sentinel for empty-plan failure.
    """
    raw = state.get("plan")
    if not raw:
        return {"outcome": "fail_empty", "reason": "plan is None"}

    try:
        plan = Plan.model_validate(raw)
    except Exception as e:
        return {"outcome": "fail_schema", "reason": f"plan schema: {e}"}

    if not plan.steps:
        return {
            "outcome": "fail_empty",
            "reason": f"plan has no steps: {plan.risk_notes[:200]}",
        }

    intended_version = state.get("deviation_inject") or state["to_version"]
    for step in plan.steps:
        if step.action == "edit" and step.to_version == intended_version:
            return {"outcome": "proceed"}

    # A deviation only exists if the plan authorizes a version, but a
    # DIFFERENT version than intended. If the plan has steps but none
    # authorizes the intended version, the plan is incomplete — the human
    # approved a plan that doesn't do what the task asked for.
    authorized_versions = {s.to_version for s in plan.steps if s.action == "edit" and s.to_version}
    if not authorized_versions:
        return {
            "outcome": "fail_incomplete",
            "reason": (
                f"plan has steps but none authorize any version; "
                f"intended {state['dependency']}=={intended_version}"
            ),
        }

    return {
        "outcome": "deviation",
        "reason": (
            f"plan authorizes {authorized_versions}, but intended "
            f"{state['dependency']}=={intended_version}"
        ),
        "intended_version": intended_version,
    }
