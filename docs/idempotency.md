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

## What is NOT proven

- **Real GitHub PR creation.** The benchmark writes a descriptor file, not
  a real PR. The idempotency logic is identical, but the real GitHub API
  would need rate-limit handling and PAT management on top.
- **Crash during `record_action` itself.** If the process is killed after
  the file write but before `record_action`, resume would find no key and
  re-execute. The file would be overwritten with identical content — net
  effect is one PR with correct content, so functionally idempotent, but
  the audit trail would show one row (from the successful insert on resume).
  A stricter design would use a two-phase commit (write key first, then
  effect), at the cost of an "intent to act" row that may not correspond
  to a completed effect. Not implemented.