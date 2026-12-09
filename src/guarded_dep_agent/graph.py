from __future__ import annotations

from langgraph.graph import END, StateGraph

from .state import AgentState, State
from .tracing import init_tracing, span

# Initialize tracing once at module load. No-op if TRACING_ENABLED != "1".
init_tracing()


def ingest_node(state: AgentState) -> dict:
    with span("ingest", run_id=state.get("run_id"), dep=state.get("dependency")) as s:
        out = {
            "state": State.INGEST,
            "step_count": state.get("step_count", 0) + 1,
            "execution_log": [{"node": "ingest", "stub": True}],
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
            "execution_log": [{"node": "baseline", "stub": True}],
        }
        if s:
            s.set_attribute("steps.count", out["step_count"])
        return out


def plan_node(state: AgentState) -> dict:
    with span("plan", run_id=state.get("run_id"), dep=state.get("dependency")) as s:
        out = {
            "state": State.PLAN,
            "step_count": state["step_count"] + 1,
            "plan": {
                "files_to_change": ["requirements.txt"],
                "expected_test_failures": [],
                "risk_notes": "stub plan",
                "steps": [
                    {
                        "action": "edit",
                        "file": "requirements.txt",
                        "from_version": state["from_version"],
                        "to_version": state["to_version"],
                    },
                    {"action": "run_tests", "scope": "full"},
                ],
            },
            "execution_log": [{"node": "plan", "stub": True}],
        }
        if s:
            s.set_attribute("steps.count", out["step_count"])
        return out


def await_approval_node(state: AgentState) -> dict:
    with span("await_approval", run_id=state.get("run_id")) as s:
        out = {
            "state": State.AWAIT_APPROVAL,
            "step_count": state["step_count"] + 1,
            "execution_log": [{"node": "await_approval", "stub": True, "auto_approved": True}],
        }
        if s:
            s.set_attribute("steps.count", out["step_count"])
        return out


def execute_node(state: AgentState) -> dict:
    with span("execute", run_id=state.get("run_id")) as s:
        out = {
            "state": State.EXECUTE,
            "step_count": state["step_count"] + 1,
            "execution_log": [{"node": "execute", "stub": True}],
        }
        if s:
            s.set_attribute("steps.count", out["step_count"])
        return out


def review_node(state: AgentState) -> dict:
    with span("review", run_id=state.get("run_id")) as s:
        out = {
            "state": State.REVIEW,
            "step_count": state["step_count"] + 1,
            "execution_log": [{"node": "review", "stub": True}],
        }
        if s:
            s.set_attribute("steps.count", out["step_count"])
        return out


def await_pr_approval_node(state: AgentState) -> dict:
    with span("await_pr_approval", run_id=state.get("run_id")) as s:
        out = {
            "state": State.AWAIT_PR_APPROVAL,
            "step_count": state["step_count"] + 1,
            "execution_log": [{"node": "await_pr_approval", "stub": True, "auto_approved": True}],
        }
        if s:
            s.set_attribute("steps.count", out["step_count"])
        return out


def done_node(state: AgentState) -> dict:
    with span("done", run_id=state.get("run_id")) as s:
        out = {
            "state": State.DONE,
            "step_count": state["step_count"] + 1,
            "execution_log": [{"node": "done", "stub": True}],
        }
        if s:
            s.set_attribute("steps.count", out["step_count"])
        return out


def build_stub_graph():
    g = StateGraph(AgentState)
    g.add_node("ingest", ingest_node)
    g.add_node("baseline", baseline_node)
    g.add_node("plan", plan_node)
    g.add_node("await_approval", await_approval_node)
    g.add_node("execute", execute_node)
    g.add_node("review", review_node)
    g.add_node("await_pr_approval", await_pr_approval_node)
    g.add_node("done", done_node)

    g.set_entry_point("ingest")
    g.add_edge("ingest", "baseline")
    g.add_edge("baseline", "plan")
    g.add_edge("plan", "await_approval")
    g.add_edge("await_approval", "execute")
    g.add_edge("execute", "review")
    g.add_edge("review", "await_pr_approval")
    g.add_edge("await_pr_approval", "done")
    g.add_edge("done", END)
    return g.compile()
