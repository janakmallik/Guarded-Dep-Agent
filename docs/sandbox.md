# Sandbox

Execute step runs in a Docker container. One container per task.

## RBAC: tool → risk → sandbox → approval scope

| Tool | Risk | Sandbox | Network | Approval scope |
|---|---|---|---|---|
| `write_in_sandbox` | write inside container | yes (fresh container per task) | none | covered by plan-level approval |
| `run_in_sandbox` (install) | code execution + network | yes | bridge (PyPI only, via whitelist) | covered by plan-level approval |
| `run_in_sandbox` (tests) | code execution | yes | none | covered by plan-level approval |

## Container configuration

- **Image:** `guarded-dep-agent-sandbox:0.1.0` — `python:3.11-slim` + `git` +
  `ca-certificates` pre-installed. Built from `sandbox/Dockerfile`.
  Rebuild with `make sandbox-image`. Base slim image ships no git; the
  Dockerfile fixes that once instead of running `apt-get install git`
  inside every task.
- **Memory:** 1 GB hard cap
- **CPU:** 50% of one core (quota 50000 / period 100000)
- **Filesystem:** no host mount. Workspace is `/workspace`, container-local.
- **Network:** `none` by default; enabled only for `git clone`, `pip install`,
  and the dependency bump. Disabled for pytest.
- **Lifetime:** one container per task, removed with `force=True` on `__exit__`

## Task lifecycle inside the sandbox

1. `git clone --branch <tag> <repo_url> repo` at a pinned tag (network on)
2. `pip install -e '.[dev]'` from repo root (network on)
3. For each plan `edit` step: `pip install '<dep>==<to_version>'` (network on)
4. Run the task's `test_command` (network off)

**Pinning commit:** every task pins a tag in `tasks.yaml`. `main` moves;
if `httpx` releases a new version tomorrow, `task_001` must still behave
identically. Reproducibility over "always latest."

**Per-task test command:** `test_command` is specified per task, not
global. Different repos have different test layouts, filters, timeouts.
Hardcoding `pytest -q` in `execute_node` means every task runs the same
suite regardless of what's appropriate. Per-task is honest and traceable.

## Why fresh container per task

Reused containers carry state (leftover files, caches, installed packages).
That contaminates the next task's result and makes success non-reproducible.
Fresh container = isolated + honest. Cost: ~1s container startup per task.

## Why network is gated

`pip install` needs PyPI. `pytest` does not. If a test needs network, that's
a bug in the test (or a hidden dependency we should surface). The mode is a
parameter to `exec(network=...)`, not a global config — that's how "least
privilege" becomes enforced, not aspirational.

## Known limitations

- **Network-marked tests excluded.** httpx declares `@pytest.mark.network`
  for tests that require external connectivity. The benchmark runs with
  `-m "not network"` because the sandbox disables network during test
  execution. This is a deliberate scope boundary: the agent must not
  reach external endpoints after approval. httpx's own marker exists for
  exactly this constraint, so no custom exclusion logic is needed.
- **All five httpx extras installed.** `[brotli,cli,http2,socks,zstd]` —
  each covers a test file the suite exercises. Missing any one causes a
  collection error, not a graceful skip.
- **Install retries once on transient network errors.** PyPI occasionally
  drops connections mid-download. `execute_node` retries the install step
  exactly once when stderr matches a known transient pattern
  (`ProtocolError`, `ReadTimeout`, `ConnectionResetError`, `IncompleteRead`,
  `urllib3.exceptions`, `Temporary failure in name resolution`). Non-transient
  errors propagate without retry, so real incompatibilities stay visible.
  See `docs/failure-analysis.md`, Incident 1.
- **Test-result parsing is exit-code only.** A `pytest` exit 0 means tests
  passed. No structured result parsing (X failed, Y skipped). Acceptable
  for benchmark grading; would need parsing for CI annotations.
- **`open_pr` writes a descriptor JSON, not a real GitHub PR.** The
  idempotency logic is identical (`<run_id>:pr_create` in `action_log`),
  but the benchmark doesn't need a PAT or GitHub rate-limit handling.
  No task's LLM-generated plan includes `open_pr`; the kill test
  (`scripts/test_idempotency.py`) injects it via `--inject-open-pr` to
  exercise the code path deterministically. See `docs/idempotency.md`.
- **Deviation check is structural, not semantic.** See ADR-005. A pip
  install matching the plan's version passes even if the command has
  additional arguments (e.g., `--index-url`). Argument-level validation
  is future work.