# Sandbox

Execute step runs in a Docker container. One container per task.

## RBAC: tool → risk → sandbox → approval scope

| Tool | Risk | Sandbox | Network | Approval scope |
|---|---|---|---|---|
| `write_in_sandbox` | write inside container | yes (fresh container per task) | none | covered by plan-level approval |
| `run_in_sandbox` (install) | code execution + network | yes | bridge (PyPI only, via whitelist) | covered by plan-level approval |
| `run_in_sandbox` (tests) | code execution | yes | none | covered by plan-level approval |

## Container configuration

- **Image:** `python:3.11-slim` (189 MB, deterministic base)
- **Memory:** 1 GB hard cap
- **CPU:** 50% of one core (quota 50000 / period 100000)
- **Filesystem:** no host mount. Workspace is `/workspace`, container-local.
- **Network:** `none` by default; switched to `bridge` only during `pip install`
- **Lifetime:** one container per task, removed with `force=True` on `__exit__`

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

- **Image pull is not gated.** If `python:3.11-slim` isn't present locally,
  `Sandbox.__enter__` raises. No auto-pull. Intentional — pull should be an
  explicit setup step, not a hidden network call inside a task run.
- **`pip install` timeout is 180s.** A slow PyPI or a heavy wheel set can
  exceed this. Day 5 will measure install times per task to calibrate.
- **No test-result parsing yet.** Day 4 uses a stub test command. Day 5
  runs real pytest and parses the exit code.