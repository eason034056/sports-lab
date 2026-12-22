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

## Follow-up: where the memory went

The OOM was not the archive. Games, box scores, and players for 7,200 games fit in a few hundred megabytes. The batched builder returned every roster row, and `build_labeled_rows` indexed all of them. On this archive that is 28,800 cutoffs, 160 roster players, and 10 markets: 46,080,000 roster rows. Each row held a 39-key feature dict. Three games already kept 19,200 of those rows.

`build_labeled_rows` now consumes one cutoff at a time and drops that batch after it copies the labeled players. Feature values sit in `FeatureMap`, one `array('d')` of 39 floats, instead of a dict. Combo rows reuse the component maps. The per-cutoff builder and the point-in-time rule are unchanged. The locked split is unchanged. The betting line stays out of `features`.

The 12-cutoff sample was measured again on the same archive after this change: 2.783330327000158 seconds, 19,200 rows, peak RSS 366.37890625 MB. Those 19,200 batched rows still matched `build_roster_features`.

The streamed full cutoff build finished: 28,800 cutoffs, 46,080,000 feature rows, 3174.8287167820004 seconds, peak RSS 507.53125 MB, peak live roster rows 1,600.

`build_labeled_rows` on the same archive finished: 5,760,000 labeled rows, 3204.0624189269993 seconds, peak RSS 7834.51953125 MB.

`python -m models predict-history` on that archive finished with variant `pooled.mean.direct.box_only`: exit 0, 960,000 prediction rows, 4112.79333165 seconds, peak RSS 8271.07421875 MB. The default CLI still scores all 16 variants; this run used one variant.

## Changes

| Path | Role |
| --- | --- |
| `packages/features/src/features/builder.py` | Advance visible roster history with `as_of`; cache team totals; yield one cutoff at a time |
| `packages/features/src/features/contract.py` | Compact `FeatureMap` for the 39 feature values |
| `packages/features/tests/test_cutoff_batch_speed.py` | Equality, leakage, and no-rescan tests |
| `packages/models/src/models/dataset.py` | Build labeled rows from one cutoff batch at a time |
| `packages/models/src/models/contract.py` | Store complete labeled feature maps as `FeatureMap` |
| `packages/models/tests/test_labeled_memory.py` | Labeled rows do not retain every roster row |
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

## Follow-up RED

Test commit `65a5668`, before the memory fix.

```
uv run pytest packages/models/tests/test_labeled_memory.py --tb=short
1 failed in 0.72s
```

The labeled builder kept every roster row. Peak live `RosterFeatureRow` objects were 192 on 8 games, 4 snapshots, and 6 players.

```
assert 192 <= (6 * 2)
```

## Follow-up GREEN

After streaming each cutoff and compacting feature maps:

```
uv run pytest packages/models/tests/test_labeled_memory.py packages/features/tests/test_cutoff_batch_speed.py --tb=line -q
4 passed in 0.92s
```

## Follow-up mutation check

`build_labeled_rows` was changed to `list(...)` every cutoff batch before labeling. The memory test failed again: `assert 192 <= (6 * 2)`. The streaming loop was restored, and the same 4 tests passed.

## Verification

Postgres 16. Local role and database match `.github/workflows/ci.yml`.

```
uv sync --frozen
# Audited 74 packages

uv run ruff check .
# All checks passed!

uv run ruff format --check .
# 236 files already formatted

uv run pytest
# 915 passed, 1 xfailed in 25.51s

python3 scripts/check_no_data.py .
# Data guard check passed
```

The xfail is the existing `packages/db/tests/test_qa_probe_pr5.py::test_core_tables_carry_a_league_key`.

## Callers

`models.dataset.build_labeled_rows` consumes `iter_roster_features_for_cutoffs` and keeps labeled rows only. `build_roster_features_for_cutoffs` still returns the full tuple for callers that ask for every roster row. Snapshot prediction writing still uses `build_roster_features` for one game. Both keep the same public results.
