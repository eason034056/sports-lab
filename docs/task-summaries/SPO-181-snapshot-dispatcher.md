# SPO-181: Snapshot schedule dispatcher

## What landed

`packages/dispatcher` is a uv workspace member. The Lambda path does not import `psycopg` or `db`. `dispatcher.rds_sync` is the only module that imports `psycopg`. The CDK asset for the function excludes that file.

| Module | Role |
| --- | --- |
| `dispatcher.schedule_doc` | Reads the `schedule.json` document from SPO-178: `generated_at` and `games[]` with `game_id` and `tip_utc`. |
| `dispatcher.points` | Lead times `12h`, `6h`, `3h`, `1h`. A point is due when `tip - p <= now < tip`. |
| `dispatcher.plan` | For one `(game_id, tip_utc)`, only the latest due point is runnable. Earlier due points are missed and are not backfilled. |
| `dispatcher.claims` | S3 key `claims/{game_id}/{tip_utc}/{point}`. Create uses `If-None-Match: *`. Reclaim uses `If-Match` of the etag just read. |
| `dispatcher.fargate` | One `RunTask` per tick. The batch is container environment `SNAPSHOT_BATCH`. |
| `dispatcher.dispatch` | Plans, claims, starts the task, and marks new claims `failed` if `RunTask` raises. |
| `dispatcher.handler` | Lambda entry `dispatcher.handler.handler`. No VPC and no database client. |
| `dispatcher.rds_sync` | Copies claim status into `snapshot_runs` and supersedes the previous tip. |

There is no separate architecture note for NEW-5 in `docs/`. The schedule shape is the one `ingest.schedule.schedule_payload` writes. The Fargate batch contract is the `SNAPSHOT_BATCH` environment value:

```json
{"items": [{"game_id": 7001, "tip_utc": "2026-01-15T17:00:00+00:00", "point": "1h", "claim_key": "claims/7001/2026-01-15T17:00:00+00:00/1h", "target_at": "2026-01-15T16:00:00+00:00"}]}
```

The image command is not replaced.

A claim object is JSON with `status`, `claimed_at` (UTC ISO-8601), `game_id`, `tip_utc`, and `point`. Reclaim is allowed only while `now < tip`, and only when `status` is `failed` or `status` is `claimed` and `claimed_at` is more than 8 minutes old. Eight minutes exactly is not stale. `running`, `completed`, `missed`, and `superseded` are not reclaimed. Nothing is claimed once `now >= tip`.

`infra` adds `sports-lab-snapshot-dispatcher` (Python 3.12, arm64, 256 MB, 60 seconds, no `VpcConfig`) on `rate(5 minutes)`. It reads `schedule.json` from the raw bucket and writes `claims/`. One Fargate task definition, `sports-lab-snapshot`, uses the public subnets, `assignPublicIp=ENABLED`, and the existing task security group. The cluster does not add a NAT gateway, a VPC endpoint, or a CloudWatch log group. The task role can read `sports-lab/rds/credentials`.

Revision `0002_snapshot_run_status` widens `snapshot_runs.status` to `claimed`, `running`, `completed`, `done`, `failed`, `missed`, and `superseded`. `done` stays valid. `prediction_snapshots` is unchanged except that a new tip sets older rows to `superseded`.

`packages/ingest` is not modified. CI workflow files are not modified.

## RED

Test commit, before `dispatcher.claims`, `dispatcher.plan`, `dispatcher.rds_sync`, and `dispatcher.handler` existed.

```
uv run pytest packages/dispatcher/tests infra/tests/test_snapshot_dispatcher.py --tb=line -q
collected 5 items / 4 errors
ModuleNotFoundError: dispatcher.claims, dispatcher.plan, dispatcher.rds_sync
4 errors in 1.55s
```

Exit code 2. The five tests that collected still failed when run on their own:

```
infra/tests/test_snapshot_dispatcher.py FF
assert 0 == 1
StopIteration
2 failed in 3.60s

packages/dispatcher/tests/test_lambda_isolation.py FFF
FileNotFoundError: dispatcher/handler.py
ModuleNotFoundError: No module named 'dispatcher.handler'
FileNotFoundError: dispatcher/rds_sync.py
3 failed in 0.03s
```

## GREEN

Postgres 16 (`PGHOST=127.0.0.1`, `PGPORT=5432`, `PGUSER=sports`, `PGPASSWORD=sports`, `PGDATABASE=sports_lab`):

```
uv run pytest
# 574 passed, 1 xfailed in 12.06s

uv run ruff check .
# All checks passed!

uv run ruff format --check .
# 104 files already formatted

uv run python scripts/check_no_data.py .
# Data guard check passed
```

The only xfail is `packages/db/tests/test_qa_probe_pr5.py::test_core_tables_carry_a_league_key`. Dispatcher tests: 28 passed. New stack tests: 2 passed. Existing infra, db, ingest, and odds-history tests passed in the same run, including `test_migrations` against revision `0002`.

## Mutation check

Each edit was restored before the next one. After the restores, `uv run pytest packages/dispatcher/tests --tb=line -q` reported `28 passed in 0.86s`.

1. A `claimed` object became reclaimable at exactly 8 minutes (`>` changed to `>=`).

```
FAILED test_reclaim_rules
AssertionError: assert True is False
FAILED test_stale_claimed_is_reclaimed_and_fresh_claimed_is_not
AssertionError: assert True is False
2 failed, 7 passed in 0.02s
```

2. Every due point was sent to run, instead of only the latest.

```
FAILED test_multiple_due_points_keep_only_the_latest
AssertionError: assert [(7001, '12h'), ...] == [(7001, '3h')]
FAILED test_two_due_games_share_one_run_task
FAILED test_missed_points_are_not_backfilled_on_the_next_tick
3 failed, 10 passed in 0.03s
```

3. A `RunTask` error no longer marked the new claims `failed`.

```
FAILED test_run_task_failure_marks_the_new_claims_failed
AssertionError: assert 'claimed' == 'failed'
1 failed in 0.02s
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

The dispatcher tests inject fake S3 and ECS clients. They do not call AWS. `dispatcher.rds_sync` tests apply the migrations to a throwaway database.

## Blast radius

`packages/ingest` has no diff. `.github/workflows` has no diff. `packages/db` gains revision `0002` only. Columns, primary keys, and the `prediction_snapshots` status check are unchanged. Existing inserts of `done`, `missed`, `failed`, and `superseded` still pass, and `pending` is still rejected. `infra` adds the dispatcher, cluster, task definition, and three service roles. The GitHub deploy role is still the only role that trusts `token.actions.githubusercontent.com`, and it still trusts only `repo:eason034056/sports-lab:ref:refs/heads/master`. IAM statements still cannot use `Resource: "*"` except `ecr:GetAuthorizationToken`. The template still has no NAT gateway, no VPC endpoint, no log group, four buckets, and one Postgres ingress rule.

## Round 2

Six review fixes. Tests were run red before the production edits.

### RED

```
uv run pytest <the ten new tests> --tb=line -q
10 failed in 2.68s
```

| Test | Failure before the fix |
| --- | --- |
| HTTP 409 create, reclaim, missed, and mark_failed | `ConditionalRequestConflict` |
| `RunTask` `{"tasks": [], "failures": [{"reason": "RESOURCE:CPU"}]}` | `Failed: DID NOT RAISE RuntimeError` |
| rollback of claim 1 raises | expected `RunTask failed`, actual `mark_failed failed` |
| unsorted `(newer tip, older tip)` and equal `claimed_at` | older tip stayed `claimed` |
| `0002` downgrade with claim rows | `CheckViolation` `23514` on `snapshot_runs_status_check` |
| `ecs:RunTask` resource | `assert 2 == 1`; resources were the task definition and the cluster ARN |

### What changed

`_is_precondition_failed` treats HTTP 409 `ConditionalRequestConflict` the same way as HTTP 412 on create, reclaim, `record_missed`, and `mark_failed`. `run_snapshot_batch` raises `RuntimeError` when `failures` is non-empty or `tasks` is empty, and `dispatch` then marks the new claims `failed`. The rollback loop isolates each `mark_failed` error and re-raises the original `RunTask` error. `sync_claims` picks the tip with the latest `claimed_at`, and the later `tip_utc` when those timestamps match. `0002_downgrade.sql` maps `completed` to `done` and `claimed` / `running` to `failed` before restoring the narrower check. `ecs:RunTask` names only the task-definition ARN and sets `Condition.ArnEquals["ecs:cluster"]` to the snapshot cluster.

### GREEN

```
uv run pytest
# 584 passed, 1 xfailed in 12.28s

uv run ruff check .
# All checks passed!

uv run ruff format --check .
# 105 files already formatted

uv run python scripts/check_no_data.py .
# Data guard check passed
```

The xfail is still `packages/db/tests/test_qa_probe_pr5.py::test_core_tables_carry_a_league_key`. `packages/ingest` and `.github/workflows` have no diff. The template still has no NAT gateway, no VPC endpoint, and no log group. The GitHub deploy role is still the only role that trusts `token.actions.githubusercontent.com`, and it still trusts only `repo:eason034056/sports-lab:ref:refs/heads/master`.
