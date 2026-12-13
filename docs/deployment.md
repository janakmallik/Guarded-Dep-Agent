# Deployment

## Local topology (docker compose)

Three services:

| Service | Purpose | Ports |
|---|---|---|
| `postgres` | Checkpointer + action_log | 5432 |
| `approval` | FastAPI HTTP endpoint for out-of-band approval | 8000 |
| `agent` | The CLI as a container (runs one task per invocation) | — |

The agent is **not** a long-running daemon. Each `docker compose run --rm
agent run --dependency X ...` starts a process, drives the state machine
until it hits an `interrupt()`, and exits. The approval service is a
separate process that resumes the graph via Postgres checkpoint.

This is the out-of-band property in production form: **the agent process
and the approval process are different processes, potentially on different
hosts, communicating through Postgres.** Approval latency is unbounded
without holding a worker alive.

## Why no Phoenix in Compose

Phoenix is started separately (`make phoenix` or the `docker run` from
`docs/tracing.md`). Reasons:

- It's an observability tool, not a dependency for running the agent.
- Projects 1 and 2 can share one Phoenix instance.
- A fresh clone can start the agent without Phoenix; tracing is opt-in
  via `TRACING_ENABLED=1`.

## Why the `agent` service mounts the Docker socket

The sandbox in `execute_node` calls `docker.from_env()`. Inside the agent
container, that means the container talks to the host Docker daemon via
`/var/run/docker.sock`. Sibling containers, not child containers.

This is a known trade-off: mounting the Docker socket gives the agent
process full Docker API access, which is effectively root-equivalent on
the host. For a demonstration that's acceptable; for production, run the
sandbox in a separate host or use a dedicated Docker-in-Docker sidecar
with tightened capabilities.

## Production gaps

- **No auth on the approval endpoint.** The FastAPI service accepts
  approve/reject from anyone who can reach it. Production needs API key
  or OIDC.
- **No TLS.** Compose runs plain HTTP on localhost. Production terminates
  TLS at a reverse proxy.
- **No rate limiting.** Approval endpoint accepts unlimited requests.
- **Docker socket mount is broad.** See above.
- **No PID 1 handling.** The FastAPI service under uvicorn handles
  signals correctly; the CLI agent exits cleanly, so this only matters if
  the agent becomes a long-running service.

## What works today

```bash
docker compose up -d postgres approval

# Start a run (from the host, using the local venv)
guarded-dep-agent run --dependency httpcore --to-version 1.0.6
# → prints run_id, pauses at plan_approval

# Approve via HTTP (out-of-band)
curl -X POST http://localhost:8000/approve/<run_id>
# → resumes, pauses at pr_approval

curl -X POST http://localhost:8000/approve/<run_id>
# → state: DONE
```

The two approvals happen via HTTP, not CLI. Same `action_log`, same
checkpoint, same state machine — different transport. This is the claim
the project makes: **out-of-band means out-of-process, and the transport
doesn't matter as long as the checkpoint is durable.**