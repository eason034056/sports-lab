# SPO-195: Historical odds game matching

## Problem

On `dev` at `9d7f802`, the historical importer matched 274/1319 games in 2023-24, 168/1321 in 2024-25, and 138/1322 in 2025-26. Clippers games matched 0 in those seasons.

`match_game_id` required `games.tip_utc` to equal the odds `commence_time`. `_same_team` compared the normalized full name or abbreviation only. The teams table stores `LA Clippers`. The odds files use `Los Angeles Clippers`.

This change does not rewrite stored tip times. It does not run the live historical backtest.

## Offset findings

Offset = `games.tip_utc` minus odds `commence_time`, in minutes. Counts below are distinct `(event, commence_time)` pairs from the measured archive, nearest same home/away game within 36 hours, Clippers alias applied. This workspace does not have that archive; the numbers are the measured inputs for the bound.

| Season | Dominant offsets | Other offsets inside 15 minutes | Outside 15 minutes | No same-pair game within 36h |
| --- | --- | --- | --- | --- |
| 2023-24 | `-10`: 1065, `0`: 292 | `-15`: 2, `-12`: 1, `-5`: 15, `-4`: 1 | `+20`: 4, `+50`: 3, `+60`: 1 | 1 |
| 2024-25 | `-10`: 1138, `0`: 179 | `-5`: 51 | `-70`: 1, `+20`: 3, `+50`: 2 | 3 |
| 2025-26 | `-10`: 1181, `0`: 149 | `-15`: 3, `-14`: 1, `-12`: 3, `-11`: 5, `-8`: 1, `-5`: 1 | `-130`: 1, `-100`: 1, `-70`: 1, `-60`: 1, `-40`: 3, `+20`: 3, `+50`: 1, `+80`: 1, `+110`: 3, `+1430`: 1 | 3 |
| 2026-27 (partial) | `-10`: 302, `0`: 16 | `-12`: 1, `-11`: 1 | `-100`: 1, `-70`: 1, `+20`: 1, `+50`: 1, `+140`: 1, `+1370`: 1, `+1430`: 1 | 31 (games not yet stored) |

The usual offsets are `-10` minutes and `0`. 153 events list more than one `commence_time` across snapshot files; usually one snapshot says the tip and another says tip+10 minutes, and both point to the same game.

Simulated events matched to exactly one game, Clippers alias applied, seasons 2023-24 / 2024-25 / 2025-26 / 2026-27:

| Window | Unique matches |
| --- | --- |
| exact (`0`) | 292 / 179 / 149 / 16 |
| +/-12 min | 1315 / 1321 / 1315 / 319 |
| +/-15 min | 1316 / 1321 / 1318 / 319 |
| +/-20 min | 1319 / 1321 / 1319 / 320 |
| +/-30 min | 1319 / 1321 / 1319 / 320 |
| +/-60 min | 1319 / 1321 / 1320 / 321 |

No window up to 60 minutes produced two candidate games for the same home/away pair, and no game was claimed by two events. Without the Clippers alias, exact matching gives 292, 179, 149. The stored match counts 274, 168, 138 differ from those exact counts by the Clippers games whose tip equals `commence_time` (18, 11, 11). The only odds team name that matched no database full name or abbreviation was `Los Angeles Clippers` (283 appearances).

## Tolerance

`TIP_MATCH_TOLERANCE` is 15 minutes. A candidate matches when the absolute difference between `games.tip_utc` and `commence_time` is at most 15 minutes, the home and away names match, and exactly one game remains.

Fifteen minutes covers the usual `-10` and `0` offsets, and the nearby cluster from `-15` through `0` (`-15`, `-14`, `-12`, `-11`, `-8`, `-5`, `-4`). The next measured step is `+20`, then `+50` and hour-scale postponement shifts. Those stay unmatched. A +/-20 minute window would pick up the rare `+20` rows, and the simulation did not show a second candidate inside 60 minutes, but the bound stays at the usual cluster so a later schedule change of 20 minutes or more cannot attach a different tip. If two games for the same home/away pair both fall inside 15 minutes, the matcher still returns no id.

## Aliases

One alias: `Los Angeles Clippers` → `LA Clippers`. It is applied only in team-token comparison. `normalize_name` is unchanged, so player matching, coverage pair keys, and bookmaker classification stay the same. No other team alias was added. `Los Angeles Lakers` still does not match a stored `LA Lakers` label.

## Point-in-time rule

`available_at` and `observed_at` remain the snapshot clock (`body.timestamp`, else `visible_time`). The snapshot point remains the file or envelope label (`12h`, `6h`, `3h`, `1h`). Parse still rejects a snapshot whose clock is after `commence_time`.

The stored tip is usually 10 minutes before `commence_time`. A snapshot between those two clocks would pass the parse check and, after the wider match, could have been stored as a pre-game row. After a game id is resolved, the importer now drops that id when `available_at` is after `games.tip_utc`. The snapshot is then unmapped and is not inserted into `odds_raw`.

## Tests

Red, before the matcher change, `uv run pytest packages/odds_history/tests/test_game_matching.py`: 4 failed, 4 passed.

- `test_tip_ten_minutes_before_commence_matches`: `None == 11`
- `test_two_candidates_inside_the_window_stay_unmatched`: exact tip `22` was chosen
- `test_los_angeles_clippers_matches_la_clippers_at_home_and_away`: `None == 31`
- `test_post_tip_snapshot_is_not_treated_as_pregame`: the `-10` minute game did not match, so the pre-tip snapshot had `game_id` `None`

Green, after the change: those 8 tests pass. Full suite on this branch: see Verification.

Covered cases: tip 10 minutes before commence matches; exact tip still matches; a tip 16 minutes early and a tip 20 minutes late do not match; two candidates inside the window stay unmatched; Los Angeles Clippers matches LA Clippers at home and away; Lakers and Celtics names are unchanged; swapped home/away does not match; a snapshot after the stored tip is not a pre-game row.

## Verification

Local Postgres 16.16. `PGHOST=127.0.0.1`, `PGPORT=5432`, `PGUSER=sports`, `PGDATABASE=sports_lab`. The password stayed in the environment.

| Command | Result |
| --- | --- |
| `uv run pytest` | 919 passed, 1 xfailed |
| `uv run ruff check .` | All checks passed |
| `uv run ruff format --check .` | 235 files already formatted |
| `uv run python scripts/check_no_data.py .` | Data guard check passed |

Baseline on `9d7f802` was 911 passed, 1 xfailed. The eight new tests account for the increase.

`match_game_id` on synthetic candidates: `-10` minute tip → `11`; exact tip → `12`; Clippers alias → `31`; two candidates → `None`.

Importer against a scratch local database and a synthetic snapshot directory: `-10` minute Celtics/Knicks → `100`; exact tip → `300`; Clippers → `200`; two candidates → `None`; snapshot at 00:05 with tip 00:00 and commence 00:10 → `None`. Stored `games.tip_utc` for game 100 stayed `2024-11-13T00:00:00+00:00`. The scratch database was dropped. Production RDS and S3 were not used.

## Blast radius

- `match_game_id` is defined and called in `importer.py`. Tests call it directly. `PostgresResolver.resolve_game` is the production path.
- `_same_team` is used only by `match_game_id`.
- `normalize_name` is unchanged. Callers: bookmaker classification in `books.py`, player matching in `importer.py`, coverage pair keys in `coverage.py`.
- `packages/backtest/src/backtest/cli.py` calls `PostgresResolver.resolve_game`, so historical event maps pick up the new window and the Clippers alias. Backtest code was not edited. That map path does not apply the post-tip drop in `_resolve`; parse still rejects a clock after `commence_time`.
- Median builder, coverage reports, and stored tip times were not changed.
- Nothing outside `packages/odds_history` was edited except this task summary.
