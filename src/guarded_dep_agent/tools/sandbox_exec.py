"""Run tests inside the sandbox. Idempotent via action_log."""

from __future__ import annotations

from ..action_log import check_idempotent, record_action
from ..sandbox import Sandbox, SandboxResult


def run_in_sandbox(
    sandbox: Sandbox,
    *,
    run_id: str,
    step_index: int,
    cmd: list[str],
    network: bool,
    timeout: int = 180,
) -> SandboxResult:
    key = f"{run_id}:{step_index}:exec:{':'.join(cmd)}"
    prev = check_idempotent(key)
    if prev is not None:
        return SandboxResult(
            exit_code=prev["payload"]["exit_code"],
            stdout=prev["payload"]["stdout"],
            stderr=prev["payload"]["stderr"],
            timed_out=prev["payload"].get("timed_out", False),
        )
    result = sandbox.exec(cmd, network=network, timeout=timeout)
    record_action(
        key,
        run_id=run_id,
        step_index=step_index,
        action_type="exec",
        payload={
            "cmd": cmd,
            "exit_code": result.exit_code,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "timed_out": result.timed_out,
        },
    )
    return result
