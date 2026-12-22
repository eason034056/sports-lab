# SPO-200: Snapshot Dockerfile and production deploy workflow

## Summary

This change adds an arm64 `Dockerfile` for the `sports-lab-snapshot` Fargate task, a GitHub Actions production deploy workflow, a CI static-export build, and the one-time bootstrap notes required before `master` auto-deploy. `GitHubDeployRole` now has a fixed role name and can read `SportsLabProd` outputs. The seven stateful logical IDs stay unchanged.

## Decisions

| Topic | Choice |
| --- | --- |
| Image | `python:3.12-slim`, `uv sync --frozen --no-dev --package dispatcher`, non-root user `snapshot`. |
| Command | `CMD ["python", "-m", "dispatcher.snapshot_task"]`. The task definition already sets that command, so the image does not set `ENTRYPOINT`. |
| Deploy role | Physical name `GitHubDeployRole`. Trust is `repo:eason034056@129682160/sports-lab@1492295245:ref:refs/heads/master`. ARN used by the workflow: `arn:aws:iam::031976263011:role/GitHubDeployRole`. Adding explicit `RoleName: GitHubDeployRole` is create-only in CloudFormation: safe for a fresh first deploy, and it replaces the role if a stack already exists. |
| Outputs | `EcrRepositoryUri`, `StaticSiteBucketName`, and `CloudFrontDistributionId`. Those ids do not collide with existing SSM or bucket constructs. |
| Extra IAM | `cloudformation:DescribeStacks` on `SportsLabProd`. CDK, ECR, S3, and CloudFront rights were already present. |
| Alert email | Fail before AWS when `vars.ALERT_EMAIL` is empty or `alerts@example.com`. CDK receives the whitespace-trimmed value. |
| Job gate | `if: github.ref == 'refs/heads/master'` so `workflow_dispatch` from another branch stops immediately. |
| CDK CLI | `npx --yes aws-cdk@2.1150.0`. |

## TDD

RED commit `69de789`. Command:

```
uv run pytest scripts/test_spo200_deploy.py --tb=line -q
```

collected 7 items and reported 7 failed. Failures were the missing `Dockerfile`, `.dockerignore`, `deploy.yml`, `pnpm -r build` in CI, stack outputs, and task summary.

QA Round 1 RED commit `2505814`. Command:

```
uv run pytest infra/tests/test_stack.py infra/tests/test_stack_qa_probe.py scripts/test_spo200_deploy.py --tb=line -q
```

collected 42 items and reported 9 failed, 33 passed. Failures were the legacy OIDC subject `repo:eason034056/sports-lab:ref:refs/heads/master`, the missing deploy job `if`, the missing `alert_email` step id, and the task summary still naming the legacy subject.

## pstack

### Workflow

Inspected `infra/`, `.github/workflows/`, `apps/web/next.config.ts`, `pyproject.toml`, `docs/runbook.md`, and `docs/pre-launch-checklist.md` before editing. `CLAUDE.md` is not in this repository. The Fargate task family is `sports-lab-snapshot`, architecture `ARM64`, image tag `latest`, command `python -m dispatcher.snapshot_task`, environment `BDL_API_KEY_SECRET`, `RDS_SECRET_ID`, and `SCHEDULE_BUCKET`. Tests were written first, RED was confirmed, then the image, workflows, stack, and docs were changed until those tests passed.

### Prove-it-works

Round 2 re-ran the same commands after the QA Round 1 GREEN change.

| Command | Result |
| --- | --- |
| `uv run pytest` | Exit 0. `993 passed, 1 xfailed`. The xfail is the existing `packages/db/tests/test_qa_probe_pr5.py::test_core_tables_carry_a_league_key`. |
| `uv run ruff check .` | Exit 0. `All checks passed!` |
| `uv run ruff format --check .` | Exit 0. `260 files already formatted` |
| `uv run python scripts/check_no_data.py .` | Exit 0. `Data guard check passed` |
| `pnpm -r lint` | Exit 0 |
| `pnpm -r test` | Exit 0. `Test Files 14 passed (14)`, `Tests 83 passed (83)` |
| `pnpm -r build` | Exit 0. Next.js static export wrote `apps/web/out` |
| `npx --yes aws-cdk@2.1150.0 synth SportsLabProd` | Exit 0. Template written under `/tmp/spo200-qa1`. Synthesized `GitHubDeployRole` trust `sub` is `repo:eason034056@129682160/sports-lab@1492295245:ref:refs/heads/master`. |
| YAML validation of `.github/workflows/deploy.yml` and `.github/workflows/ci.yml` | Parsed with PyYAML. Deploy triggers are `push` to `master` and `workflow_dispatch`. Deploy job `if` is `github.ref == 'refs/heads/master'`. CI jobs remain `python`, `node`, and `data-guard`. |
| Docker build of `Dockerfile` | Daemon started in this VM. `linux/arm64` Buildx build succeeded. Image architecture `arm64`, user `snapshot`, workdir `/app`, cmd `python -m dispatcher.snapshot_task`. A run without `SNAPSHOT_BATCH` printed `SNAPSHOT_BATCH is required` and exited 2. |

### Blast-radius

Compared synthesized `SportsLabProd` at `0268f8afee3eb398ee57b41b7996fceea95c8878` with this branch. All 7 stateful logical IDs are byte-identical:

- `Postgres9DC8BB04`
- `RawBucket0C3EE094`
- `ModelsBucketA3610ED4`
- `PublicDataBucket2EEA6267`
- `SiteBucket397A1860`
- `Vpc8378EB38`
- `MonthlyCostBudget`

IAM role count stayed 4 and IAM policy count stayed 4. Three of four roles and policies are unchanged: `SnapshotDispatcherRole41D3A8EF`, `SnapshotExecutionRole07E6B4EC`, `SnapshotTaskRole7FFF734A`, and their default policies. `GitHubDeployRoleED73FD64` gained physical name `GitHubDeployRole`. Its trust policy `sub` is now `repo:eason034056@129682160/sports-lab@1492295245:ref:refs/heads/master`. `GitHubDeployRoleDefaultPolicy26C27B56` gained `cloudformation:DescribeStacks` on `stack/SportsLabProd/*` so the workflow can read stack outputs. New outputs: `EcrRepositoryUri`, `StaticSiteBucketName`, `CloudFrontDistributionId`.

## QA Round 1

Must-fix: this repository was created on `2026-12-11T06:42:57Z`, after GitHub's immutable OIDC subject change. Actions in this repo emit `repo:eason034056@129682160/sports-lab@1492295245:ref:refs/heads/master`. `GITHUB_REPOSITORY_SUBJECT` now uses that value.

Should-fix: the deploy job is gated with `if: github.ref == 'refs/heads/master'`. The CDK deploy step passes the whitespace-trimmed `ALERT_EMAIL` from `steps.alert_email.outputs.email`. The Deploy role row records that explicit `RoleName: GitHubDeployRole` is create-only in CloudFormation.

## Checks

```
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run python scripts/check_no_data.py .
pnpm -r lint
pnpm -r test
pnpm -r build
npx --yes aws-cdk@2.1150.0 synth SportsLabProd
```

`cdk synth` is the blast-radius command for this change.

`docs/progress.md` is not part of this change.

## Caveats

* Live AWS deploy, ECR push, S3 sync, and CloudFront invalidation were not run from this environment.
* `CLAUDE.md` is not in this repository.
* `python:3.12-slim` is multi-arch, including `linux/arm64`. The production workflow builds `linux/arm64` with QEMU and Buildx.
