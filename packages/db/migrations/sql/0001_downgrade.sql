DROP TABLE IF EXISTS prediction_snapshots;
-- statement-break
DROP TABLE IF EXISTS snapshot_runs;
-- statement-break
DROP TABLE IF EXISTS market_gate;
-- statement-break
DROP TABLE IF EXISTS experiment_ledger;
-- statement-break
DROP TABLE IF EXISTS odds_median;
-- statement-break
DROP TABLE IF EXISTS odds_raw;
-- statement-break
DROP TABLE IF EXISTS injury_report_rows;
-- statement-break
DROP TABLE IF EXISTS injury_reports;
-- statement-break
DROP TABLE IF EXISTS stats_quarantine;
-- statement-break
DROP TABLE IF EXISTS player_game_stats;
-- statement-break
DROP TABLE IF EXISTS games;
-- statement-break
DROP TABLE IF EXISTS players;
-- statement-break
DROP TABLE IF EXISTS teams;
-- statement-break
DROP TABLE IF EXISTS model_versions;
-- statement-break
DROP FUNCTION IF EXISTS enforce_prediction_model_version();
-- statement-break
DROP FUNCTION IF EXISTS reject_odds_raw_mutation();
-- statement-break
DROP FUNCTION IF EXISTS game_date_et_from_tip(timestamptz);
