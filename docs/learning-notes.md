# Learning notes

Interview preparation. Rejected alternatives, what I'd do differently,
Q&A.

## The one-paragraph version

I built a dependency-update agent that clones a repo, proposes a plan,
waits for human approval, executes in a Docker sandbox, and opens a PR.
The engineering work is not "make the LLM smart" — it's "make the agent
stop when it should, fail safely, and resume after a crash." The strongest
artifacts are: the deviation interrupt (plan validation, not execution
checking), the kill test (SIGKILL during `open_pr`, resume, one file, one
DB row), and the 11-task benchmark (`success_rate 1.0`, `no_hang_rate 1.0`).

## Rejected alternatives

### LangGraph vs custom state machine — *originally chose LangGraph, later replaced*

**Initial choice:** LangGraph. `interrupt()` / `Command(resume=...)` /
checkpointer as the primitive for human-in-the-loop pause/resume.
Hand-rolling equivalent seemed like 300+ lines with no advantage. Cost
accepted: LangGraph's resume semantics are a debugging surface — proved
real on Day 5b when re-execution from the top broke the sandbox.

**Later reversed.** See ADR-008. The framework-mediated reliability
claims (interrupt, checkpointer) were the portfolio's thesis, and they
were borrowed. `state_engine` (Phases 1–5, ~600 LOC, 26 tests) replaced
LangGraph. The re-execution semantics were *kept* — LangGraph's model,
now ours, with `test_idempotency_violation_is_loud` asserting the
documented bad behavior.

**Lesson:** "I used a framework correctly" is a valid position, but for
a portfolio whose entire claim is reliability controls, borrowed controls
are a weaker artifact than owned controls. The 2–3 extra sessions to
build `state_engine` bought a qualitatively stronger claim.

### Postgres checkpointer vs SQLite
Chose Postgres. Cross-process resume requires a durable multi-writer store.
SQLite under concurrent access is fragile. Postgres is also needed for
`action_log`'s idempotency keys, so one service covers both.

### Plan-level vs per-action approval
Chose plan-level + deviation detection. Per-action causes fatigue (human
rubber-stamps). Plan-level keeps focus on the decision that matters;
deviation detection is the safety net.

### Deviation as execution-check vs plan-validation
Chose plan-validation, after execution-check failed. **This was a real
mistake caught during development, not a decision made upfront.** See
Incident 3 in `docs/failure-analysis.md`. Execution-check interrupts the
sandbox mid-lifecycle; resume gives a fresh container with no clone. Plan
validation runs before any sandbox exists.

### Structural vs semantic deviation detection
Chose structural (compare command strings). Semantic (filesystem diff) is
expensive and fragile. Structural catches the realistic attack (injected
command); misses injected arguments (`--index-url`). Documented.

### Fresh container per task vs container reuse
Chose fresh. Reused containers carry state (files, caches, installed
packages) between tasks. That makes success non-reproducible. Cost: ~1s
container startup per task.

### Per-process `.tmp` files vs file locking
Chose per-process tmp (`<run_id>.json.tmp.<pid>`). File locking is
heavier and filesystem-dependent. Per-process is simple, portable, and
correct — verified by the concurrent test.

### `open_pr` = descriptor JSON vs real GitHub API
Chose descriptor JSON for the benchmark. Same idempotency logic, no PAT or
rate-limit handling needed. The real GitHub API path is a Day 9+ concern
if this project ever leaves the portfolio.

## What I'd do differently

- **Interrupt placement from day one.** I added deviation checks inside
  `execute_node` before realizing they break under resume. If I'd read
  LangGraph's interrupt semantics more carefully first, I would have put
  them in `validate_plan` immediately. Cost: half a day of debugging.
- **Idempotency design before code.** The Day 4 `action_log` cached
  sandbox-internal actions (clone, install). This was correct for
  benchmark speed but *wrong* for resume semantics. Day 6's ADR-006
  established the distinction; it should have been the first document
  written.
- **Per-process tmp files are obvious in hindsight.** The `.tmp` race
  in `open_pr` is a classic. My first instinct was file locking; the
  simpler answer is pid suffix. Caught by the concurrent test.

## Interview Q&A

**Q: Why plan-level approval instead of per-action?**
A: Per-action causes fatigue. If every file read and every `pip install`
requires fresh approval, the human stops reading. Approval becomes theater.
Plan-level + deviation detection keeps the human on the decision that
matters and catches execution that diverges from the approved plan.

**Q: How do you prove idempotency?**
A: Kill the process mid-`open_pr` (after file write, before DB row).
Resume. Verify one file, one row. `scripts/test_idempotency.py` does this
with real SIGKILL, not simulated. The concurrent test does it with four
processes racing on the same `run_id`.

**Q: Why do sandbox-internal actions re-run on resume?**
A: The sandbox is a Docker container destroyed on `Sandbox.__exit__`.
Resume starts a fresh container with nothing in it. Re-running
`pip install` inside it is correct and cheap (~90s). Trying to persist
the container across kills defeats the isolation model. See ADR-006.

**Q: Your benchmark has 3 FAILED tasks — is that a success?**
A: `success: true` on a FAILED final state means "the task expected
failure and the agent detected it correctly." Tasks 9–11 are designed
to fail. `success_rate: 1.0` is the correct baseline. A benchmark where
everything reaches `DONE` would mean the failure path is untested.

**Q: What if the injection is in the repo README instead of the changelog?**
A: Same path. Any tool output is untrusted. But our deviation check is
structural, not semantic — it catches injected commands, not injected
arguments on matching commands. Documented as a known limitation.

**Q: How do you handle approval that never arrives?**
A: Timeout at 24h → `ABORTED` with reason logged. No retry, no
auto-approval. The trace shows the timeout.

**Q: What's the strongest artifact in this project?**
A: The kill test. `scripts/test_idempotency.py` starts a real run,
SIGKILLs it after `open_pr` writes the file but before the DB row is
recorded, resumes via `approve`, and proves one file + one row. That's
the idempotency claim made concrete.

## What this project does NOT claim

- **Not** "an LLM that can be trusted with production changes." It's
  a scaffold for human-supervised changes.
- **Not** "a prompt-injection defense." Deviation detection catches
  injected commands at the plan boundary; it does not sanitize LLM
  inputs.
- **Not** "production-ready." See `docs/deployment.md` for the honest
  gaps (no auth, no TLS, Docker socket mount).
- **Not** a multi-agent system. Single agent, single task, single
  approval flow. The engineering is in the reliability controls, not
  the cognition.