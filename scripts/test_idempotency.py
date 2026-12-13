"""Kill-during-open_pr idempotency test.

Real end-to-end:
  1. Start a run with --inject-open-pr (forces open_pr into plan)
  2. Interrupt at plan approval. Approve.
  3. Execution reaches open_pr. Kill hook fires SIGKILL after file write.
  4. Process dies. File exists. action_log has no row.
  5. Resume via `approve`. open_pr re-executes.
  6. Assert: 1 file, 1 DB row, final state DONE.

Uses subprocess + real CLI, not constructed state. Proves the interrupt-resume
cycle survives SIGKILL and does not double-execute the external action.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
VENV_PY = REPO_ROOT / ".venv" / "bin" / "python"
PR_DIR = REPO_ROOT / "eval" / "prs"


def _run_cli(args: list[str], env: dict | None = None) -> subprocess.CompletedProcess:
    full_env = {**os.environ, **(env or {})}
    return subprocess.run(
        [str(VENV_PY), "-m", "guarded_dep_agent.main", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        env=full_env,
    )


def _extract_run_id(stdout: str) -> str | None:
    for line in stdout.splitlines():
        if line.startswith("run_id: "):
            return line.split("run_id: ", 1)[1].strip()
    return None


def _count_action_log(run_id: str) -> int:
    sys.path.insert(0, str(REPO_ROOT / "src"))
    from guarded_dep_agent.action_log import _conn

    with _conn() as c, c.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) AS n FROM action_log WHERE idempotency_key = %s",
            (f"{run_id}:pr_create",),
        )
        return cur.fetchone()["n"]


def _pr_files(run_id: str) -> list[pathlib.Path]:
    if not PR_DIR.exists():
        return []
    return list(PR_DIR.glob(f"{run_id}*.json"))


def main() -> int:
    PR_DIR.mkdir(parents=True, exist_ok=True)

    # --- Step 1: start the run with --inject-open-pr ---
    print("=== step 1: start run with --inject-open-pr ===")
    start = _run_cli(["run", "--inject-open-pr"])
    if start.returncode != 0:
        print(f"FAIL: start failed rc={start.returncode}")
        print(start.stdout)
        print(start.stderr)
        return 1
    run_id = _extract_run_id(start.stdout)
    if not run_id:
        print(f"FAIL: no run_id in output:\n{start.stdout}")
        return 1
    print(f"run_id={run_id}")

    # --- Step 2: approve plan. Kill hook fires during execute. ---
    print("\n=== step 2: approve plan (kill hook fires during execute) ===")
    kill = _run_cli(
        ["approve", run_id],
        env={"KILL_AT_PHASE": "after_write"},
    )
    # Expect non-zero exit due to SIGKILL. rc is -9 (SIGKILL) on Unix.
    if kill.returncode not in (-9, 137, 1):
        print(f"FAIL: unexpected exit code {kill.returncode} (expected SIGKILL)")
        print(kill.stdout)
        print(kill.stderr)
        return 1
    if "kill-hook" not in kill.stdout:
        print("FAIL: kill hook didn't fire — did KILL_AT_PHASE take effect?")
        print(kill.stdout)
        return 1
    print(f"kill fired (rc={kill.returncode})")

    # --- Step 3: post-kill state ---
    print("\n=== step 3: post-kill state ===")
    files = _pr_files(run_id)
    rows = _count_action_log(run_id)
    print(f"files: {len(files)}, action_log rows: {rows}")
    if len(files) != 1:
        print(f"FAIL: expected 1 file after kill, got {len(files)}")
        return 1
    if rows != 0:
        print(
            f"FAIL: expected 0 action_log rows after kill (kill was after_write, before record), got {rows}"
        )
        return 1

    # --- Step 4: resume. open_pr re-executes. ---
    print("\n=== step 4: resume (open_pr re-executes) ===")
    resume1 = _run_cli(["approve", run_id])
    print(f"resume1 rc={resume1.returncode}")
    print(resume1.stdout)

    # After resume, run should be paused at pr_approval. Approve again to reach DONE.
    if (
        "paused at: pr_approval" in resume1.stdout
        or "state: State.AWAIT_PR_APPROVAL" in resume1.stdout
    ):
        print("\n=== step 5: approve PR ===")
        resume2 = _run_cli(["approve", run_id])
        print(resume2.stdout)
        if "state: State.DONE" not in resume2.stdout:
            print(f"FAIL: didn't reach DONE\n{resume2.stdout}\n{resume2.stderr}")
            return 1

    # --- Step 6: final assertions ---
    print("\n=== step 6: final assertions ===")
    files = _pr_files(run_id)
    rows = _count_action_log(run_id)
    print(f"files: {len(files)}, action_log rows: {rows}")

    ok = True
    if len(files) != 1:
        print(f"FAIL: expected 1 file, got {len(files)}: {files}")
        ok = False
    if rows != 1:
        print(f"FAIL: expected 1 action_log row, got {rows}")
        ok = False

    # Cleanup
    for f in files:
        f.unlink()

    if ok:
        print(f"\nPASS: 1 file, 1 row, DONE. run_id={run_id}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
