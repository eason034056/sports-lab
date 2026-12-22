CREATE FUNCTION game_date_et_from_tip(tip timestamptz)
RETURNS date
LANGUAGE sql
IMMUTABLE
SET search_path = pg_catalog
AS $$
    SELECT CAST((tip AT TIME ZONE 'America/New_York') AS date)
$$;
-- statement-break
CREATE FUNCTION enforce_prediction_model_version()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $$
DECLARE
    model_market text;
    other_version text;
BEGIN
    -- A reb model cannot be stored on an stl snapshot. The foreign key only
    -- proves the version exists.
    SELECT market
      INTO model_market
      FROM model_versions
     WHERE version = NEW.model_version;
    IF model_market IS DISTINCT FROM NEW.market THEN
        RAISE EXCEPTION 'model_version % belongs to market %, not %',
            NEW.model_version, model_market, NEW.market
            USING ERRCODE = '23514';
    END IF;

    -- One transaction at a time for this game, market, and tip. The lock is
    -- held until commit, so a second READ COMMITTED writer waits and then
    -- sees the version that was committed.
    PERFORM pg_advisory_xact_lock(
        hashtextextended(
            NEW.game_id::text || ':' || NEW.market || ':' || NEW.tip_utc::text,
            0
        )
    );

    -- Runs at statement end (or at commit, if the constraint is deferred),
    -- so every row of this UPDATE is already the new version.
    SELECT model_version
      INTO other_version
      FROM prediction_snapshots
     WHERE game_id = NEW.game_id
       AND market = NEW.market
       AND tip_utc = NEW.tip_utc
       AND (player_id, snapshot_point) IS DISTINCT FROM (NEW.player_id, NEW.snapshot_point)
       AND model_version IS DISTINCT FROM NEW.model_version
     LIMIT 1;
    IF other_version IS NOT NULL THEN
        RAISE EXCEPTION 'model_version does not match the version already stored for this game, market, and tip'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
-- statement-break
CREATE FUNCTION reject_odds_raw_mutation()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog
AS $$
BEGIN
    RAISE EXCEPTION 'odds_raw is append-only';
END;
$$;
-- statement-break
CREATE TABLE teams (
    team_id bigint PRIMARY KEY,
    abbreviation text NOT NULL,
    full_name text NOT NULL,
    conference text,
    division text
);
-- statement-break
CREATE TABLE players (
    player_id bigint PRIMARY KEY,
    first_name text NOT NULL,
    last_name text NOT NULL,
    full_name text NOT NULL,
    position text,
    team_id bigint REFERENCES teams (team_id)
);
-- statement-break
CREATE TABLE model_versions (
    version text PRIMARY KEY,
    market text NOT NULL,
    family text NOT NULL,
    trained_through date NOT NULL,
    code_sha text NOT NULL,
    feature_hash text NOT NULL,
    metrics jsonb NOT NULL,
    s3_uri text NOT NULL,
    status text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT model_versions_status_check CHECK (
        status IN ('candidate', 'live', 'retired')
    )
);
-- statement-break
CREATE TABLE games (
    game_id bigint PRIMARY KEY,
    season text NOT NULL,
    season_type text NOT NULL,
    tip_utc timestamptz NOT NULL,
    game_date_et date GENERATED ALWAYS AS (game_date_et_from_tip(tip_utc)) STORED NOT NULL,
    status text,
    home_team_id bigint NOT NULL REFERENCES teams (team_id),
    away_team_id bigint NOT NULL REFERENCES teams (team_id),
    available_at timestamptz NOT NULL,
    CONSTRAINT games_game_id_game_date_et_key UNIQUE (game_id, game_date_et),
    CONSTRAINT games_game_date_et_matches_tip CHECK (
        game_date_et = CAST((tip_utc AT TIME ZONE 'America/New_York') AS date)
    ),
    CONSTRAINT games_distinct_teams CHECK (home_team_id <> away_team_id)
);
-- statement-break
CREATE TABLE player_game_stats (
    game_id bigint NOT NULL,
    player_id bigint NOT NULL REFERENCES players (player_id),
    game_date_et date NOT NULL,
    starter boolean,
    "min" numeric NOT NULL,
    pts numeric,
    reb numeric,
    ast numeric,
    fg3m numeric,
    stl numeric,
    blk numeric,
    available_at timestamptz NOT NULL,
    PRIMARY KEY (game_id, player_id),
    CONSTRAINT player_game_stats_game_date_fkey
        FOREIGN KEY (game_id, game_date_et)
        REFERENCES games (game_id, game_date_et)
        ON UPDATE CASCADE,
    CONSTRAINT player_game_stats_one_game_per_player_date
        UNIQUE (player_id, game_date_et),
    -- numeric NaN compares equal to itself and sorts above every finite value,
    -- so "min >= 0" alone accepts both NaN and Infinity.
    CONSTRAINT player_game_stats_min_nonnegative CHECK (
        "min" <> 'NaN'::numeric
        AND "min" >= 0
        AND "min" < 'Infinity'::numeric
    ),
    CONSTRAINT player_game_stats_counting_stats_finite CHECK (
        (pts IS NULL OR (
            pts <> 'NaN'::numeric
            AND pts > '-Infinity'::numeric
            AND pts < 'Infinity'::numeric
        ))
        AND (reb IS NULL OR (
            reb <> 'NaN'::numeric
            AND reb > '-Infinity'::numeric
            AND reb < 'Infinity'::numeric
        ))
        AND (ast IS NULL OR (
            ast <> 'NaN'::numeric
            AND ast > '-Infinity'::numeric
            AND ast < 'Infinity'::numeric
        ))
        AND (fg3m IS NULL OR (
            fg3m <> 'NaN'::numeric
            AND fg3m > '-Infinity'::numeric
            AND fg3m < 'Infinity'::numeric
        ))
        AND (stl IS NULL OR (
            stl <> 'NaN'::numeric
            AND stl > '-Infinity'::numeric
            AND stl < 'Infinity'::numeric
        ))
        AND (blk IS NULL OR (
            blk <> 'NaN'::numeric
            AND blk > '-Infinity'::numeric
            AND blk < 'Infinity'::numeric
        ))
    )
);
-- statement-break
CREATE TABLE stats_quarantine (
    player_id bigint NOT NULL,
    game_date_et date NOT NULL,
    game_id bigint NOT NULL,
    conflict_reason text NOT NULL,
    source text NOT NULL,
    raw_payload jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (player_id, game_date_et, game_id)
);
-- statement-break
CREATE TABLE injury_reports (
    report_id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    url text NOT NULL UNIQUE,
    published_at_et timestamptz NOT NULL,
    sha256 text NOT NULL,
    s3_key text NOT NULL,
    parse_status text NOT NULL,
    CONSTRAINT injury_reports_parse_status_check CHECK (
        parse_status IN ('ok', 'empty_valid', 'failed', 'missing')
    )
);
-- statement-break
CREATE TABLE injury_report_rows (
    report_id bigint NOT NULL REFERENCES injury_reports (report_id),
    team_id bigint NOT NULL REFERENCES teams (team_id),
    player_raw text NOT NULL,
    player_id bigint REFERENCES players (player_id),
    status text,
    reason text,
    match_method text,
    PRIMARY KEY (report_id, team_id, player_raw)
);
-- statement-break
CREATE TABLE odds_raw (
    game_id bigint NOT NULL REFERENCES games (game_id),
    player_id bigint NOT NULL REFERENCES players (player_id),
    market text NOT NULL,
    vendor text NOT NULL,
    line numeric NOT NULL,
    observed_at timestamptz NOT NULL,
    over_odds integer,
    under_odds integer,
    bdl_updated_at timestamptz,
    snapshot_point text NOT NULL,
    market_type text NOT NULL,
    available_at timestamptz NOT NULL,
    PRIMARY KEY (game_id, player_id, market, vendor, line, observed_at),
    CONSTRAINT odds_raw_snapshot_point_check CHECK (
        snapshot_point IN ('12h', '6h', '3h', '1h')
    ),
    CONSTRAINT odds_raw_market_type_over_under CHECK (market_type = 'over_under'),
    CONSTRAINT odds_raw_line_finite CHECK (
        line <> 'NaN'::numeric
        AND line > '-Infinity'::numeric
        AND line < 'Infinity'::numeric
    ),
    -- One side may be missing. A present American price is at or outside 100.
    CONSTRAINT odds_raw_over_odds_american CHECK (
        over_odds IS NULL OR over_odds <= -100 OR over_odds >= 100
    ),
    CONSTRAINT odds_raw_under_odds_american CHECK (
        under_odds IS NULL OR under_odds <= -100 OR under_odds >= 100
    )
);
-- statement-break
CREATE TRIGGER odds_raw_append_only
BEFORE UPDATE OR DELETE ON odds_raw
FOR EACH ROW
EXECUTE FUNCTION reject_odds_raw_mutation();
-- statement-break
CREATE TRIGGER odds_raw_reject_truncate
BEFORE TRUNCATE ON odds_raw
FOR EACH STATEMENT
EXECUTE FUNCTION reject_odds_raw_mutation();
-- statement-break
CREATE TABLE odds_median (
    game_id bigint NOT NULL REFERENCES games (game_id),
    player_id bigint NOT NULL REFERENCES players (player_id),
    market text NOT NULL,
    snapshot_point text NOT NULL,
    tip_utc timestamptz NOT NULL,
    line numeric NOT NULL,
    book_count integer NOT NULL,
    bdl_overlap_book_count integer NOT NULL,
    vendors text[] NOT NULL,
    available_at timestamptz NOT NULL,
    PRIMARY KEY (game_id, player_id, market, snapshot_point, tip_utc),
    CONSTRAINT odds_median_snapshot_point_check CHECK (
        snapshot_point IN ('12h', '6h', '3h', '1h')
    ),
    CONSTRAINT odds_median_line_finite CHECK (
        line <> 'NaN'::numeric
        AND line > '-Infinity'::numeric
        AND line < 'Infinity'::numeric
    ),
    CONSTRAINT odds_median_book_count_positive CHECK (book_count >= 1),
    CONSTRAINT odds_median_bdl_overlap_positive CHECK (bdl_overlap_book_count >= 1),
    CONSTRAINT odds_median_book_count_covers_overlap CHECK (
        book_count >= bdl_overlap_book_count
    ),
    CONSTRAINT odds_median_vendors_present CHECK (cardinality(vendors) >= 1),
    CONSTRAINT odds_median_vendors_match_overlap CHECK (
        cardinality(vendors) = bdl_overlap_book_count
    )
);
-- statement-break
CREATE TABLE snapshot_runs (
    game_id bigint NOT NULL REFERENCES games (game_id),
    snapshot_point text NOT NULL,
    tip_utc timestamptz NOT NULL,
    target_at timestamptz NOT NULL,
    started_at timestamptz,
    published_at timestamptz,
    status text NOT NULL,
    json_key text,
    PRIMARY KEY (game_id, snapshot_point, tip_utc),
    CONSTRAINT snapshot_runs_snapshot_point_check CHECK (
        snapshot_point IN ('12h', '6h', '3h', '1h')
    ),
    CONSTRAINT snapshot_runs_status_check CHECK (
        status IN ('done', 'missed', 'failed', 'superseded')
    )
);
-- statement-break
CREATE TABLE prediction_snapshots (
    game_id bigint NOT NULL REFERENCES games (game_id),
    player_id bigint NOT NULL REFERENCES players (player_id),
    market text NOT NULL,
    snapshot_point text NOT NULL,
    tip_utc timestamptz NOT NULL,
    as_of timestamptz NOT NULL,
    model_version text NOT NULL REFERENCES model_versions (version),
    prediction double precision NOT NULL,
    line numeric NOT NULL,
    edge double precision NOT NULL,
    gate_open boolean NOT NULL,
    status text NOT NULL,
    PRIMARY KEY (game_id, player_id, market, snapshot_point, tip_utc),
    CONSTRAINT prediction_snapshots_snapshot_point_check CHECK (
        snapshot_point IN ('12h', '6h', '3h', '1h')
    ),
    CONSTRAINT prediction_snapshots_status_check CHECK (
        status IN ('active', 'superseded')
    ),
    -- On PostgreSQL 16, NaN equals NaN and sorts above every finite float,
    -- so the open bounds are what reject NaN and both infinities.
    CONSTRAINT prediction_snapshots_prediction_finite CHECK (
        prediction = prediction
        AND prediction > '-Infinity'::double precision
        AND prediction < 'Infinity'::double precision
    ),
    CONSTRAINT prediction_snapshots_edge_finite CHECK (
        edge = edge
        AND edge > '-Infinity'::double precision
        AND edge < 'Infinity'::double precision
    ),
    CONSTRAINT prediction_snapshots_line_finite CHECK (
        line <> 'NaN'::numeric
        AND line > '-Infinity'::numeric
        AND line < 'Infinity'::numeric
    )
);
-- statement-break
-- Statement-end check: one UPDATE may rotate every row for a game, market,
-- and tip when they agree afterwards. SET CONSTRAINTS ... DEFERRED moves
-- the same check to commit time.
CREATE CONSTRAINT TRIGGER prediction_snapshots_same_model_version
AFTER INSERT OR UPDATE ON prediction_snapshots
DEFERRABLE INITIALLY IMMEDIATE
FOR EACH ROW
EXECUTE FUNCTION enforce_prediction_model_version();
-- statement-break
CREATE TABLE market_gate (
    market text NOT NULL,
    snapshot_point text NOT NULL,
    decided_at timestamptz NOT NULL,
    passed boolean NOT NULL,
    n integer NOT NULL,
    hit_rate double precision,
    ci_low double precision,
    mae double precision,
    naive_mae double precision,
    evidence_uri text,
    PRIMARY KEY (market, snapshot_point, decided_at),
    CONSTRAINT market_gate_snapshot_point_check CHECK (
        snapshot_point IN ('12h', '6h', '3h', '1h')
    ),
    -- NULL is allowed. NaN compares equal to itself and sorts above every
    -- finite float8, so these bounds reject NaN and both infinities.
    CONSTRAINT market_gate_hit_rate_finite CHECK (
        hit_rate <> 'NaN'::float8
        AND hit_rate > '-Infinity'::float8
        AND hit_rate < 'Infinity'::float8
    ),
    CONSTRAINT market_gate_ci_low_finite CHECK (
        ci_low <> 'NaN'::float8
        AND ci_low > '-Infinity'::float8
        AND ci_low < 'Infinity'::float8
    ),
    CONSTRAINT market_gate_mae_finite CHECK (
        mae <> 'NaN'::float8
        AND mae > '-Infinity'::float8
        AND mae < 'Infinity'::float8
    ),
    CONSTRAINT market_gate_naive_mae_finite CHECK (
        naive_mae <> 'NaN'::float8
        AND naive_mae > '-Infinity'::float8
        AND naive_mae < 'Infinity'::float8
    )
);
-- statement-break
CREATE TABLE experiment_ledger (
    run_id text PRIMARY KEY,
    family text NOT NULL,
    ladder_step text,
    ewma jsonb,
    half_life_years double precision,
    split text NOT NULL,
    metrics jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT experiment_ledger_half_life_finite CHECK (
        half_life_years <> 'NaN'::float8
        AND half_life_years > '-Infinity'::float8
        AND half_life_years < 'Infinity'::float8
    )
);
-- statement-break
CREATE INDEX players_team_id_idx ON players (team_id);
-- statement-break
CREATE INDEX games_home_team_id_idx ON games (home_team_id);
-- statement-break
CREATE INDEX games_away_team_id_idx ON games (away_team_id);
-- statement-break
CREATE INDEX injury_report_rows_player_id_idx ON injury_report_rows (player_id);
-- statement-break
CREATE INDEX prediction_snapshots_model_version_idx ON prediction_snapshots (model_version);
-- statement-break
COMMENT ON COLUMN games.game_date_et IS
    'America/New_York calendar date of tip_utc. Stored by a generated column and checked.';
-- statement-break
COMMENT ON TABLE stats_quarantine IS
    'Rows whose player and ET date already belong to a different game_id.';
-- statement-break
COMMENT ON TABLE odds_raw IS
    'Append-only over/under ladder. The primary key includes line. Updates, deletes, and truncates are rejected. Milestone rows are rejected.';
