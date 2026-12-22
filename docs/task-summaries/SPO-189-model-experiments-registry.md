# SPO-189: Model experiments, registry, and ledger

## Summary

`packages/models` trains a single finite float per row for every full-game market in `db.constants.MARKETS`: `pts`, `reb`, `ast`, `fg3m`, `stl`, `blk`, `pr`, `pa`, `ra`, `pra`. The approved families are `lightgbm`, `xgboost`, and `catboost`. There is no probability-of-over output.

The prop line, odds, price, vig, book, vendor, and edge stay out of the feature matrix. `fit_model` and `predict` call `features.assert_line_free` on the raw feature names and on the designed column names. A banned token raises `ValueError`. The line is used only when scoring: `edge = prediction - line`, and a hit is the same side of the line. The break-even hit rate recorded in metrics is `0.524`. It is not a selection input.

## Variant grid

`ALL_VARIANTS` is a tuple of 16 frozen `VariantSpec` values. The loops are `time_point_mode`, then `objective`, then `combo_mode`, then `include_game_context`. The id is `{time}.{objective}.{combo}.{game_context|box_only}`. The first id is `pooled.mean.direct.box_only`. The last is `per_snapshot.median.sum_components.game_context`.

| Axis | `False` / first | `True` / second |
| --- | --- | --- |
| `time_point_mode` | `pooled`: one model, plus numeric `snapshot_hours_before_tip` (`12`, `6`, `3`, `1`) | `per_snapshot`: one model per `snapshot_point` present in the training rows |
| `objective` | `mean`: squared error | `median`: absolute error |
| `combo_mode` | `direct`: train on the market total | `sum_components`: for a combo with more than one component, predict each component and add; a one-column market still trains one direct model |
| `include_game_context` | box, schedule, team, and injury columns from `FEATURE_NAMES` | also `game_context_available`, `game_spread_home`, `game_total_points` |

Game context is an optional map keyed by `game_id`. A missing game is `(0.0, 0.0, 0.0)`, including `game_context_available`. A present game defaults `game_context_available` to `1.0` unless the map sets it. The column names do not contain a banned token.

Known hyperparameters are `n_estimators`, `max_depth`, `learning_rate`, `random_state`, `min_child_samples`, `num_leaves`, `subsample`, `colsample_bytree`, `reg_lambda`, `reg_alpha`, and `l2_leaf_reg`. An unknown name raises `ValueError`. Tests pass small trees. Training uses the library's own booster API, one thread, and a fixed seed. `num_leaves` is applied on LightGBM. CatBoost refuses a matrix where every column is constant.

## Artifacts

`LocalArtifactStore(base_dir)` writes under that directory and returns a `file://` URI. By default it refuses a `base_dir` inside a git worktree. `S3ArtifactStore` takes an object with `put_object` and `get_object` and returns `s3://bucket/prefix/key/manifest.json`. Tests inject a fake client. No live cloud credentials are required.

Each bundle is the library's text format plus `manifest.json`:

| Family | File |
| --- | --- |
| LightGBM | `model.lgb.txt` |
| XGBoost | `model.xgb.json` |
| CatBoost | `model.cbm.json` |

`per_snapshot` files live under `snapshots/{point}/`. `sum_components` files live under `components/{market}/`. Both axes nest as `components/{market}/snapshots/{point}/`. The manifest stores `schema_version` 1, the version, market, family, variant, feature names, the SHA-256 of the canonical JSON name list, `trained_through`, `code_sha`, hyperparameters, sub-model paths, and a SHA-256 for every model file. `load_model` checks the schema, the name hash, and every file hash. A mismatch raises `ArtifactIntegrityError`. Restored predictions match the pre-save model within `1e-6`.

## Registry and ledger

Both tables already exist in `packages/db/migrations/sql/0001_upgrade.sql`. This package does not change the migration.

`register_model`, `get_model_version`, `list_model_versions`, `promote_model_version`, `retire_model_version`, and `load_registered_model` use `model_versions`. Market, family, and status (`candidate`, `live`, `retired`) are checked in Python before the insert. Metrics must be finite. A duplicate version raises `ValueError`. Promoting a version to `live` retires any other `live` row for that market inside `conn.transaction()`. A failed update rolls the retire back. Another market can stay `live`. `load_registered_model` reads `s3_uri` and restores the bundle. The column stores either a `file://` or an `s3://` URI.

`record_experiment_run`, `get_experiment_run`, `list_experiment_runs`, and `count_holdout_runs` use `experiment_ledger`. `ladder_step` is the variant id. `ewma` is a JSON object with the variant, market, hyperparameters, feature hash, train seasons, eval season, experiment id, candidate index, and family. `half_life_years` may be null or any finite float, including zero and a negative number, matching the table check. `CandidateSpec` still requires a positive finite half-life when a weight is requested. `split` is `walk_forward_val` or `holdout_test`. `count_holdout_runs` counts `holdout_test` rows whose JSON `experiment_id` and `market` match. The table has no experiment-id column.

## Labeled rows

`build_labeled_rows(conn, points=None, markets=None, skip_zero_minutes=True)` calls `features.build_features(conn, as_of)`. `conn` must yield dict rows.

When `points` is omitted, each cutoff is a distinct `(game_id, snapshot_point, available_at)` from `odds_median` with `available_at` strictly before `games.tip_utc`. An explicit `EvalPoint` with `as_of` at or after tip raises `ValueError`.

After the feature row exists:

* no `player_game_stats` row for that player and game: dropped
* `skip_zero_minutes` and `min == 0`: dropped
* any component in `MARKET_COMPONENTS` is null: dropped, and a null is not stored as zero

`actual` is the sum of the components. `line` is copied from the feature row and is not a feature. Combo rows also carry `component_features` for `pts`, `reb`, and `ast` when the market has more than one component.

## Walk-forward and holdout

`run_walk_forward_selection` drops every row whose season year is greater than `validation_end_season` (`2024-25` by default), including `holdout_season` (`2025-26`). For each remaining season that has an earlier season and at least one labeled row, each `CandidateSpec` is fit on `season < s_val` and scored on `s_val`. A half-life sets weight `0.5 ** (gap_years / half_life_years)` against `s_val`. When the half-life is null, no sample weight is passed.

Each fold is written with `split='walk_forward_val'` and run id `{experiment_id}:{market}:{index}:{season}:walk_forward_val`.

`choose_winner_index` uses only those out-of-sample metrics. Seasons are averaged with equal weight, not by row count:

1. highest mean `ci_low`
2. highest mean `hit_rate`
3. lowest mean `mae`
4. lowest candidate index

`score_predictions` computes `mae`, `rmse`, and `naive_mae` on every row. `naive_mae` uses `player_target_mean_10`. A push (`actual == line` or `prediction == line`) is left out of `hit_rate` only. `ci_low` resamples `game_date_et` clusters 400 times with NumPy's Generator and takes the nearest-rank 5th percentile. If decided rows are under 8, or fewer than two dates exist, `ci_low` is `0.0`. `beat_naive_mae` is `mae < naive_mae`. `beat_breakeven` is `hit_rate > 0.524`. Neither flag chooses `H*`.

`run_holdout_evaluation` raises `HoldoutAlreadyEvaluatedError` before fitting when a `holdout_test` row already exists for that experiment and market. Otherwise it trains `H*` on seasons at or before the validation end (weights, if any, use the holdout season as the reference), scores the holdout season once, and saves the bundle. The write transaction takes `pg_advisory_xact_lock(hashtextextended('experiment_ledger:holdout:' || experiment_id || ':' || market, 0))`, checks the count again, writes `split='holdout_test'` (`run_id` `holdout:{experiment_id}:{market}`), and registers `status='candidate'`. A concurrent second caller waits on that lock and then raises `HoldoutAlreadyEvaluatedError` instead of a primary-key error. Walk-forward fits are not registered.

## Checks

RED commit `9f239b2`, before `packages/models/pyproject.toml` existed. `uv run pytest` could not start because the workspace member had no project file. The venv pytest reported:

```
.venv/bin/pytest packages/models/tests --tb=line -q
collected 0 items / 7 errors
ModuleNotFoundError: No module named 'models'
7 errors in 0.53s
```

Exit code 2.

After the package, the workspace dependency, the pytest path, and `uv.lock`:

```
uv sync --frozen
uv run ruff check .
uv run ruff format --check .
uv run pytest
python3 scripts/check_no_data.py .
```

`uv run pytest` collected 781 items: 780 passed, 1 xfailed. The models tests are 36 of those passes, including two connections racing `promote_model_version` and two connections racing the holdout write. The data guard exited 0. Model files in tests are written under `tmp_path`.

The leakage tests mutate `2025-26` and then `2024-25` and require the earlier fold predictions and metrics to match byte for byte. The overfit test requires the candidate with the lower training error to lose when its validation `mae` is worse and `ci_low` and `hit_rate` tie. A second holdout call raises before another registration.

## Caveats

* One `live` row per market is enforced inside the promote transaction and inside `register_model` when `status` is `live`. Both take `pg_advisory_xact_lock(hashtextextended('model_versions:' || market, 0))` before retiring the previous live row. The migration has no partial unique index.
* Holdout identity is the JSON pair `(experiment_id, market)`, not its own column. The holdout write locks that pair with `pg_advisory_xact_lock` before inserting.
* `ci_low` is `0.0` on a small sample, so a short fold does not outrank a longer one on the bound alone.
* A `per_snapshot` model exists only for snapshots seen in training. Predicting an unseen snapshot raises.
* CatBoost cannot train when every feature column is constant.
* The ledger accepts a non-positive finite `half_life_years`. `CandidateSpec` and the recency weight do not.
* Internal validation models are not inserted into `model_versions`. Only the holdout fit is registered, and it is registered as `candidate`.
