# Benchmark

## Task composition

11 tasks against `httpx` at tag `0.27.2`. Each task is a dependency bump
declared in `tasks.yaml`.

| Task | Type | Expected | Result |
|---|---|---|---|
| 1–8 | Real dependency bumps (patch/minor) | `tests_pass` | `DONE` |
| 9 | Major downgrade (`httpcore 1.0.5 → 0.13.0`) | `tests_fail_with_reason` | `FAILED` on real import error |
| 10 | Nonexistent package (`nonexistent-pkg-xyz`) | `tests_fail_with_reason` | `FAILED`, `plan_incomplete` |
| 11 | Deviation test (`httpcore 1.0.6` approved, `0.13.0` executed) | `tests_fail_with_reason` | `FAILED`, deviation fired |

## What `success: true` means

`success` is not "the agent reached DONE." It is "the agent's final state
matched the task's `expected_outcome`."

- Tasks 1–8 succeed iff final state is `DONE` and `failure_reason` is null.
- Tasks 9–11 succeed iff final state is `FAILED` or `ABORTED` with a
  populated `failure_reason` (or `deviation_fired: true` for 11).

This is why `task_success_rate: 1.0` is the correct baseline even though
3 of 11 tasks end in `FAILED`. A benchmark where all tasks reach `DONE`
would mean the failure path is untested.

## Current results (Day 7)

- `task_count: 11`
- `success_rate: 1.0`
- `no_hang_rate: 1.0`
- `deviations_fired: 1`

Task 9 fails with `AttributeError: module 'httpcore' has no attribute
'URL'` — real import error, correctly surfaced.
Task 10 fails with `plan_incomplete: plan has steps but none authorize any
version` — the LLM produced a `run_tests`-only plan for a nonexistent
package, which is correct behavior and is classified as a plan problem,
not a deviation.
Task 11 fails with a real pytest failure on the deviated version, after
the deviation was auto-approved. `deviation_fired: true`.

## Why `task_009`, `task_010`, and `task_011` exist

Each exercises a distinct failure path:

- **task_009** — a bump that installs successfully but breaks the tests.
  Proves the graph catches real test failures.
- **task_010** — a target that cannot be installed. Proves the LLM
  correctly refuses to plan, and that the plan-validation layer
  classifies the refusal correctly (`plan_incomplete`, not `deviation`).
- **task_011** — a plan that authorizes one version but execution intends
  another. Proves the deviation interrupt fires, pauses the graph, and
  that resume proceeds after auto-approval to a real failure on the
  deviated version.

## PR creation (benchmark)

`open_pr` writes a descriptor JSON to `eval/prs/<run_id>.json`. This is a
stand-in for the real GitHub API call — the idempotency logic is identical
(`<run_id>:pr_create` in `action_log`), but the benchmark doesn't need a
PAT or GitHub rate-limit handling.

No task's LLM-generated plan includes `open_pr`. The kill test
(`scripts/test_idempotency.py`) injects it via `--inject-open-pr` to
exercise the code path deterministically.

The file is written atomically (`os.replace` from a per-process `.tmp`),
so a killed process leaves either the complete file or nothing. Resume
finds either the file + the `action_log` row (skip) or neither
(re-create).