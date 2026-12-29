# sports-lab pre-launch checklist

Account `031976263011`, region `us-east-1`. Check each box in order. The **k6 load test is DEFERRED** until public launch and does not block this checklist.

## 0. Initial bootstrap before master auto-deploy

`GitHubDeployRole` is created by `SportsLabProd`. Complete this once before the first `master` auto-deploy.

- [ ] If needed, run `cdk bootstrap` in account `031976263011`, region `us-east-1`:

```bash
npx --yes aws-cdk@2.1150.0 bootstrap aws://031976263011/us-east-1
```

- [ ] Deploy the stack with `cdk deploy SportsLabProd` and a real alert address:

```bash
npx --yes aws-cdk@2.1150.0 deploy SportsLabProd --require-approval never -c alertEmail=<real-email>
```

If account `031976263011` already has the GitHub OIDC provider, pass the existing ARN so CloudFormation does not try to create it again:

```bash
npx --yes aws-cdk@2.1150.0 deploy SportsLabProd --require-approval never -c alertEmail=<real-email> -c githubOidcProviderArn="arn:aws:iam::031976263011:oidc-provider/token.actions.githubusercontent.com"
```

- [ ] Set the GitHub repository variable `ALERT_EMAIL` to that same real address. Leave `alerts@example.com` unused.

## 1. Production schema

- [ ] Read the RDS endpoint from stack output `RdsEndpointAddress`.
- [ ] Apply every revision through head:

```bash
uv run python -c "from db.migrate import upgrade; import os; upgrade(os.environ['DATABASE_URL'])"
```

- [ ] Confirm `alembic_version` is `0007_drop_prediction_gate_open`.

## 2. Production RDS backfill

Keep reports and checkpoints outside the git checkout.

- [ ] BallDontLie history (`2020-21` through the current season):

```bash
uv run python -m ingest backfill
```

- [ ] NBA injury PDFs for each game snapshot:

```bash
uv run python -m ingest injury-backfill --s3-bucket "$RAW_BUCKET"
```

- [ ] Odds API history already downloaded through 2026-12-11, copied to S3, then imported:

```bash
uv run python -m odds_history import \
  --source "s3://${RAW_BUCKET}/odds-history-raw/" \
  --database-url "$DATABASE_URL"
```

A local `--source /workspace/odds-history-raw` is also valid.

## 3. Live BDL recorder, then Odds API delta

SPO-175 stopped at **2026-12-11**. After the live recorder is up:

- [ ] Deploy and confirm the live BDL 4-snapshot recorder is recording snapshots on time (`12h`, `6h`, `3h`, `1h`).
- [ ] Note the exact cutoff timestamp when that on-time recording is confirmed. Call it cutoff.
- [ ] Run one Odds API delta fetch covering **2026-12-12 up to that exact cutoff timestamp**. The CLI takes dates, so use `--start-date 2026-12-12` and `--end-date` equal to the UTC date of `CUTOFF`:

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

- [ ] Drop any delta snapshot whose clock is after `CUTOFF`. `odds_raw` cannot delete a bad import.
- [ ] Back up the filtered files to S3 and import them into production RDS:

```bash
aws s3 sync /workspace/odds-history-delta \
  "s3://${RAW_BUCKET}/odds-history-delta/" --region us-east-1

uv run python -m odds_history import \
  --source "s3://${RAW_BUCKET}/odds-history-delta/" \
  --database-url "$DATABASE_URL"
```

- [ ] Confirm historical Odds API lines and live BDL snapshots connect with no gap and no post-cutoff overlap. Details are in `docs/runbook.md`.

Do not run the live Odds API fetch from CI.

## 4. Alert email delivery

The daily job runs twice a day from EventBridge and ends a good run with the line `daily ok`. An alarm on the `SportsLab/Pipelines` metrics fires when 19 hours pass without one, and when a snapshot point is missed. Weekly retrain is a CLI job with no schedule. A failed run emails through the ECS task-failure rule.

- [ ] Confirm the SNS alert email subscription for `sports-lab-alerts`.
- [ ] Dry-run:

```bash
uv run python scripts/verify_alert_email.py \
  --topic-arn "$ALERT_TOPIC_ARN" \
  --expected-email "$ALERT_EMAIL"
```

- [ ] Eason live delivery test, after deploy, only when he is ready to receive mail:

```bash
uv run python scripts/verify_alert_email.py \
  --topic-arn "$ALERT_TOPIC_ARN" \
  --expected-email "$ALERT_EMAIL" \
  --publish-test --confirm-send
```

- [ ] Eason confirms the inbox message whose subject starts with `TEST sports-lab alert email`.

## 5. Monthly cost at or under $110

- [ ] Run `uv run python scripts/monthly_cost_audit.py` and confirm the estimate, including BallDontLie, is within **$110**.
- [ ] Confirm AWS Budgets alerts at **$50** and **$65** on budget `sports-lab-monthly`.
- [ ] Confirm the template still has no NAT gateway and no VPC endpoints.
- [ ] Eason or QA runs the live Cost Explorer command in `docs/monthly-cost-audit.md`. Do not treat the estimate as a measured bill.

## 6. 7-day line-recorder tracking

- [ ] After launch, record for 7 days whether each due `12h`/`6h`/`3h`/`1h` snapshot completed on time.
- [ ] Count `snapshot_runs` rows with `status = 'completed'` against due points. Missed or failed points need a runbook entry.

## 7. `dev` to `master` and CloudFront

- [ ] Merge `dev` into `master` after QA.
- [ ] Confirm the GitHub OIDC deploy role still trusts only `refs/heads/master`.
- [ ] Open the CloudFront distribution domain and check `/`, `/data/v1/public/latest/slate.json`, and one game JSON path.

## 8. Go-live sign-off

- [ ] Eason records an explicit go-live sign-off after the steps above.
- [ ] k6 load test remains DEFERRED until public launch.
