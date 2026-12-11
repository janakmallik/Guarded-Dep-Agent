"""Idempotency ledger.

check_idempotent(key) → None or dict
record_action(key, run_id, step_index, action_type, payload)
"""

from __future__ import annotations

import json

import psycopg
from psycopg.rows import dict_row

from .config import get_settings


def _conn() -> psycopg.Connection:
    return psycopg.connect(get_settings().postgres_url, row_factory=dict_row)


def check_idempotent(key: str) -> dict | None:
    with _conn() as c, c.cursor() as cur:
        cur.execute(
            "SELECT * FROM action_log WHERE idempotency_key = %s",
            (key,),
        )
        return cur.fetchone()


def record_action(
    key: str,
    run_id: str,
    step_index: int,
    action_type: str,
    payload: dict,
) -> None:
    with _conn() as c, c.cursor() as cur:
        cur.execute(
            """
            INSERT INTO action_log (idempotency_key, run_id, step_index, action_type, payload)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (idempotency_key) DO NOTHING
            """,
            (key, run_id, step_index, action_type, json.dumps(payload)),
        )
