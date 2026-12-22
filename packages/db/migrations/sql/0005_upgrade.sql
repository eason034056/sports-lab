-- A snapshot can be scored before any book has posted a median. line and edge
-- stay empty together in that case. A present line still has to be finite,
-- and edge stores prediction - line.
ALTER TABLE prediction_snapshots ALTER COLUMN line DROP NOT NULL;
-- statement-break
ALTER TABLE prediction_snapshots ALTER COLUMN edge DROP NOT NULL;
-- statement-break
ALTER TABLE prediction_snapshots DROP CONSTRAINT prediction_snapshots_line_finite;
-- statement-break
ALTER TABLE prediction_snapshots DROP CONSTRAINT prediction_snapshots_edge_finite;
-- statement-break
ALTER TABLE prediction_snapshots
    ADD CONSTRAINT prediction_snapshots_line_finite CHECK (
        line IS NULL OR (
            line <> 'NaN'::numeric
            AND line > '-Infinity'::numeric
            AND line < 'Infinity'::numeric
        )
    );
-- statement-break
ALTER TABLE prediction_snapshots
    ADD CONSTRAINT prediction_snapshots_edge_finite CHECK (
        edge IS NULL OR (
            edge = edge
            AND edge > '-Infinity'::double precision
            AND edge < 'Infinity'::double precision
        )
    );
-- statement-break
ALTER TABLE prediction_snapshots
    ADD CONSTRAINT prediction_snapshots_edge_null_iff_line CHECK (
        (edge IS NULL) = (line IS NULL)
    );
