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