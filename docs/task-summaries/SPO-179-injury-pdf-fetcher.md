# SPO-179: Live NBA official injury PDF fetcher

## What landed

`packages/ingest` fetches one official NBA injury PDF for a timestamp. The repo has no architecture note for this fetcher. `docs/` has task summaries only, and none of them name the injury PDF URL or a raw-object key. The filename follows the requested pattern, and the object key is defined here.

| Piece | Behavior |
| --- | --- |
| URL | `https://ak-static.cms.nba.com/referee/injury/Injury-Report_YYYY-MM-DD_HHMMAM.pdf` or `PM`. Hour is Eastern, 01-12. Minutes are always two digits. 12:00 AM is `1200AM` and 12:00 PM is `1200PM`. |
| Slot | 15 minutes. The first request is `T` floored to that grid. A hit stops the walk. |
| Fallback | Step back in UTC, at most 24 hours. Each instant is formatted in `America/New_York`. The spring-forward gap is not requested. The repeated fall-back hour produces one URL and is requested once. |
| HTTP | 403 and 404 are unpublished. That URL is not retried in the same run. Other statuses raise. |
| Pace | At least 1.0s between outbound requests. The clock and sleeper are injectable. |
| Archive | Raw bucket key `nba/injury-reports/YYYY/MM/DD/<filename>`, Eastern date. `injury_reports` is upserted on `url` with `published_at_et`, `sha256`, `s3_key`, and `parse_status`. |
| `parse_status` | `ok` means the PDF bytes were archived. Player rows are not parsed. |
| Local copy | Optional `--out` directory. A path inside the git checkout, including `..` and a symlink, raises before any request. An existing local file is not read as a cache. |

`packages/db`, `infra`, CI workflows, and the root `pyproject.toml` are unchanged. The `injury_reports` table is the one from revision `0001_core_schema`.

## RED

Test commit only, before `ingest.injury_reports` existed. Postgres 16.16 was running (`PGHOST=127.0.0.1`, `PGPORT=5432`, `PGUSER=sports`, `PGPASSWORD=sports`, `PGDATABASE=sports_lab`).

```
uv run pytest packages/ingest/tests/test_injury_reports.py --tb=line -q
collected 0 items / 1 error
E   ModuleNotFoundError: No module named 'ingest.injury_reports'
ERROR packages/ingest/tests/test_injury_reports.py
1 error in 0.32s
```

Exit code 2.

## GREEN

Same Postgres 16.16.

```
uv run pytest
# 560 passed, 1 xfailed in 15.06s

uv run ruff check .
# All checks passed!

uv run ruff format --check .
# 88 files already formatted

uv run python scripts/check_no_data.py .
# Data guard check passed
```

The xfail is `packages/db/tests/test_qa_probe_pr5.py::test_core_tables_carry_a_league_key`. Injury tests: 16 passed. Fixtures are synthetic text under `packages/ingest/tests/fixtures/synthetic/`. No live NBA call and no PDF is committed.

## Mutation check

Each break was restored before the next one. After the restore, the module bytes matched the green copy.

1. HTTP 403 raised instead of counting as unpublished.

```
FAILED test_fallback_stops_at_the_first_published_slot
FAILED test_not_found_is_missing_and_the_window_ends_at_24h
FAILED test_all_missing_does_not_insert_a_row
InjuryReportHttpError: HTTP 403
3 failed, 13 passed in 0.27s
```

2. Lookback shortened from 24 hours to 23 hours.

```
FAILED test_slots_floor_to_the_current_quarter_hour_and_stop_at_24h
FAILED test_spring_forward_skips_the_missing_hour_without_a_gap_in_real_slots
FAILED test_not_found_is_missing_and_the_window_ends_at_24h
3 failed, 13 passed in 0.27s
```

3. The upsert dropped `ON CONFLICT (url) DO UPDATE`.

```
FAILED test_repeat_run_keeps_one_row_and_refreshes_bytes
UniqueViolation: duplicate key value violates unique constraint "injury_reports_url_key"
1 failed, 15 passed in 0.32s
```

## How to run locally

Postgres 16, then:

```
export PGHOST=127.0.0.1 PGPORT=5432 PGUSER=sports PGPASSWORD=sports PGDATABASE=sports_lab
uv sync --frozen
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run python scripts/check_no_data.py .
```

`uv run python -m ingest injury-report --at 2026-01-15T17:00:00Z --s3-bucket <raw-bucket>` needs a database URL and AWS credentials. `--out` must be a directory outside the git checkout. Tests inject the HTTP transport, the S3 client, and the clock.
