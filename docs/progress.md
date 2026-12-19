# Progress

## SPO-192 — Backtest and go-live gate report

`packages/backtest` scores the 40 market-by-snapshot combos, writes `market_gate` rows, and writes a frontend-compatible gate report to an output directory that is not committed. The live historical backtest was not run in this environment: `odds_median` and the box-score tables were not available. Site gating is unchanged; all 40 gates stay open.
