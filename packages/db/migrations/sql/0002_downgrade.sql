ALTER TABLE snapshot_runs DROP CONSTRAINT snapshot_runs_status_check;
-- statement-break
ALTER TABLE snapshot_runs ADD CONSTRAINT snapshot_runs_status_check CHECK (
    status IN ('done', 'missed', 'failed', 'superseded')
);
