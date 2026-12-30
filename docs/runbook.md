# sports-lab operational runbook

Production is one stack, `SportsLabProd`, in account `031976263011`, region `us-east-1`. CloudWatch pipeline alarms publish to SNS topic `sports-lab-alerts`. Budget emails still go to the address in `/sports-lab/alerts/email`.

## Initial bootstrap before master auto-deploy

`GitHubDeployRole` is created by `SportsLabProd`. GitHub Actions cannot assume that role until the stack exists. Run this once from a workstation that can deploy to account `031976263011` in `us-east-1`, using a real alert address. Do not use `alerts@example.com`.

```bash
npx --yes aws-cdk@2.1150.0 bootstrap aws://031976263011/us-east-1
npx --yes aws-cdk@2.1150.0 deploy SportsLabProd --require-approval never -c alertEmail=<real-email>
```

Skip `cdk bootstrap` when the account already has the CDK qualifier `hnb659fds` bootstrap stack in `us-east-1`. The first stack update is `cdk deploy SportsLabProd -c alertEmail=<real-email>`. After the stack exists, set the GitHub repository variable `ALERT_EMAIL` to the same real address. `.github/workflows/deploy.yml` then runs on push to `master` and on `workflow_dispatch` from `master`.

Daily ingest and game-log publish run in the Fargate task started by EventBridge rule `DailyMorningPipelineSchedule` at 06:45 and 13:45 UTC (`python -m dispatcher.daily_job`). The first run stores last night's games before the next 12h predictions. The second picks up games that ran long (`unfinished=` in the log) and stat corrections. The pre-game task publishes the predictions, for the dates it just scored and the home page. In its `publish uploaded= unchanged= stale=` log line, `stale` counts files that another task had already published from a later read. That is expected when two tasks overlap. Weekly retrain is still a CLI job.

After it uploads the game logs, the daily job waits 75 seconds for the CloudFront cache and runs `publish verify` against the public site. A mismatch has to show up twice before the job fails. A run that finished every stage ends with the line `daily ok`.

Before that check, it writes how the live predictions did to `reports/forward-test/<season>.json` in the raw bucket. See [Read the live results](#read-the-live-results).

## What each alert means

Every alert emails the `sports-lab-alerts` topic.

| Alert | What happened | Look first at |
| --- | --- | --- |
| `SnapshotTaskFailure` rule | A Fargate task exited non-zero: daily, pre-game, or training | That task's log stream |
| `DailyJobSilenceAlarm` | No `daily ok` for 19 hours. The job did not start, failed, or skipped a stage | The last daily log. A `skipped:` line names the missing setting or model |
| `DispatcherSilenceAlarm` | The dispatcher has not run for 15 minutes | EventBridge rule `SnapshotDispatchSchedule`, enabled or not |
| `DispatcherErrorAlarm`, `DispatcherThrottleAlarm` | The dispatcher ran and failed | The dispatcher log |
| `DispatcherScheduleFailureAlarm`, `DailyMorningScheduleFailureAlarm` | EventBridge could not start its target | The rule's target and role |
| `MissedPointsAlarm` | A snapshot point passed without a run. Its odds cannot be fetched again | The dispatcher log line with `MissedPoints` names the games and points |

The two custom metrics, `DailyJobSucceeded` and `MissedPoints`, are in the CloudWatch namespace `SportsLab/Pipelines`.

Two cases are expected:

- `DailyJobSilenceAlarm` emails once right after the deploy that creates it, because no run has printed `daily ok` yet. It returns to OK after the next daily run.
- A tip time that moves on game day counts the points already past under the new tip as missed.

`publish verify` compares the home page with the game logs. Last night's game may differ, because box scores can arrive or be corrected after a prediction. Any older difference is a real mismatch. To run the same check by hand:

```bash
uv run python -m publish verify --base-url "https://$(aws cloudformation describe-stacks --region us-east-1 --stack-name SportsLabProd --query "Stacks[0].Outputs[?OutputKey=='DistributionDomainName'].OutputValue" --output text)"
```

To test the silence alarm, disable the daily rule for a day, wait for the email, and enable it again:

```bash
rule=$(aws events list-rules --region us-east-1 --query "Rules[?starts_with(Name, 'SportsLabProd-DailyMorningPipelineSchedule')].Name" --output text)
aws events disable-rule --region us-east-1 --name "$rule"
aws events enable-rule --region us-east-1 --name "$rule"
```

## Read the live results

The daily job grades every prediction of the season against the box scores and the prices that books posted. The file is private. Each run rebuilds it from the database, so a failed run or a corrected box score needs no repair.

Results by day:

```bash
raw=$(aws ssm get-parameter --region us-east-1 --name /sports-lab/buckets/raw --query Parameter.Value --output text)
aws s3 cp "s3://$raw/reports/forward-test/2026-27.json" - | jq -r '["model","date","bets","roi","favorite_roi","hit_rate"], (.models[] | .model as $m | .days[] | [$m, .date, .bets, .roi, .favorite_roi, .hit_rate]) | @tsv' | column -t
```

Each model has a `total`, its `days`, and its `cells` (market and snapshot point). They hold the same fields:

| Field | Meaning |
| --- | --- |
| `bets` | Predictions with a line, a side, a result, and a posted price for both sides of that line |
| `no_line`, `no_side`, `no_result`, `unpriced` | Why the other predictions are not bets. A player who did not play has no result, because books return that stake |
| `roi` | Profit per unit staked, at the average posted price. `-0.045` is a loss of 4.5% |
| `roi_ci_low` | The lower bound of `roi` when whole days are resampled. Above 0 means the profit is unlikely to be luck. Empty until there are two days |
| `favorite_roi` | The same bets, always on the side that pays less. A model with skill beats this |
| `hit_rate` | Share of bets won. Pushes are left out |
| `clv` | How far the line moved toward our side by the last snapshot. Always 0 at `1h` |
| `mae`, `line_mae` | Average miss of the prediction, and of the line |

The four snapshot points of one prop are four bets on the same result, so `bets` overstates how much evidence there is. Read `roi_ci_low`, not only `roi`. Days without predictions are not listed.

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

3. Read logs. The dispatcher uses the default Lambda log group `/aws/lambda/sports-lab-snapshot-dispatcher`. The snapshot task writes to CloudWatch log group `/ecs/sports-lab-snapshot` with 14-day retention.

```bash
aws logs tail /aws/lambda/sports-lab-snapshot-dispatcher --region us-east-1 --since 2h
aws logs tail /ecs/sports-lab-snapshot --region us-east-1 --since 2h
aws ecs list-tasks --region us-east-1 --cluster sports-lab --desired-status STOPPED
```

4. Common causes:
   - BallDontLie key missing or GOAT endpoints rejected (`sports-lab/bdl-api-key`)
   - RDS stopped for off-season, or the Fargate task cannot read `sports-lab/rds/credentials`
   - `schedule.json` missing from the raw bucket after a failed daily ingest
   - Snapshot claim already `missed` because the task started after tip
   - Publish refused because the daily data check failed
   - Weekly retrain missing labeled rows or a live model

## Train and promote models

Training and serving are two Fargate tasks with separate images and roles.

| | `sports-lab-train` | `sports-lab-snapshot` |
| --- | --- | --- |
| Image | ECR `sports-lab-train`, built by hand from `dev` | The pipeline repository, built on each deploy from `master` |
| Size | 2 vCPU, 16 GB, enough for one market | 0.5 vCPU, 1 GB |
| Models bucket | Read, and add new files. It cannot replace or delete one | Read |
| Raw bucket, public site | No access | Read and write |
| `--promote-version` | Refused | Allowed |

1. Merge the training code to `dev` and build its image. A release from `master` is not needed.

```bash
gh workflow run train-image.yml --ref dev
```

2. Pick a new experiment id. Model files are write-once, so an id that already holds another model stops the run with `already holds another model`. Start one task per market. A market takes about three hours.

```bash
output() { aws cloudformation describe-stacks --region us-east-1 --stack-name SportsLabProd --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }
network="awsvpcConfiguration={subnets=[$(output PublicSubnetIds)],securityGroups=[$(output FargateSecurityGroupId)],assignPublicIp=ENABLED}"
experiment=<new-experiment-id>
for market in pts reb ast fg3m stl blk pr pa ra pra; do
  aws ecs run-task --region us-east-1 --cluster sports-lab --launch-type FARGATE \
    --task-definition sports-lab-train --started-by "$experiment" --network-configuration "$network" \
    --overrides '{"containerOverrides":[{"name":"train","command":["python","-m","dispatcher.train_job","--experiment-id","'"$experiment"'","--markets","'"$market"'"]}]}' \
    --query "tasks[0].taskArn" --output text
done
```

3. Read the result in `/ecs/sports-lab-snapshot`, in the log streams that start with `train/`. A finished run prints `gate`, `candidates registered=` and `returns` lines, and stores the market's return on the holdout season with the model. A failed run emails `sports-lab-alerts`. The model stays a candidate either way.

```bash
aws logs tail /ecs/sports-lab-snapshot --region us-east-1 --since 12h --log-stream-name-prefix train/
```

4. Promote one version on the production task. That image is the one that will load the model, so it refuses a model it cannot use. It prints the stored returns of the candidate and the live model of that market.

```bash
version="$experiment:pts:holdout"
aws ecs run-task --region us-east-1 --cluster sports-lab --launch-type FARGATE \
  --task-definition sports-lab-snapshot --started-by promote --network-configuration "$network" \
  --overrides '{"containerOverrides":[{"name":"snapshot","command":["python","-m","dispatcher.train_job","--promote-version","'"$version"'"]}]}' \
  --query "tasks[0].taskArn" --output text
```

The promotion is refused when the candidate's return is below the live model's, when either return is missing, or when the two were not scored on the same bets. A loss is not a reason to refuse, because no model makes a profit yet. The rule is in `packages/backtest/src/backtest/promotion.py`.

- A return is missing or the bets differ: run step 2 again with the experiment id of that model. It loads the stored model, does not train, and stores the return. This also works for a live model, and it stays live.
- Promote anyway: add `"--reason","<why>"` after the version in the command. The reason, both returns and the replaced version are stored in `model_versions.metrics` under `promotion`. A reason does not promote a model that cannot load.

## A model was trained on another feature version

A pre-game task that stops with `was trained on feature version 1, but this code builds version 2` has a live model that does not match the deployed code. Odds are still recorded. No predictions are written for that run. `--promote-version` refuses the same models.

`FEATURE_VERSION` in `packages/features/src/features/contract.py` goes up when a change gives different feature values. To release such a change:

1. Merge the change to `dev` and train every market on it, as above. The result stays a candidate.
2. Deploy between the last tip of the day and the next 12h point. A game keeps the model version of its first prediction, so a game that already has one cannot be scored by the new code.
3. Promote each new version on the `sports-lab-snapshot` task, as above. The old model cannot run on the new code, so a market whose return went down still needs its new version. Promote it with `--reason`.

To go back, deploy the previous code first. Then roll the models back as below.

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
