DROP INDEX IF EXISTS player_game_stats_team_id_idx;
-- statement-break
ALTER TABLE player_game_stats
    DROP CONSTRAINT IF EXISTS player_game_stats_team_id_fkey;
-- statement-break
ALTER TABLE player_game_stats
    DROP COLUMN IF EXISTS team_id;
