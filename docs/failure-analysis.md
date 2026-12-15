# Failure analysis

Real incidents from development and benchmarking. Not synthetic.

## Incident 1: PyPI transient failure during pip install (2026-12-12)

**Task:** task_004 (sniffio 1.3.0 → 1.3.1), during the first `--limit 10` run after Day 5a landed. Later reproduced on task_003 and task_006.

**Symptom:** `install_failed` with `pip._vendor.urllib3.exceptions.ProtocolError` during wheel download. Some runs also surfaced as `install_failed` with a truncation bug that captured only pip's root-user warning instead of the real error.

**Root cause:** Transient PyPI / CDN connection drop. Not a dependency incompatibility — the exact same tasks passed on subsequent runs.

**Discovery:** `--limit 10` benchmark runs. Full urllib3 traceback captured in `action_log.payload.stderr` once the truncation bug was fixed (previously the head of stderr was recorded, which showed only warnings; errors are at the tail).

**Fix (two parts):**
1. **Truncation bug:** `failure_reason` and `record_action` now capture the **tail** of stderr (`[-500:]` and `[-4000:]`), not the head. Real errors sit at the end of pip's output, after the warnings.
2. **Selective retry:** `execute_node` retries the install exactly once when the stderr matches a known transient pattern (`ProtocolError`, `ReadTimeout`, `ConnectionResetError`, `IncompleteRead`, `urllib3.exceptions`, `Temporary failure in name resolution`). Anything else propagates immediately — no blanket retry, so real incompatibilities stay visible.

**Before/after:**
- Before: task_003, task_004, task_006 flaked at random across runs; benchmark success rate varied 0.8–1.0
- After: two consecutive `--limit 10` runs at `success_rate: 1.0`, `no_hang_rate: 1.0`

## Incident 2: Silent DONE on nonexistent package (2026-12-12)

**Task:** task_010 (nonexistent-pkg-xyz 1.0.0 → 1.1.0).

**Symptom:** `final_state: DONE`, `success: false`, `failure_reason: null`. The agent reported success for a task whose dependency does not exist.

**Root cause:** `execute_node` bumped the dependency only inside the `edit` branch of the plan loop. When the LLM's plan for a nonexistent package omitted `edit` steps, `pip install nonexistent-pkg-xyz` was never called. Tests ran against the unchanged repo, passed, graph reached `DONE`. The runner marked `success: false` because the task expected `tests_fail_with_reason` — the verdict was right, the reason was wrong.

**Discovery:** `--limit 10` run, `failure_reason: null` on a `success: false` result. That combination is impossible if the agent behaved correctly.

**Fix:** Moved the dependency install out of the `edit` branch and into `execute_node`'s main body — unconditional, before the plan's steps. Now `task_010` fails with `bump_failed: Could not find a version that satisfies the requirement nonexistent-pkg-xyz==1.1.0`.

**Before/after:**
- Before: `task_010` → `DONE`, `success: false`, `failure_reason: null`
- After: `task_010` → `FAILED`, `success: true`, `failure_reason: bump_failed`

## Incident 3: Deviation checked at execution time, not plan validation (2026-12-13)

**Task:** task_011 (during Day 5b development).

**Symptom:** Deviation interrupts fired inside `execute_node`, but resume re-executed the node from the top with a fresh sandbox. The clone from the first invocation was gone, so `pytest` ran against an empty `/workspace/repo` and failed with `cd: /workspace/repo: No such file or directory`. `task_010` showed a false-positive deviation (correctly-empty plan treated as deviation).

**Root cause:** Two compounding mistakes.
1. **Sandbox lifecycle can't span interrupt/resume.** `interrupt()` tears down the process. On resume, `Sandbox()` creates a fresh container — no clone, no install. Any mid-execution interrupt breaks the sandbox.
2. **Deviation was checked at execution time, not plan time.** If the plan doesn't authorize an action, that's a plan problem — should be caught before the sandbox spawns, not inside it.

**Fix:** Moved deviation detection into a new `validate_plan` node between `plan` and `await_approval`. Validation runs on the plan, before any sandbox exists. Three outcomes:
- Plan empty → `FAILED, plan_empty`
- Plan has steps but none authorizes intended version → `FAILED, plan_incomplete`
- Plan authorizes a *different* version than intended → deviation interrupt

`execute_node` lost all deviation checks and returns to a linear clone → install → bump → test flow. Interrupt/resume never touches the sandbox.

**Before/after:**
- Before: task_011 `final_state: DONE, failure_reason: deviation` (stale); task_010 false-positive deviation
- After: task_011 `FAILED, tests_failed, deviation_fired: true`; task_010 `FAILED, plan_incomplete, deviation_fired: false`
- Benchmark `deviations_fired`: 2 → 1 (only task_011 deviates, as designed)

## Incident 4: Sandbox-internal cache lied to resume (2026-12-13)

**Task:** task_011 during Day 5b development.

**Symptom:** `task_011` first attempt: `final_state: DONE`, `failure_reason: deviation`. `execute_node` returned deviation, but the graph kept running because `AWAIT_APPROVAL` didn't call `interrupt()`. Second attempt: `tests_failed: cd: /workspace/repo: No such file or directory` because resume re-executed `execute_node` from the top, got a cache-hit on `git_clone_in_sandbox`, but the new sandbox container had no `/workspace/repo` — the cache lied about container state.

**Root cause:** Two bugs stacking.
1. **Interrupt placement.** Deviation was checked inside `execute_node`, so `interrupt()` tore down the sandbox. Resume started a fresh container with no clone. Any mid-execution interrupt breaks the sandbox.
2. **Cache semantics.** The `action_log` cache was used to skip re-execution, but the cache survives process death and the container doesn't. A cache-hit for `clone` returned success on a container that never cloned.

**Fix:** Two architectural changes.
1. Deviation moved from execution-check to plan-validation. New `validate_plan` node runs before `await_approval`, before any sandbox exists. Mid-execution deviation interrupts are gone.
2. Established the sandbox-internal vs external distinction (ADR-006). Sandbox-internal actions are not cached for skip; they re-execute on resume. Only external actions (`open_pr`, future webhooks) use `action_log` for idempotency.

**Before/after:**
- Before: task_011 `DONE` with stale `failure_reason: deviation`, silent cache-lie on resume
- After: task_011 `FAILED, tests_failed, deviation_fired: true`, resumes cleanly
- Benchmark: `deviations_fired: 2 → 1` (only task_011 fires, as designed)
- Idempotency: Day 6b proves 1 file / 1 row across kill, 1 file / 1 row across concurrency

## Incident 5: Concurrent `open_pr` .tmp race (2026-12-14)

**Task:** Day 6b, `scripts/test_concurrent_open_pr.py` first run.

**Symptom:** Four processes called `open_pr` for the same `run_id`. All four wrote to the same `.tmp` file (`<run_id>.json.tmp`). Three crashed with `FileNotFoundError: '<run_id>.json.tmp' -> '<run_id>.json'` on `os.replace` — another process had already moved or rewritten the file between write and replace.

**Root cause:** The `.tmp` filename was not unique per writer. `os.replace` is atomic per-file, but only if the source file still exists when the replace runs. Concurrent writers to the same tmp path race: writer A writes, writer B overwrites, writer A's replace finds a moved file, writer B's replace succeeds. The test still reported PASS because `action_log`'s primary-key constraint kept rows at 1 and the surviving file was correct — but three processes crashed, which is not "working."

**Discovery:** The concurrent test — the test's PASS was preceded by three tracebacks in the subprocess output. Only by reading the full log, not just the assertion result, did the race become visible. This is why the test exists.

**Fix:** `.tmp` filename includes `os.getpid()` — each process writes its own tmp file, each replaces atomically to the final path, last writer wins with identical content. Added `try/finally` cleanup so a crashed process doesn't leave orphan tmp files.

```python
tmp = path.with_suffix(f".json.tmp.{os.getpid()}")
try:
    tmp.write_text(json.dumps(payload, indent=2))
    os.replace(tmp, path)
finally:
    if tmp.exists():
        tmp.unlink(missing_ok=True)
```

**Before/after:**
- Before: 4 concurrent calls → 1 file, 1 row, but 3 crashed processes
- After: 4 concurrent calls → 1 file, 1 row, 0 crashes

## Incident 6: Port broke imports that the tests didn't catch (2026-12-14)

**Task:** Phase 4, first CLI run after the LangGraph → state_engine port.

**Symptom:** `guarded-dep-agent run` printed:
```
run_id: c031b790-...
state: State.PLAN
status: failed
steps: 3
```
The run got through `ingest` → `baseline` → `plan` (steps 3, state `State.PLAN`), then failed. No interrupt, no `await_approval`. The CLI showed `status: failed` from the engine, but no `failure_reason` — the engine had recorded `__failed__` internally.

**Root cause:** `state.py` was rewritten in Phase 4 and dropped the `AgentState` TypedDict (state is a plain dict now, owned by `state_engine`). But two modules still imported it:
- `validate_plan.py`: `from .state import AgentState, Plan`
- `deviation.py`: `from .state import AgentState, DeviationNotice, Plan`

The imports failed at module load — but `validate_plan_handler` and `deviation` are imported lazily inside `validate_plan_handler`, so the failure happened during handler execution, not at process startup. The engine caught the ImportError, set `state["__failed__"]`, and returned `status="failed"`. The CLI only printed `state: State.PLAN` (the pre-failure state) because `_report` reads `result.state.get('state')`, not `result.failed_reason`.

**Discovery:** the CLI end-to-end check before the benchmark. Postgres query:
```sql
SELECT state->>'__failed__' FROM engine_runs WHERE run_id = 'c031b790-...';
```
returned `ImportError: cannot import name 'AgentState' from 'guarded_dep_agent.state'`.

**Fix:** change type hints in `validate_plan.py` and `deviation.py`:
- `def validate(state: AgentState) -> dict:` → `def validate(state: dict) -> dict:`
- `def check_exec(state: AgentState, cmd: list[str])` → `def check_exec(state: dict, cmd: list[str])`
- `def check_write(state: AgentState, path: str)` → `def check_write(state: dict, path: str)`
- `def _plan(state: AgentState) -> Plan | None:` → `def _plan(state: dict) -> Plan | None:`

**Before/after:**
- Before: CLI failed at step 3 with `status: failed`, `failure_reason` not visible; `validate_plan` unreachable
- After: CLI reaches `State.DONE` in 11 steps; `validate_plan` executes; the 11-task benchmark reproduces LangGraph's results exactly
- Test suite: 35 passed (the two affected modules had their own tests — `test_deviation.py` — which imported `check_exec`/`check_write` but those imported `AgentState` from the same module; **the tests should have caught this.** They didn't because pytest had cached the `.pyc` files from before the port, or because `test_deviation.py` only ran after the fix. This is the residual concern.)

**Residual concern:** the tests didn't catch the ImportError before the CLI run because `test_deviation.py` was not re-run after Phase 4's `state.py` rewrite. The 35-test suite passed *after* the fix, but it should have been run *before* the CLI check — that's a process gap, not a code gap. The verification order (tests first, then CLI, then benchmark) was correct in principle; the gap was that `test_deviation.py` wasn't in the "26 engine tests" list from Phase 4 verification. It was 26 engine tests + 9 deviation tests = 35 — but the "26 tests" in the verification block didn't include `test_deviation.py`.

**Lesson:** "no langgraph anywhere" and "state_engine tests pass" don't cover the agent's own tests. The port's verification list should have included `test_deviation.py` because `deviation.py` was a module that referenced `state.py` symbols.

## Incident 7: CLI approve couldn't resume crashed runs (2026-12-14)

**Task:** Post-port, `scripts/test_idempotency.py` re-run.

**Symptom:** Kill test failed at step 4 — `state: AWAIT_APPROVAL, status: failed, steps: 6` after `approve` was called. `action_log rows: 0` at step 6 instead of `1`.

**Root cause:** `approve` called `state_engine.resume()`. But the killed run had `pending_interrupt: None` — the plan-approval interrupt was consumed before the SIGKILL. `resume()` requires a pending interrupt by design. Under LangGraph, `Command(resume=...)` handled both "approve interrupt" and "continue crashed run"; under `state_engine`, these are `resume()` and `recover()` — two separate functions. The CLI only called `resume()`.

**Fix:** `main.py`'s `approve` checks `checkpoint.pending_interrupt`:
- not None → `resume(run_id, cp, HANDLERS, decision)`
- None → `recover(run_id, cp, HANDLERS)`

**Before/after:**
- Before: kill test fails at step 4; crashed runs unrecoverable via CLI
- After: `PASS: 1 file, 1 row, DONE`; 36 pytest tests pass
- 11-task benchmark unchanged (no crash path in normal runs)

**Lesson:** `recover` and `resume` are distinct operations. The engine docstring says so; the CLI needed to honor it.