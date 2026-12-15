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

---

## ADR-008: Replace LangGraph with a custom durable state machine

**Context.** The project was built on LangGraph for orchestration — `StateGraph`, `interrupt()`, `Command(resume=...)`, `PostgresSaver`. It worked. The benchmark passed. The incidents were real.

But three things made the framework a liability for this portfolio:

1. **The interesting claims were framework-mediated.** "The agent stops when it should" is LangGraph's `interrupt()`. "It resumes after a crash" is LangGraph's checkpointer. The portfolio's thesis is "reliability controls" — but the controls were borrowed.
2. **The hardest bug (Incident 3) was *caused* by the framework's semantics.** LangGraph re-executes the interrupted node from the top on resume. That's what broke the sandbox lifecycle and forced deviation into `validate_plan`. Understanding that was the learning — but owning the semantics is a stronger claim than "I understood LangGraph's."
3. **"I used LangGraph" is junior signal for a senior-track engineering role.** "I built a durable state machine and used it in an agent" is a qualitatively different sentence. The second is what an infrastructure-engineering interviewer wants to hear.

**Decision.** Build `state_engine` — a standalone durable state machine with interrupt/resume — and port the agent off LangGraph.

**The engine (`src/state_engine/`, ~600 LOC):**
- `types.py` — `HandlerResult`, `RunResult`, `Checkpoint`, `RunSummary`, `EngineError`
- `executor.py` — `run()`, `recover()`, `resume()`, `run_in_memory()`, `_advance()`
- `checkpointer.py` — `Checkpointer` class over `psycopg_pool`, optimistic locking
- `migrations/001_engine_runs.sql` — one table, two indexes
- 26 unit tests across executor / persistence / interrupts

**Design choices:**
- **Re-execution on resume** (not skip-re-execution). A handler that interrupts must be idempotent up to the interrupt point. §3.3 of `docs/engine-spec.md`. The test `test_idempotency_violation_is_loud` asserts the *violation* — a naive handler does side effects twice — so any change to re-execution semantics breaks the test loudly.
- **Optimistic concurrency** (`UPDATE ... WHERE version = expected`) over pessimistic locking. Per-`run_id` serialization, cross-`run_id` independence, no locks held across handler execution.
- **Plain `INSERT` on run start**, `UPDATE ... WHERE version = expected` on every subsequent commit. Duplicate `run_id` → `duplicate_run_id` status. Concurrent resume → `concurrent_resume` status. Both loud, neither silent.
- **Reserved-key check** on commit — a handler that sets `__terminal__` or `__resume_value__` fails the run loudly.
- **Step budget** (`MAX_STEPS_PER_RUN = 100`) hard-caps the loop.

**Port (Phase 4).** Each LangGraph node became a `state_engine` handler. Three handlers (`validate_plan`, `await_approval`, `await_pr_approval`) required restructuring: LangGraph's `interrupt()` *returns* the resume value on re-dispatch; `state_engine`'s handlers *check* `state["__resume_value__"]` themselves. Seven handlers were mechanical ports.

**One incident (Incident 6):** after the port, `validate_plan.py` and `deviation.py` still imported `AgentState` from `state.py`, which the port had deleted. The CLI failed with `ImportError: cannot import name 'AgentState'`. Caught by the CLI end-to-end check before the benchmark ran. Fixed by changing the type hints from `AgentState` to `dict`.

**What we kept from LangGraph:**
- The state machine shape (10 states, same transitions)
- The interrupt-at-`await_approval` / `await_pr_approval` / `validate_plan` design
- The re-execution semantics (LangGraph's model, now ours)
- Every prior decision that wasn't about orchestration (deviation-as-validation, sandbox, idempotency, benchmark)

**What we dropped:**
- `langgraph`, `langgraph-checkpoint-postgres` — removed from `pyproject.toml`
- `langchain-openai` — removed in Phase 5 (see ADR-009)
- `src/guarded_dep_agent/checkpointer.py` — deleted; `state_engine.Checkpointer` replaces it
- `build_graph()`, `StateGraph`, `END`, `interrupt()` from `graph.py`

**Alternatives considered:**
- **Keep LangGraph and add more framework-mediated features.** Rejected: the more LangGraph-specific the work, the more the portfolio reads as "I know LangGraph" rather than "I know reliability."
- **Hand-roll only parts of the engine (e.g., checkpointer but keep `StateGraph`).** Rejected: half-framework is worse than either extreme — you get the debugging surface of both.
- **Full rewrite of the agent from scratch.** Rejected: the handlers, sandbox, deviation logic, and benchmark all survive the port. Only the orchestration layer changes.

**Consequences.**
- +600 LOC, +26 tests, +5 commits (Phases 1–5).
- The benchmark's `success_rate: 1.0`, `no_hang_rate: 1.0`, `deviations_fired: 1` are unchanged — the port is behaviorally identical to the LangGraph version.
- The engine is standalone and can be reused by a future project without pulling in any agent framework.
- Every claim in the resume bullet about "durable state machine," "interrupt/resume," and "idempotency" is now provable from first principles in this repo.

---

## ADR-009: Replace langchain-openai with raw httpx

**Context.** `src/guarded_dep_agent/llm.py` used `langchain_openai.ChatOpenAI` as an HTTP wrapper over DeepSeek's OpenAI-compatible chat-completions endpoint. `ChatOpenAI` is not an agent framework — it's a client. But it drags in the entire `langchain-core` dependency tree (`langchain-core`, `langsmith`, `tiktoken`, `tenacity`, `jsonpatch`, `jsonpointer`, `langchain-protocol`, `orjson`, `httpx2`, `httpcore2`, `websockets`, `xxhash`, `zstandard`, …).

**Decision.** Rewrite `llm.py` to call DeepSeek's `/chat/completions` directly with `httpx.Client`.

**Rationale.**
- **The dependency tree mattered more than the code did.** `ChatOpenAI` is ~30 lines of wrapping; the ~60 transitive packages it pulled in are not.
- **The claim "I called an LLM API" is stronger than "I called `ChatOpenAI`."** Understanding HTTP, JSON mode, `response_format`, `temperature`, token usage, retry-on-transient is what a mid-level engineer should know from first principles.
- **DeepSeek's API is stable and documented.** No need for a framework to abstract over one endpoint.
- **Retry semantics become explicit.** `ChatOpenAI`'s retry was opaque. The raw client has a named constant `TRANSIENT_HTTP_RETRIES = 2`, a documented list of retryable exceptions (`httpx.TimeoutException`, `httpx.ConnectError`, `httpx.ReadError`, `httpx.RemoteProtocolError`), and 5xx retry with exponential backoff. The 4xx path fails immediately — a config error is not transient.
- **Schema validation was never the framework's job.** `response_format={"type": "json_object"}` (JSON mode) is the API-level guarantee. Pydantic validation with `Plan.model_validate` is the schema-level guarantee. Neither is `langchain-openai`'s responsibility.

**What changed:**
- `llm.py` rewritten as raw httpx: `_call_deepseek()` returns `(content, prompt_tokens, completion_tokens)`.
- `pyproject.toml`: `openai` and `langchain-openai` removed. `httpx` remains (already present under `# http`).
- No other file changed. `graph.py` calls `generate_plan(...)` with the same signature.

**Alternatives considered:**
- **Keep `langchain-openai` for its retry logic.** Rejected: `tenacity` (the retry library it uses) is 20 lines of custom code if you want it. The framework's retry was opaque; a named constant + an exception tuple + backoff is more readable.
- **Use the official `openai` Python SDK.** Rejected: `openai` SDK is larger than raw httpx and adds an abstraction over the same endpoint. `httpx` is already a dependency.
- **Use `requests` instead of `httpx`.** Rejected: `httpx` is already the project's HTTP client (the sandbox uses `docker`, which uses `requests`, but the LLM path is independent). One HTTP client across the project is cleaner than two.

**Consequences.**
- Dependency tree reduces from ~60 packages to ~30. `pip install -e .` is faster, `pip freeze` is shorter, the Dockerfile image is smaller.
- `llm.py` is ~180 lines, ~60 of which are the retry + parse logic. Readable end-to-end.
- Benchmark is unchanged: `success_rate: 1.0`, `no_hang_rate: 1.0`.
- One more claim in the resume: "raw HTTP client for LLM calls; retry semantics are explicit, not framework-mediated."