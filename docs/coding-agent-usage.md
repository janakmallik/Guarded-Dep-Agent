# Coding agent usage

Per the portfolio spec: what was delegated, what was done by hand, what
mistakes the agent made, what guardrails were set.

## Used

Claude Code (Anthropic) — used as a pair-programmer and code generator.
Not used as an autonomous agent that pushed commits unsupervised.

## Delegated to the coding agent

- Boilerplate: Pydantic models, Typer CLI signatures, Docker client
  wrappers, FastAPI route skeletons.
- Test scaffolding: the initial `tests/test_deviation.py` skeleton
  (test cases and assertions were reviewed and adjusted by hand).
- Documentation drafting: first pass of `docs/setup.md`,
  `docs/sandbox.md`, `docs/benchmark.md`. Every section was reviewed
  for accuracy against the actual code and the actual benchmark numbers.
- The kill-hook pattern in `pr_create.py` (`_kill_if_phase`) — drafted
  by the agent, verified by running `KILL_AT_PHASE=after_write` and
  confirming SIGKILL.

## Done by hand (not delegated)

- **State machine design** — the choice of states, the placement of
  `interrupt()` calls, and the deviation-as-validation refactor that
  moved deviation out of `execute_node` into `validate_plan_node`.
  This was a design decision made in conversation, not delegated.
- **Idempotency architecture** — the distinction between
  sandbox-internal and external actions (ADR-006), the decision to use
  `action_log` as an audit trail for external actions but not as a
  skip-cache for sandbox internals.
- **The per-process tmp fix** (ADR-007) — the concurrent test failure
  was diagnosed by reading the traceback, not by asking the agent to
  fix it. The agent's first implementation used a shared `.tmp`
  filename; the fix was hand-written.
- **Every incident in `docs/failure-analysis.md`** — the incidents are
  real failures from development, and the root-cause analysis is
  hand-written based on reading the actual traces and tracebacks.
- **Threshold values in `eval/ci_thresholds.yaml`** — set by hand based
  on the actual observed success rates, not generated.

## Agent mistakes (caught before they landed)

- **Shared `.tmp` filename in `open_pr`** — the first version used
  `<run_id>.json.tmp` as the tmp path. Concurrent calls raced, three of
  four processes crashed. Caught by the concurrent test; fixed by hand
  with per-process pid suffix.
- **Deviation check inside `execute_node`** — the agent's first attempt
  put the deviation check inside `execute_node`. It looked correct in
  isolation but broke under resume (the interrupt tore down the sandbox
  and the cache lied on re-entry). Caught by the `task_011` kill test.
- **Kill hook in the wrong module** — the agent's first version of the
  kill hook was added to `pr_create.py`, which was correct, but the
  first attempt at plumbing `inject_open_pr` through put the flag in
  `runner.py` instead of `main.py`. Caught by `grep -n "inject_open_pr"`
  across files.

## Guardrails

- **Every change touching `action_log`, `open_pr`, or the checkpointer
  was reviewed line-by-line** before commit. These are the modules where
  a subtle bug becomes a silent data-loss or double-execution bug.
- **The pre-push hook (CI gate)** runs the full 11-task benchmark on
  every push to `main`. This is the last-line defense against agent
  regressions.
- **Test-first for the deviation module** — the unit tests in
  `tests/test_deviation.py` were written before the Pydantic
  `DeviationNotice` refactor that fixed the first `ValidationError`.
- **Every commit message describes what changed and why** — not just
  "fix bug." The message is the compressed incident replay.