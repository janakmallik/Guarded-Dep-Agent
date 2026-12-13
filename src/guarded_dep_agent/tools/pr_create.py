"""Real external action: create a PR.

For the benchmark, "PR" means a descriptor JSON file at eval/prs/<run_id>.json.
For production, this would call the GitHub API with a Personal Access Token.

Idempotency is the whole point: same run_id must produce exactly one PR file,
even if the process is killed and resumed.

The action_log's ON CONFLICT DO NOTHING catches double-inserts. But that only
protects the DB row — it doesn't prevent the file write. So the flow is:
  1. Check action_log for the idempotency key
  2. If present, return early (no file write)
  3. If absent, write the file
  4. Record the action (catches concurrent inserts)
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from ..action_log import check_idempotent, record_action

PR_DIR = Path(__file__).resolve().parents[3] / "eval" / "prs"


def open_pr(
    *,
    run_id: str,
    step_index: int,
    repo_url: str,
    commit: str,
    dependency: str,
    from_version: str,
    to_version: str,
) -> dict:
    """Create a PR descriptor file. Idempotent per run_id."""
    key = f"{run_id}:pr_create"
    prev = check_idempotent(key)
    if prev is not None:
        return prev["payload"]

    PR_DIR.mkdir(parents=True, exist_ok=True)
    path = PR_DIR / f"{run_id}.json"
    payload = {
        "run_id": run_id,
        "repo_url": repo_url,
        "base_commit": commit,
        "dependency": dependency,
        "from_version": from_version,
        "to_version": to_version,
        "status": "open",
    }
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2))
    os.replace(tmp, path)

    record_action(
        key,
        run_id=run_id,
        step_index=step_index,
        action_type="pr_create",
        payload=payload,
    )
    return payload
