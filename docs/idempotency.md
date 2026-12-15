# Idempotency

## The claim

A run can be killed mid-execution, restarted, and resumed. No external
side effect will happen twice. Sandbox-internal actions may re-run — that's
correct and cheap, because the sandbox is ephemeral.

## Two categories of action

### Sandbox-internal (not idempotency-critical)

`git clone`, `pip install`, `pytest` run inside a Docker container that is
destroyed on `Sandbox.__exit__`. If the process dies mid-execution and
resumes, the container is gone. Re-running clone/install/test on the fresh
container is exactly what should happen.

**These are not made idempotent.** The action_log caches their results for
benchmark speed, not for correctness. If a cache-hit lies about container
state, the container is still the source of truth — and the container is
always fresh on resume.

### External (idempotency-critical)

Actions with side effects outside the sandbox:

| Action | Side effect | Idempotency key |
|---|---|---|
| `open_pr` | writes `eval/prs/<run_id>.json` | `<run_id>:pr_create` |
| (future) GitHub API call | real PR on GitHub | `<run_id>:pr_create` |
| (future) webhook | POST to external URL | `<run_id>:webhook:<name>` |

These must produce exactly one effect per `run_id`, regardless of how many
times the run is resumed.

## The mechanism

Every external action:

1. Computes an idempotency key: `<run_id>:<action>:<discriminator>`.
2. Checks `action_log` for that key. If present, returns the stored result
   without re-executing.
3. If absent, performs the action.
4. Records the action in `action_log` with the key as primary key.

The `action_log` table has `PRIMARY KEY (idempotency_key)` and
`ON CONFLICT DO NOTHING` on insert, so even a concurrent double-call
produces one row.

## Why this works across process kill

- **The run_id is stable.** It's written to Postgres on the first checkpoint
  and read back on resume. All idempotency keys include it.
- **The action_log is in Postgres,** not in memory. Survives process death.
- **The file write is atomic.** `os.replace` from a `.tmp` file means a
  killed write leaves either the complete file or nothing — never a
  half-written JSON.

## What IS proven (Day 6b)

- **Kill during `open_pr` after the file write, before `record_action`.**
  File exists, DB row does not. Resume re-executes `open_pr`, overwrites
  the file with identical content, inserts the row. Final: 1 file, 1 row.
  Transcript: `scripts/test_idempotency.py`. First attempt at this test
  failed because the CLI's default `test_command` didn't include
  `-m "not network"` — execute failed on a network test before reaching
  `open_pr`. Fixed in `main.py`.
- **Concurrent `open_pr` from multiple processes on the same `run_id`.**
  Four processes start simultaneously, each writes its own
  `<run_id>.json.tmp.<pid>`. Each replaces atomically to the final path.
  `action_log`'s primary-key constraint produces 1 row. Final: 1 file,
  1 row, 0 crashes. Transcript: `scripts/test_concurrent_open_pr.py`.
  First attempt crashed three of four processes (shared `.tmp` race) —
  see Incident 5.

## What is NOT proven

- **Real GitHub PR creation.** The benchmark writes a descriptor file, not
  a real PR. The idempotency logic is identical, but the real GitHub API
  would need rate-limit handling and PAT management on top.
- **Crash during `record_action` itself** (specifically, Postgres rollback
  after SIGKILL). `state_engine.Checkpointer`'s optimistic lock (`UPDATE
  ... WHERE version = expected`) + psycopg's transaction semantics
  guarantee either-commit-or-rollback, but no test exercises a
  mid-transaction SIGKILL. Trust the DB; don't trust the process.
- **Double-resume** (two `approve` commands racing on the same `run_id`).
  `state_engine`'s optimistic lock catches this — one resume commits,
  the other gets `status="failed"` with reason `"concurrent_resume"`.
  The mechanism is the same one tested in
  `tests/test_engine_persistence.py::test_concurrent_run_same_id_one_wins_one_duplicate`
  (for the `run()` path); a `resume()`-specific race test is not present
  but would exercise the same lock.