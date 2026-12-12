# CI gate

Ported from Project 1's two-tier gate. Structure reused; thresholds and
gate command are Project-2-specific.

## Two tiers

| Tier | Where | Tasks | Purpose |
|---|---|---|---|
| Smoke | GitHub Actions | 5 | Catch gross regressions on every PR, no GPU/Docker needed |
| Full | Local pre-push hook | 10 | Strict gate before main-branch push |

Both run the same command:

```
python3 eval/ci_gate.py --smoke   # or --full
```

The gate:
1. Runs the benchmark runner on `--limit` tasks.
2. Compares `task_success_rate` and `no_hang_rate` against `eval/ci_thresholds.yaml`.
3. Exits 1 on any breach.

## Thresholds

| Metric | Smoke | Full | Why |
|---|---|---|---|
| task_success_rate | 0.60 | 0.60 | Room for stub execute on Day 3; tightens when real sandbox lands |
| no_hang_rate | 1.00 | 1.00 | Zero hangs allowed; a hang is the worst failure mode |

Thresholds tighten as the benchmark grows. Never loosen without a new ADR.

## What this gate does NOT cover

- Plan correctness beyond schema-validity
- Whether the edited file is the right one
- Whether the tests are the right tests

Those are covered by the benchmark's `expected_outcome` field (tests_pass
vs tests_fail_with_reason) and by the deviation check.

## Current state (Day 5a)

- Gate command: `python3 eval/ci_gate.py --full` → 10 tasks, real Docker sandbox, real pytest
- Thresholds: `task_success_rate 1.00`, `no_hang_rate 1.00`
- `execute_node` clones httpx at a pinned tag, installs `.[brotli,cli,http2,socks,zstd]`, bumps the target dependency unconditionally, runs pytest with `-m "not network"`
- Install retries once on transient-network errors (`ProtocolError`, `ReadTimeout`, etc.); non-transient failures propagate immediately
- Tests marked `@pytest.mark.network` are excluded — see `docs/sandbox.md`
- Pre-push hook runs the gate on every push to `main`