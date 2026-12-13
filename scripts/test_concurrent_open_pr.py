"""Concurrent open_pr test.

Two processes call open_pr for the same run_id at the same time.
Expected: 1 file, 1 DB row. Catches the .tmp file race.
"""

from __future__ import annotations

import multiprocessing
import pathlib
import sys
import uuid

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from guarded_dep_agent.action_log import _conn  # noqa: E402
from guarded_dep_agent.tools import open_pr  # noqa: E402

PR_DIR = REPO_ROOT / "eval" / "prs"


def _worker(run_id: str, barrier) -> None:
    barrier.wait()  # maximize race
    open_pr(
        run_id=run_id,
        step_index=1,
        repo_url="https://github.com/encode/httpx.git",
        commit="0.27.2",
        dependency="httpcore",
        from_version="1.0.5",
        to_version="1.0.6",
    )


def main() -> int:
    PR_DIR.mkdir(parents=True, exist_ok=True)
    run_id = str(uuid.uuid4())

    n_procs = 4
    barrier = multiprocessing.Barrier(n_procs)
    procs = [
        multiprocessing.Process(target=_worker, args=(run_id, barrier)) for _ in range(n_procs)
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join()

    files = list(PR_DIR.glob(f"{run_id}*.json"))
    with _conn() as c, c.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) AS n FROM action_log WHERE idempotency_key = %s",
            (f"{run_id}:pr_create",),
        )
        rows = cur.fetchone()["n"]

    print(f"files: {len(files)}, action_log rows: {rows}")
    ok = len(files) == 1 and rows == 1
    for f in files:
        f.unlink()
    if ok:
        print(f"PASS: {n_procs} concurrent open_pr calls → 1 file, 1 row")
        return 0
    print("FAIL: concurrency protection broken")
    return 1


if __name__ == "__main__":
    sys.exit(main())
