"""Write a file inside the sandbox. Idempotent via action_log."""

from __future__ import annotations

from ..action_log import check_idempotent, record_action
from ..sandbox import Sandbox, SandboxError


def write_in_sandbox(
    sandbox: Sandbox,
    *,
    run_id: str,
    step_index: int,
    path: str,
    content: str,
) -> None:
    key = f"{run_id}:{step_index}:write:{path}"
    if check_idempotent(key) is not None:
        return
    sandbox.write_file(path, content)
    record_action(
        key,
        run_id=run_id,
        step_index=step_index,
        action_type="write",
        payload={"path": path, "content_sha1_prefix": _sha1_prefix(content)},
    )


def _sha1_prefix(content: str) -> str:
    import hashlib

    return hashlib.sha1(content.encode()).hexdigest()[:12]
