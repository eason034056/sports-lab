# SPO-198: 2026-27 forward-test report

## Summary

`packages/backtest` now writes a daily 2026-27 report of walk-forward hit rate and closing line value for the same 40 cells as the gate: ten markets times `12h`, `6h`, `3h`, and `1h`. Pass/fail on each cell is the latest stored `market_gate` decision. The 2026-27 numbers are supplementary evidence. Failed cells stay on the report.

The refresh command is `python -m backtest forward`. It reads recorded predictions, lines, and box scores. If a line, prediction, result, or `market_gate` row is missing, the report says so. It does not invent a result. It does not write `market_gate`, does not refit the 2025-26 holdout, and does not change what the site shows.

Tests use synthetic fixtures on a throwaway local Postgres. This environment has no production 2026-27 dump. No live season hit rate is claimed here.

## Decisions

| Topic | Choice |
| --- | --- |
| Season | Only `games.season = '2026-27'` enters the forward scores. `2025-26` stays out. |
| Pass/fail | Latest `market_gate` row per `(market, snapshot_point)`. Missing gate rows leave `passed` null and count `n_missing_market_gate`. |
| Hit rate, `n`, CI, MAE | `backtest.gate.score_combo`. Pushes stay out of hit rate. Prediction equal to the line is not a recommendation. `ci_low` is the date-clustered bootstrap. No Holm correction. |
| CLV | `backtest.clv.score_clv` and `closing_line`. Close is the latest available pre-tip median. `1h` is last. |
| Pick line | Recorded `prediction_snapshots.line` when present. If that line is null, the snapshot median is used only when `available_at <=` the snapshot `as_of` and `available_at < tip`. |
| Result | Sum of `MARKET_COMPONENTS` from `player_game_stats` when the box is visible at the report `as_of` and minutes are not zero. A missing box is counted, not filled. |
| Naive | Last-10 mean of prior games with minutes, using boxes with `available_at <=` the snapshot `as_of`. Empty history is `0.0`, matching `features.rolling.mean`. |
| Refresh | Overwrites `forward-test.json` and `forward-test-evidence.json`. `forward-test-history.json` keeps one entry per UTC `as_of` date and replaces that date on a second refresh. |
| CLI | `python -m backtest forward --output-dir ... --as-of ...`. No database settings prints that the forward test was not run and exits 0. A database error exits non-zero. |
| Exam | `assemble_scored_rows` still keeps only `2025-26`. Gate thresholds and matching rules are unchanged. |

Reuse: scoring calls `score_combo`, `score_clv`, `closing_line`, `gate_combos`, and `GATE_CI_THRESHOLD`. The pick-line join is new because live rows store the recorded line on `prediction_snapshots`, while the 2025-26 assembler reads a caller-supplied median map and keeps only `GATE_SEASON`.

## Metric definitions

| Metric | Definition | Source | Denominator | Missing |
| --- | --- | --- | --- | --- |
| `n` | Recommendations: prediction strictly above or below the pick line | `score_combo` | — | `0` when no scored rows |
| `n_decided` | Recommendations whose actual is not equal to the line | `score_combo` / `models.metrics.score_predictions` | — | `0` |
| `n_push` | Recommendations whose actual equals the line | `score_combo` | — | `0` |
| `n_equal_line` | Rows whose prediction equals the line | `score_combo` | — | `0` |
| `hit_rate` | Hits / decided recommendations. Push excluded | `score_combo` | `n_decided` | `null` when `n_decided = 0` |
| `ci_low` | Date-clustered bootstrap lower bound, seed 0, no Holm | `score_combo` → `models.metrics.score_predictions` | decided rows, clustered by `game_date_et` | `0.0` when the metric helper returns that floor |
| `mae` / `naive_mae` | Mean absolute error on recommendations, including pushes | `score_combo` | recommendation count `n` | `null` when `n = 0` |
| `mean_clv` | Mean signed CLV. Over: `close - pick`. Under: `pick - close` | `score_clv` | `n_clv` | `null` when `n_clv = 0` |
| `share_positive_clv` | Share of CLV values `> 0` | `score_clv` | `n_clv` | `null` when `n_clv = 0` |
| `n_clv` | Recommendations with a closing line | `score_clv` | — | `0` |
| `n_missing_close` | Recommendations with no pre-tip close | `score_clv` | — | counted |
| `passed` | Stored `market_gate.passed` | `market_gate` latest `decided_at` | — | `null` if that cell has no stored row |
| `gate_n` / `gate_hit_rate` | Stored exam counts | `market_gate` | exam recommendations | `null` if missing |

Leakage: a snapshot at tip minus Nh uses the prediction and line recorded for that snapshot. A median stamped after that snapshot `as_of` is not the pick. The close may use later pre-tip medians and is used only for CLV. The naive mean uses only boxes with `available_at` at or before the snapshot `as_of`. A result is scored only when the box is visible at the report `as_of`. Future tips are not scored.

## TDD

Tests were written first. `.venv` / `uv run pytest packages/backtest/tests/test_forward_report.py packages/backtest/tests/test_forward_cli.py --tb=line -q` collected 4 items and reported:

```
ERROR collecting packages/backtest/tests/test_forward_report.py
E   ModuleNotFoundError: No module named 'backtest.forward'
!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
=============================== 1 error in 2.47s ===============================
```

Exit code 2. After the implementation, `uv run pytest packages/backtest/tests/test_forward_report.py packages/backtest/tests/test_forward_cli.py` reported 22 passed.

## Mutation checks

Each change was applied, the named test was run, then the original code was restored.

1. Ignore stored `market_gate.passed`. `test_pass_fail_matches_stored_market_gate` failed: `assert False is True`.
2. Drop failed cells. `test_report_shows_all_forty_cells_including_failed_gate` failed: `assert 0 == 40`.
3. Use the close as the 12h pick line. `test_snapshot_pick_does_not_use_a_later_line` failed: `assert 30.5 == 27.5`.
4. Set the close equal to the pick line. `test_close_is_latest_pre_tip_median_and_1h_is_last` failed: `assert 27.5 == 28.5`.
5. Invent a missing result as `0`. `test_missing_result_is_reported_and_not_invented` failed: `assert 1 == 0` on `n`.
6. Append history without replacing the same day. `test_refresh_is_idempotent_and_later_day_does_not_duplicate` failed: `assert 2 == 1`.
7. Load every season. `test_2025_26_rows_stay_out_of_the_forward_report` failed: `n_games` was 1.
8. Let naive use a box stamped after the snapshot `as_of`. `test_naive_uses_only_boxes_available_at_snapshot` failed: naive stayed `26.0`.
9. Allow a median stamped after the snapshot `as_of` to be the pick. `test_line_available_after_snapshot_as_of_is_not_the_pick` failed: one scored row appeared.
10. Invent `passed=False` when `market_gate` is missing. `test_missing_market_gate_is_reported_not_invented` failed: `assert False is None`.
11. Count pushes in the hit-rate denominator inside `score_combo`. `test_forward_hit_rate_uses_gate_definitions` failed: `n_decided` was 3.
12. Count prediction equal to the line as a recommendation. The same test failed: `n` was 4.
13. Raise `GATE_CI_THRESHOLD` to `0.99875`. The same test failed: `assert 0.99875 == 0.524`.

After restore, the forward tests and `test_gate.py` passed.

## Checks

```
uv sync --frozen
uv run pytest packages/backtest/tests/test_forward_report.py packages/backtest/tests/test_forward_cli.py
uv run pytest
uv run ruff check .
uv run ruff format --check .
python3 scripts/check_no_data.py .
```

`uv run pytest` collected 951 items and reported `950 passed, 1 xfailed` in 32.39s. The xfail is the existing `packages/db/tests/test_qa_probe_pr5.py::test_core_tables_carry_a_league_key`. Postgres 16 was local. The password stayed in the environment.

A second run of the forward tests produced the same 22 passes. Refreshing the same `as_of` twice left one history day and 40 current cells.

## Blast radius

`market_gate` is read, not written. Schema tests still insert rows. The frontend still loads `/data/v1/public/gate.json` and `openMarkets` still returns every market. The prediction writer still sets `gate_open` only from a caller map. `python -m backtest` without `forward` still builds the 2025-26 gate. `assemble_scored_rows` still keeps `GATE_SEASON = "2025-26"`. Holdout helpers were not called.

Readers of tables this report reads: ingest, features, predictions, publish, dispatcher, and the existing gate CLI. Those paths were not edited. Their behavior is unchanged.

## Caveats

* The live 2026-27 database was not available. Do not treat fixture hit rates as season results.
* No schedule, cron, or workflow was added. A later job can call the refresh command.
* Nothing was written to production RDS or S3.
* `docs/progress.md` is not part of this change.

## Progress notes (for the docs PR)

SPO-198 added a 2026-27 forward-test report and `python -m backtest forward`. The report shows all 40 market and snapshot cells, copies pass/fail from the stored `market_gate` exam, and scores 2026-27 hit rate and CLV with the same gate helpers. Missing lines, predictions, results, or gate rows are counted. Refresh replaces the current files and that day's history entry. The 2025-26 exam was not rerun.
