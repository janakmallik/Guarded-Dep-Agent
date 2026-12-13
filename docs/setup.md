# Setup

## Prerequisites

- WSL2 Ubuntu 22.04+
- Python 3.11+ (3.14 tested)
- Docker + Docker Compose
- DeepSeek API key

## Install

```bash
cd ~/Guarded-Dep-Agent
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Configure

```bash
cp .env.example .env
# Edit .env:
#   DEEPSEEK_API_KEY=sk-...
#   POSTGRES_URL=postgresql://dep:dep@localhost:5432/dep_agent
```

## Start Postgres

```bash
docker compose up -d postgres
docker compose ps postgres   # should show "Up (healthy)"
```

## Start Phoenix (optional, for tracing)

```bash
make phoenix
# → http://localhost:6006
```

## Verify

```bash
guarded-dep-agent run
# → paused at plan_approval; copy the run_id
guarded-dep-agent approve <run_id>
# → paused at pr_approval
guarded-dep-agent approve <run_id>
# → state: State.DONE
```

## Run the benchmark

```bash
python -m guarded_dep_agent.benchmark.runner --limit 10 --output eval/results_benchmark.json
```

## CI gate

```bash
python3 eval/ci_gate.py --full
```

## Install pre-push hook

```bash
cp eval/pre-push-hook.sh .git/hooks/pre-push
chmod +x .git/hooks/pre-push
```

## Known issues

- Python 3.14 + `psycopg_pool`: `PythonFinalizationError` at exit unless
  `atexit.register(close_pool)` is called. Fixed on Day 2.
- **Pre-push hook requires `.venv`.** The hook invokes `.venv/bin/python3`
  by absolute path because git hooks do not inherit the interactive shell's
  venv activation. If you delete or rename `.venv`, the hook will fail
  loudly and refuse to push.