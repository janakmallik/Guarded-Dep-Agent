# Workflows

No GitHub Actions workflows are active in this repo.

The CI gate for Guarded-Dep-Agent is the **local pre-push hook**
(`eval/pre-push-hook.sh`), installed to `.git/hooks/pre-push`. It runs
the full 11-task benchmark against a real Docker sandbox on every push to
`main`. Thresholds: `task_success_rate ≥ 0.85`, `no_hang_rate = 1.00`.

## Why pre-push, not GitHub Actions

The gate runs 11 real Docker tasks (clone httpx, install with all extras,
run pytest). Each task is 90–120s of wall-clock, mostly `pip install`
against PyPI. On GitHub Actions' free tier this would consume ~20 minutes
of compute per push — enough to hit the monthly limit in a single day of
iterating.

The pre-push hook runs on the developer's machine, where Docker and the
sandbox image are already present. It's faster (no cold container pulls),
free, and enforces the gate on the only action that matters: pushing to
`main`.

## What a GitHub Actions workflow WOULD run

If you want to add one for CI on PRs (not main), the CPU-only smoke gate
is: `python3 eval/ci_gate.py --smoke` (5 tasks, no reranker). It requires
Docker-in-Docker on the runner, which is available on `ubuntu-latest`.
The workflow isn't in this repo because the free tier cost/benefit
doesn't justify it for a portfolio project — but the gate command exists
and is tested.