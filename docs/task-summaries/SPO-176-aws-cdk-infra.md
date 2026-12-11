# SPO-176: AWS CDK production stack

## Summary

Added a Python AWS CDK app at `infra/` and wired it into the uv workspace. The app defines one production stack, `SportsLabProd`, in `us-east-1`. There is no staging stack. Synthesis and template tests are the verification. Nothing in this change calls `cdk deploy` or an AWS account.

## Layout

| Path | Role |
| --- | --- |
| `infra/src/infra/stack.py` | `SportsLabStack` and `create_app` |
| `infra/src/infra/app.py` | Module entry point used by `cdk.json` |
| `infra/tests/test_stack.py` | `aws_cdk.assertions.Template` checks |
| `infra/tests/test_stack_qa_probe.py` | Independent template probes |
| `cdk.json` | App command: `uv run python -m infra.app` |
| `pyproject.toml` | Workspace member `infra`, pytest path `infra` |

`aws-cdk-lib` 2.279.0 is a dependency of the `infra` package. `uv sync` on the repository root installs it, so the existing GitHub Actions `python` job runs these tests with `uv run pytest`.

## Design notes

**Region and environment.** `create_app` always constructs `SportsLabProd` with `env.region = us-east-1`. A `stage` context value does not add a second stack.

**VPC.** Public subnets are for Fargate tasks that receive a public IP (`assignPublicIp` recorded in SSM as `ENABLED`). Private isolated subnets hold RDS. `nat_gateways=0`. The stack does not create VPC endpoints. SSM records `/sports-lab/network/fargate-subnet-type = PUBLIC`.

The subnet group spans `us-east-1a` and `us-east-1b`. RDS rejects a DB subnet group that does not cover two Availability Zones. The instance property `MultiAZ` is `false`, so the database runs in a single AZ. Those AZ names are fixed in code so synthesis does not call `DescribeAvailabilityZones`. The hardcoded-AZ rule `CloudFormation-Validate::W3010` is acknowledged for that reason.

**Security groups.** `FargateTaskSg` has no inbound rules and allows all outbound traffic. `DatabaseSg` allows TCP 5432 only from `FargateTaskSg`.

**RDS.** PostgreSQL 16 (`EngineVersion` `16`), class `db.t4g.micro`, 20 GB `gp3`, storage encryption on, `PubliclyAccessible` false, `BackupRetentionPeriod` 7. Seven days of automated backups is the RDS point-in-time recovery window. The master password is a Secrets Manager `GenerateSecretString` referenced as `{{resolve:secretsmanager:...:SecretString:password}}`. The secret name is `sports-lab/rds/credentials`. Username is `postgres`. `DeletionPolicy` and `UpdateReplacePolicy` on that secret are both `Retain`. `instance.secret` is only the attachment, so Retain is applied to the `DatabaseSecret` child that owns the secret resource. This is a standard DB instance: no Aurora cluster, no read replica, `DeletionProtection` true. AWS still accepts `StopDBInstance` while deletion protection is on.

**Off-season stop and start (July–September).** SSM `/sports-lab/rds/off-season-stop-months` is `7,8,9`.

```bash
aws rds stop-db-instance --region us-east-1 --db-instance-identifier <id>
aws rds start-db-instance --region us-east-1 --db-instance-identifier <id>
```

AWS starts a stopped instance again after 7 days. Repeat the stop through September, then start the instance before the season resumes. The stack does not schedule that stop.

**Buckets.** Four buckets, tagged `purpose` = `raw`, `models`, `public-data`, and `site`. Each uses `BlockPublicAccess` all four flags, SSE-S3 (`AES256`), and a bucket policy that denies `aws:SecureTransport = false`. `models` has versioning enabled and expires noncurrent versions after 90 days. `public-data` expires the `gamelog/` prefix after 3 days.

**CloudFront.** One distribution, no aliases, no ACM certificate, no Route 53 records. The hostname is the default `*.cloudfront.net` name. Default behavior reads the `site` bucket through origin access control, with `index.html` as the root object. `/data/v1/public/latest/*`, `/data/v1/public/slates/*`, `/data/v1/public/games/*`, and `/data/v1/*` read the `public-data` bucket through origin access control. The broader `/data/v1/*` behavior is listed after the more specific paths. Every behavior sets `Compress` true. Cache policies set `EnableAcceptEncodingGzip` and `EnableAcceptEncodingBrotli`. Latest and slates use min/default/max TTL 60. Games use min/default/max TTL 31536000. The site behavior uses min 0, default 3600, max 31536000. Price class is `PriceClass_100`.

**ECR.** One repository, tagged `platform=linux/arm64`, scan on push. Lifecycle rules expire untagged images after 1 day and keep the newest 10 images.

**Secrets and SSM.** `sports-lab/bdl-api-key` is an empty Secrets Manager secret (no `SecretString` in the template). Set the real BallDontLie key out of band:

```bash
aws secretsmanager put-secret-value --region us-east-1 \
  --secret-id sports-lab/bdl-api-key --secret-string "$BDL_API_KEY"
```

SSM parameters publish the four bucket names, the repository URI, the distribution id, the alert email, the off-season months, the Fargate network settings, and the BallDontLie secret ARN.

**Outputs.** `CfnOutput` exports `GitHubDeployRoleArn`, `RdsInstanceIdentifier`, `RdsEndpointAddress`, `DistributionDomainName`, `FargateSecurityGroupId`, and `PublicSubnetIds`. Export names are `SportsLabProd-<name>`. Values are stack tokens. No account id is hardcoded.

**GitHub OIDC.** Default synthesis creates `AWS::IAM::OIDCProvider` for `https://token.actions.githubusercontent.com` with client id `sts.amazonaws.com` and the public GitHub thumbprints. Pass `-c githubOidcProviderArn=...` to reuse a provider that already exists. The deploy role trusts `sts:AssumeRoleWithWebIdentity` only when `sub` is `repo:eason034056/sports-lab:ref:refs/heads/master`. It may assume the four CDK bootstrap roles (`deploy`, `file-publishing`, `image-publishing`, `lookup`) for qualifier `hnb659fds` in `us-east-1`, push to the pipeline repository, write the four buckets, and create CloudFront invalidations. `ecr:GetAuthorizationToken` is the only action on `*`, because that API does not accept a resource ARN. The template contains no `AWS::IAM::User` and no `AWS::IAM::AccessKey`. This change does not add a GitHub Actions workflow file.

**Budget.** `AWS::Budgets::Budget` monthly cost limit is 110 USD. Email notifications use `ABSOLUTE_VALUE` thresholds 50 and 65, type `ACTUAL`, subscriber type `EMAIL`. The default address is `alerts@example.com`. Override it with `-c alertEmail=ops@example.com`. The same value is stored in `/sports-lab/alerts/email`.

## RED

Command: `uv run pytest infra/tests/test_stack.py --tb=short -q`

The tests imported `infra.stack`, which did not exist yet.

```text
E   ModuleNotFoundError: No module named 'infra.stack'
=========================== short test summary info ============================
FAILED infra/tests/test_stack.py::test_single_production_stack_in_us_east_1
FAILED infra/tests/test_stack.py::test_stage_context_does_not_add_a_staging_stack
FAILED infra/tests/test_stack.py::test_existing_oidc_provider_arn_is_reused
FAILED infra/tests/test_stack.py::test_alert_email_can_be_overridden_from_context
ERROR infra/tests/test_stack.py::test_no_nat_gateways_or_vpc_endpoints
ERROR infra/tests/test_stack.py::test_public_subnets_and_isolated_database_subnets
ERROR infra/tests/test_stack.py::test_fargate_sg_has_no_inbound_and_rds_allows_only_5432
ERROR infra/tests/test_stack.py::test_rds_postgres_16_micro_single_az_gp3_encrypted_private
ERROR infra/tests/test_stack.py::test_rds_backup_retention_enables_pitr_and_instance_can_be_stopped
ERROR infra/tests/test_stack.py::test_rds_password_comes_from_secrets_manager
ERROR infra/tests/test_stack.py::test_exactly_four_locked_down_buckets
ERROR infra/tests/test_stack.py::test_models_bucket_is_versioned
ERROR infra/tests/test_stack.py::test_public_data_expires_gamelog_after_three_days
ERROR infra/tests/test_stack.py::test_cloudfront_uses_default_domain_and_oac
ERROR infra/tests/test_stack.py::test_cloudfront_compresses_site_and_json
ERROR infra/tests/test_stack.py::test_cloudfront_cache_ttls
ERROR infra/tests/test_stack.py::test_ecr_prunes_untagged_and_old_images
ERROR infra/tests/test_stack.py::test_bdl_secret_is_a_placeholder_without_a_committed_key
ERROR infra/tests/test_stack.py::test_ssm_parameters_publish_runtime_config
ERROR infra/tests/test_stack.py::test_github_oidc_trusts_only_master
ERROR infra/tests/test_stack.py::test_deploy_role_is_least_privilege_without_iam_users
ERROR infra/tests/test_stack.py::test_monthly_budget_alerts_at_50_and_65
========================= 4 failed, 18 errors in 0.57s =========================
```

Every failure and error is `ModuleNotFoundError: No module named 'infra.stack'`.

## GREEN

| Command | Result |
| --- | --- |
| `uv run pytest infra/tests/test_stack.py --tb=line -q` | 22 passed |
| `uv run pytest --tb=line -q` | 205 passed (packages, scripts, and infra) |
| `uv run ruff check .` | All checks passed |
| `uv run ruff format --check .` | 16 files already formatted |
| `python3 scripts/check_no_data.py .` | Data guard check passed |
| `pnpm -r test` | `web`: No tests yet |
| `pnpm -r lint` | `web`: No linting configured yet |

`scripts/check_attribution.py` is not on `dev`, so that script was not run.

## cdk synth

Command, with AWS credential environment variables unset:

```bash
npx --yes aws-cdk@2.1150.0 synth --output /tmp/spo176-cli.out
```

Exit code 0. The CLI printed `87 feature flags are not configured`. That notice does not change the template. Flags were left unset so the CLI and the pytest synthesis follow the same library defaults.

Resource counts in `SportsLabProd.template.json`:

| Type | Count |
| --- | --- |
| `AWS::EC2::VPC` | 1 |
| `AWS::EC2::NatGateway` | 0 |
| `AWS::EC2::VPCEndpoint` | 0 |
| `AWS::EC2::Subnet` | 4 (2 public, 2 isolated) |
| `AWS::EC2::SecurityGroup` | 2 |
| `AWS::EC2::SecurityGroupIngress` | 1 (tcp 5432) |
| `AWS::RDS::DBInstance` | 1 |
| `AWS::RDS::DBCluster` | 0 |
| `AWS::S3::Bucket` | 4 |
| `AWS::CloudFront::Distribution` | 1 |
| `AWS::CloudFront::CachePolicy` | 3 (TTL 60/60/60, 31536000/31536000/31536000, and site 0/3600/31536000) |
| `AWS::CloudFront::OriginAccessControl` | 2 |
| `AWS::ECR::Repository` | 1 |
| `AWS::IAM::OIDCProvider` | 1 |
| `AWS::IAM::Role` | 1 |
| `AWS::IAM::User` | 0 |
| `AWS::IAM::AccessKey` | 0 |
| `AWS::SecretsManager::Secret` | 2 |
| `AWS::SSM::Parameter` | 11 |
| `AWS::Budgets::Budget` | 1 |
| `AWS::CertificateManager::Certificate` | 0 |
| `AWS::Route53::HostedZone` | 0 |

RDS properties in the template: `Engine=postgres`, `EngineVersion=16`, `DBInstanceClass=db.t4g.micro`, `MultiAZ=false`, `AllocatedStorage=20`, `StorageType=gp3`, `StorageEncrypted=true`, `PubliclyAccessible=false`, `BackupRetentionPeriod=7`.

Budget: `BudgetLimit {Amount: 110, Unit: USD}`, email thresholds 50 and 65 with `ThresholdType=ABSOLUTE_VALUE` and `SubscriptionType=EMAIL`.

`python -m infra.app` also synthesizes successfully. Its validation report conclusion is success. Rule W3010 is suppressed, with zero remaining violations.

## Mutation check

Each edit was reverted before the next one. After the last revert, `uv run pytest` was 205 passed.

| Edit | Pytest |
| --- | --- |
| `nat_gateways=0` changed to `nat_gateways=1` | 1 failed, 21 passed. `test_no_nat_gateways_or_vpc_endpoints`: Expected 0 `AWS::EC2::NatGateway` but found 1 |
| `InstanceSize.MICRO` changed to `InstanceSize.SMALL` | 1 failed, 21 passed. `test_rds_postgres_16_micro_single_az_gp3_encrypted_private`: `db.t4g.small` != `db.t4g.micro` |
| `LATEST_TTL` changed from 60 seconds to 300 seconds | 1 failed, 21 passed. `test_cloudfront_cache_ttls`: `(300, 300, 300) != (60, 60, 60)` |
| `backup_retention` changed from 7 days to 1 day | 1 failed, 21 passed. `test_rds_backup_retention_enables_pitr_and_instance_can_be_stopped`: `1 != 7` |

## Blast radius

Existing Python tests under `packages/` and `scripts/` passed in the same `uv run pytest` run (183 tests plus the 22 new ones). Node scripts in `apps/web` still print their placeholder success lines. CI workflow files were not edited. `cdk.out/` and `cdk.context.json` are gitignored so a local synthesis does not enter the tree.

## QA round 1

The credentials secret resource now has `DeletionPolicy: Retain` and `UpdateReplacePolicy: Retain`. Retain is applied on the `DatabaseSecret` child (`Postgres/Secret`), because `instance.secret` is only the `SecretTargetAttachment`. `DeletionProtection` is true. `StopDBInstance` still works with that setting. The QA probe file does not assert `DeletionProtection`. The unit test `test_rds_backup_retention_enables_pitr_and_instance_can_be_stopped` asserts it is true.

Six outputs export the deploy role ARN, the RDS identifier, the RDS endpoint address, the CloudFront domain name, the Fargate security group id, and the public subnet ids. The models bucket expires noncurrent versions after 90 days. `infra/tests/test_stack_qa_probe.py` has 10 strict probes. The xfail marker is not present.

| Command | Result |
| --- | --- |
| `uv run pytest --tb=line -q` | 216 passed, 0 xfailed (23 in `test_stack.py`, 10 in `test_stack_qa_probe.py`) |
| `uv run ruff check .` | All checks passed |
| `uv run ruff format --check .` | 18 files already formatted |
| `python3 scripts/check_no_data.py .` | Data guard check passed |
| `npx --yes aws-cdk@2.1150.0 synth --output /tmp/spo176-qa.out` | Exit 0. `sports-lab/rds/credentials` is `DeletionPolicy: Retain` and `UpdateReplacePolicy: Retain`. The CLI printed that 87 feature flags are not configured. |
