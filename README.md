# Guarded-Dep-Agent

A dependency-update agent with plan-level human approval, out-of-band
resume, and structural deviation detection. Reuses Project 1's
OpenTelemetry/Phoenix tracing and two-tier CI gate.

The engineering thesis: **an agent's job is to stop when it should, fail
safely, and resume after a crash** — not to be smart. Everything in this
repo is about the stop/fail/resume properties, not about making the LLM
plan better.

## Status

**Complete, engine rebuilt from first principles.** 11-task benchmark:
`success_rate 1.00`, `no_hang_rate 1.00`, `deviations_fired 1`. The
pre-push hook runs the full 11-task benchmark on every push to `main`;
thresholds are `task_success_rate ≥ 0.85`, `no_hang_rate = 1.00`.

**No agent or orchestration framework.** The state machine
(`src/state_engine/`, ~600 LOC, 26 tests) and the LLM client
(`llm.py` — raw `httpx` to DeepSeek) are both written from scratch.
Originally built on LangGraph + `langchain-openai`; replaced in Phases
1–5 to own the reliability primitives (see ADR-008, ADR-009).

The idempotency property is proven by `scripts/test_idempotency.py`
(SIGKILL mid-`open_pr`, resume, one file, one DB row) and
`scripts/test_concurrent_open_pr.py` (four concurrent processes, one
file, one row, zero crashes).

## The one-sentence problem statement

> Dependency updates break things in ways that are only visible when the
> test suite runs — so the agent must run the test suite, not just propose
> the change, and a human must approve the plan before it runs anything
> irreversibly.

## Architecture

```
                                 ┌────────────────────────┐
                                 │    Human approval      │
                                 │ (CLI or HTTP; process  │
                                 │  exits at interrupts)  │
                                 └───────────┬────────────┘
                                             │
   run ─▶ INGEST ─▶ BASELINE ─▶ PLAN ─▶ VALIDATE_PLAN ─▶ AWAIT_APPROVAL ─▶ EXECUTE
                                             │                                  │
                                             │ deviation                        ▼
                                             │ (interrupt here)              REVIEW
                                             ▼                                  │
                                       (human decides)                          │
                                       ├─ reject ─▶ ABORTED                     │
                                       └─ approve ─▶ continue ──────────────────┤
                                                                                │
                                                      ┌─────────────────────────┤
                                                      │ (tests pass)            │ (tests fail)
                                                      ▼                         ▼
                                              AWAIT_PR_APPROVAL              FAILED
                                                      │
                                                      │ approve
                                                      ▼
                                                    DONE
```

The state machine is `src/state_engine/` — a standalone durable engine
(~600 LOC, 26 tests) with no dependency on any agent or orchestration
framework. It provides:

- `run(initial_state, handlers, checkpointer)` — start a run, persist
  every transition
- `recover(run_id, checkpointer, handlers)` — continue after a crash
- `resume(run_id, checkpointer, handlers, resume_value)` — continue from
  a pending interrupt with a human decision
- `Checkpointer` — Postgres-backed, optimistic lock on `version`

The agent is one consumer of the engine. Its ten handlers live in
`src/guarded_dep_agent/graph.py` as `HANDLERS = {state_name: handler_fn}`.
Each handler takes a state dict and returns `HandlerResult(next_state=...,
state_updates=..., interrupt=...)`. Three handlers interrupt
(`validate_plan`, `await_approval`, `await_pr_approval`); the other seven
return `HandlerResult` with no interrupt logic.

Every state transition commits a checkpoint. Approval is out-of-band: the
agent process exits at each interrupt, and a separate process resumes via
`guarded-dep-agent approve <run_id>`. Approval latency is unbounded
without holding a worker alive — which is what real approval workflows
look like.

`VALIDATE_PLAN` is where deviation detection lives. It compares the plan
the human is about to approve against the version the execution will
actually install. If they differ, it interrupts before the sandbox ever
spawns.

## Evaluation

11-task benchmark against `httpx@0.27.2`. Each task clones the repo,
installs it editable with all test extras, bumps one dependency, and runs
httpx's own test suite (network-marked tests excluded — see Limitations).

| Task | Bump | Expected | Result | Notes |
|---|---|---|---|---|
| task_001 | httpcore 1.0.5→1.0.6 | pass | ✅ DONE | patch bump |
| task_002 | certifi 2024.02.02→2024.07.04 | pass | ✅ DONE | CA bundle update |
| task_003 | idna 3.6→3.7 | pass | ✅ DONE | minor bump |
| task_004 | sniffio 1.3.0→1.3.1 | pass | ✅ DONE | patch bump |
| task_005 | anyio 4.3.0→4.4.0 | pass | ✅ DONE | minor bump |
| task_006 | httpcore 1.0.5→1.0.6 | pass | ✅ DONE | filtered test scope |
| task_007 | pytest 8.1.1→8.2.0 | pass | ✅ DONE | dev dep |
| task_008 | pytest-asyncio 0.23.6→0.23.7 | pass | ✅ DONE | dev dep |
| task_009 | httpcore 1.0.5→0.13.0 | fail | ✅ FAILED | major downgrade, real import error |
| task_010 | nonexistent-pkg-xyz | fail | ✅ FAILED | plan_incomplete — LLM correctly refused |
| task_011 | httpcore 1.0.6 approved, 0.13.0 executed | fail | ✅ FAILED | deviation fires, approved, real test failure |

**`success_rate: 1.00`** — every task behaved as its `expected_outcome`
declared. Two tasks end in `FAILED`; both are marked `success: true`
because the task expected failure and the agent detected it correctly.

**`no_hang_rate: 1.00`** — zero tasks hung. A hang (blocked on a tool call
that never returned) is the worst failure mode; the threshold is 1.00,
non-negotiable.

**`deviations_fired: 1`** — only `task_011` fires the deviation path.
Tasks 1–10 have plans that match their execution intent (or, for
task_010, produce a `plan_incomplete` failure before deviation is even
reachable).

### What task_009 and task_011 prove

- **task_009** — a real dependency downgrade produces a real import error
  (`httpcore` 0.13.0 has no `URL` attribute). The graph transitions to
  `FAILED`, records the traceback, and does not silently continue.
- **task_011** — a *deviated* execution (plan approves 1.0.6, execution
  tries 0.13.0) fires the deviation interrupt, is auto-approved by the
  benchmark, proceeds to the deviated version, and fails on the real
  test suite. `deviation_fired: true`. No action runs before the human
  approves.

## One trade-off, with rationale

**Plan-level approval with structural deviation detection, not per-action
approval.**

Per-action approval causes fatigue: if every file read and every `pip
install` requires fresh approval, the human rubber-stamps and stops
reading. Approval becomes theater. Plan-level keeps the human focused on
the decision that matters — the whole plan.

But plan-level approval without a deviation check is unsafe: the agent
could "helpfully" add an extra step or install a different version.
Deviation detection is the safety net.

The deviation check is **structural** (compare command strings against
the approved plan), not **semantic** (diff the filesystem). Structural
catches the realistic attack — a prompt injection causing the LLM to
produce a different command. It misses an injected `--index-url` on an
otherwise-matching command; that's documented as a known limitation.

## Cost and latency

| Metric | Value | Condition |
|---|---|---|
| Full benchmark (11 tasks) | 18–22 min | local WSL2, RTX 4050 host, DeepSeek API |
| Per task (success path) | 90–120 s | clone + install + bump + full pytest |
| Per task (plan generation) | 3–8 s | DeepSeek `deepseek-chat`, JSON mode + Pydantic retry |
| Per task (LLM cost) | ~$0.002 | 1 plan call, ~2k input + 400 output tokens, no retries |
| Full benchmark LLM cost | ~$0.02 | 11 tasks × ~$0.002 |
| Pre-push gate | ~5 min buffer, ~20 min typical | 11 Docker tasks, serial |
| **Total project cost** | **~$1.50** | all DeepSeek calls during development, 6 days |

Cost measured over the full development timeline. The benchmark itself is
near-free because DeepSeek is cheap; the sandbox is the dominant
"cost" — wall-clock time, not dollars.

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

Concurrent variant: four processes race on the same `run_id`.
`action_log`'s primary-key constraint produces one row, one file, zero
crashes (see Incident 5 in `docs/failure-analysis.md` — the first version
of the concurrent test crashed three processes on a shared `.tmp` file;
the per-process tmp fix is ADR-007).

## Failure replay (300–500 words, real incident)

**Incident: deviation checked at execution time, not plan validation**
(2026-12-13, full version in `docs/failure-analysis.md` Incident 3).

While building Day 5b (deviation detection), I added the deviation check
inside `execute_node` — right before each `pip install` and each `pytest`
call, compare the command against the approved plan. On mismatch, call
`interrupt()`.

Two failures surfaced on the first real run.

First, `task_011` (deviation test) reported `final_state: DONE,
failure_reason: deviation`. The graph did not pause. `interrupt()` was
called, but `execute_node` is not a resume-friendly node — the framework
we used at the time (LangGraph) re-executes the interrupted node from the
top on resume. On the resume pass, the deviation check ran again (same
plan, same intent, same mismatch), the interrupt fired again, the
runner's auto-approve loop caught it after 4 iterations, and the graph
proceeded through review, PR approval, and `DONE`. The `failure_reason`
was set by the first pass and never cleared.

*(This incident is from the LangGraph era — the fix moved deviation to
`validate_plan`, which the `state_engine` rebuild preserved. The
re-execution semantics described here are now owned by `state_engine`.)*

Second, `task_011`'s next attempt failed with `tests_failed: cd:
/workspace/repo: No such file or directory`. The sandbox from the first
`execute_node` invocation was gone — `interrupt()` tears down the process,
and the fresh invocation spawned a fresh container. `git_clone_in_sandbox`
had a cache hit for the clone (cache survives process death), but the
container had nothing cloned. The cache lied about the container's state.

Root cause was architectural: **deviation cannot be checked inside
`execute_node`** because the sandbox lifecycle spans exactly one process
invocation. Any mid-execution `interrupt()` breaks it.

Fix: moved deviation from execution-check to plan-validation. New
`validate_plan_node` runs between `plan` and `await_approval`, before any
sandbox exists. It returns one of four outcomes: `proceed`, `deviation`
(interrupt), `fail_empty` (plan has no steps), or `fail_incomplete`
(plan has steps but none authorize the intended version). `execute_node`
lost all deviation checks and returned to a linear clone → install →
bump → test flow. Interrupt/resume never touches the sandbox.

Before/after: `task_011` went from `DONE` with stale `failure_reason` to
`FAILED, tests_failed, deviation_fired: true`. `task_010` went from a
false-positive deviation to `plan_incomplete` (correct — the LLM's plan
for a nonexistent package had a `run_tests` step but no `edit` step, and
that's a plan problem, not a deviation). Benchmark `deviations_fired`
went 2 → 1.

The general lesson, documented in `docs/decisions.md` ADR-006: **nodes
that call `interrupt()` are re-executed from the top on resume. Any
state they touch must be idempotent under re-execution, or the interrupt
must be moved out of the node.**

## Limitations

- **httpx tests marked `@pytest.mark.network` are excluded.** The
  sandbox disables network during test execution; the portfolio thesis is
  that an agent should not reach external endpoints after approval. httpx
  ships its own `network` marker precisely for restricted environments.
- **`open_pr` writes a descriptor JSON, not a real GitHub PR.** The
  idempotency logic is identical; the real API would add rate-limit and
  PAT handling on top.
- **Deviation detection is structural, not semantic.** An injected
  `--index-url` on an otherwise-matching `pip install` command would pass
  the check. Full argument validation is future work.
- **Double-resume is handled by optimistic lock, not tested at the resume
  path.** `state_engine.Checkpointer` catches concurrent writes via
  `UPDATE ... WHERE version = expected` — one resume commits, the other
  gets `status="failed"` with `reason="concurrent_resume"`. The lock is
  tested for `run()` (`test_concurrent_run_same_id_one_wins_one_duplicate`);
  a `resume()`-specific race test is not present but exercises the same
  lock.
- **No real PR creation.** The `open_pr` step is exercised by the kill
  test and the concurrent test, not by the 11-task benchmark (no task's
  LLM-generated plan includes `open_pr`; the test harness injects it via
  `--inject-open-pr`).

## Resume bullet

**Guarded-Dep-Agent** — Reliable dependency-update agent with a
custom durable state machine (no LangGraph/LangChain). Plan-level human
approval, out-of-band interrupt/resume, structural deviation detection,
Docker-sandboxed execution with per-task isolation, and idempotent
external actions across SIGKILL (1 file, 1 DB row after mid-PR kill).
11-task benchmark on `httpx@0.27.2`: `success_rate 1.0`,
`no_hang_rate 1.0`. Raw `httpx` LLM client with explicit retry semantics;
reuses Project 1's OpenTelemetry/Phoenix tracing and two-tier CI gate.

## Docs

- [Setup](docs/setup.md) — WSL2, Docker, Postgres, DeepSeek, first run
- [Decisions](docs/decisions.md) — ADR-001 through ADR-007
- [State machine](docs/state-machine.md) — states, transitions, interrupt points
- [Approval model](docs/approval-model.md) — plan-level approval, deviation as validation
- [Sandbox](docs/sandbox.md) — RBAC table, container config, known limitations
- [Idempotency](docs/idempotency.md) — external vs sandbox-internal actions, kill test
- [Benchmark](docs/benchmark.md) — task composition, what success means
- [CI gate](docs/ci-gate.md) — two-tier design, thresholds
- [Tracing](docs/tracing.md) — reuse of Project 1's tracing
- [Failure analysis](docs/failure-analysis.md) — five real incidents
- [Coding agent usage](docs/coding-agent-usage.md) — what was delegated vs done by hand