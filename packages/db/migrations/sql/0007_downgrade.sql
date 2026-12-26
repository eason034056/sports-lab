-- Restore the original NOT NULL flag. The 0001 column had no default, so
-- existing rows are filled false, matching the live writer, then NOT NULL
-- is applied.
ALTER TABLE prediction_snapshots
    ADD COLUMN gate_open boolean;
-- statement-break
UPDATE prediction_snapshots
    SET gate_open = FALSE
    WHERE gate_open IS NULL;
-- statement-break
ALTER TABLE prediction_snapshots
    ALTER COLUMN gate_open SET NOT NULL;
