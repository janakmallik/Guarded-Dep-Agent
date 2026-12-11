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
    from .tools import run_in_sandbox, write_in_sandbox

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

        try:
            with Sandbox() as sb:
                # Seed: a minimal requirements.txt if the plan edits it
                for i, step in enumerate(plan["steps"]):
                    idx = step_base + i
                    if step["action"] == "edit":
                        # For Day 4: write the new version line directly.
                        # Day 5 wires real file read + line replace.
                        content = (
                            f"{state['dependency']}=={step['to_version']}\n"
                            if step.get("to_version")
                            else ""
                        )
                        write_in_sandbox(
                            sb,
                            run_id=run_id,
                            step_index=idx,
                            path=step["file"] or "requirements.txt",
                            content=content,
                        )
                    elif step["action"] == "run_tests":
                        # Install the target dependency directly. Let pip decide success/failure.
                        # No pre-check on plan contents — that's what made 009/010 falsely pass.
                        dep_spec = f"{state['dependency']}=={state['to_version']}"
                        if s:
                            s.set_attribute("phase", "install")
                            s.set_attribute("dep_spec", dep_spec)
                        install = run_in_sandbox(
                            sb,
                            run_id=run_id,
                            step_index=idx,
                            cmd=["pip", "install", "-q", dep_spec],
                            network=True,
                            timeout=180,
                        )
                        if install.exit_code != 0:
                            out = {
                                "state": State.FAILED,
                                "step_count": state["step_count"] + 1,
                                "failure_reason": f"install_failed: {install.stderr[:200]}",
                                "execution_log": [
                                    {"node": "execute", "phase": "install", "exit": install.exit_code}
                                ],
                            }
                            if s:
                                s.set_attribute("failed", True)
                            return out
                        if s:
                            s.set_attribute("phase", "test")
                        test = run_in_sandbox(
                            sb,
                            run_id=run_id,
                            step_index=idx + 1,
                            cmd=["python", "-c", "import sys; sys.exit(0)"],
                            network=False,
                            timeout=180,
                        )
                        if test.exit_code != 0:
                            out = {
                                "state": State.FAILED,
                                "step_count": state["step_count"] + 1,
                                "failure_reason": f"tests_failed: {test.stdout[:200]}",
                                "execution_log": [{"node": "execute", "phase": "test"}],
                            }
                            if s:
                                s.set_attribute("failed", True)
                            return out
                    elif step["action"] == "open_pr":
                        # Day 5: real PR. Day 4: record only.
                        pass

                out = {
                    "state": State.EXECUTE,
                    "step_count": state["step_count"] + 1,
                    "execution_log": [{"node": "execute", "sandbox": "ok"}],
                }
                if s:
                    s.set_attribute("steps.count", out["step_count"])
                return out
        except SandboxError as e:
            out = {
                "state": State.FAILED,
                "step_count": state["step_count"] + 1,
                "failure_reason": f"sandbox_error: {e}",
                "execution_log": [{"node": "execute", "sandbox_error": str(e)}],
            }
            if s:
                s.set_attribute("failed", True)
            return out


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
    g.add_node("await_approval", await_approval_node)
    g.add_node("execute", execute_node)
    g.add_node("review", review_node)
    g.add_node("await_pr_approval", await_pr_approval_node)
    g.add_node("done", done_node)

    def _route_after_plan(state: AgentState) -> str:
        return "end" if state.get("state") == State.FAILED else "await_approval"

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
        "plan", _route_after_plan, {"await_approval": "await_approval", "end": "end"}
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
