# Tracing

Reuses Project 1's `tracing.py` **verbatim**. Only the project name
changed (two lines: `project_name=` and `get_tracer(...)`).

Verified by:
```
grep -n "guarded-dep-agent" src/guarded_dep_agent/tracing.py
# 48: register(project_name="guarded-dep-agent", set_global_tracer_provider=True)
# 49: _tracer = trace.get_tracer("guarded-dep-agent")
```

## Env gating

Same as Project 1: `TRACING_ENABLED=1` + `PHOENIX_COLLECTOR_ENDPOINT`.
Default off so CI and routine runs never need a Phoenix container.

## Spans emitted

| Span | Emitted by | Attributes |
|---|---|---|
| ingest | ingest_node | run_id, dep, steps.count |
| baseline | baseline_node | run_id, steps.count |
| plan | plan_node | run_id, dep, attempts, steps.count |
| await_approval | await_approval_node | run_id, approved |
| execute | execute_node | run_id, steps.count |
| review | review_node | run_id, final_state |
| await_pr_approval | await_pr_approval_node | run_id, approved |
| done | done_node | run_id, final_state |

## Verify

```bash
make phoenix
TRACING_ENABLED=1 guarded-dep-agent run
# open http://localhost:6006 → project guarded-dep-agent
```

## Known limitations

- `SimpleSpanProcessor` (Project 1's choice) blocks on each span end.
  Correct for low-volume agent runs; would need `BatchSpanProcessor` for
  high-QPS serving. Not changing it — reuse means reuse.