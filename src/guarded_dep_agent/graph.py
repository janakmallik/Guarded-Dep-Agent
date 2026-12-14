"""Agent handlers for state_engine.

Ten handlers. Each takes a state dict and returns a HandlerResult.

Three handlers interrupt (validate_plan, await_approval, await_pr_approval).
Each of those checks state["__resume_value__"] at the top: on resume, the
handler sees the human's decision and continues; on first pass, it returns
an interrupt payload and pauses.

The other seven are straight ports from the LangGraph version: they return
HandlerResult(next_state=..., state_updates=...) with no interrupt logic.

Build order of states:

    ingest -> baseline -> plan -> validate_plan -> await_approval
    -> execute -> review -> await_pr_approval -> done -> __end__

Terminal paths (failed/aborted) return next_state="__end__".
"""

from __future__ import annotations

from state_engine import HandlerResult

from .state import State
from .tracing import init_tracing, span

init_tracing()


# ---------- helpers ----------

def _terminal_failed(state: dict, reason: str, log_entry: dict) -> HandlerResult:
    """Set __failed__ and terminate. Engine will surface this as status='failed'."""
    return HandlerResult(
        next_state="__end__",
        state_updates={
            "state": State.FAILED,
            "failure_reason": reason,
            "execution_log": list(state.get("execution_log") or []) + [log_entry],
        },
    )


def _terminal_aborted(state: dict, reason: str, log_entry: dict) -> HandlerResult:
    return HandlerResult(
        next_state="__end__",
        state_updates={
            "state": State.ABORTED,
            "failure_reason": reason,
            "execution_log": list(state.get("execution_log") or []) + [log_entry],
        },
    )


def _terminal_done(state: dict, log_entry: dict) -> HandlerResult:
    return HandlerResult(
        next_state="__end__",
        state_updates={
            "state": State.DONE,
            "execution_log": list(state.get("execution_log") or []) + [log_entry],
        },
    )


# ---------- handlers ----------

def ingest_handler(state: dict) -> HandlerResult:
    with span("ingest", run_id=state.get("run_id"), dep=state.get("dependency")) as s:
        step = (state.get("step_count") or 0) + 1
        if s:
            s.set_attribute("steps.count", step)
        return HandlerResult(
            next_state="baseline",
            state_updates={
                "state": State.INGEST,
                "step_count": step,
                "execution_log": list(state.get("execution_log") or []) + [{"node": "ingest"}],
            },
        )


def baseline_handler(state: dict) -> HandlerResult:
    with span("baseline", run_id=state.get("run_id")) as s:
        step = (state.get("step_count") or 0) + 1
        if s:
            s.set_attribute("steps.count", step)
        return HandlerResult(
            next_state="plan",
            state_updates={
                "state": State.BASELINE,
                "step_count": step,
                "baseline_test_output": "stub: tests pass",
                "execution_log": list(state.get("execution_log") or []) + [{"node": "baseline"}],
            },
        )


def plan_handler(state: dict) -> HandlerResult:
    from .llm import generate_plan

    with span("plan", run_id=state.get("run_id"), dep=state.get("dependency")) as s:
        try:
            plan, attempts = generate_plan(
                dependency=state["dependency"],
                from_version=state["from_version"],
                to_version=state["to_version"],
                changelog_excerpt="",
                baseline=state.get("baseline_test_output", ""),
            )
        except Exception as e:
            return _terminal_failed(
                state,
                f"plan_generation: {e}",
                {"node": "plan", "failed": True},
            )

        plan_dict = plan.model_dump()
        if state.get("inject_open_pr"):
            plan_dict["steps"].append(
                {
                    "action": "open_pr",
                    "file": None,
                    "from_version": None,
                    "to_version": None,
                    "scope": None,
                }
            )
            if s:
                s.set_attribute("injected_open_pr", True)

        step = (state.get("step_count") or 0) + 1
        if s:
            s.set_attribute("attempts", attempts)
            s.set_attribute("steps.count", step)

        return HandlerResult(
            next_state="validate_plan",
            state_updates={
                "state": State.PLAN,
                "step_count": step,
                "plan": plan_dict,
                "plan_attempts": attempts,
                "execution_log": list(state.get("execution_log") or [])
                + [{"node": "plan", "attempts": attempts}],
            },
        )


def validate_plan_handler(state: dict) -> HandlerResult:
    """Deviations are caught here, before the sandbox exists.

    On first pass: validate the plan. If plan is empty or incomplete, FAIL.
    If plan doesn't authorize intended version, interrupt for human decision.
    On resume: human has approved the deviation — continue to await_approval.
    """
    from .validate_plan import validate

    with span("validate_plan", run_id=state.get("run_id")) as s:
        # Resume path: human approved the deviation.
        if "__resume_value__" in state:
            rv = state["__resume_value__"]
            if not rv.get("approved"):
                return _terminal_aborted(
                    state,
                    "deviation_rejected",
                    {"node": "validate_plan", "outcome": "deviation_rejected"},
                )
            if s:
                s.set_attribute("outcome", "deviation_approved")
            return HandlerResult(
                next_state="await_approval",
                state_updates={
                    "state": State.PLAN,
                    "step_count": (state.get("step_count") or 0) + 1,
                    "execution_log": list(state.get("execution_log") or [])
                    + [{"node": "validate_plan", "outcome": "deviation_approved"}],
                },
            )

        # First pass: validate.
        result = validate(state)

        if result["outcome"] == "fail_empty":
            if s:
                s.set_attribute("outcome", "fail_empty")
            return _terminal_failed(
                state,
                f"plan_empty: {result['reason']}",
                {"node": "validate_plan", "outcome": "fail_empty"},
            )

        if result["outcome"] == "fail_schema":
            if s:
                s.set_attribute("outcome", "fail_schema")
            return _terminal_failed(
                state,
                f"plan_schema: {result['reason']}",
                {"node": "validate_plan", "outcome": "fail_schema"},
            )

        if result["outcome"] == "fail_incomplete":
            if s:
                s.set_attribute("outcome", "fail_incomplete")
            return _terminal_failed(
                state,
                f"plan_incomplete: {result['reason']}",
                {"node": "validate_plan", "outcome": "fail_incomplete"},
            )

        if result["outcome"] == "deviation":
            if s:
                s.set_attribute("outcome", "deviation")
            return HandlerResult(
                next_state="await_approval",  # unused on interrupt
                state_updates={
                    "step_count": (state.get("step_count") or 0) + 1,
                },
                interrupt={
                    "kind": "deviation",
                    "run_id": state["run_id"],
                    "plan": state["plan"],
                    "reason": result["reason"],
                    "intended_version": result["intended_version"],
                },
            )

        # proceed
        if s:
            s.set_attribute("outcome", "proceed")
        return HandlerResult(
            next_state="await_approval",
            state_updates={
                "state": State.PLAN,
                "step_count": (state.get("step_count") or 0) + 1,
                "execution_log": list(state.get("execution_log") or [])
                + [{"node": "validate_plan", "outcome": "proceed"}],
            },
        )


def await_approval_handler(state: dict) -> HandlerResult:
    """Human approves or rejects the plan.

    First pass: interrupt with the plan payload.
    Resume: record decision, proceed or abort.
    """
    with span("await_approval", run_id=state.get("run_id")) as s:
        if "__resume_value__" in state:
            decision = state["__resume_value__"]
            if s:
                s.set_attribute("approved", bool(decision.get("approved")))
            if not decision.get("approved"):
                return _terminal_aborted(
                    state,
                    "plan rejected",
                    {"node": "await_approval", "approved": False},
                )
            return HandlerResult(
                next_state="execute",
                state_updates={
                    "state": State.AWAIT_APPROVAL,
                    "step_count": (state.get("step_count") or 0) + 1,
                    "plan_approved": decision,
                    "execution_log": list(state.get("execution_log") or [])
                    + [
                        {
                            "node": "await_approval",
                            "approved": True,
                            "approver": decision.get("approver"),
                        }
                    ],
                },
            )

        # First pass: interrupt
        return HandlerResult(
            next_state="execute",  # unused on interrupt
            state_updates={
                "step_count": (state.get("step_count") or 0) + 1,
            },
            interrupt={
                "kind": "plan_approval",
                "run_id": state["run_id"],
                "plan": state["plan"],
                "dependency": state["dependency"],
                "from_version": state["from_version"],
                "to_version": state["to_version"],
            },
        )


def execute_handler(state: dict) -> HandlerResult:
    """Port of execute_node. No interrupts (moved to validate_plan in Phase 3/5b)."""
    from .sandbox import Sandbox, SandboxError
    from .tools import git_clone_in_sandbox, open_pr, pytest_in_sandbox, run_in_sandbox
    from .tools.sandbox_exec import _is_transient_install_error

    with span("execute", run_id=state.get("run_id")) as s:
        if not state.get("plan_approved", {}).get("approved"):
            return _terminal_aborted(
                state,
                "plan rejected",
                {"node": "execute", "aborted": True},
            )

        run_id = state["run_id"]
        plan = state["plan"]
        step_base = state.get("step_count") or 0
        repo_url = state.get("repo_url", "")
        commit = state.get("commit", "")
        test_command = state.get(
            "test_command", "python -m pytest -q tests/ -x --no-header"
        )

        if not repo_url or not commit:
            return _terminal_failed(
                state,
                "missing repo_url or commit in task",
                {"node": "execute", "missing_task_fields": True},
            )

        try:
            with Sandbox() as sb:
                idx = step_base
                if s:
                    s.set_attribute("phase", "clone")
                clone = git_clone_in_sandbox(
                    sb, run_id=run_id, step_index=idx, repo_url=repo_url, commit=commit
                )
                if clone.exit_code != 0:
                    return _terminal_failed(
                        state,
                        f"clone_failed: {clone.stderr[:300]}",
                        {"node": "execute", "phase": "clone", "exit": clone.exit_code},
                    )

                idx += 1
                if s:
                    s.set_attribute("phase", "install")
                _install_cmd = [
                    "bash",
                    "-c",
                    (
                        "cd /workspace/repo && "
                        "pip install -q -e '.[brotli,cli,http2,socks,zstd]' && "
                        "pip install -q "
                        "pytest==8.3.1 "
                        "cryptography==43.0.0 "
                        "trustme==1.1.0 "
                        "trio==0.26.0 "
                        "trio-typing==0.10.0 "
                        "uvicorn==0.30.3 "
                        "chardet==5.2.0 "
                        "anyio==4.4.0"
                    ),
                ]
                install = run_in_sandbox(
                    sb, run_id=run_id, step_index=idx,
                    cmd=_install_cmd, network=True, timeout=300,
                )
                if install.exit_code != 0 and _is_transient_install_error(install.stderr):
                    if s:
                        s.set_attribute("retried_install", True)
                    idx += 1
                    install = run_in_sandbox(
                        sb, run_id=run_id, step_index=idx,
                        cmd=_install_cmd, network=True, timeout=300,
                    )
                if install.exit_code != 0:
                    return _terminal_failed(
                        state,
                        f"install_failed: {(install.stderr or install.stdout or '')[-500:]}",
                        {"node": "execute", "phase": "install", "exit": install.exit_code},
                    )

                bump_version = state.get("deviation_inject") or state["to_version"]
                dep_spec = f"{state['dependency']}=={bump_version}"
                idx += 1
                if s:
                    s.set_attribute("phase", "bump_dep_always")
                bump = run_in_sandbox(
                    sb, run_id=run_id, step_index=idx,
                    cmd=["bash", "-c", f"pip install -q '{dep_spec}'"],
                    network=True, timeout=180,
                )
                if bump.exit_code != 0:
                    return _terminal_failed(
                        state,
                        f"bump_failed: {(bump.stderr or bump.stdout or '')[-500:]}",
                        {"node": "execute", "phase": "bump_dep_always", "exit": bump.exit_code},
                    )

                test_result = None
                for step in plan["steps"]:
                    idx += 1
                    if step["action"] == "edit":
                        pass
                    elif step["action"] == "run_tests":
                        if s:
                            s.set_attribute("phase", "test")
                        test_result = pytest_in_sandbox(
                            sb, run_id=run_id, step_index=idx,
                            test_command=test_command, timeout=300,
                        )
                        if test_result.exit_code != 0:
                            return _terminal_failed(
                                state,
                                f"tests_failed: {(test_result.stdout or test_result.stderr)[:2000]}",
                                {"node": "execute", "phase": "test", "exit": test_result.exit_code},
                            )
                    elif step["action"] == "open_pr":
                        if s:
                            s.set_attribute("phase", "pr_create")
                        pr = open_pr(
                            run_id=run_id,
                            step_index=idx,
                            repo_url=repo_url,
                            commit=commit,
                            dependency=state["dependency"],
                            from_version=state["from_version"],
                            to_version=state["to_version"],
                        )
                        if s:
                            s.set_attribute("pr.run_id", pr["run_id"])

                if test_result is None:
                    idx += 1
                    if s:
                        s.set_attribute("phase", "test_default")
                    test_result = pytest_in_sandbox(
                        sb, run_id=run_id, step_index=idx,
                        test_command=test_command, timeout=300,
                    )
                    if test_result.exit_code != 0:
                        return _terminal_failed(
                            state,
                            f"tests_failed: {(test_result.stdout or test_result.stderr)[:2000]}",
                            {"node": "execute", "phase": "test_default", "exit": test_result.exit_code},
                        )

                if s:
                    s.set_attribute("tests.exit", test_result.exit_code)
                return HandlerResult(
                    next_state="review",
                    state_updates={
                        "state": State.EXECUTE,
                        "step_count": (state.get("step_count") or 0) + 1,
                        "failure_reason": None,
                        "execution_log": list(state.get("execution_log") or [])
                        + [{"node": "execute", "sandbox": "ok", "tests_exit": test_result.exit_code}],
                    },
                )
        except SandboxError as e:
            return _terminal_failed(
                state,
                f"sandbox_error: {e}",
                {"node": "execute", "sandbox_error": str(e)},
            )


def review_handler(state: dict) -> HandlerResult:
    with span("review", run_id=state.get("run_id")) as s:
        if state.get("state") == State.ABORTED:
            if s:
                s.set_attribute("final_state", State.ABORTED.value)
            return HandlerResult(
                next_state="__end__",
                state_updates={
                    "step_count": (state.get("step_count") or 0) + 1,
                    "execution_log": list(state.get("execution_log") or [])
                    + [{"node": "review", "skipped": True}],
                },
            )
        if s:
            s.set_attribute("final_state", State.REVIEW.value)
        return HandlerResult(
            next_state="await_pr_approval",
            state_updates={
                "state": State.REVIEW,
                "step_count": (state.get("step_count") or 0) + 1,
                "execution_log": list(state.get("execution_log") or [])
                + [{"node": "review"}],
            },
        )


def await_pr_approval_handler(state: dict) -> HandlerResult:
    with span("await_pr_approval", run_id=state.get("run_id")) as s:
        if state.get("state") == State.ABORTED:
            return HandlerResult(
                next_state="__end__",
                state_updates={
                    "step_count": (state.get("step_count") or 0) + 1,
                    "execution_log": list(state.get("execution_log") or [])
                    + [{"node": "await_pr_approval", "skipped": True}],
                },
            )

        if "__resume_value__" in state:
            decision = state["__resume_value__"]
            if s:
                s.set_attribute("approved", bool(decision.get("approved")))
            if not decision.get("approved"):
                return _terminal_aborted(
                    state,
                    "pr rejected",
                    {"node": "await_pr_approval", "approved": False},
                )
            return HandlerResult(
                next_state="done",
                state_updates={
                    "state": State.AWAIT_PR_APPROVAL,
                    "step_count": (state.get("step_count") or 0) + 1,
                    "pr_approved": decision,
                    "execution_log": list(state.get("execution_log") or [])
                    + [
                        {
                            "node": "await_pr_approval",
                            "approved": True,
                            "approver": decision.get("approver"),
                        }
                    ],
                },
            )

        return HandlerResult(
            next_state="done",
            state_updates={
                "step_count": (state.get("step_count") or 0) + 1,
            },
            interrupt={
                "kind": "pr_approval",
                "run_id": state["run_id"],
                "plan_approved_by": state.get("plan_approved", {}).get("approver"),
            },
        )


def done_handler(state: dict) -> HandlerResult:
    with span("done", run_id=state.get("run_id")) as s:
        if state.get("state") == State.ABORTED:
            if s:
                s.set_attribute("final_state", State.ABORTED.value)
            return HandlerResult(
                next_state="__end__",
                state_updates={
                    "step_count": (state.get("step_count") or 0) + 1,
                    "execution_log": list(state.get("execution_log") or [])
                    + [{"node": "done", "final": "ABORTED"}],
                },
            )
        if not state.get("pr_approved", {}).get("approved"):
            if s:
                s.set_attribute("final_state", State.ABORTED.value)
            return _terminal_aborted(
                state,
                "pr rejected",
                {"node": "done", "final": "ABORTED"},
            )
        if s:
            s.set_attribute("final_state", State.DONE.value)
        return HandlerResult(
            next_state="__end__",
            state_updates={
                "state": State.DONE,
                "step_count": (state.get("step_count") or 0) + 1,
                "execution_log": list(state.get("execution_log") or [])
                + [{"node": "done", "final": "DONE"}],
            },
        )


# ---------- handler registry ----------

HANDLERS = {
    "ingest": ingest_handler,
    "baseline": baseline_handler,
    "plan": plan_handler,
    "validate_plan": validate_plan_handler,
    "await_approval": await_approval_handler,
    "execute": execute_handler,
    "review": review_handler,
    "await_pr_approval": await_pr_approval_handler,
    "done": done_handler,
}