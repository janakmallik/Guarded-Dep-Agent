# Sandbox base image for Guarded-Dep-Agent.
#
# python:3.11-slim is minimal — no git. We add git + build essentials so
# the sandbox can clone a pinned repo and install its deps.
#
# Rebuild:  docker build -t guarded-dep-agent-sandbox:0.1.0 sandbox/
# Update config.py's SANDBOX_IMAGE if you bump the tag.

FROM python:3.11-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        git \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Pre-upgrade pip to avoid per-task "new pip available" noise in stderr
RUN pip install --no-cache-dir --upgrade pip

WORKDIR /workspace

CMD ["sleep", "infinity"]