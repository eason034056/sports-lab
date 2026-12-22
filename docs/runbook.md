# sports-lab operational runbook

Production is one stack, `SportsLabProd`, in account `031976263011`, region `us-east-1`. CloudWatch pipeline alarms publish to SNS topic `sports-lab-alerts`. Budget emails still go to the address in `/sports-lab/alerts/email`.

Daily ingest, prediction publish, and weekly retrain are CLI jobs. They are not EventBridge schedules. Those jobs do not yet emit `SportsLab/Pipelines` metrics, so the matching alarms stay OK until a metric is published. After a failed CLI run, put a failure metric so the matching alarm can fire:

```bash
aws cloudwatch put-metric-data --region us-east-1 \
  --namespace SportsLab/Pipelines \
  --metric-name DailyIngestFailures \
  --value 1
```

Use `SnapshotRecorderFailures`, `PredictionPublishFailures`, or `WeeklyRetrainFailures` for those jobs.

## Failure triage

1. List alarms in ALARM:

```bash
aws cloudwatch describe-alarms --region us-east-1 --state-value ALARM
```

2. Confirm the SNS email subscription is confirmed:

```bash
aws sns list-subscriptions-by-topic --region us-east-1 \
  --topic-arn "$(aws ssm get-parameter --region us-east-1 --name /sports-lab/alerts/topic-arn --query Parameter.Value --output text)"
```

3. Read logs. The dispatcher uses the default Lambda log group. The snapshot task uses the default ECS log stream for family `sports-lab-snapshot`. This stack does not create `AWS::Logs::LogGroup` resources.

```bash
aws logs tail /aws/lambda/sports-lab-snapshot-dispatcher --region us-east-1 --since 2h
aws ecs list-tasks --region us-east-1 --cluster sports-lab --desired-status STOPPED
```

4. Common causes:
   - BallDontLie key missing or GOAT endpoints rejected (`sports-lab/bdl-api-key`)
   - RDS stopped for off-season, or the Fargate task cannot read `sports-lab/rds/credentials`
   - `schedule.json` missing from the raw bucket after a failed daily ingest
   - Snapshot claim already `missed` because the task started after tip
   - Publish refused because the daily data check failed
   - Weekly retrain missing labeled rows or a live model

## Model version rollback

A live switch and a rollback both require explicit approval. `rollback_live_model` restores `previous_live_version` for one market.

```bash
uv run python - <<'PY'
import os
import psycopg
from models import rollback_live_model

with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
    rollback_live_model(conn, "pts", approved=True)
    conn.commit()
PY
```

Repeat for each market that must roll back. Then republish JSON with `python -m publish --output-dir /tmp/sports-lab-publish` and sync the files to the public-data bucket. Invalidate CloudFront after the sync.

To roll back a site or JSON deployment, restore the previous objects in the `site` or `public-data` bucket and create a CloudFront invalidation for `/` and `/data/v1/*`.

## Re-run a missed daily ingest

```bash
python -m ingest daily --lookback-days 3 --s3-bucket "$RAW_BUCKET"
```

`RAW_BUCKET` is `/sports-lab/buckets/raw`. The command writes `schedule.json`. Confirm the object exists before the next dispatcher tick.

## Re-run missed snapshots

The dispatcher claims a point only while `now < tip`. A point that is already past tip is `missed` and is not backfilled by the live recorder. For a still-open window, invoke the dispatcher once:

```bash
aws lambda invoke --region us-east-1 \
  --function-name sports-lab-snapshot-dispatcher \
  /tmp/dispatcher-out.json
```

If the claim is `failed` or a stale `claimed`/`running` older than 8 minutes, the next tick can reclaim it while `now < tip`.

## Odds API handoff after 2026-12-11

SPO-175 downloaded The Odds API historical odds through **2026-12-11**. The live BDL recorder writes `prop_line_observations` at `12h`, `6h`, `3h`, and `1h`. Close the gap with one delta fetch. Do not start that fetch until the live recorder is confirmed on time.

The downloader CLI accepts calendar dates, not timestamps:

- `--season` (required, repeatable): `2023-24`, `2024-25`, `2025-26`, `2026-27`, or `all`
- `--start-date` / `--end-date`: `YYYY-MM-DD`, inclusive, and they only narrow the season window
- `--out`: directory outside git (default `/workspace/odds-history-raw`)
- `--dry-run`, `--fetch-events`, `--max-credits`, `--max-account-used`, `--min-remaining`
- `--events-step-days` default `1`

Each events window starts at 12:00Z of the start date. `--end-date 2026-12-11` therefore covers commence times through `2026-12-12T11:59:59Z`. Start the delta at `--start-date 2026-12-12`.

1. Deploy the stack and confirm the live BDL 4-snapshot recorder is recording snapshots on time. Check `snapshot_runs.status = 'completed'` and matching `prop_line_observations` rows for the four points.
2. Write down the exact cutoff timestamp when that on-time recording is confirmed. Example shape: `2026-12-22T18:05:00Z`. Call that value `CUTOFF`.
3. Dry-run, then fetch the delta into a new directory so the original tree is left alone:

```bash
uv run python -m odds_history download \
  --season 2026-27 \
  --start-date 2026-12-12 \
  --end-date YYYY-MM-DD \
  --out /workspace/odds-history-delta \
  --dry-run

uv run python -m odds_history download \
  --season 2026-27 \
  --start-date 2026-12-12 \
  --end-date YYYY-MM-DD \
  --out /workspace/odds-history-delta \
  --max-credits 200000
```

Set `--end-date` to the UTC calendar date of `CUTOFF`.

4. `odds_raw` is append-only. Before upload, remove any delta snapshot whose `visible_time` or `body.timestamp` is after `CUTOFF`. Those later snapshots belong to the live BDL recorder. Keep snapshots at or before `CUTOFF`.
5. Back up the filtered tree and import it:

```bash
aws s3 sync /workspace/odds-history-delta \
  "s3://${RAW_BUCKET}/odds-history-delta/" --region us-east-1

uv run python -m odds_history import \
  --source "s3://${RAW_BUCKET}/odds-history-delta/" \
  --database-url "$DATABASE_URL"
```

The importer also accepts the local directory. A second import uses `ON CONFLICT DO NOTHING`.

6. Verify no gap and no post-cutoff overlap:

```sql
SELECT max(available_at) FROM odds_raw;
SELECT min(available_at) FROM prop_line_observations;
SELECT count(*) FROM odds_raw WHERE available_at > TIMESTAMPTZ 'CUTOFF';
```

`max(odds_raw.available_at)` should reach the last historical snapshot at or before `CUTOFF`. Live `prop_line_observations.available_at` should start at the confirmed recorder window. The post-cutoff `odds_raw` count must be 0.
