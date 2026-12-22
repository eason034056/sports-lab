# SPO-199: Pre-launch checklist, alerts, runbook, email test, and cost audit

## Summary

The production stack now publishes pipeline failure alarms to SNS topic `sports-lab-alerts` and emails the same alert address used by the $50 and $65 budget notices. `docs/runbook.md` covers triage, model rollback, missed ingest and snapshot reruns, and the Odds API handoff. `docs/pre-launch-checklist.md` is the go-live list. `scripts/verify_alert_email.py` checks the SNS subscription and stays dry-run unless `--publish-test --confirm-send` is set. `scripts/monthly_cost_audit.py` prints a labeled estimate that includes BallDontLie GOAT and stays under the $110 cap. The k6 load test is DEFERRED until public launch.

SPO-175 downloaded The Odds API historical odds through **2026-12-11**. The checklist and runbook require this order: confirm the live BDL 4-snapshot recorder is on time, record that cutoff timestamp, fetch **2026-12-12** through the cutoff date with `python -m odds_history download --season 2026-27 --start-date 2026-12-12 --end-date YYYY-MM-DD`, drop snapshots after the cutoff, sync to S3, and `python -m odds_history import`. The live fetch was not run.

## Decisions

| Topic | Choice |
| --- | --- |
| Alert topic | New SNS topic `sports-lab-alerts`. Existing budget resource `MonthlyCostBudget` is unchanged. |
| Dispatcher alarms | Lambda `Errors` and `Throttles`, plus EventBridge `FailedInvocations` on the 5 minute rule. |
| Recorder failures | EventBridge rule on ECS `STOPPED` with a non-zero container exit, plus custom metric `SnapshotRecorderFailures`. |
| CLI pipelines | Custom metrics `DailyIngestFailures`, `PredictionPublishFailures`, and `WeeklyRetrainFailures`. Missing data does not alarm. |
| Email test | Default dry-run. Tests use a fake SNS client. CI does not send mail. |
| Cost | Estimates only. Live billing stays an AWS CLI Cost Explorer step for Eason or QA. |
| Odds API CLI | Dates only: `--start-date`, `--end-date`, `--season`, `--out`, `--dry-run`, `--max-credits`. |
| k6 | DEFERRED until public launch. |

## TDD

RED commit `8925be9`. Command:

```
uv run pytest infra/tests/test_alerts.py scripts/test_verify_alert_email.py scripts/test_monthly_cost_audit.py scripts/test_prelaunch_docs.py --tb=line -q
```

collected 20 items and reported 20 failed. Failures were missing SNS topic (`assert 0 == 1`), `ModuleNotFoundError` for `verify_alert_email` and `monthly_cost_audit`, and missing docs.

QA round 1 RED commit `cb0a567`. Command:

```
uv run pytest infra/tests/test_alerts.py scripts/test_monthly_cost_audit.py scripts/test_prelaunch_docs.py --tb=line -q
```

collected 17 items and reported 6 failed. Failures were the missing `cloudwatch.amazonaws.com` publish grant, `estimate_monthly_cost()` rejecting `cap_usd`, and docs missing the metrics, retention, and pstack notes.

## pstack

### Workflow

Tests were written first, RED was confirmed, then the stack, cost script, and docs were changed until those tests passed.

### Prove-it-works

```
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run python scripts/check_no_data.py .
pnpm -r lint
pnpm -r test
```

### Blast-radius

`cdk synth` keeps stateful logical IDs `Postgres9DC8BB04`, `RawBucket0C3EE094`, `ModelsBucketA3610ED4`, `PublicDataBucket2EEA6267`, `SiteBucket397A1860`, `Vpc8378EB38`, and `MonthlyCostBudget`. IAM role and policy counts stay unchanged. `AlertTopicPolicy` grants `sns:Publish` to both `events.amazonaws.com` and `cloudwatch.amazonaws.com`.

## Checks

```
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run python scripts/check_no_data.py .
pnpm -r lint
pnpm -r test
npx --yes aws-cdk@2.1150.0 synth --output /tmp/spo199-cli.out
```

`uv run pytest` collected 985 items and reported `984 passed, 1 xfailed`. The xfail is the existing `packages/db/tests/test_qa_probe_pr5.py::test_core_tables_carry_a_league_key`. After GREEN, the QA-round tests passed. `ruff check` and `ruff format --check` passed. The data guard passed. `pnpm -r test` reported 83 passed. CDK synth wrote one `SportsLabProd` template with 1 RDS instance, 4 buckets, 1 VPC, 0 NAT gateways, 0 VPC endpoints, 1 budget, 1 SNS topic, and 7 CloudWatch alarms. `AlertTopicPolicy3376BC02` grants `sns:Publish` to `events.amazonaws.com` and `cloudwatch.amazonaws.com`. IAM role count stayed 4 and IAM policy count stayed 4.

`docs/progress.md` is not part of this change.

## Caveats

* Live SNS email delivery was not tested from this environment.
* Live Cost Explorer billing was not queried.
* The Odds API delta download was not run.
* Daily ingest, prediction publish, and weekly retrain still have no EventBridge schedule. They do not yet emit `SportsLab/Pipelines` metrics. Their alarms watch those custom metrics and stay OK on missing data.
* `CLAUDE.md` is not in this repository.
