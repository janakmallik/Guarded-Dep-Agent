-- action_log: idempotency ledger for write actions.
-- Every write tool call records an idempotency key. Before executing a write,
-- the agent checks this table. If the key exists, the action is skipped.
-- This is what makes resume-after-kill safe (Day 6 test).

CREATE TABLE IF NOT EXISTS action_log (
    idempotency_key TEXT PRIMARY KEY,
    run_id          TEXT NOT NULL,
    step_index      INTEGER NOT NULL,
    action_type     TEXT NOT NULL,
    payload         JSONB NOT NULL,
    executed_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS action_log_run_id_idx ON action_log (run_id);