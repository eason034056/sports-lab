-- Record the club a player suited up for in that game. The column stays
-- nullable so the ALTER does not rewrite the live table. Existing rows stay
-- NULL until ingest or the one-off backfill fills them.
ALTER TABLE player_game_stats
    ADD COLUMN team_id bigint;
-- statement-break
ALTER TABLE player_game_stats
    ADD CONSTRAINT player_game_stats_team_id_fkey
        FOREIGN KEY (team_id) REFERENCES teams (team_id);
-- statement-break
CREATE INDEX player_game_stats_team_id_idx ON player_game_stats (team_id);
-- statement-break
COMMENT ON COLUMN player_game_stats.team_id IS
    'Club the player suited up for in this game. NULL until ingest or backfill fills it.';
