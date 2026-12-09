#!/usr/bin/env bash
# Git pre-push hook — runs the local CI gate before pushing to main.
#
# Install:
#   cp eval/pre-push-hook.sh .git/hooks/pre-push
#   chmod +x .git/hooks/pre-push
#
# Bypass for emergencies:
#   git push --no-verify

set -eo pipefail

BRANCH=$(git rev-parse --abbrev-ref HEAD)

# Only gate pushes to main. Feature branches iterate freely.
if [ "$BRANCH" != "main" ]; then
    echo "[pre-push] branch '$BRANCH' — skipping CI gate"
    exit 0
fi

echo "[pre-push] running CI gate on main (retrieval-only)..."
echo "[pre-push] expected ~90s, ~\$0. Ctrl+C to abort."
echo "[pre-push] bypass with: git push --no-verify"
echo

if python3 eval/ci_gate.py --retrieval-only; then
    echo "[pre-push] CI gate passed — push proceeds"
    exit 0
else
    echo
    echo "[pre-push] CI gate FAILED — push blocked"
    echo "[pre-push] to bypass (only if you're sure): git push --no-verify"
    exit 1
fi