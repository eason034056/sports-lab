# SPO-192: Backtest and go-live gate report

## Summary

`packages/backtest` builds the 40-combo gate: the ten markets in `db.constants.MARKETS` (`pts`, `reb`, `ast`, `fg3m`, `stl`, `blk`, `pr`, `pa`, `ra`, `pra`) times the four snapshot points (`12h`, `6h`, `3h`, `1h`). Each combo is scored on its own. The package writes one `market_gate` row per combo and a `gate.json` file that matches `gateReportSchema` in `apps/web/src/lib/schema.ts`. The report is written to a caller-chosen output directory. `backtest-output/` is gitignored. Writing the report does not publish `/data/v1/public/gate.json`, does not change `apps/web` gating, and does not set `prediction_snapshots.gate_open`.

The live historical backtest was **not** run. This environment has no migrated `odds_median` table and no box-score rows (`uv run python -m backtest` reported `relation "odds_median" does not exist`). Tests use small synthetic fixtures. No hit rate, MAE, or CLV number in this note comes from a live season.

## Decisions

| Topic | Choice |
| --- | --- |
| `n` | Count of recommendations. A recommendation is a row with a line whose prediction is strictly above or below that line. Pushes stay in `n`. `market_gate.n` uses the same count. |
| `n >= 500` | "About 500" is implemented as `n >= 500`. |
| `prediction == line` | Cannot be labeled over or under. Left out of recommendations and counted in `n_equal_line`. |
| Push | `actual == line`. Left out of the hit-rate numerator and denominator. Still a recommendation if the prediction is not equal to the line. |
| Label | Over when `prediction > line`, under when `prediction < line`. No edge threshold. v1 predictions are one number. |
| CI | Reuses `models.metrics.score_predictions` `ci_low`: date-clustered bootstrap, 400 draws, nearest-rank 5th percentile, seed default 0. No Holm or other multiple-comparison correction. Pass requires `ci_low > 0.524`. |
| MAE | Compared with `player_target_mean_10`. Pass requires `mae < naive_mae` (strict). MAE uses every scored row, matching `score_predictions`. |
| Close | Latest available pre-tip median for the same game, player, and market. Snapshot order is `12h`, `6h`, `3h`, `1h`, so `1h` is last when present. If `1h` is missing, the latest remaining pre-tip snapshot is the close. A missing close is excluded from CLV and counted. |
| CLV sign | Over: `close - pick`. Under: `pick - close`. Positive means the close moved with the pick. Report mean CLV and share of picks with CLV `> 0`. |
| Gate season | Selection is walk-forward through `2024-25` via `run_walk_forward_selection`. Hit rate needs historical lines (`2023-24` and `2024-25` for selection). `2025-26` is the holdout exam, run once. A second call returns `retest_count` from `count_holdout_runs` and does not refit. |
| Regrade | A correction is accepted when its date is the game date or within the next 30 calendar days. Later corrections are ignored and counted. Accepted corrections are recorded on the result and scores are recomputed. |
| Lines | Read `odds_median`, or parse raw JSON with bookmakers at `body.data.bookmakers` through `odds_history.importer.parse_snapshot` and `odds_history.median_builder` / `db.median`. |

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

## Mutation checks

Each change was applied, the named test was run, then the original code was restored.

1. Include pushes in the hit-rate denominator. `test_pushes_are_left_out_of_hit_rate_but_count_as_recommendations` failed: `assert 3 == 2` on `n_decided`.
2. Raise the CI bar to `0.99875` (Holm-like for 40 combos). `test_ci_threshold_is_uncorrected_break_even` failed: `assert 0.99875 == 0.524`. A second mutation that left the constant at `0.524` but required `ci_low > 0.99875` in `combo_passed` failed the same test: `combo_passed(borderline)` with `ci_low=0.525` was false.
3. Flip the MAE comparison to `mae > naive_mae`. `test_combo_passes_only_when_all_three_rules_hold` failed: a 500-row passing combo returned `passed is False`.
4. Drop the `n >= 500` check. The same test failed: a 499-row combo returned `passed is True`.

After restore, the nine gate tests passed.

## Checks

```
uv sync --frozen
uv run ruff check .
uv run ruff format --check .
uv run pytest
uv run python scripts/check_no_data.py .
```

`uv run pytest` collected 863 items and reported `862 passed, 1 xfailed` in 22.65s. Postgres 16 was local. The password stayed in the environment. Node checks were not required: `apps/web` was not modified.

## Blast radius

`market_gate` is created in migration `0001` and written by this package. Schema tests insert rows; they do not drive the site. The frontend loads `/data/v1/public/gate.json` through `loadGate`. `openMarkets` ignores the gate and returns all ten markets. `picks-board.tsx` still says every market stays on the board. The dispatcher does not read `market_gate`. The prediction writer sets `gate_open` only from a caller-supplied map and defaults to false. This change does not call that writer and does not update `gate_open`.

## Leakage

Features stay on the labeled row from `models.dataset.build_labeled_rows`, which builds features at a cutoff strictly before tip. The pick line is the median for that snapshot. The close is used only after the fact for CLV, not as a model input. Holdout `2025-26` is excluded from walk-forward selection.

## Caveats

* The live 40-combo exam was not run. Do not treat any test fixture hit rate as a season result.
* `ci_low` is `0.0` when decided rows are under 8 or fewer than two dates exist, matching `models.metrics`. A combo under 500 recommendations already fails `n`.
* The CLI refuses to invent a gate when tables are missing or empty. A full live run still needs labeled rows, walk-forward candidates, and an artifact store supplied by the caller.
* Regrade records live on the returned result. There is no new regrade table; `market_gate` schema is unchanged.
