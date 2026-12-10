# State machine

## States

| State | Terminal | Notes |
|---|---|---|
| INGEST | no | read repo, parse deps, fetch changelog |
| BASELINE | no | run existing test suite |
| PLAN | no | LLM generates structured plan |
| AWAIT_APPROVAL | no | interrupt() — human approves plan |
| EXECUTE | no | apply plan in sandbox |
| REVIEW | no | check tests; branch to PR approval or FAILED |
| AWAIT_PR_APPROVAL | no | interrupt() — human approves opening PR |
| DONE | yes | success |
| ABORTED | yes | human rejected or approval timed out |
| FAILED | yes | schema failure, step budget exhausted, tool error |

## Transitions

INGEST → BASELINE → PLAN → AWAIT_APPROVAL → EXECUTE → REVIEW →
AWAIT_PR_APPROVAL → DONE / ABORTED / FAILED

Terminal states never transition. Guards at the top of EXECUTE, REVIEW,
AWAIT_PR_APPROVAL, DONE short-circuit to ABORTED if the plan was rejected.

## Why `interrupt()` at those two points

- **Plan approval:** the point of highest leverage. Everything after this
  executes autonomously; the human needs to see the whole plan here.
- **PR approval:** the point where a wrong action escapes the sandbox
  (opens a PR on a real repo). Cannot be automated without losing the
  safety property.

Between these two, execution is autonomous but bounded by the deviation
check and step/token budgets.

## Resume contract

Every state transition writes a checkpoint. Resume is:
`graph.invoke(Command(resume=<decision>), config={"configurable": {"thread_id": <run_id>}})`

Fresh process; state lives in Postgres.