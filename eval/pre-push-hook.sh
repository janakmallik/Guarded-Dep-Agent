#!/usr/bin/env bash
# Git pre-push hook — runs the agent benchmark gate before pushing to main.
# Install: cp eval/pre-push-hook.sh .git/hooks/pre-push && chmod +x .git/hooks/pre-push
# Bypass:  git push --no-verify

set -eo pipefail

BRANCH=$(git rev-parse --abbrev-ref HEAD)

if [ "$BRANCH" != "main" ]; then
    echo "[pre-push] branch '$BRANCH' — skipping CI gate"
    exit 0
fi

echo "[pre-push] running CI gate on main (full benchmark)..."
echo "[pre-push] expected ~5 min (10 Docker sandbox tasks). Ctrl+C to abort."
echo "[pre-push] bypass with: git push --no-verify"
echo

# Use the project's venv Python, not system python3. Git hooks run outside
# the shell's venv context, so `python3` alone resolves to system Python
# and fails to import guarded_dep_agent.
VENV_PY="$(git rev-parse --show-toplevel)/.venv/bin/python3"
if [ ! -x "$VENV_PY" ]; then
    echo "[pre-push] missing $VENV_PY — venv not created? Refusing to run gate."
    exit 1
fi

if "$VENV_PY" eval/ci_gate.py --full; then
    echo "[pre-push] CI gate passed — push proceeds"
    exit 0
else
    echo
    echo "[pre-push] CI gate FAILED — push blocked"
    echo "[pre-push] to bypass (only if you're sure): git push --no-verify"
    exit 1
fi