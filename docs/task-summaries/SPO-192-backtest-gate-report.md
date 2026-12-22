# SPO-192: Backtest and go-live gate report

## Summary

`packages/backtest` builds the 40-combo gate: the ten markets in `db.constants.MARKETS` (`pts`, `reb`, `ast`, `fg3m`, `stl`, `blk`, `pr`, `pa`, `ra`, `pra`) times the four snapshot points (`12h`, `6h`, `3h`, `1h`). Each combo is scored on its own. The package writes one `market_gate` row per combo and a `gate.json` file that matches `gateReportSchema` in `apps/web/src/lib/schema.ts`. The report is written to a caller-chosen output directory. `backtest-output/` is gitignored. Writing the report does not publish `/data/v1/public/gate.json`, does not change `apps/web` gating, and does not set `prediction_snapshots.gate_open`.

The live historical backtest was **not** run. This environment has no historical odds-history dump and no labeled season predictions for a live exam. Tests use small synthetic fixtures. No hit rate, MAE, or CLV number in this note comes from a live season.

This note is the SPO-192 progress record. Feature work does not add or edit `docs/progress.md`.

## Decisions

| Topic | Choice |
| --- | --- |
| `n` | Count of recommendations. A recommendation is a row with a line whose prediction is strictly above or below that line. Pushes stay in `n`. `market_gate.n` uses the same count. |
| `n >= 500` | "About 500" is implemented as `n >= 500`. |
| `prediction == line` | Cannot be labeled over or under. Left out of recommendations, hit rate, CI, and MAE. Counted in `n_equal_line`. |
| Push | `actual == line`. Left out of the hit-rate numerator and denominator. Still a recommendation if the prediction is not equal to the line. Pushes stay in MAE. |
| Label | Over when `prediction > line`, under when `prediction < line`. No edge threshold. v1 predictions are one number. |
| CI | Reuses `models.metrics.score_predictions` `ci_low`: date-clustered bootstrap, 400 draws, nearest-rank 5th percentile, seed default 0. No Holm or other multiple-comparison correction. Pass requires `ci_low > 0.524`. Equal-line rows are already left out of that hit-rate path. |
| MAE | Compared with `player_target_mean_10`. Pass requires `mae < naive_mae` (strict). Gate MAE and naive MAE use recommendations only. A row with `prediction == line` is not a pick, so its error does not move the gate. QA's probe is the reason: 500 recommendation hits passed; adding 10 equal-line rows with large error kept `n=500` and, under the old every-row MAE, made MAE `0.186` vs naive `0.100` and failed the combo. After this change those 10 rows leave MAE unchanged and the combo still passes. |
| Close | Latest available pre-tip median for the same game, player, and market. Snapshot order is `12h`, `6h`, `3h`, `1h`, so `1h` is last when present. If `1h` is missing, the latest remaining pre-tip snapshot is the close. A missing close is excluded from CLV and counted. |
| CLV sign | Over: `close - pick`. Under: `pick - close`. Positive means the close moved with the pick. Report mean CLV and share of picks with CLV `> 0`. |
| Gate season | Selection is walk-forward through `2024-25` via `run_walk_forward_selection`. Hit rate needs historical lines (`2023-24` and `2024-25` for selection). `2025-26` is the holdout exam, run once. A second call returns `retest_count` from `count_holdout_runs` and does not refit. |
| Regrade | A correction is accepted when the America/New_York date of `corrected_at` is the game date or within the next 30 calendar days. The timestamp's own zone is not used. Later corrections are ignored and counted. Accepted corrections are recorded on the result and scores are recomputed. |
| Lines | Read `odds_median` rows with `available_at` strictly before `tip_utc`, or parse raw JSON with bookmakers at `body.data.bookmakers` through `odds_history.importer.parse_snapshot` and `odds_history.median_builder` / `db.median`. A group with no BDL-overlap book is skipped and counted, matching `build_historical_medians`. A malformed snapshot is skipped and counted. One bad group or file does not abort the batch. |
| Assembler | `assemble_scored_rows` joins labeled predictions to the snapshot median, sets the close with `closing_line()`, and keeps the last-10 naive already stored on the labeled row. `run_gate_pipeline` then calls `build_combo_results` and `write_gate_outputs`. |
| CLI | `python -m backtest` runs that pipeline when predictions plus a raw odds directory, or predictions plus database lines, are present. Raw files are read recursively as `<season>/<event_id>/T-12h.json` and the other snapshot names. `_events` caches are skipped. Game and player maps come from `--game-id` / `--player-id`, from `--game-map` / `--player-map` JSON files, or from the database through the existing importer resolver. Missing inputs print that the live backtest was not run and exit 0. Bad arguments and a database error exit non-zero. The command does not invent scores. |

## TDD

Tests were written first. The package did not exist yet. `.venv/bin/pytest packages/backtest/tests --tb=line -q` collected 0 items and reported:

```
ERROR collecting packages/backtest/tests/test_clv.py
...
E   ModuleNotFoundError: No module named 'backtest'
...
!!!!!!!!!!!!!!!!!!! Interrupted: 7 errors during collection !!!!!!!!!!!!!!!!!!!!
============================== 7 errors in 2.58s ===============================
```

Exit code 2. `uv run pytest` could not start at that moment because `packages/backtest` matched the workspace glob and had no `pyproject.toml`.

After the package, `uv run pytest packages/backtest/tests` reported 24 passed.

QA follow-up tests were also written first. The red run then failed on the MAE probe (`mae=0.18627`), on `InsufficientBdlOverlap`, on a malformed snapshot, on a line stamped at tip, on the New York regrade date, on CLI database errors exiting 0, and on a missing assembler module.

After the QA fixes, `uv run pytest packages/backtest/tests` reported 37 passed. After the nested-file and map-file follow-up, the same command reported 41 passed.

## Mutation checks

Each change was applied, the named test was run, then the original code was restored.

1. Include pushes in the hit-rate denominator. `test_pushes_are_left_out_of_hit_rate_but_count_as_recommendations` failed: `assert 3 == 2` on `n_decided`.
2. Raise the CI bar to `0.99875` (Holm-like for 40 combos). `test_ci_threshold_is_uncorrected_break_even` failed: `assert 0.99875 == 0.524`. A second mutation that left the constant at `0.524` but required `ci_low > 0.99875` in `combo_passed` failed the same test: `combo_passed(borderline)` with `ci_low=0.525` was false.
3. Flip the MAE comparison to `mae > naive_mae`. `test_combo_passes_only_when_all_three_rules_hold` failed: a 500-row passing combo returned `passed is False`.
4. Drop the `n >= 500` check. The same test failed: a 499-row combo returned `passed is True`.
5. Score MAE on every row, including `prediction == line`. `test_gate_mae_ignores_prediction_equal_to_line_rows` failed: `mae` was `0.18627450980392157`.
6. Let `InsufficientBdlOverlap` escape `medians_from_raw_payloads`. `test_non_overlap_group_is_skipped_and_counted` failed with that error.
7. Let a malformed snapshot abort the batch. `test_malformed_snapshot_is_skipped_and_counted` failed with `SnapshotParseError`.
8. Drop `available_at < tip_utc`. `test_load_lines_from_db_drops_lines_at_or_after_tip` failed: `assert 2 == 1`.
9. Use the timestamp's own date in the regrade window. `test_regrade_window_uses_america_new_york_date` failed: `n_accepted` was 0.
10. Return 0 on a database connection error. `test_cli_database_error_exits_nonzero` in `test_backtest_cli.py` failed: `assert 0 != 0`.
11. Skip `closing_line` in the assembler. `test_assembler_uses_snapshot_line_and_closing_line` failed: `close_line` was `None`.
12. Skip the file pipeline in the CLI. `test_cli_runs_pipeline_from_predictions_and_raw_odds` in `test_backtest_cli.py` failed because `gate.json` was missing.

After restore, the 37 backtest tests passed.

## Checks

```
uv sync --frozen
uv run ruff check .
uv run ruff format --check .
uv run pytest
uv run python scripts/check_no_data.py .
```

The first-turn full suite collected 863 items and reported `862 passed, 1 xfailed`. After the QA fixes, `uv run pytest` collected 876 items and reported `875 passed, 1 xfailed` in 22.85s. After the nested-file and map-file follow-up, `uv run pytest` collected 880 items and reported `879 passed, 1 xfailed` in 23.77s. Postgres 16 was local. The password stayed in the environment. Node checks were not required: `apps/web` was not modified.

## Blast radius

`market_gate` is created in migration `0001` and written by this package. Schema tests insert rows; they do not drive the site. The frontend loads `/data/v1/public/gate.json` through `loadGate`. `openMarkets` ignores the gate and returns all ten markets. `picks-board.tsx` still says every market stays on the board. The dispatcher does not read `market_gate`. The prediction writer sets `gate_open` only from a caller-supplied map and defaults to false. This change does not call that writer and does not update `gate_open`.

## Leakage

Features stay on the labeled row from `models.dataset.build_labeled_rows`, which builds features at a cutoff strictly before tip. The pick line is the median for that snapshot, and a database line is used only when `available_at` is strictly before tip. The close is used only after the fact for CLV, not as a model input. Holdout `2025-26` is excluded from walk-forward selection.

## Caveats

* The live 40-combo exam was not run. Do not treat any test fixture hit rate as a season result.
* `ci_low` is `0.0` when decided rows are under 8 or fewer than two dates exist, matching `models.metrics`. A combo under 500 recommendations already fails `n`.
* The CLI refuses to invent a gate when predictions or lines are missing. A file run writes `gate.json` and the evidence file. `market_gate` rows are written when the CLI has a database connection.
* Regrade records live on the returned result. There is no new regrade table; `market_gate` schema is unchanged.
* `docs/progress.md` is not part of this change.
