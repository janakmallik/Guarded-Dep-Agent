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

---

## ADR-005: Plan-level approval with structural deviation detection

**Context.** After approving a plan, the agent executes autonomously.
Without a deviation check, execution can differ from the approved plan
(e.g., a prompt injection through a tool output causes the LLM to install
a different package, or a bug causes it to write to a different file).

**Decision.** Every tool call inside `execute_node` is checked against the
approved plan's `steps`. On mismatch, the graph pauses and re-interrupts
at `AWAIT_APPROVAL` with a `DeviationNotice`; the human sees what was
attempted vs what was approved.

The check is **structural** (inspect the command string), not **semantic**
(diff the filesystem). `pip install <dep>==<version>` matches if the version
matches an `edit` step's `to_version`. Test commands match if the plan has
any `run_tests` step. Writes match if the path matches an `edit` step.

**Rationale.**
- **Structural is enough for the realistic attack.** A prompt injection
  through tool output will cause the LLM to produce a *different command*,
  not a different filesystem effect from the same command. Catching the
  command is sufficient.
- **Semantic checking is expensive and fragile.** Filesystem diffing
  requires snapshotting, diffing, and defining "meaningful difference."
  High cost, marginal benefit over structural checking.
- **Interrupt + resume preserves the plan-level UX.** The human doesn't
  re-approve every step, only deviations. That's the correct granularity.

**Alternatives considered.** Per-action approval (rejected: fatigue),
post-hoc audit log (rejected: too late for irreversible actions),
semantic filesystem diffing (deferred: cost/benefit doesn't justify).

**Consequences.** Some evasion paths are not caught (e.g., an injected
instruction to `pip install <dep>==<version>` that matches the plan but
with an `--index-url` pointing at an attacker's mirror — the command
starts the same, so the check passes). This is documented as a known
limitation; full argument validation is future work.

---

## ADR-006: Idempotency applies to external actions, not sandbox-internal ones

**Context.** The portfolio spec asks for "kill the process mid-run, resume,
prove no double execution." Taken literally, this would mean making every
action idempotent — including `git clone` and `pip install` inside the
sandbox.

**Decision.** Only external actions are made idempotent. Sandbox-internal
actions are allowed to re-run on resume.

**Rationale.**
- The sandbox is a Docker container destroyed on `Sandbox.__exit__`. On
  resume, the container is fresh. There is nothing to be "double-executed"
  inside it — the previous container's state is gone.
- Trying to make sandbox-internal actions idempotent would require
  persisting the container across process death, which defeats the
  isolation model and creates its own state-corruption surface.
- External side effects (PR creation, webhook, database write outside the
  sandbox) are the real concern. Those are made idempotent via
  `action_log` with `run_id`-prefixed keys.

**Alternatives considered.**
- **Persist the container between kill and resume.** Rejected: contradicts
  the fresh-container-per-task design (see ADR-004), and the container's
  lifetime is exactly one process invocation.
- **Cache-hit skip everything, including sandbox internals.** Rejected:
  the cache can lie (a "cached" clone result on a fresh container points
  to a directory that doesn't exist). This was tested during Day 5b and
  caused a silent test failure (`cd: /workspace/repo: No such file or directory`).
  Sandbox internals must be re-run on resume — the cache is only an audit
  trail, not a skip mechanism for them.

**Consequences.**
- `execute_node` may re-run `git clone`, `pip install`, `pytest` on resume.
  Each is cheap (per-task cost: ~90s) and correct (the fresh container
  needs it).
- The idempotency guarantee is narrower but honest: "no external side
  effect happens twice per `run_id`." That's the claim the portfolio spec
  is really asking for.
- The kill test (Day 6b) kills during `open_pr`, not during `pip install` —
  because that's where idempotency actually matters.

---

## ADR-007: Per-process tmp files for atomic writes

**Context.** `open_pr` writes a descriptor file atomically via
`os.replace(tmp, final)`. Initial implementation used `<run_id>.json.tmp`
as the tmp path — a single shared path.

**Decision.** Tmp filename includes `os.getpid()`:
`<run_id>.json.tmp.<pid>`.

**Rationale.**
- `os.replace` is atomic only if the source file exists at replace time.
- Concurrent writers to the same tmp path race: writer A writes tmp,
  writer B overwrites tmp, A's replace fails (source moved), B's replace
  succeeds. Three of four concurrent processes crashed in the test.
- Per-process tmp files make each writer's replace independent. Last
  writer wins with identical content. No crash, same outcome.
- `try/finally` cleans up orphan tmp files if a process dies mid-write.

**Alternatives considered.** File locking (heavier, filesystem-dependent),
serialized writes via a queue (overkill for one file per run), no atomic
write at all (leaves half-written files on kill — rejected, defeats the
whole idempotency claim).

**Consequences.** Small disk overhead (one tmp file per concurrent writer,
cleaned up in finally). Zero behavior change for the single-writer case.