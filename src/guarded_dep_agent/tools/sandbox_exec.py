"""Sandbox tools. All idempotent via action_log."""

from __future__ import annotations

from ..action_log import check_idempotent, record_action
from ..sandbox import Sandbox, SandboxResult

_TRANSIENT_PATTERNS = (
    "ProtocolError",
    "ReadTimeoutError",
    "ReadTimeout",
    "ConnectionError",
    "ConnectionResetError",
    "IncompleteRead",
    "ChunkedEncodingError",
    "urllib3.exceptions",
    "requests.exceptions",
    "Temporary failure in name resolution",
)


def _is_transient_install_error(stderr: str) -> bool:
    if not stderr:
        return False
    return any(p in stderr for p in _TRANSIENT_PATTERNS)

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
            "stdout": result.stdout[-4000:],
            "stderr": result.stderr[-4000:],
            "timed_out": result.timed_out,
        },
    )
    return result


def git_clone_in_sandbox(
    sandbox: Sandbox,
    *,
    run_id: str,
    step_index: int,
    repo_url: str,
    commit: str,
) -> SandboxResult:
    """Clone repo at a pinned SHA into /workspace/repo. Network on."""
    key = f"{run_id}:{step_index}:clone:{repo_url}@{commit}"
    prev = check_idempotent(key)
    if prev is not None:
        return SandboxResult(
            exit_code=prev["payload"]["exit_code"],
            stdout=prev["payload"].get("stdout", ""),
            stderr=prev["payload"].get("stderr", ""),
        )
    # Single shell command: clone, checkout pinned SHA, confirm.
    # `--depth 1 --branch <tag>` is fastest for tags, but works only for branch/tag names,
    # not raw SHAs. task files pin by tag name, so `--branch <tag>` is safe here.
    result = sandbox.exec(
        [
            "bash",
            "-c",
            f"set -e; cd /workspace && "
            f"git clone --quiet --depth 1 --branch {commit} {repo_url} repo 2>&1 || "
            f"(git clone --quiet {repo_url} repo && cd repo && git checkout --quiet {commit})",
        ],
        network=True,
        timeout=180,
    )
    record_action(
        key,
        run_id=run_id,
        step_index=step_index,
        action_type="clone",
        payload={
            "repo_url": repo_url,
            "commit": commit,
            "exit_code": result.exit_code,
            "stdout": result.stdout[:2000],
            "stderr": result.stderr[:2000],
        },
    )
    return result


def pytest_in_sandbox(
    sandbox: Sandbox,
    *,
    run_id: str,
    step_index: int,
    test_command: str,
    timeout: int = 300,
) -> SandboxResult:
    """Run the task's test command in /workspace/repo. Network off."""
    key = f"{run_id}:{step_index}:pytest:{test_command}"
    prev = check_idempotent(key)
    if prev is not None:
        return SandboxResult(
            exit_code=prev["payload"]["exit_code"],
            stdout=prev["payload"]["stdout"],
            stderr=prev["payload"]["stderr"],
            timed_out=prev["payload"].get("timed_out", False),
        )
    result = sandbox.exec(
        ["bash", "-c", f"cd /workspace/repo && {test_command}"],
        network=False,
        timeout=timeout,
    )
    record_action(
        key,
        run_id=run_id,
        step_index=step_index,
        action_type="pytest",
        payload={
            "test_command": test_command,
            "exit_code": result.exit_code,
            "stdout": result.stdout[-4000:],
            "stderr": result.stderr[-4000:],
            "timed_out": result.timed_out,
        },
    )
    return result
