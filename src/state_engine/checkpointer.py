"""Postgres-backed checkpointer for state_engine.

One public class: Checkpointer. Six methods.

Persistence contract (spec §5.2):
- insert() uses plain INSERT. Duplicate run_id → raises, caller maps to `duplicate_run_id`.
- update() uses UPDATE ... WHERE version = expected. Zero rows affected → ConcurrentResume.
- get() and list() are read-only.
- Every write commits immediately. No explicit transaction wraps multiple handlers.

No TTL, no cleanup, no deletion. Documented limitation; see docs/engine.md §7.1.
"""

from __future__ import annotations

from datetime import datetime

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Json
from psycopg_pool import ConnectionPool

from .types import Checkpoint, EngineError, RunSummary


class ConcurrentResume(RuntimeError):
    """Raised when an update loses the optimistic-lock race."""


class DuplicateRunId(RuntimeError):
    """Raised when insert() sees an existing run_id."""


class Checkpointer:
    def __init__(self, postgres_url: str, *, pool_min: int = 1, pool_max: int = 10):
        self._url = postgres_url
        self._pool = ConnectionPool(
            conninfo=postgres_url,
            min_size=pool_min,
            max_size=pool_max,
            kwargs={"autocommit": True, "prepare_threshold": 0},
            open=True,
        )
        self._closed = False

    def setup(self, migrations_dir: str | None = None) -> None:
        """Apply migrations. Idempotent (CREATE TABLE IF NOT EXISTS)."""
        from pathlib import Path

        if migrations_dir is None:
            migrations_dir = str(Path(__file__).parent / "migrations")
        mdir = Path(migrations_dir)
        if not mdir.exists():
            raise EngineError(f"migrations dir not found: {mdir}")
        with self._pool.connection() as conn:
            for sql_file in sorted(mdir.glob("*.sql")):
                sql = sql_file.read_text()
                # Split on statement-terminating semicolons. Skip empty chunks
                # (trailing newlines, comments-only segments).
                statements = [s.strip() for s in sql.split(";") if s.strip()]
                with conn.cursor() as cur:
                    for stmt in statements:
                        # Pass prepare=False so psycopg3 doesn't try to
                        # prepare a statement that might contain multiple
                        # commands after stripping comments.
                        cur.execute(stmt, prepare=False)

    def insert(
        self,
        run_id: str,
        state: dict,
        current_node: str,
        interrupt: dict | None = None,
    ) -> int:
        """Insert a new run. Returns version (always 1 on success)."""
        self._ensure_open()
        try:
            with self._pool.connection() as conn, conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO engine_runs (run_id, state, current_node, pending_interrupt, version)
                    VALUES (%s, %s, %s, %s, 1)
                    """,
                    (
                        run_id,
                        Json(state),
                        current_node,
                        Json(interrupt) if interrupt is not None else None,
                    ),
                )
        except psycopg.errors.UniqueViolation as e:
            raise DuplicateRunId(run_id) from e
        return 1

    def update(
        self,
        run_id: str,
        expected_version: int,
        state: dict,
        current_node: str,
        interrupt: dict | None = None,
    ) -> int:
        """Optimistic update. Returns new version, or raises ConcurrentResume."""
        self._ensure_open()
        with self._pool.connection() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE engine_runs
                SET state = %s,
                    current_node = %s,
                    pending_interrupt = %s,
                    version = version + 1,
                    updated_at = NOW()
                WHERE run_id = %s AND version = %s
                """,
                (
                    Json(state),
                    current_node,
                    Json(interrupt) if interrupt is not None else None,
                    run_id,
                    expected_version,
                ),
            )
            if cur.rowcount == 0:
                raise ConcurrentResume(
                    f"run {run_id} at version {expected_version} not found; "
                    f"either deleted or a concurrent writer won"
                )
        return expected_version + 1

    def get(self, run_id: str) -> Checkpoint | None:
        self._ensure_open()
        with self._pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT run_id, state, current_node, pending_interrupt, version, updated_at
                FROM engine_runs WHERE run_id = %s
                """,
                (run_id,),
            )
            row = cur.fetchone()
        if row is None:
            return None
        return Checkpoint(
            run_id=row["run_id"],
            state=row["state"],
            current_node=row["current_node"],
            pending_interrupt=row["pending_interrupt"],
            version=row["version"],
            updated_at=row["updated_at"],
        )

    def list(self, status: str | None = None, limit: int = 100) -> list[RunSummary]:
        self._ensure_open()
        if limit <= 0:
            raise EngineError("limit must be > 0")
        with self._pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT run_id, state, current_node, pending_interrupt,
                       version, created_at, updated_at
                FROM engine_runs
                ORDER BY updated_at DESC, run_id ASC
                LIMIT %s
                """,
                (limit,),
            )
            rows = cur.fetchall()
        results = []
        for row in rows:
            s = _derive_status(row["state"], row["pending_interrupt"])
            if status is not None and s != status:
                continue
            results.append(
                RunSummary(
                    run_id=row["run_id"],
                    current_node=row["current_node"],
                    status=s,
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                )
            )
        return results

    def close(self) -> None:
        if self._closed:
            return
        self._pool.close()
        self._closed = True

    def _ensure_open(self) -> None:
        if self._closed:
            raise EngineError("checkpointer is closed")


def _derive_status(state: dict, pending_interrupt: dict | None) -> str:
    """Map a stored row to the four public statuses (plus in_progress)."""
    if state.get("__failed__"):
        return "failed"
    if state.get("__terminal__"):
        return "completed"
    if pending_interrupt is not None:
        return "interrupted"
    return "in_progress"
