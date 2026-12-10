# Guarded-Dep-Agent

Dependency-update agent with plan-level human approval, out-of-band
resume, and reuse of Project 1's tracing + CI gate.

## Status

Day 3 of 8. State machine + Postgres checkpointing + LLM plan generation
work end-to-end. Sandbox, deviation detection, and idempotency test land
Days 4–6.

The first push (commit `e44ccb4`) used `git push --no-verify` because
`eval/ci_gate.py` is a placeholder until Day 5. From Day 5 onward,
every push to `main` goes through the pre-push hook.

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