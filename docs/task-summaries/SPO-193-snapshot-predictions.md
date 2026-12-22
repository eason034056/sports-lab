# SPO-193: Four-snapshot prediction writer

## Contract for the prediction JSON publisher (NEW-15)

Read `prediction_snapshots`. The primary key is `(game_id, player_id, market, snapshot_point, tip_utc)`.

| Column | Meaning |
| --- | --- |
| `game_id`, `player_id` | The game and the player. |
| `market` | One of `pts`, `reb`, `ast`, `fg3m`, `stl`, `blk`, `pr`, `pa`, `ra`, `pra`. The table has no market check. The writer checks the name against `db.constants.MARKETS`. |
| `snapshot_point` | `12h`, `6h`, `3h`, or `1h`. |
| `tip_utc` | The tip stored with this row. It can differ from `games.tip_utc` after a postponement. |
| `as_of` | The scheduled snapshot instant, `tip_utc` minus 12, 6, 3, or 1 hours. It is not the wall clock of the job. |
| `model_version` | The registry version that produced `prediction`. One version per `(game_id, market, tip_utc)` across players and the four points. The version's market is that row's market. |
| `prediction` | One finite float. There is no `p_over` column and the writer does not return one. |
| `line` | The `odds_median` row for the same snapshot point and tip. It is accepted when `available_at <= now` and `available_at < tip_utc`, including a live stamp a few minutes after the scheduled instant. NULL when no such median exists. |
| `edge` | `prediction - line` when `line` is present, using the prediction stored on the row. NULL when `line` is NULL. The two are NULL together. |
| `gate_open` | Whether that `(market, snapshot_point)` passed the gate report. It is false until SPO-192 exists. It does not hide the row and does not control display. A later lookup can set the flag without changing which rows a publisher reads. |
| `status` | `active` for the current tip. `superseded` for an older tip, or for a tip that was current and then moved. Publishers should read `active` rows for the current tip. |

A rerun does not insert a second row for a primary key that already exists, and does not change a stored `prediction`, `model_version`, or `as_of`. A player who newly enters the home or away roster can add rows. A stored NULL `line` is filled once, together with `edge`, when the median for that same snapshot point and tip is present. A stored non-NULL `line` is left unchanged. A tip change does not delete rows. Rows for the previous tip become `superseded` and are not filled. If the game returns to a tip that was already stored, those rows become `active` again, and a NULL line on that tip can then be filled.

## Writer

`write_snapshot_predictions(conn, game_id, snapshot_point, *, now, store, gate=None)` uses a dict-row connection. `now` is timezone-aware. The call writes nothing when the scheduled `as_of` is after `now`, and nothing when `now` is at or after tip.

Features are read at the scheduled `as_of`. Games and box scores need `available_at <= as_of`. Prior games also need `tip_utc` before the target tip. The injury report comes from `select_injury_report_as_of`, so `published_at_et <= as_of`. The median line is the `odds_median` row for the same snapshot point and the game's current tip, accepted when `available_at <= now` and `available_at < tip_utc`. A median the live job stamped a few minutes after the scheduled instant is kept. A median for a different snapshot point is ignored, and a stamp after `now` is ignored. The line is not a model input.

`build_features` still returns only rows that have a visible median. `build_roster_features` is the separate path. Its default universe is every player whose current `players.team_id` is the home or away team of the game. That is the current team id, not a historical roster. Players on that roster are scored for all ten markets even when they have no line. A player who has a visible median but whose team is neither club is scored only for the markets that have a line. `extra_player_ids` is how the writer adds those quoted players. It is not part of the no-line universe.

The prop line never enters the feature matrix. The writer calls `features.assert_line_free` on the feature names. The line is used only for `edge`. Combo models with `sum_components` receive `component_features` the same way `models.dataset` builds them for labeled rows: one feature map per component market, copied from the component's own point-in-time vector.

`gate` is an optional map of `(market, snapshot_point)` to bool. A missing key is false. Every player in that market still gets a row.

The first written snapshot for `(game_id, market, tip_utc)` pins `model_version`. The later points reuse it, even if a newer live model is promoted in between. If no row exists yet, the writer uses the `live` version for that market. If the market has no `live` version, it raises `NoLiveModelError` and writes nothing for the call.

When stored tips differ from the current `games.tip_utc`, one transaction sets `status = 'superseded'` on the other tips and inserts every snapshot point whose scheduled `as_of` has arrived. When the current tip was stored and later superseded, those rows are set back to `active` instead of being inserted again, and the other tips are superseded. The writer never `DELETE`s from `prediction_snapshots`. Inserts use `ON CONFLICT DO NOTHING` on the primary key. On a rerun of a due point, and on the points a tip-change call writes for the current tip, a NULL `line` is filled with the accepted median and `edge` is the stored `prediction` minus that line. That update does not change `prediction`, `model_version`, `as_of`, `gate_open`, or `status`.

## Migration 0005

`0005_prediction_line_nullable` revises `0004_bdl_opening_props`. It drops `NOT NULL` on `prediction_snapshots.line` and `prediction_snapshots.edge`. The finite checks remain and allow NULL (`line IS NULL OR (...)`, and the same for `edge`). `prediction_snapshots_edge_null_iff_line` requires `edge` to be NULL exactly when `line` is NULL. Downgrade restores `NOT NULL` only when no NULL rows exist. If any NULL row exists, downgrade raises `NULL rows exist` and does not delete rows.

## Mutation check

Restoring `available_at <= as_of` on the median query made four tests fail: `test_late_information_does_not_change_the_prediction`, `test_median_stamped_after_the_scheduled_instant_is_stored`, `test_rerun_fills_a_null_line_without_a_new_row`, and `test_restored_tip_fills_a_null_line_and_the_old_tip_stays_empty`. Ten tests in that file still passed. Skipping the NULL-line fill made `test_rerun_fills_a_null_line_without_a_new_row` and `test_restored_tip_fills_a_null_line_and_the_old_tip_stays_empty` fail, and the other twelve passed. The `now` and tip filter and the fill were put back after those runs.

## Checks

`uv sync --frozen`, `uv run ruff check .`, `uv run ruff format --check .`, and `python3 scripts/check_no_data.py .` passed. `uv run pytest` reported 838 passed and 1 xfailed. Postgres 16 was local (`PGHOST=127.0.0.1`, `PGPORT=5432`, `PGUSER=sports`, `PGDATABASE=sports_lab`). The password stayed in the environment.
