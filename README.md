# Guarded-Dep-Agent

Dependency-update agent with plan-level human approval, out-of-band
resume, and reuse of Project 1's tracing + CI gate.

## Status

Day 4 of 8. State machine, Postgres checkpointing, LLM plan generation,
Docker sandbox with per-task isolation, and the CI gate all work
end-to-end.

The pre-push hook is live as of commit `353c75a`: every push to `main`
runs 10 Docker sandbox tasks and blocks if `task_success_rate < 0.80` or
`no_hang_rate < 1.00`. Current baseline: `0.90` / `1.00`.

Deviation detection, the prompt-injection test, and the idempotency
kill/resume test land Days 5–6.

## Architecture

Trigger → INGEST → BASELINE → PLAN → AWAIT_APPROVAL (interrupt) →
EXECUTE → REVIEW → AWAIT_PR_APPROVAL (interrupt) → DONE

Every state transition writes a checkpoint to Postgres. Approval is
out-of-band: the agent process exits at each interrupt, and a separate
process resumes via `guarded-dep-agent approve <run_id>`.

## Quickstart

See [`docs/setup.md`](docs/setup.md).

## Evaluation

Filled in Day 5.

## Cost and latency

| Metric | Value | Condition |
|---|---|---|
| _pending benchmark_ | — | — |

## Idempotency (kill test)

An interrupted run resumes without duplicating its external side effect.

```
=== step 1: start run with --inject-open-pr ===
run_id=8b2b9b8d-2e0b-4a96-8889-9e902aa92b40

=== step 2: approve plan (kill hook fires during execute) ===
[kill-hook] SIGKILL at phase=after_write pid=...
kill fired (rc=-9)

=== step 3: post-kill state ===
files: 1, action_log rows: 0

=== step 4: resume (open_pr re-executes) ===
state: State.REVIEW, paused at: pr_approval

=== step 5: approve PR ===
state: State.DONE

=== step 6: final assertions ===
files: 1, action_log rows: 1

PASS: 1 file, 1 row, DONE.
```

The kill lands **after** the file is written but **before** the DB row is
recorded — the most dangerous window. Resume finds no row, re-executes,
overwrites with identical content, inserts the row. The external side
effect happens exactly once.

Concurrent variant: four processes race on the same `run_id`, `action_log`'s
primary-key constraint produces one row, one file, zero crashes.

## Limitations

Filled in Day 8.

## Docs

- [Setup](docs/setup.md)
- [Decisions](docs/decisions.md)
- [State machine](docs/state-machine.md)
- [CI gate](docs/ci-gate.md)
- [Tracing](docs/tracing.md)