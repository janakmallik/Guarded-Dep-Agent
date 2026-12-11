# Architectural decisions

ADR log. Append-only. Each new decision gets a new entry — never edit an
old one; if a decision is superseded, add a new ADR that references the old.

---

## ADR-001: LangGraph over a custom state machine

**Context.** Agent has a fixed state machine with two human-in-the-loop
interrupts and requires cross-process resume.

**Decision.** Use LangGraph + its Postgres checkpointer.

**Rationale.**
- `interrupt()` / `Command(resume=...)` / `checkpointer` is the correct
  primitive for human-in-the-loop pause/resume.
- Hand-rolling equivalent requires implementing checkpoint serialization,
  resume semantics, and interrupt propagation — 300+ lines, no
  demonstrated advantage.
- The framework's resume semantics are a debugging surface (proved real on
  Day 2: `psycopg_pool` `PythonFinalizationError` at process exit — fixed
  via explicit `atexit` close). That's a cost we accept.

**Alternatives considered.** Custom state machine (rejected: reinvention),
Prefect/Dagster (rejected: heavier, batch-oriented, wrong fit for per-run
approval), Temporal (rejected: correct but disproportionately heavy for a
single-agent project).

**Consequences.** Framework-specific behavior becomes part of the
maintenance surface. Accepted.

---

## ADR-002: Plan-level approval with deviation detection, not per-action

**Context.** Human-in-the-loop approval can be at the plan level (approve
the whole plan, execute without per-step interruption) or per-action
(every tool call requires fresh approval).

**Decision.** Plan-level approval + deviation detection. After approval,
execution proceeds; if a proposed action deviates from the approved plan,
the state machine pauses and returns to AWAIT_APPROVAL with a deviation
notice.

**Rationale.**
- Per-action approval causes fatigue: humans rubber-stamp, which is worse
  than no approval. Approval becomes theater.
- Plan-level risks (e.g., "the plan quietly modifies test expectations")
  are invisible step-by-step. Plan-level review keeps the human focused on
  the decision that matters.
- Deviation detection is the safety net that makes plan-level approval
  safe.

**Alternatives considered.** Per-action approval (rejected: fatigue),
post-hoc audit (rejected: too late for irreversible actions).

**Consequences.** Requires structured plan schema + deviation comparison
logic. Accepted.

---

## ADR-003: Postgres checkpointer, not SQLite

**Context.** Cross-process resume required: approval is out-of-band, so
the checkpoint must survive process exit.

**Decision.** LangGraph Postgres checkpointer.

**Rationale.**
- SQLite under concurrent access is fragile (file locks, WAL complexity).
- The approval outlives the process; a durable, multi-writer store is the
  correct default.
- Postgres is already required for the `action_log` idempotency table
  (Day 6), so one service covers both.

**Alternatives considered.** SQLite (rejected: concurrency), Redis
(rejected: durability), filesystem (rejected: no atomicity guarantees).

**Consequences.** Requires a Postgres service in Compose. Accepted —
also needed for `action_log`.

---

## ADR-004: Fresh Docker container per task, network gated

**Context.** `execute_node` must run real commands (pip install, tests)
without giving the agent host access or an always-on network.

**Decision.** One fresh `python:3.11-slim` container per task. Network is
disabled by default and enabled only during `pip install`. No host mount.
Memory capped at 1 GB, CPU at 50% of one core. Container removed with
`force=True` on exit.

**Rationale.**
- **Fresh container per task:** reused containers carry state (files,
  cache, packages) between tasks. That makes success non-reproducible and
  contaminates the next task's result. Fresh is the only honest isolation.
  Cost is ~1s startup — accepted.
- **Network gated, per-call:** `pip install` needs PyPI; `pytest` doesn't.
  Making network a parameter of `exec()` rather than a container-level
  property means the two phases are visibly different in code and in
  traces. That's least privilege enforced, not stated.
- **No host mount:** a mounted workspace means the agent can corrupt the
  developer's repo. Container-local only. If the task needs the repo, it
  comes in via `write_in_sandbox` (explicit, logged) or via `git clone`
  inside the container (Day 5).

**Alternatives considered.** Long-lived shared container (rejected: state
contamination), `--network=host` (rejected: violates isolation), no
container at all / subprocess (rejected: no isolation), gVisor (rejected:
right idea, wrong scope for this project).

**Consequences.** Every task pays ~1s container startup. `docker pull` must
be a documented setup step. Accepted.