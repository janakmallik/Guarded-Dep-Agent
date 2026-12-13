FROM python:3.11-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        git \
        curl \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml ./
COPY src/ ./src/

RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -e .

# Non-root for the approval/agent services. The sandbox uses a separate
# container, so this user doesn't need Docker socket access beyond the mount.
RUN useradd --create-home --shell /bin/bash app && chown -R app:app /app
USER app

CMD ["guarded-dep-agent", "--help"]