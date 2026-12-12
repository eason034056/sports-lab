# SPO-187: Point-in-time feature builder

## Summary

`packages/features` adds `build_features(conn, as_of)`. It returns one `FeatureRow` per upcoming player, full-game market, and snapshot. The ten markets are `db.constants.MARKETS`: `pts`, `reb`, `ast`, `fg3m`, `stl`, `blk`, `pr`, `pa`, `ra`, `pra`.

`as_of` must be timezone-aware. It is converted to a UTC instant before every comparison. `conn` must yield dict rows, because `select_injury_report_as_of` reads columns by name.

A row is emitted only when the game, the median, and the history were knowable at that instant:

| Source | Rule |
| --- | --- |
| `games` | `available_at <= as_of` |
| `player_game_stats` | `pgs.available_at <= as_of`, the joined game is visible, `tip_utc` is before the target tip, and `game_id` is not the target |
| `odds_median` | `available_at <= as_of`, the game is visible, and `games.tip_utc > as_of` |
| `injury_reports` | `select_injury_report_as_of(conn, as_of)` only. That helper keeps `published_at_et <= as_of`, then the higher `report_id` |

`snapshot_point=None` keeps one median per `(game_id, player_id, market)`: newest `available_at`, then `1h` over `3h` over `6h` over `12h`, then the later odds `tip_utc`. `FeatureRow.tip_utc` is the game tip, the cutoff for prior games. Passing `snapshot_point` keeps that lead time only. It must be one of `12h`, `6h`, `3h`, `1h`.

The line, book count, and odds timestamp are columns on the row. They are not keys of `features`. `assert_line_free` rejects a name that contains `line`, `odds`, `price`, `vig`, `book`, `vendor`, `edge`, or `implied`.

## How a number is computed

Player windows use prior games with `min > 0`, ordered by `(tip_utc, game_id)`. A combo is null when any component on that game is null, and that game is left out of the combo series. It is not treated as zero. `player_target_mean_season` uses the target game's `season` only. The other windows keep earlier seasons. A window of 5 or 10 uses as many prior games as exist, up to that length.

The mean is `sum(window) / len(window)`. The EWMA uses span smoothing over the whole prior series: `alpha = 2 / (span + 1)`, the first game is the level, and each later game is `alpha * value + (1 - alpha) * level`. `player_target_std_10` is the sample standard deviation (divide by `n - 1`). Fewer than two games yields `0.0`.

`rest_days` is the Eastern calendar-day gap from the previous played game to the target. With no prior played game it is `7.0` and `is_b2b` is `0.0`. With a prior game, `is_b2b` is `1.0` when the gap is at most one day. There is no extra cap on a long gap.

`player_game_stats` has no team column. A player's team is `players.team_id`. A box-score row counts toward a team total only when that id is the home or away team of the game. A null component drops that player from a combo total; teammates with complete components still count. `team_games_played` and `opp_games_played` count prior visible games that have at least one attributed row, including a row with `min = 0`. Player rolling features ignore `min = 0`.

Injury status words are matched after stripping and case-folding. Only the exact words `out`, `doubtful`, `questionable`, and `probable` set a flag. Teammate counts exclude the player. A row with a null `player_id` still counts as a teammate and adds nothing to `team_missing_min_out`.

Cold start, including zero prior games: every mean, EWMA, standard deviation, rate, and team or opponent total is `0.0`. `player_games_played` is `0.0`. `rest_days` is `7.0` and `is_b2b` is `0.0`. No feature is null, NaN, or infinite.

`empty_valid` sets `injury_report_available` to `1.0` and every count and flag to `0.0`, even if stray rows are stored. `failed`, `missing`, or no report sets `injury_report_available` to `0.0` and the counts to `0.0`. A newer report wins even when it is not `ok`, so an older `ok` report stays hidden.

## Changes

| Path | Role |
| --- | --- |
| `packages/features/src/features/builder.py` | `build_features` |
| `packages/features/src/features/contract.py` | `FeatureRow`, `FEATURE_NAMES`, `MARKET_COMPONENTS`, `assert_line_free` |
| `packages/features/src/features/rolling.py` | mean, span EWMA, sample standard deviation |
| `packages/features/tests/test_pit_features.py` | leakage, hand checks, injury instants, line contract |
| Root `pyproject.toml`, `uv.lock` | workspace member, dependency, and pytest path |

## Why

Training and scoring have to see the same prior games. A box score, report, or line that was not knowable at `as_of` must not move the features. The price stays on the row so a later model can subtract it from a prediction without the builder having learned the number.

## RED

Test commit `bbf4287`, before `builder.py` existed.

```
uv run pytest packages/features/tests/test_pit_features.py --tb=line -q
collected 0 items / 1 error
ModuleNotFoundError: No module named 'features'
ERROR packages/features/tests/test_pit_features.py
1 error in 0.23s
```

Exit code 2.

## GREEN

After the package, the workspace wiring, and the lock:

```
uv run pytest packages/features/tests/test_pit_features.py --tb=line -q
27 passed in 0.70s
```

## Mutation check

Each edit was restored before the next one. The command each time was:

```
uv run pytest packages/features/tests/test_pit_features.py::test_future_rows_do_not_change_features --tb=line -q
```

After the last restore that test passed (`1 passed in 0.25s`) and the work tree matched the feature commit.

1. Dropped `games.available_at <= as_of` on the game load, the box-score join, and the odds join. Left the box-score and odds stamps in place. Exit code 1.

```
AssertionError: assert (...'3h'...) == (...'3h'...)
Right contains one more item: (datetime.datetime(2026, 1, 16, 2, 0, tzinfo=datetime.timezone.utc), 801, 101, 'pts', '3h')
1 failed in 0.28s
```

2. Dropped `player_game_stats.available_at <= as_of` and kept the game stamp. Exit code 1.

```
AssertionError: player_target_mean_5
assert b'@\x10\x00...' == b'@ \x00\x00\x00\x00\x00\x00'
1 failed in 0.27s
```

3. Widened `published_at_et <= %(target)s` inside `select_injury_report_as_of` to `+ interval '7 days'`. The builder still called that helper and did not query `injury_reports` itself. Exit code 1.

```
AssertionError: player_injury_out
assert b'\x00\x00...' == b'?\xf0\x00...'
1 failed in 0.29s
```

4. Loaded every `injury_report_rows` row instead of the selected `report_id`. Exit code 1.

```
AssertionError: player_injury_out
assert b'\x00\x00...' == b'?\xf0\x00...'
1 failed in 0.26s
```

5. Dropped `odds_median.available_at <= as_of` and kept the game stamp. Exit code 1.

```
AssertionError: assert (...'3h'...) == (...'1h'...)
At index 0 diff: (..., 900, 101, 'ast', '3h') != (..., 900, 101, 'ast', '1h')
Right contains one more item: (..., 900, 102, 'pts', '1h')
1 failed in 0.25s
```

## Verification

Postgres 16. Local role and database match `.github/workflows/ci.yml` (`PGHOST=127.0.0.1`, `PGPORT=5432`, `PGUSER=sports`, `PGDATABASE=sports_lab`).

```
uv sync --frozen
# Audited 49 packages

uv run ruff check .
# All checks passed!

uv run ruff format --check .
# 129 files already formatted

uv run pytest
# 695 passed, 1 xfailed in 22.24s

uv run python scripts/check_no_data.py .
# Data guard check passed
```

The xfail is the existing `packages/db/tests/test_qa_probe_pr5.py::test_core_tables_carry_a_league_key`. Feature tests in that run: 27 passed.

## QA notes

- Team totals follow the current `players.team_id`. A trade after the game can attach that box score to the new team, and only when the new team played the game.
- Odds rows for a different `tip_utc` can win the tie break. The row's `tip_utc` stays the game tip.
- `Out For Season` does not set `player_injury_out`. The status has to be the single word `out`.
