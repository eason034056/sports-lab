CREATE TABLE prop_line_observations (
    game_id bigint NOT NULL REFERENCES games (game_id),
    player_id bigint NOT NULL REFERENCES players (player_id),
    market text NOT NULL,
    vendor text NOT NULL,
    line numeric NOT NULL,
    tip_utc timestamptz NOT NULL,
    snapshot_point text NOT NULL,
    observed_at timestamptz NOT NULL,
    over_odds integer,
    under_odds integer,
    bdl_updated_at timestamptz,
    market_type text NOT NULL,
    available_at timestamptz NOT NULL,
    PRIMARY KEY (game_id, player_id, market, vendor, line, tip_utc, snapshot_point),
    CONSTRAINT prop_line_observations_market_check CHECK (
        market IN ('pts', 'reb', 'ast', 'fg3m', 'stl', 'blk', 'pr', 'pa', 'ra', 'pra')
    ),
    CONSTRAINT prop_line_observations_snapshot_point_check CHECK (
        snapshot_point IN ('12h', '6h', '3h', '1h')
    ),
    CONSTRAINT prop_line_observations_market_type_over_under CHECK (
        market_type = 'over_under'
    ),
    CONSTRAINT prop_line_observations_line_finite CHECK (
        line <> 'NaN'::numeric
        AND line > '-Infinity'::numeric
        AND line < 'Infinity'::numeric
    ),
    CONSTRAINT prop_line_observations_over_odds_american CHECK (
        over_odds IS NULL OR over_odds <= -100 OR over_odds >= 100
    ),
    CONSTRAINT prop_line_observations_under_odds_american CHECK (
        under_odds IS NULL OR under_odds <= -100 OR under_odds >= 100
    )
);
-- statement-break
CREATE INDEX prop_line_observations_snapshot_idx
    ON prop_line_observations (game_id, snapshot_point, tip_utc);
-- statement-break
COMMENT ON TABLE prop_line_observations IS
    'Live over/under ladder for one snapshot point. The primary key includes line and tip_utc. A rerun updates the same key.';
