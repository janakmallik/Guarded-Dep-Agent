# state_engine

A durable state machine with interrupt/resume. Standalone package —
zero dependencies on any specific workload.

## What it is

`state_engine` runs a graph of handlers. Each handler executes one state's
logic and returns a `HandlerResult`. The engine commits a checkpoint to
Postgres after every handler return. If the process dies, the next call
to `recover()` or `resume()` starts from the last committed checkpoint.

## What it is not

Not a workflow framework. No DAG builder, no parallel branches, no
scheduling. Just a linear state loop with persistence.

## The five public functions

| Function | Purpose | Phase |
|---|---|---|
| `run(initial_state, handlers, checkpointer, run_id=None)` | Start a new run | 2 |
| `recover(run_id, checkpointer, handlers, resume_value=None)` | Continue a run after a crash. No interrupt semantics | 2 |
| `resume(run_id, checkpointer, handlers, resume_value)` | Continue a run after a human decision | 3 |
| `get_state(run_id, checkpointer)` | Read the last committed checkpoint | 2 |
| `list_runs(checkpointer, status=None, limit=100)` | Recent runs | 2 |

## Why `recover` and `resume` are different

`recover` continues from a checkpoint but does not touch the interrupt
machinery. Useful for crash recovery: the process died, restart, pick up.

`resume` continues from a *pending interrupt* — a handler explicitly
halted waiting for external input. It passes `resume_value` into state
as `__resume_value__` and re-dispatches the interrupted handler.

The names carry the distinction. `resume` internally calls `recover`
for the non-interrupt case.

## The commit boundary

Every handler return = one Postgres commit. Nothing more, nothing less.
Multi-handler transactions are not supported; the durability guarantee
is per-transition.

If the process dies between handler return and commit, the last committed
checkpoint is what `recover` starts from. The handler runs again. **Handler
idempotency is the handler author's responsibility**, not the engine's.
See `docs/idempotency.md` for how the agent uses `action_log` to dedupe.

## Concurrency

Per-`run_id` serialization via optimistic lock (`UPDATE ... WHERE version = expected`).
Cross-`run_id` runs are independent. No locks held across handler execution.

Two concurrent operations on the same `run_id` → one wins, one gets
`concurrent_resume` (a loud, honest error). No silent data loss.

## Explicitly out of scope

- **Parallelism.** One handler at a time per run.
- **Branching DAGs.** Linear chains with explicit `next_state` only.
- **Sub-graphs.** No nested state machines.
- **Timers / scheduled interrupts.** Interrupts are handler-driven only.
- **Dynamic handler registration.** Fixed at `run()` time.
- **State schema validation.** Pydantic at the handler level is the consumer's job.
- **TTL / cleanup of completed runs.** The `engine_runs` table grows
  indefinitely. Production would partition by `created_at` and TTL after
  N days; the engine does not. This is a deliberate scope choice, not an
  oversight — the portfolio project does not run long enough to need it.
- **Pagination beyond `limit`.** `list_runs` returns the most recent N,
  not a paginated cursor. Same reasoning as above.

## Reference consumer

`guarded_dep_agent` is the reference consumer. It uses the engine for its
ten-state dependency-update workflow. See its `graph.py` for how handlers
are structured, how interrupts are declared, and how `recover`/`resume`
map to the CLI's `approve`/`reject` commands.

## Spec

The full interface spec (with 20 acceptance criteria) is at
`docs/engine-spec.md`. This document is the reader-friendly companion.