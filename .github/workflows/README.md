# Workflows

## guarded-dep-agent-eval.yml

Smoke gate: runs 5 benchmark tasks on every PR + push to main. CPU-only,
no Docker, no GPU. Catches "the graph is broken" and "the plan schema is
corrupted."

Does NOT gate on:
- Full 10-task success rate (needs Docker)
- Idempotency (needs kill/resume test)
- Prompt injection (needs attack fixtures)

Those are enforced by the local pre-push hook (`eval/pre-push-hook.sh`),
which is the strict gate for main-branch pushes.

## Why two tiers

Same reasoning as Project 1: GitHub Actions is fast + free but can't run
Docker-heavy or GPU benchmarks; local pre-push is slower but has the full
environment. Split is by what each tier can afford to run, not by
importance.