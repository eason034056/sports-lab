-- Restoring NOT NULL would delete the meaning of a scored prop that had no
-- median. Refuse instead of deleting those rows.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM prediction_snapshots
        WHERE line IS NULL OR edge IS NULL
    ) THEN
        RAISE EXCEPTION
            'cannot restore NOT NULL on prediction_snapshots.line and prediction_snapshots.edge: NULL rows exist';
    END IF;
END
$$;
-- statement-break
ALTER TABLE prediction_snapshots
    DROP CONSTRAINT prediction_snapshots_edge_null_iff_line;
-- statement-break
ALTER TABLE prediction_snapshots DROP CONSTRAINT prediction_snapshots_line_finite;
-- statement-break
ALTER TABLE prediction_snapshots DROP CONSTRAINT prediction_snapshots_edge_finite;
-- statement-break
ALTER TABLE prediction_snapshots ALTER COLUMN line SET NOT NULL;
-- statement-break
ALTER TABLE prediction_snapshots ALTER COLUMN edge SET NOT NULL;
-- statement-break
ALTER TABLE prediction_snapshots
    ADD CONSTRAINT prediction_snapshots_edge_finite CHECK (
        edge = edge
        AND edge > '-Infinity'::double precision
        AND edge < 'Infinity'::double precision
    );
-- statement-break
ALTER TABLE prediction_snapshots
    ADD CONSTRAINT prediction_snapshots_line_finite CHECK (
        line <> 'NaN'::numeric
        AND line > '-Infinity'::numeric
        AND line < 'Infinity'::numeric
    );
