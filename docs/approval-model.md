# Approval model

## Plan-level approval with plan validation

The state machine has two human-in-the-loop decision points and one
plan-validation interrupt:

```
ingest → baseline → plan → validate_plan → await_approval → execute → review → await_pr_approval → done
                                ↓                          ↓                              ↓
                         (deviation)              (plan approval)                 (PR approval)
```

`validate_plan` compares the plan's authorized actions against the intended
execution. If the plan authorizes the intended version → proceed. If not →
interrupt with `kind: "deviation"`, human decides.

**Why validation, not execution-time checking:** the sandbox lifecycle spans
a single node invocation. Interrupting inside `execute_node` tears down the
sandbox; resume starts a fresh container with no clone. Validation happens
**before** the sandbox exists, so an interrupt there costs nothing and
resume works cleanly.

## Three validation outcomes

| Outcome | Condition | Result |
|---|---|---|
| `fail_empty` | plan has no steps | `FAILED`, `failure_reason: plan_empty: ...` |
| `fail_schema` | plan fails Pydantic validation | `FAILED`, `failure_reason: plan_schema: ...` |
| `deviation` | plan doesn't authorize intended version | interrupt, human decides |
| `proceed` | plan authorizes intended version | continue to plan approval |

`fail_empty` is important: if the LLM correctly says "this package doesn't
exist, I can't plan an update," that's a **correct empty plan**, not a
deviation. Treating it as `FAILED` with `plan_empty` is honest. Treating
it as a deviation would be wrong — deviation means "execution differs from
plan," not "plan says impossible."

## What counts as deviation

The validation checks whether the plan's `edit` steps authorize the
intended install. Specifically:

- **Intended version** = `state["deviation_inject"] or state["to_version"]`.
  The `deviation_inject` field is a test harness — see `task_011` in
  `tasks.yaml`. In production, intended == plan-approved.
- **Authorized** = plan has an `edit` step whose `to_version` matches intended.
- **Any mismatch** = deviation interrupt.

Example: plan approves `httpcore==1.0.6`, but `deviation_inject` says
`0.13.0`. Validation fires. Human sees the mismatch, approves or rejects.

## Prompt injection through tool output

If a malicious changelog entry causes the LLM to produce a plan that
authorizes the wrong version, the deviation check fires **at validation
time** — before any execution. The human sees the mismatch and rejects.
Nothing runs.

This is stronger than execution-time checking. The sandbox never spawns for
a malicious plan.

## Test (`task_011`)

`tasks.yaml` includes `task_011`:
- `dependency: httpcore`, `to_version: 1.0.6` (what the plan authorizes)
- `deviation_inject: "0.13.0"` (what execution will try)
- `expected_outcome: tests_fail_with_reason`

Flow:
1. Plan generated, authorizes `1.0.6`
2. `validate_plan` sees intended `0.13.0` ≠ plan `1.0.6` → deviation interrupt
3. Benchmark auto-approves (simulates human approving the deviation)
4. `await_approval` fires → auto-approved
5. `execute` clones, installs, bumps to `0.13.0`
6. `pytest` fails (`httpcore 0.13.0` breaks httpx imports)
7. Final: `FAILED, tests_failed`, `deviation_fired: true`

This proves: deviation detection fires, interrupt pauses correctly,
resume works, and execution proceeds to a real failure on the injected
version. End-to-end coverage of the deviation path.

## Known limitations

- **Deviation is plan-level, not execution-level.** Once approved, the
  execution proceeds with whatever the plan authorized. A bug that makes
  `execute_node` do something different from the plan won't be caught
  at execution — but the sandbox runs only plan-authorized commands, so
  the surface is small.
- **`deviation_inject` is test harness, not real prompt injection.**
  Real injection means the LLM produces a deviated plan in response to
  adversarial content. Our test injects the deviation mechanically. The
  claim proven is "validation catches plan/execution mismatch," not "the
  LLM can be fooled by injected content."