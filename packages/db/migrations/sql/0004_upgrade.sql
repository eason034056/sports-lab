CREATE TABLE bdl_opening_props (
    game_id bigint NOT NULL REFERENCES games (game_id),
    player_id bigint NOT NULL REFERENCES players (player_id),
    market text NOT NULL,
    vendor text NOT NULL,
    line numeric NOT NULL,
    opened_at timestamptz NOT NULL,
    over_odds integer,
    under_odds integer,
    market_type text NOT NULL,
    available_at timestamptz NOT NULL,
    PRIMARY KEY (game_id, player_id, market, vendor),
    CONSTRAINT bdl_opening_props_market_check CHECK (
        market IN ('pts', 'reb', 'ast', 'fg3m', 'stl', 'blk', 'pr', 'pa', 'ra', 'pra')
    ),
    CONSTRAINT bdl_opening_props_vendor_nonempty CHECK (vendor <> ''),
    CONSTRAINT bdl_opening_props_market_type_over_under CHECK (
        market_type = 'over_under'
    ),
    CONSTRAINT bdl_opening_props_line_finite CHECK (
        line <> 'NaN'::numeric
        AND line > '-Infinity'::numeric
        AND line < 'Infinity'::numeric
    ),
    CONSTRAINT bdl_opening_props_over_odds_american CHECK (
        over_odds IS NULL OR over_odds <= -100 OR over_odds >= 100
    ),
    CONSTRAINT bdl_opening_props_under_odds_american CHECK (
        under_odds IS NULL OR under_odds <= -100 OR under_odds >= 100
    )
);
-- statement-break
COMMENT ON TABLE bdl_opening_props IS
    'BDL historical opening player prop. One over/under line per game, player, market, and book. available_at is opened_at. This is not a 12h/6h/3h/1h snapshot.';
