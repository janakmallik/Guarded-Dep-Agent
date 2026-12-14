-- state_engine: durable run table.
--
-- One row per run_id. Every handler return commits one UPDATE (or the initial INSERT).
-- The optimistic lock is the `version` column: UPDATE ... WHERE version = expected.
-- Zero rows affected = concurrent resume, caller sees `concurrent_resume`.

CREATE TABLE IF NOT EXISTS engine_runs (
    run_id            TEXT PRIMARY KEY,
    state             JSONB NOT NULL,
    current_node      TEXT NOT NULL,
    pending_interrupt JSONB,
    version           INTEGER NOT NULL DEFAULT 1,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS engine_runs_updated_at_idx
    ON engine_runs (updated_at DESC);

CREATE INDEX IF NOT EXISTS engine_runs_pending_interrupt_idx
    ON engine_runs (run_id)
    WHERE pending_interrupt IS NOT NULL;