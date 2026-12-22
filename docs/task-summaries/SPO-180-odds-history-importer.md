# SPO-180: Historical Odds JSON importer and BDL-overlap median

## What was built

`packages/odds_history` now reads the Phase A snapshot files and appends over/under rows to Postgres. The schema table for those rows is `odds_raw`. There is no `prop_line_observations` table. `odds_raw` is append-only: updates, deletes, and truncates are rejected. The importer inserts with `ON CONFLICT DO NOTHING`, so a second run does not error and does not change a stored price.

`available_at` and `observed_at` are the snapshot clock. The parser uses `body.timestamp`, then `visible_time` when the body has no timestamp. `requested_at` is not used. A file with only `requested_at` is skipped.

| Piece | Role |
| --- | --- |
| `books.py` | Maps the ten Odds API market keys onto `db.constants.MARKETS`. `player_threes` is `fg3m`. Classifies the nine BDL-overlap books. `williamhill_us` and `caesars` are both Caesars. |
| `importer.py` | Reads a local directory (default `/workspace/odds-history-raw`) or an `s3://` prefix. Pairs Over and Under. Drops milestone labels and illegal American prices. Resolves games by tip plus home/away, and players by normalized name. |
| `median_builder.py` | Calls `db.median.main_ou_median`. One overlap book is enough. An even count averages the two middle lines and rounds half up to the nearest 0.5. Non-overlap books stay in `book_count` and out of `line`. |
| `coverage.py` | Writes JSON and Markdown by season, market, and snapshot point. Refuses a path inside the git work tree. |
| CLI | `import` and `coverage` sit next to `download`. `import --dry-run` does not open Postgres. |

`db.median.main_ou_median` has no `min_bdl_overlap` argument. The minimum is hard-coded at 1. This package does not reimplement that rule.

A raw Odds API body (no envelope) is accepted. `data: null` is an empty snapshot. Event-list files under `_events` are skipped. An unmapped game or player is recorded and the rest of the batch continues.

## TDD

Tests were committed first, against modules that did not exist.

Red, `uv run pytest` on the new files:

- `test_importer.py`, `test_median_builder.py`, and `test_coverage.py` failed at collection with `ModuleNotFoundError` (`odds_history.books`, `odds_history.importer`, `odds_history.coverage`).
- `test_import_cli.py`: `import` and `coverage` were invalid choices (only `download`). The existing download dry-run test passed.
- `test_importer_postgres.py` failed with `ModuleNotFoundError: No module named 'odds_history.importer'`.

Green, after the implementation: the new files pass, and the full suite is 457 passed, 1 xfailed.

## Mutation check

Two invariants were broken on purpose, the tests went red, and the edits were reverted.

1. `betmgm` was added to the overlap map in `books.py`.
   - `test_classify_bookmaker_keeps_nine_overlap_books_and_maps_caesars` failed: `('BetMGM', True) == ('BetMGM', False)`.
   - `test_import_is_idempotent_and_median_excludes_betmgm` failed: `bdl_overlap_book_count` was 3, expected 2. BetMGM had entered the median.
   - The pure median tests that pass `bdl_overlap=False` on the observation stayed green, because they do not consult the book map.
2. `parse_snapshot` preferred `requested_at` over `body.timestamp`.
   - `test_available_at_is_the_snapshot_timestamp_not_requested_at` failed: `12:05` against the snapshot `11:57:20`.
   - The Postgres import failed the same way: stored `available_at` was `12:05`, expected `11:57:20`.

Both edits were removed. The suite was run again after the revert.

## Verification

Postgres 16.16, same variables as `packages/db/tests/conftest.py` (`PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD`, `PGDATABASE`).

| Command | Result |
| --- | --- |
| `uv run pytest` | 457 passed, 1 xfailed in 15.38s |
| `uv run ruff check .` | All checks passed |
| `uv run ruff format --check .` | 65 files already formatted |
| `uv run python scripts/check_no_data.py .` | Data guard check passed |

The xfail is the existing `test_core_tables_carry_a_league_key`.

`packages/odds_history` collected 174 tests. 25 of those are new (11 importer, 5 median, 3 coverage, 4 CLI, 2 Postgres). The previous 149 downloader, credit, and CLI tests passed. `packages/db` and `infra` passed with no source changes in those trees.

## QA round 1

The first review found six bugs. Each one now has a passing regression in `packages/odds_history/tests/test_qa_probe_pr6.py` (10 cases: six accented names, plus the clock, median, S3, and path checks).

- `normalize_name` applies `NFKD` and drops combining marks before it lowercases, so `Luka Dončić` matches `Luka Doncic`. The same fold covers Jokić, Schröder, Porziņģis, José Alvarado, and Bogdanović.
- `build_historical_medians` sets `available_at` to the latest quote in the group. A median built from an 11:00 line and a 12:00 line is stamped 12:00.
- `parse_snapshot` raises `SnapshotParseError` when the snapshot clock is after `commence_time`. The batch records that as a `ParseIssue` and does not insert the rows.
- `_iter_s3` catches `OSError` from `get_object` and from the body read, records a `ParseIssue`, and keeps the other keys.
- `write_coverage` resolves the output path and walks parents for `.git`. A run started in `/tmp` still refuses an absolute path, a `..` path, a missing nested directory, and a symlink into the work tree, and it does not create those paths. The exit code is 2. The `..` path is built from the checkout root, so it resolves inside the work tree on a CI runner as well as on a local machine.
- `tests/builders.py` loads `event.json`, `bookmaker.json`, `outcome.json`, `odds_shape.json`, and `quota_headers.json`, then overrides the fields a test needs.

## Blast radius

- New modules: `books.py`, `importer.py`, `median_builder.py`, `coverage.py`.
- `cli.py` dispatches `import` and `coverage` before the existing download path. Download flags, including `--dry-run`, are unchanged.
- `odds-history` depends on the workspace `db` package. `uv.lock` records that edge.
- No raw JSON was added. Tests build envelopes in memory and write them under pytest `tmp_path`.
- `docs/progress.md` was not edited.
