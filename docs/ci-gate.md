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

## Current state (Day 4)

- Gate command works: `python3 eval/ci_gate.py --full` → PASS (10 tasks, real Docker sandbox)
- Thresholds reflect Day 4 baseline: `task_success_rate 0.90`, `no_hang_rate 1.00`
- `execute_node` runs real pip install; test command still a stub (`python -c "import sys; sys.exit(0)"`) — real pytest lands Day 5
- `task_009` reaches DONE with `success: false` — major downgrade that pip accepts, benchmark marks incorrect. Deviation detection (Day 5) addresses this.
- Pre-push hook installed; the next push attempts `ci_gate.py --full` for real