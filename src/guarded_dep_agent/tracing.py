"""OpenTelemetry tracing via Arize Phoenix.

Enabled by TRACING_ENABLED=1 (env var or .env). Default OFF, so the CI gate
and routine evals never need a Phoenix container running.

Usage:
    from tracing import init_tracing, span
    init_tracing()
    with span("retrieve", query=q, k_final=5) as s:
        ...
        if s: s.set_attribute("chunks.retrieved", len(results))
"""

import os
from contextlib import contextmanager

_tracer = None


def _load_env_endpoint() -> None:
    """If TRACING_ENABLED=1, ensure PHOENIX_COLLECTOR_ENDPOINT is set."""
    if os.environ.get("PHOENIX_COLLECTOR_ENDPOINT"):
        return
    from pathlib import Path

    env_path = Path(__file__).resolve().parents[1] / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text().splitlines():
        if line.startswith("PHOENIX_COLLECTOR_ENDPOINT="):
            val = line.split("=", 1)[1].strip().strip('"').strip("'")
            if val:
                os.environ["PHOENIX_COLLECTOR_ENDPOINT"] = val
            return


def init_tracing():
    """Call once at process start. No-op if TRACING_ENABLED != '1'."""
    global _tracer
    if _tracer is not None:
        return _tracer
    if os.environ.get("TRACING_ENABLED", "0") != "1":
        return None
    _load_env_endpoint()
    from opentelemetry import trace
    from phoenix.otel import register

    register(project_name="guarded-dep-agent", set_global_tracer_provider=True)
    _tracer = trace.get_tracer("guarded-dep-agent")
    print(
        f"[tracing] enabled → {os.environ.get('PHOENIX_COLLECTOR_ENDPOINT', 'default')}"
    )
    return _tracer


@contextmanager
def span(name: str, **attrs):
    """No-op when tracing is off. Otherwise starts a span with attributes."""
    if _tracer is None:
        yield None
        return
    with _tracer.start_as_current_span(name) as s:
        for k, v in attrs.items():
            if v is None:
                continue
            if isinstance(v, (str, int, float, bool)):
                s.set_attribute(k, v)
            else:
                s.set_attribute(k, str(v))
        yield s
