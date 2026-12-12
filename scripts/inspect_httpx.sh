#!/usr/bin/env bash
# One-off: inspect httpx@0.27.2's dependency declarations.
# Run: bash scripts/inspect_httpx.sh

set -e

docker run --rm guarded-dep-agent-sandbox:0.1.0 bash -c '
  git clone --quiet --depth 1 --branch 0.27.2 https://github.com/encode/httpx.git /workspace/repo 2>/dev/null
  cd /workspace/repo
  echo "=== requirements.txt ==="
  cat requirements.txt
  echo ""
  echo "=== pyproject.toml (full, first 120 lines) ==="
  head -120 pyproject.toml
'