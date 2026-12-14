"""Out-of-band approval HTTP endpoint.

Separate process from the agent CLI. Accepts approve/reject via HTTP and
resumes the graph via state_engine.
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from state_engine import Checkpointer, resume as engine_resume

from ..config import get_settings
from ..graph import HANDLERS

app = FastAPI(title="Guarded-Dep-Agent Approval API")

_checkpointer: Checkpointer | None = None


def _cp() -> Checkpointer:
    global _checkpointer
    if _checkpointer is None:
        _checkpointer = Checkpointer(get_settings().postgres_url)
        _checkpointer.setup()
    return _checkpointer


def _resume(run_id: str, decision: dict) -> dict:
    try:
        result = engine_resume(run_id, _cp(), HANDLERS, decision)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"resume failed: {e}") from e
    return {
        "run_id": run_id,
        "status": result.status,
        "state": str(result.state.get("state")),
        "paused_at": (
            (result.interrupt_payload or {}).get("kind") if result.status == "interrupted" else None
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
