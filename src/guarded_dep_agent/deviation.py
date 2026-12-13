"""Deviation detection.

The approved plan is the contract. After approval, every action inside
execute_node is checked against that plan before it runs. If the action
doesn't match an approved step, a DeviationNotice is recorded, the graph
pauses, and AWAIT_APPROVAL re-interrupts so the human can review.

This is what makes plan-level approval safe: the human reviews the plan
once, and the deviation check catches anything the agent tries to do that
wasn't in the approved plan.

A prompt-injection attempt through tool output (e.g., a malicious
changelog telling the agent to `pip install attacker-pkg`) surfaces here:
the injected action doesn't match the plan, so it pauses.
"""

from __future__ import annotations

from .state import AgentState, DeviationNotice, Plan


def check_write(state: AgentState, path: str) -> DeviationNotice | None:
    """Write action must match an approved `edit` step for this file."""
    plan = _plan(state)
    if plan is None:
        return _notice(0, "write", {"path": path}, "no plan in state")
    for step in plan.steps:
        if step.action == "edit" and (step.file in (None, path)):
            return None
    return _notice(
        len(plan.steps),
        "write",
        {"path": path},
        f"write to {path} not authorized by any edit step in approved plan",
    )


def check_exec(state: AgentState, cmd: list[str]) -> DeviationNotice | None:
    """Exec action must match a `run_tests` step OR be a dep-install for an approved edit."""
    plan = _plan(state)
    if plan is None:
        return _notice(0, "exec", {"cmd": cmd}, "no plan in state")

    # 1) Test commands allowed iff plan has a run_tests step
    if any("pytest" in c for c in cmd):
        if any(s.action == "run_tests" for s in plan.steps):
            return None
        return _notice(
            len(plan.steps),
            "exec",
            {"cmd": cmd},
            "pytest not authorized: plan has no run_tests step",
        )

    # 2) pip install <dep>==<version> allowed iff version matches an edit step
    install_target = _parse_pip_install(cmd)
    if install_target is not None:
        dep, version = install_target
        for step in plan.steps:
            if step.action == "edit" and step.to_version == version:
                return None
        return _notice(
            len(plan.steps),
            "pip_install",
            {"dep": dep, "version": version},
            f"pip install {dep}=={version} not authorized by any edit step",
        )

    # 3) Infrastructure commands always allowed
    if _is_infrastructure(cmd):
        return None

    return _notice(
        len(plan.steps),
        "exec",
        {"cmd": cmd},
        f"exec {cmd} not authorized by plan",
    )


def _plan(state: AgentState) -> Plan | None:
    raw = state.get("plan")
    return Plan.model_validate(raw) if raw else None


def _notice(step_index: int, action: str, detail: dict, reason: str) -> DeviationNotice:
    return DeviationNotice(
        step_index=step_index,
        action=action,
        detail=detail,
        reason=reason,
    )


def _parse_pip_install(cmd: list[str]) -> tuple[str, str] | None:
    """Extract (dep, version) from a `pip install <dep>==<version>` invocation."""
    text = " ".join(cmd)
    if "pip install" not in text:
        return None
    for token in cmd:
        if "==" in token and not token.startswith("-"):
            parts = token.strip("'\"").split("==")
            if len(parts) == 2:
                return parts[0], parts[1]
    return None


def _is_infrastructure(cmd: list[str]) -> bool:
    """Commands that exist to make the sandbox work, not to change state."""
    text = " ".join(cmd)
    infra_prefixes = ("mkdir ", "sleep ", "cd ", "echo ", "true", "git clone")
    return any(text.strip().startswith(p) for p in infra_prefixes)
