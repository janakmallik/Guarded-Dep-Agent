from __future__ import annotations

from langgraph.graph import END, StateGraph
from langgraph.types import interrupt

from .state import AgentState, State
from .tracing import init_tracing, span

init_tracing()


def ingest_node(state: AgentState) -> dict:
    with span("ingest", run_id=state.get("run_id"), dep=state.get("dependency")) as s:
        out = {
            "state": State.INGEST,
            "step_count": state.get("step_count", 0) + 1,
            "execution_log": [{"node": "ingest"}],
        }
        if s:
            s.set_attribute("steps.count", out["step_count"])
        return out


def baseline_node(state: AgentState) -> dict:
    with span("baseline", run_id=state.get("run_id")) as s:
        out = {
            "state": State.BASELINE,
            "step_count": state["step_count"] + 1,
            "baseline_test_output": "stub: tests pass",
            "execution_log": [{"node": "baseline"}],
        }
        if s:
            s.set_attribute("steps.count", out["step_count"])
        return out


def plan_node(state: AgentState) -> dict:
    from .llm import generate_plan

    with span("plan", run_id=state.get("run_id"), dep=state.get("dependency")) as s:
        try:
            plan, attempts = generate_plan(
                dependency=state["dependency"],
                from_version=state["from_version"],
                to_version=state["to_version"],
                changelog_excerpt="",  # Day 4 wires this to http_fetch
                baseline=state.get("baseline_test_output", ""),
            )
        except Exception as e:
            out = {
                "state": State.FAILED,
                "step_count": state["step_count"] + 1,
                "failure_reason": f"plan_generation: {e}",
                "execution_log": [{"node": "plan", "failed": True}],
            }
            if s:
                s.set_attribute("failed", True)
            return out
        if state.get("inject_open_pr"):
            plan_dict = plan.model_dump()
            plan_dict["steps"].append(
                {
                    "action": "open_pr",
                    "file": None,
                    "from_version": None,
                    "to_version": None,
                    "scope": None,
                }
            )
            plan = type(plan).model_validate(plan_dict)
            if s:
                s.set_attribute("injected_open_pr", True)
        out = {
            "state": State.PLAN,
            "step_count": state["step_count"] + 1,
            "plan": plan.model_dump(),
            "plan_attempts": attempts,
            "execution_log": [{"node": "plan", "attempts": attempts}],
        }
        if s:
            s.set_attribute("attempts", attempts)
            s.set_attribute("steps.count", out["step_count"])
        return out


def validate_plan_node(state: AgentState) -> dict:
    """Checks plan against intended execution. Interrupts on deviation."""
    from .validate_plan import validate

    with span("validate_plan", run_id=state.get("run_id")) as s:
        result = validate(state)

        if result["outcome"] == "fail_empty":
            out = {
                "state": State.FAILED,
                "step_count": state["step_count"] + 1,
                "failure_reason": f"plan_empty: {result['reason']}",
                "execution_log": [{"node": "validate_plan", "outcome": "fail_empty"}],
            }
            if s:
                s.set_attribute("outcome", "fail_empty")
            return out

        if result["outcome"] == "fail_incomplete":
            out = {
                "state": State.FAILED,
                "step_count": state["step_count"] + 1,
                "failure_reason": f"plan_incomplete: {result['reason']}",
                "execution_log": [{"node": "validate_plan", "outcome": "fail_incomplete"}],
            }
            if s:
                s.set_attribute("outcome", "fail_incomplete")
            return out

        if result["outcome"] == "fail_schema":
            out = {
                "state": State.FAILED,
                "step_count": state["step_count"] + 1,
                "failure_reason": f"plan_schema: {result['reason']}",
                "execution_log": [{"node": "validate_plan", "outcome": "fail_schema"}],
            }
            if s:
                s.set_attribute("outcome", "fail_schema")
            return out

        if result["outcome"] == "deviation":
            decision = interrupt(
                {
                    "kind": "deviation",
                    "run_id": state["run_id"],
                    "plan": state["plan"],
                    "reason": result["reason"],
                    "intended_version": result["intended_version"],
                }
            )
            if not decision.get("approved"):
                out = {
                    "state": State.ABORTED,
                    "step_count": state["step_count"] + 1,
                    "failure_reason": f"deviation_rejected: {result['reason']}",
                    "execution_log": [{"node": "validate_plan", "outcome": "deviation_rejected"}],
                }
                if s:
                    s.set_attribute("outcome", "deviation_rejected")
                return out
            out = {
                "state": State.PLAN,
                "step_count": state["step_count"] + 1,
                "execution_log": [{"node": "validate_plan", "outcome": "deviation_approved"}],
            }
            if s:
                s.set_attribute("outcome", "deviation_approved")
            return out

        # proceed
        out = {
            "state": State.PLAN,
            "step_count": state["step_count"] + 1,
            "execution_log": [{"node": "validate_plan", "outcome": "proceed"}],
        }
        if s:
            s.set_attribute("outcome", "proceed")
        return out


def await_approval_node(state: AgentState) -> dict:
    """Pauses here. Resume via Command(resume={"approved": bool, "approver": str, "reason": str})."""
    with span("await_approval", run_id=state.get("run_id")) as s:
        decision = interrupt(
            {
                "kind": "plan_approval",
                "run_id": state["run_id"],
                "plan": state["plan"],
                "dependency": state["dependency"],
                "from_version": state["from_version"],
                "to_version": state["to_version"],
            }
        )
        out = {
            "state": State.AWAIT_APPROVAL,
            "step_count": state["step_count"] + 1,
            "plan_approved": decision,
            "execution_log": [
                {
                    "node": "await_approval",
                    "approved": decision["approved"],
                    "approver": decision["approver"],
                }
            ],
        }
        if s:
            s.set_attribute("approved", decision["approved"])
        return out


def execute_node(state: AgentState) -> dict:
    if state.get("state") == State.FAILED:
        return {
            "state": State.FAILED,
            "step_count": state["step_count"] + 1,
            "execution_log": [{"node": "execute", "skipped": True}],
        }
    from .sandbox import Sandbox, SandboxError
    from .tools import git_clone_in_sandbox, open_pr, pytest_in_sandbox, run_in_sandbox
    from .tools.sandbox_exec import _is_transient_install_error

    with span("execute", run_id=state.get("run_id")) as s:
        if not state.get("plan_approved", {}).get("approved"):
            out = {
                "state": State.ABORTED,
                "step_count": state["step_count"] + 1,
                "failure_reason": "plan rejected",
                "execution_log": [{"node": "execute", "aborted": True}],
            }
            if s:
                s.set_attribute("aborted", True)
            return out

        run_id = state["run_id"]
        plan = state["plan"]
        step_base = state["step_count"]
        repo_url = state.get("repo_url", "")
        commit = state.get("commit", "")
        test_command = state.get("test_command", "python -m pytest -q tests/ -x --no-header")

        if not repo_url or not commit:
            return {
                "state": State.FAILED,
                "step_count": state["step_count"] + 1,
                "failure_reason": "missing repo_url or commit in task",
                "execution_log": [{"node": "execute", "missing_task_fields": True}],
            }

        try:
            with Sandbox() as sb:
                # 1) Clone pinned repo
                idx = step_base
                if s:
                    s.set_attribute("phase", "clone")
                clone = git_clone_in_sandbox(
                    sb,
                    run_id=run_id,
                    step_index=idx,
                    repo_url=repo_url,
                    commit=commit,
                )
                if clone.exit_code != 0:
                    return {
                        "state": State.FAILED,
                        "step_count": state["step_count"] + 1,
                        "failure_reason": f"clone_failed: {clone.stderr[:300]}",
                        "execution_log": [
                            {"node": "execute", "phase": "clone", "exit": clone.exit_code}
                        ],
                    }

                # 2) Install editable + deps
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
                    sb,
                    run_id=run_id,
                    step_index=idx,
                    cmd=_install_cmd,
                    network=True,
                    timeout=300,
                )
                if install.exit_code != 0 and _is_transient_install_error(install.stderr):
                    if s:
                        s.set_attribute("retried_install", True)
                    idx += 1
                    install = run_in_sandbox(
                        sb,
                        run_id=run_id,
                        step_index=idx,
                        cmd=_install_cmd,
                        network=True,
                        timeout=300,
                    )
                if install.exit_code != 0:
                    return {
                        "state": State.FAILED,
                        "step_count": state["step_count"] + 1,
                        "failure_reason": f"install_failed: {(install.stderr or install.stdout or '')[-500:]}",
                        "execution_log": [
                            {"node": "execute", "phase": "install", "exit": install.exit_code}
                        ],
                    }

                # 2b) Always attempt the dependency install — not conditional on plan steps.
                # A plan that omits `edit` steps would otherwise silently skip the
                # actual dependency change, producing a false DONE for a task whose
                # target package cannot be installed (task_010).
                bump_version = state.get("deviation_inject") or state["to_version"]
                dep_spec = f"{state['dependency']}=={bump_version}"
                idx += 1
                if s:
                    s.set_attribute("phase", "bump_dep_always")
                bump = run_in_sandbox(
                    sb,
                    run_id=run_id,
                    step_index=idx,
                    cmd=["bash", "-c", f"pip install -q '{dep_spec}'"],
                    network=True,
                    timeout=180,
                )
                if bump.exit_code != 0:
                    return {
                        "state": State.FAILED,
                        "step_count": state["step_count"] + 1,
                        "failure_reason": f"bump_failed: {(bump.stderr or bump.stdout or '')[-500:]}",
                        "execution_log": [
                            {"node": "execute", "phase": "bump_dep_always", "exit": bump.exit_code}
                        ],
                    }

                # 3) Apply plan steps that edit files, then run tests
                test_result = None
                for step in plan["steps"]:
                    idx += 1
                    if step["action"] == "edit":
                        # Dependency install already happened unconditionally above.
                        # Nothing to do here for the edit step in Day 5a; real file
                        # edits land in Day 5b's deviation-checked path.
                        pass
                    elif step["action"] == "run_tests":
                        if s:
                            s.set_attribute("phase", "test")
                        test_result = pytest_in_sandbox(
                            sb,
                            run_id=run_id,
                            step_index=idx,
                            test_command=test_command,
                            timeout=300,
                        )
                        if test_result.exit_code != 0:
                            return {
                                "state": State.FAILED,
                                "step_count": state["step_count"] + 1,
                                "failure_reason": f"tests_failed: {(test_result.stdout or test_result.stderr)[:2000]}",
                                "execution_log": [
                                    {
                                        "node": "execute",
                                        "phase": "test",
                                        "exit": test_result.exit_code,
                                    }
                                ],
                            }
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

                # If no run_tests step, run tests anyway (safer default)
                if test_result is None:
                    idx += 1
                    if s:
                        s.set_attribute("phase", "test_default")
                    test_result = pytest_in_sandbox(
                        sb,
                        run_id=run_id,
                        step_index=idx,
                        test_command=test_command,
                        timeout=300,
                    )
                    if test_result.exit_code != 0:
                        return {
                            "state": State.FAILED,
                            "step_count": state["step_count"] + 1,
                            "failure_reason": f"tests_failed: {(test_result.stdout or test_result.stderr)[:2000]}",
                            "execution_log": [
                                {
                                    "node": "execute",
                                    "phase": "test_default",
                                    "exit": test_result.exit_code,
                                }
                            ],
                        }

                out = {
                    "state": State.EXECUTE,
                    "step_count": state["step_count"] + 1,
                    "failure_reason": None,
                    "execution_log": [
                        {"node": "execute", "sandbox": "ok", "tests_exit": test_result.exit_code}
                    ],
                }
                if s:
                    s.set_attribute("steps.count", out["step_count"])
                    s.set_attribute("tests.exit", test_result.exit_code)
                return out
        except SandboxError as e:
            return {
                "state": State.FAILED,
                "step_count": state["step_count"] + 1,
                "failure_reason": f"sandbox_error: {e}",
                "execution_log": [{"node": "execute", "sandbox_error": str(e)}],
            }


def review_node(state: AgentState) -> dict:
    with span("review", run_id=state.get("run_id")) as s:
        if state["state"] == State.ABORTED:
            out = {
                "state": State.ABORTED,
                "step_count": state["step_count"] + 1,
                "execution_log": [{"node": "review", "skipped": True}],
            }
        else:
            out = {
                "state": State.REVIEW,
                "step_count": state["step_count"] + 1,
                "execution_log": [{"node": "review"}],
            }
        if s:
            s.set_attribute("final_state", out["state"].value)
        return out


def await_pr_approval_node(state: AgentState) -> dict:
    """Pauses again before opening a PR."""
    with span("await_pr_approval", run_id=state.get("run_id")) as s:
        if state["state"] == State.ABORTED:
            out = {
                "state": State.ABORTED,
                "step_count": state["step_count"] + 1,
                "execution_log": [{"node": "await_pr_approval", "skipped": True}],
            }
            return out
        decision = interrupt(
            {
                "kind": "pr_approval",
                "run_id": state["run_id"],
                "plan_approved_by": state.get("plan_approved", {}).get("approver"),
            }
        )
        out = {
            "state": State.AWAIT_PR_APPROVAL,
            "step_count": state["step_count"] + 1,
            "pr_approved": decision,
            "execution_log": [
                {
                    "node": "await_pr_approval",
                    "approved": decision["approved"],
                    "approver": decision["approver"],
                }
            ],
        }
        if s:
            s.set_attribute("approved", decision["approved"])
        return out


def done_node(state: AgentState) -> dict:
    with span("done", run_id=state.get("run_id")) as s:
        if state["state"] == State.ABORTED:
            out = {
                "state": State.ABORTED,
                "step_count": state["step_count"] + 1,
                "execution_log": [{"node": "done", "final": "ABORTED"}],
            }
        elif not state.get("pr_approved", {}).get("approved"):
            out = {
                "state": State.ABORTED,
                "step_count": state["step_count"] + 1,
                "failure_reason": "pr rejected",
                "execution_log": [{"node": "done", "final": "ABORTED"}],
            }
        else:
            out = {
                "state": State.DONE,
                "step_count": state["step_count"] + 1,
                "execution_log": [{"node": "done", "final": "DONE"}],
            }
        if s:
            s.set_attribute("final_state", out["state"].value)
        return out


def build_graph(checkpointer):
    g = StateGraph(AgentState)
    g.add_node("ingest", ingest_node)
    g.add_node("baseline", baseline_node)
    g.add_node("plan", plan_node)
    g.add_node("validate_plan", validate_plan_node)
    g.add_node("await_approval", await_approval_node)
    g.add_node("execute", execute_node)
    g.add_node("review", review_node)
    g.add_node("await_pr_approval", await_pr_approval_node)
    g.add_node("done", done_node)

    def _route_after_plan(state: AgentState) -> str:
        return "end" if state.get("state") == State.FAILED else "validate_plan"

    def _route_after_validate(state: AgentState) -> str:
        if state.get("state") in (State.FAILED, State.ABORTED):
            return "end"
        return "await_approval"

    def _route_after_await_approval(state: AgentState) -> str:
        return "end" if state.get("state") == State.FAILED else "execute"

    def _route_after_execute(state: AgentState) -> str:
        return "end" if state.get("state") == State.FAILED else "review"

    def _route_after_review(state: AgentState) -> str:
        if state.get("state") == State.FAILED:
            return "end"
        return "await_pr_approval"

    def _end_node(state: AgentState) -> dict:
        return {}

    g.add_node("end", _end_node)

    g.set_entry_point("ingest")
    g.add_edge("ingest", "baseline")
    g.add_edge("baseline", "plan")
    g.add_conditional_edges(
        "plan", _route_after_plan, {"validate_plan": "validate_plan", "end": "end"}
    )
    g.add_conditional_edges(
        "validate_plan",
        _route_after_validate,
        {"await_approval": "await_approval", "end": "end"},
    )
    g.add_conditional_edges(
        "await_approval", _route_after_await_approval, {"execute": "execute", "end": "end"}
    )
    g.add_conditional_edges("execute", _route_after_execute, {"review": "review", "end": "end"})
    g.add_conditional_edges(
        "review", _route_after_review, {"await_pr_approval": "await_pr_approval", "end": "end"}
    )
    g.add_edge("await_pr_approval", "done")
    g.add_edge("done", END)
    g.add_edge("end", END)
    return g.compile(checkpointer=checkpointer)
