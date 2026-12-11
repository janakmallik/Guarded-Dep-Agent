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

## Limitations

Filled in Day 8.

## Docs

- [Setup](docs/setup.md)
- [Decisions](docs/decisions.md)
- [State machine](docs/state-machine.md)
- [CI gate](docs/ci-gate.md)
- [Tracing](docs/tracing.md)