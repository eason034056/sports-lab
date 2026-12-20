# SPO-196: Roster features for many cutoffs

## Summary

`build_roster_features_for_cutoffs` still returns the same point-in-time roster rows. History tables load once. Visible games and box scores then advance with `as_of`, so a later cutoff does not rescan every archive row. Team and opponent blocks are cached for the current visible history. The per-game function `build_roster_features` stays the reference path.

Each cutoff still sees only games, box scores, and injury reports knowable at that `as_of`. The locked split is unchanged: training from 2020-21, selection on 2023-24 and 2024-25, predictions and gate on 2025-26. The betting line stays out of `features`. `assert_line_free` is unchanged.

## Cost on `dev` at `9d7f802`

The ticket hypothesis was partly right. `history_at` did filter every loaded game, box score, and odds row again for each cutoff, then rebuilt `_History`. On a synthetic archive of 7,200 games and 144,000 box scores, one `history_at` took about 0.29 seconds. Twelve cutoffs spent most of their time in `features_for`: `_team_total` rescanned the same box scores for every player and market, and `_History` caches died when the next cutoff rebuilt history.

That sample is not the ticket's 12-cutoff sample. This environment has no historical database dump, so the ticket's 3 games, 177.85 seconds, and 21,960 rows could not be reconstructed.

## Sample timing

Synthetic sample, local throwaway Postgres, 12 cutoffs on 3 games labeled 2025-26, four snapshot points, archive of 7,200 games, 144,000 box scores, and 2,400 players. All ten markets. Output: 19,200 feature rows.

| When | Seconds |
| --- | --- |
| Before | 88.02591395399998 |
| After | 2.889884079000012 |

The same 19,200 batched rows matched `build_roster_features` for those 12 cutoffs.

## Full history

The historical production database was not available. Nothing was written to production RDS or S3.

A full synthetic cutoff build on the 7,200-game archive started, grew past 15 GB resident memory, and the kernel OOM killer stopped it after 342 seconds. It wrote no timing file. `python -m models predict-history` on that archive was not started, because labeled rows call the same batched builder.

A separate throwaway database with 24 games and 24 box scores ran `predict-history` with one variant. It finished in 0.392 seconds and wrote 160 prediction rows. That is not a full historical run.

## Changes

| Path | Role |
| --- | --- |
| `packages/features/src/features/builder.py` | Advance visible roster history with `as_of`; cache team totals |
| `packages/features/tests/test_cutoff_batch_speed.py` | Equality, leakage, and no-rescan tests |
| `docs/task-summaries/SPO-196-roster-cutoff-speed.md` | This note |

## RED

Test commit `15ee49c`, before the speedup.

```
uv run pytest packages/features/tests/test_cutoff_batch_speed.py --tb=short
2 passed, 1 failed in 0.33s
```

The equality and leakage tests already matched the old builder. The no-rescan test failed: 5 games were walked 30 times across 6 cutoffs.

```
assert 30 <= (5 * 2)
```

## GREEN

After the walk and the caches:

```
uv run pytest packages/features/tests --tb=short
34 passed in 0.93s
```

## Mutation check

Each edit was restored before the next one. The work tree then matched the speedup commit.

1. In `_RosterWalk._ingest`, skipped the `player_game_stats.available_at <= as_of` stop so later box scores entered every cutoff.

```
uv run pytest packages/features/tests/test_cutoff_batch_speed.py::test_batched_cutoffs_keep_later_rows_invisible packages/features/tests/test_cutoff_batch_speed.py::test_batched_features_equal_per_cutoff_builder --tb=line -q
FAILED test_batched_cutoffs_keep_later_rows_invisible
assert 1.0 == 0.0
FAILED test_batched_features_equal_per_cutoff_builder
2 failed in 0.28s
```

2. Dropped `extra_player_ids` on the batched path.

```
uv run pytest packages/features/tests/test_cutoff_batch_speed.py::test_batched_features_equal_per_cutoff_builder --tb=line -q
FAILED test_batched_features_equal_per_cutoff_builder
1 failed in 0.24s
```

After restore:

```
uv run pytest packages/features/tests/test_cutoff_batch_speed.py --tb=line -q
3 passed in 0.28s
```

## Verification

Postgres 16. Local role and database match `.github/workflows/ci.yml`.

```
uv sync --frozen
# Audited 74 packages

uv run ruff check .
# All checks passed!

uv run ruff format --check .
# 234 files already formatted

uv run pytest
# 914 passed, 1 xfailed in 31.57s

python3 scripts/check_no_data.py .
# Data guard check passed
```

The xfail is the existing `packages/db/tests/test_qa_probe_pr5.py::test_core_tables_carry_a_league_key`.

## Callers

`models.dataset.build_labeled_rows` is the production caller of `build_roster_features_for_cutoffs`. Snapshot prediction writing still uses `build_roster_features` for one game. Both keep the same public results.
