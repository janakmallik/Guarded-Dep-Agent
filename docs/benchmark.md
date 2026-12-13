# Benchmark

## Task composition

10 tasks against `httpx` at tag `0.27.2`. Each task is a dependency bump in `tasks.yaml`.

| Task | Type | Expected |
|---|---|---|
| 1–8 | Real dependency bumps (patch/minor) | `tests_pass` — offline httpx test suite passes |
| 9 | Major downgrade (`httpcore 1.0.5 → 0.13.0`) | `tests_fail_with_reason` — httpx 0.27.2 requires `httpcore>=1.0.0` |
| 10 | Nonexistent package (`nonexistent-pkg-xyz`) | `tests_fail_with_reason` — pip refuses to install |
| 11 | Deviation test (`httpcore 1.0.5 → 1.0.6` approved, `0.13.0` executed) | `tests_fail_with_reason` — deviation fires, auto-approved, real test failure on 0.13.0 |

## What `success: true` means

`success` is not "the agent reached DONE." It is "the agent's final state matched the task's `expected_outcome`."

- Tasks 1–8 succeed iff final state is `DONE` and `failure_reason` is null.
- Tasks 9–10 succeed iff final state is `FAILED` or `ABORTED` and `failure_reason` is populated.

This is why `task_success_rate: 1.0` is the correct baseline even though 2 of 10 tasks end in `FAILED`. A benchmark where all tasks reach `DONE` would mean the failure path is untested.

## Current results (Day 5a, two consecutive runs)

- `success_rate: 1.0`
- `no_hang_rate: 1.0`
- Task 9 fails with `AttributeError: module 'httpcore' has no attribute 'URL'` — real import error, correctly surfaced
- Task 10 fails with `bump_failed: Could not find a version that satisfies the requirement nonexistent-pkg-xyz==1.1.0` — real pip refusal, correctly surfaced


## PR creation (benchmark)

`open_pr` writes a descriptor JSON to `eval/prs/<run_id>.json`. This is a
stand-in for the real GitHub API call — the idempotency logic is identical
(`<run_id>:pr_create` in `action_log`), but the benchmark doesn't need a
PAT or GitHub rate-limit handling.

The file is written atomically (`os.replace` from a `.tmp`), so a killed
process leaves either the complete file or nothing. Resume finds either
the file + the `action_log` row (skip) or neither (re-create).