# SPO-178: Daily schedule, box score, lineup ingest, and data checks

## What landed

`packages/ingest` is a uv workspace member. The root project depends on it, so `uv sync --frozen` installs httpx and boto3 with the package.

| Module | Role |
| --- | --- |
| `ingest.bdl_client` | Sync HTTPX client. Key from `BDL_API_KEY` / `BALLDONTLIE_API_KEY`, or Secrets Manager when `BDL_API_KEY_SECRET` is set. Production secret name is `sports-lab/bdl-api-key`. Header is `Authorization: <key>`. Pagination follows `meta.next_cursor`. 429 and 5xx retry with backoff. |
| `ingest.schedule` | Today and tomorrow in `America/New_York`. Upserts `teams` and `games`. |
| `ingest.box_scores` | Upserts `players` and `player_game_stats` through `db.ingest`. |
| `ingest.lineups` | Sets `starter` for 2025-26 and later. Missing lineups stay null. |
| `ingest.checks` | Pre-publish checks. A failure raises `DataQualityError` before the schedule file is written. |
| `ingest.cli` | Subcommands `schedule`, `box-scores`, `check`, `daily`. |

Counting season types requested from the API are `regular`, `ist`, `playin`, and `playoffs`. Preseason is not requested. A row whose season type is `preseason`, or whose `ist_stage` casefolds to `championship`, is dropped. Group, quarterfinal, and semifinal Cup games are kept. A missing `ist_stage` is not the championship. If the same game id is later seen as excluded, the exclusion wins.

`game_date_et` is not written by this package. Postgres stores it as the `America/New_York` calendar date of `tip_utc`. A tip change updates `tip_utc`, and `player_game_stats.game_date_et` follows through `ON UPDATE CASCADE`.

`min` of `0`, `"0"`, and `"0:00"` is stored as `0.0000`. `"MM:SS"` is minutes plus seconds/60, quantized to 0.0001 half up. Non-finite and negative minutes are rejected. A second active game for the same player and ET date goes to `stats_quarantine` (the table name in `0001_upgrade.sql`). The nightly pass covers the last 3 ET dates and writes a row only when it is new or its content hash changed.

The schedule payload keys are `generated_at` and `games`. Each game has `game_id`, `tip_utc`, `game_date_et`, `home_team`, `away_team`, `status`, `postseason`, and `stage`.

`packages/db`, `packages/odds_history`, and `infra` have no content diff. Root `pyproject.toml` and `uv.lock` only wire this package. The lock moves `python-dateutil` from 4.0.0 to 2.9.0.post0 because botocore requires `python-dateutil < 3`. No application module imports dateutil. The full suite, including infra and odds history, still passes.

## RED

Local run, before the client, schedule, box score, check, and CLI modules existed. Tests and an empty `packages/ingest` package were on the path. Not a separate commit.

```
uv run pytest packages/ingest/tests --tb=line -q
collected 0 items / 5 errors
ModuleNotFoundError: ingest.bdl_client, ingest.checks, ingest.cli
5 errors in 0.28s
```

Exit code 2.

## GREEN

After the modules, on Postgres 16.16 (`PGHOST=127.0.0.1`, `PGPORT=5432`, `PGUSER=sports`, `PGPASSWORD=sports`, `PGDATABASE=sports_lab`):

```
uv run pytest packages/ingest/tests --tb=short -q
# 64 passed in 0.83s

uv run pytest
# 496 passed, 1 xfailed in 14.43s

uv run ruff check .
# All checks passed!

uv run ruff format --check .
# 72 files already formatted

uv run python scripts/check_no_data.py .
# Data guard check passed
```

The only xfail is `packages/db/tests/test_qa_probe_pr5.py::test_core_tables_carry_a_league_key`. Ingest tests: 19 client, 20 box score, 7 checks, 6 commands, 12 schedule (64). Fixtures are synthetic (team abbreviations NSQ/SSQ/ESQ/WSQ, ids 501+, 7001+, 9001+). No live API call.

## Mutation check

Each break was reverted before the next one. After all three restores, `uv run pytest packages/ingest/tests --tb=line -q` reported `64 passed in 0.65s`.

1. `is_nba_cup_championship` returned False for every stage, so the Cup championship was kept.

```
FAILED test_filter_keeps_counting_games_and_drops_preseason_and_cup_final
AssertionError: assert True is False
  counts_for_publish('ist', 'Championship')
FAILED test_preseason_and_championship_rows_are_not_stored
AssertionError: assert {7001, 7002, 7004} == {7001, 7004}
2 failed in 0.26s
```

2. `parse_minutes` rejected a zero minute value the same way it rejects a negative one.

```
FAILED test_parse_minutes_keeps_zero_and_reads_clock_time
InvalidStatError: min must be a finite number that is at least 0
FAILED test_zero_minutes_are_stored_and_a_repeat_is_unchanged
AssertionError: assert 0 == 1
2 failed in 0.30s
```

3. `publish_schedule` wrote the payload even when the check report was not ok.

```
FAILED test_publish_schedule_refuses_a_failed_report
Failed: DID NOT RAISE DataQualityError
FAILED test_preseason_row_fails_and_blocks_publish
Failed: DID NOT RAISE DataQualityError
FAILED test_daily_does_not_publish_when_a_stat_is_rejected
AssertionError: assert 0 == 1
3 failed in 0.28s
```

## How to run locally

Postgres 16, then:

```
export PGHOST=127.0.0.1 PGPORT=5432 PGUSER=sports PGPASSWORD=sports PGDATABASE=sports_lab
uv sync --frozen
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run python scripts/check_no_data.py .
```

`uv run python -m ingest daily --out /tmp/schedule.json` needs `BDL_API_KEY` or `BALLDONTLIE_API_KEY` and a database URL. Tests inject the client and the publisher and do not call the network.

## QA round 1

Review probes now live in `packages/ingest/tests/test_qa_probe_pr7.py` and pass without an expected-failure mark.

- BallDontLie response shapes are JSON files under `packages/ingest/tests/fixtures/synthetic`. `synthetic.py` loads them.
- A box score that does not match a row in `games` is skipped. An NBA Cup championship box with no stage, and a lookback box for a game that was never stored, leave `rejected` at 0 and still publish today's counting games.
- A lineup 404 or 422 keeps a non-null `starter` already stored.
- `Retry-After` of `-1`, `NaN`, or `Inf` falls back to exponential backoff and ends as `BdlRetryExhausted`.
- `LocalSchedulePublisher` writes a temp file in the destination directory and installs it with `os.replace`. A failed install deletes the temp file and leaves the previous schedule bytes. A path inside the git work tree, including `..` and a symlink, raises `ValueError` and creates no file.
- `schedule` and `daily` commit the database transaction before replacing the schedule file.
- A matching stat hash still upserts `players` (`first_name`, `last_name`, `full_name`, `position`, `team_id`).

```
uv run pytest
# 509 passed, 1 xfailed in 10.17s

uv run ruff check .
# All checks passed!

uv run ruff format --check .
# 74 files already formatted

uv run python scripts/check_no_data.py .
# Data guard check passed
```

The only xfail is still `packages/db/tests/test_qa_probe_pr5.py::test_core_tables_carry_a_league_key`. Ingest tests: 77 passed, including 13 review probes.
