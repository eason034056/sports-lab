# SPO-177: Core Postgres schema and migrations

## What landed

`packages/db` is a uv workspace member. The root project depends on it, so `uv sync --frozen` installs Alembic and psycopg. Revision `0001_core_schema` creates the core tables, and `db.migrate.upgrade` / `db.migrate.downgrade` apply or reverse that revision.

Tables:

| Table | Key rules |
| --- | --- |
| `teams` | `team_id` bigint primary key |
| `players` | `player_id` bigint primary key, nullable `position`, nullable `team_id` foreign key |
| `games` | `game_date_et` is a stored generated column: `(tip_utc AT TIME ZONE 'America/New_York')::date`, also checked, and recomputed when `tip_utc` changes |
| `player_game_stats` | Primary key `(game_id, player_id)`. `starter` nullable. `min` numeric, `min >= 0`, zero allowed. Unique `(player_id, game_date_et)` |
| `stats_quarantine` | Primary key `(player_id, game_date_et, game_id)`. Holds the conflicting stat instead of dropping it |
| `injury_reports` | `parse_status` in `ok`, `empty_valid`, `failed`, `missing`. `url` unique |
| `injury_report_rows` | Primary key `(report_id, team_id, player_raw)`. Unmatched players keep `player_id` null |
| `odds_raw` | Primary key includes `line`. `market_type` must be `over_under`. Updates and deletes are rejected |
| `odds_median` | Primary key includes `tip_utc`. `book_count >= 1` and `bdl_overlap_book_count >= 1` |
| `model_versions` | `status` in `candidate`, `live`, `retired` |
| `snapshot_runs` | Primary key `(game_id, snapshot_point, tip_utc)`. Status includes `superseded` |
| `prediction_snapshots` | Same tip key. `model_version` foreign key. No probability column. A before-insert/update trigger rejects a second model version for the same game, market, and tip |
| `market_gate` | Primary key `(market, snapshot_point, decided_at)` |
| `experiment_ledger` | `run_id` text primary key |

The ten gate markets are `pts`, `reb`, `ast`, `fg3m`, `stl`, `blk`, `pr`, `pa`, `ra`, `pra`. The four snapshot points are `12h`, `6h`, `3h`, `1h` (40 rows).

`db.ingest.upsert_player_game_stat` inserts or updates a box score. `minutes` is stored in column `min`. If that player already has a different `game_id` on the same ET date, the new row is written to `stats_quarantine` and the batch continues. `db.median.main_ou_median` picks one main line per vendor (two-sided quote, then closest even vig, then lower line), keeps BDL-overlap books only (at least one), averages the two middle values on an even count, and rounds half up to the nearest 0.5 while keeping one decimal place (`25.0`).

CI job `python` starts Postgres 16 and passes `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD`, and `PGDATABASE` into pytest. The password is the throwaway service password, not a connection string.

## RED

Test-only commit, before `packages/db/pyproject.toml` existed.

`uv run pytest` could not start:

```
error: Workspace member `/agent/repos/sports-lab/packages/db` is missing a `pyproject.toml` (matches: `packages/*`)
```

`.venv/bin/pytest` (pytest 9.2.0) failed during collection, exit 2:

```
collected 183 items / 1 error
packages/db/tests/conftest.py:17: in <module>
    from db.migrate import downgrade, upgrade
E   ModuleNotFoundError: No module named 'db'
ERROR packages/db/tests - ModuleNotFoundError: No module named 'db'
Interrupted: 1 error during collection
1 error in 0.16s
```

Postgres 16.16 was already running and empty of these tables. The tests failed before they could connect, because the package did not exist yet.

## GREEN

After the schema, helpers, lockfile, and CI service:

```
uv run ruff check .
# All checks passed!

uv run ruff format --check .
# 25 files already formatted

PGHOST=127.0.0.1 PGPORT=5432 PGUSER=sports PGPASSWORD=sports PGDATABASE=sports_lab \
  uv run pytest
# 211 passed in 1.16s

uv run python scripts/check_no_data.py .
# Data guard check passed
```

`scripts/check_attribution.py` is not on `dev`, so that command was not run.

Existing script tests are part of the 211. Both workflow files parse as YAML. The `python` job image is `postgres:16`.

## Clean database

Postgres 16.16. Created `spo177_clean` with no application tables, then called `upgrade` twice.

`\dt` (owner `sports`):

```
alembic_version
experiment_ledger
games
injury_report_rows
injury_reports
market_gate
model_versions
odds_median
odds_raw
player_game_stats
players
prediction_snapshots
snapshot_runs
stats_quarantine
teams
```

`games.game_date_et` is `date`, `is_nullable = NO`, `is_generated = ALWAYS`. `information_schema.columns` has no `p_over`, `p_under`, `prob`, or `probability` column. Notable constraints:

- `games_game_date_et_matches_tip` (check)
- `player_game_stats_one_game_per_player_date` (unique)
- `player_game_stats_min_nonnegative` (check)
- `odds_raw_market_type_over_under` (check)
- `odds_raw` primary key includes `line`
- `odds_median_bdl_overlap_positive` and `odds_median_book_count_positive` (checks)
- `odds_median` and `prediction_snapshots` and `snapshot_runs` primary keys include `tip_utc`
- `market_gate` primary key is `(market, snapshot_point, decided_at)`
- `prediction_snapshots_status_check` allows `active` and `superseded`

The database was dropped after the inspection.

## Mutation check

Each break was reverted before the next one. After all three restores, `uv run pytest -q` reported `211 passed`.

1. ET date function and check switched from `America/New_York` to `UTC`.

```
FAILED test_game_date_et_follows_new_york_across_midnight_and_dst
AssertionError: assert '2026-01-15' == '2026-01-14'
1 failed
```

2. Removed unique `(player_id, game_date_et)` and the helper branch that returns `"quarantine"`.

```
FAILED test_same_player_and_date_with_a_different_game_is_quarantined
AssertionError: at index 1 'inserted' != 'quarantined'
FAILED test_repeating_a_conflict_does_not_abort_or_duplicate
AssertionError: assert 'inserted' == 'quarantined'
FAILED test_direct_insert_of_a_date_collision_is_rejected
Failed: DID NOT RAISE UniqueViolation
3 failed, 3 passed
```

3. Added `prediction_snapshots.p_over double precision`.

```
FAILED test_no_probability_column_exists
AssertionError: column_name 'p_over' on prediction_snapshots
1 failed
```

## How to run locally

Postgres 16, then:

```
export PGHOST=127.0.0.1 PGPORT=5432 PGUSER=sports PGPASSWORD=sports PGDATABASE=sports_lab
uv sync --frozen
uv run pytest
uv run ruff check .
uv run python scripts/check_no_data.py .
```

`upgrade(database_url)` and `downgrade(database_url)` take a normal `postgresql://` URL. Callers should pass that URL from the environment rather than commit it.

## QA round 1

Postgres 16.16 re-check after the review probes. Non-finite `numeric` and `double precision` values are rejected (on this server `NaN` equals itself and sorts above every finite value, so the open bounds do the rejecting). American prices inside (-100, 100) are rejected. The main rung is the one closest to 0.5 after `p_over = implied_over / (implied_over + implied_under)`. `player_game_stats` follows an ET-date change through `ON UPDATE CASCADE`. `odds_raw` rejects `TRUNCATE`. One statement can rotate `model_version` when every row agrees, and the model market must match the snapshot. `odds_median` requires `book_count >= bdl_overlap_book_count` and `cardinality(vendors) = bdl_overlap_book_count`. Home and away teams must differ. There is still no `league` column: v2 is NBA-only.

```
uv run ruff check .
# All checks passed!

uv run ruff format --check .
# 27 files already formatted

PGHOST=127.0.0.1 PGPORT=5432 PGUSER=sports PGPASSWORD=sports PGDATABASE=sports_lab \
  uv run pytest
# 246 passed, 1 xfailed in 3.99s

uv run python scripts/check_no_data.py .
# Data guard check passed
```

The xfail is `test_core_tables_carry_a_league_key` in `packages/db/tests/test_qa_probe_pr5.py`. The other 35 probes in that file passed.
