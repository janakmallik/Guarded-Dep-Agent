"""Postgres-backed LangGraph checkpointer.

One shared connection pool. Migrations run once on first call.
Thread ID is the run_id — same ID resumes the same run across processes.
"""

from __future__ import annotations

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg_pool import ConnectionPool

from .config import get_settings
from .state import DeviationNotice, Plan, PlanStep

_EXTRA_MSGPACK_MODULES = [
    ("guarded_dep_agent.state", "DeviationNotice"),
    ("guarded_dep_agent.state", "Plan"),
    ("guarded_dep_agent.state", "PlanStep"),
]

_pool: ConnectionPool | None = None
_checkpointer: PostgresSaver | None = None


def get_checkpointer() -> PostgresSaver:
    global _pool, _checkpointer
    if _checkpointer is None:
        settings = get_settings()
        _pool = ConnectionPool(
            conninfo=settings.postgres_url,
            min_size=1,
            max_size=10,
            kwargs={"autocommit": True, "prepare_threshold": 0},
            open=True,
        )
        serde = JsonPlusSerializer(allowed_msgpack_modules=_EXTRA_MSGPACK_MODULES)
        _checkpointer = PostgresSaver(_pool, serde=serde)
        _checkpointer.setup()  # creates tables if missing; idempotent
    return _checkpointer


def close_pool() -> None:
    global _pool, _checkpointer
    if _pool is not None:
        _pool.close()
        _pool = None
    _checkpointer = None
