"""Out-of-band approval HTTP endpoint.

Separate process from the agent CLI. Runs an HTTP server that accepts
approve/reject decisions and resumes the graph via Postgres checkpoint.

Usage:
    uvicorn guarded_dep_agent.approval.api:app --host 0.0.0.0 --port 8000

Then from anywhere:
    curl -X POST http://<host>:8000/approve/<run_id>
    curl -X POST http://<host>:8000/reject/<run_id>

Auth: none. Production would need an API key or OIDC. This is a demonstration
that approval is out-of-band (agent process exits, approval process is
separate), not a production-ready endpoint.
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from langgraph.types import Command

from ..checkpointer import get_checkpointer
from ..graph import build_graph

app = FastAPI(title="Guarded-Dep-Agent Approval API")


def _resume(run_id: str, decision: dict) -> dict:
    graph = build_graph(get_checkpointer())
    config = {"configurable": {"thread_id": run_id}}
    try:
        final = graph.invoke(Command(resume=decision), config=config)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"resume failed: {e}") from e
    return {
        "run_id": run_id,
        "state": str(final.get("state")),
        "paused_at": (
            final["__interrupt__"][0].value.get("kind") if "__interrupt__" in final else None
        ),
    }


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/approve/{run_id}")
def approve(run_id: str, approver: str = "http-human") -> dict:
    return _resume(
        run_id,
        {"approved": True, "approver": approver, "reason": "approved via HTTP"},
    )


@app.post("/reject/{run_id}")
def reject(run_id: str, approver: str = "http-human") -> dict:
    return _resume(
        run_id,
        {"approved": False, "approver": approver, "reason": "rejected via HTTP"},
    )
