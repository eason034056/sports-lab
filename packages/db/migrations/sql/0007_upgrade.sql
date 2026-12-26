-- market_gate is the 40-cell source of truth. Prediction rows do not keep a
-- historical copy of that decision. Live writes stored false on every row.
ALTER TABLE prediction_snapshots
    DROP COLUMN gate_open;
