"""Direct idempotency test for open_pr.

Proves: calling open_pr twice with the same run_id produces exactly one
file and one action_log row. Nothing else.

Run: python scripts/test_open_pr_idempotency.py
Exit 0 on success, non-zero on failure.
"""

from __future__ import annotations

import pathlib
import sys
import uuid

from guarded_dep_agent.action_log import _conn
from guarded_dep_agent.tools import open_pr


def main() -> int:
    run_id = str(uuid.uuid4())
    args = dict(
        run_id=run_id,
        step_index=1,
        repo_url="https://github.com/encode/httpx.git",
        commit="0.27.2",
        dependency="httpcore",
        from_version="1.0.5",
        to_version="1.0.6",
    )

    p1 = open_pr(**args)
    p2 = open_pr(**args)

    if p1 != p2:
        print(f"FAIL: payloads differ\np1={p1}\np2={p2}")
        return 1

    files = list(pathlib.Path("eval/prs").glob(f"{run_id}*.json"))
    if len(files) != 1:
        print(f"FAIL: expected 1 file, got {len(files)}: {files}")
        return 1

    with _conn() as c, c.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) AS n FROM action_log WHERE idempotency_key = %s",
            (f"{run_id}:pr_create",),
        )
        n = cur.fetchone()["n"]
    if n != 1:
        print(f"FAIL: expected 1 action_log row, got {n}")
        return 1

    print(f"OK: 1 file, 1 DB row, run_id={run_id}")
    pathlib.Path(files[0]).unlink()
    return 0


if __name__ == "__main__":
    sys.exit(main())
