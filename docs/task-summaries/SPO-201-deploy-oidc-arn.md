# SPO-201: Pass existing GitHub OIDC provider ARN in deploy.yml

## Summary

The production deploy step now passes `-c githubOidcProviderArn="arn:aws:iam::031976263011:oidc-provider/token.actions.githubusercontent.com"` so CloudFormation reuses the GitHub OIDC provider that already exists in account `031976263011`. The trimmed alert email is passed through the step `env` block. Section 0 of the pre-launch checklist documents the same context flag for accounts that already have the provider. The seven stateful logical IDs stay unchanged.

## Decisions

| Topic | Choice |
| --- | --- |
| Existing provider | Pass the known ARN. Do not call `aws iam list-open-id-connect-providers`, because `GitHubDeployRole` does not have that permission. |
| Alert email | Move `${{ steps.alert_email.outputs.email }}` into the deploy step `env` as `ALERT_EMAIL`, then pass `-c alertEmail="$ALERT_EMAIL"`. |
| Checklist | Section 0 notes the OIDC context flag for accounts that already have the GitHub OIDC provider. |

## TDD

RED commit `ea83384`. Command:

```
uv run pytest scripts/test_spo200_deploy.py --tb=line -q
```

collected 12 items and reported 4 failed, 8 passed. Failures were the missing OIDC context flag on the deploy step, inline alert-email interpolation, the missing checklist note, and the missing SPO-201 task summary. The stack reuse check already passed because `_oidc_provider_arn()` already accepts `githubOidcProviderArn`.

## pstack

### Workflow

Inspected `.github/workflows/deploy.yml`, `docs/pre-launch-checklist.md`, `infra/src/infra/stack.py`, and `scripts/test_spo200_deploy.py` before editing. Tests were written first, RED was confirmed, then the workflow, checklist, and this summary were changed until those tests passed.

### Prove-it-works

| Command | Result |
| --- | --- |
| `uv run pytest` | Exit 0. `996 passed, 1 xfailed`. The xfail is the existing `packages/db/tests/test_qa_probe_pr5.py::test_core_tables_carry_a_league_key`. |
| `uv run ruff check .` | Exit 0. `All checks passed!` |
| `uv run python scripts/check_no_data.py` | Exit 0. `Data guard check passed` |
| `npx --yes aws-cdk@2.1150.0 synth SportsLabProd -c alertEmail=test@example.com -c githubOidcProviderArn="arn:aws:iam::031976263011:oidc-provider/token.actions.githubusercontent.com"` | Exit 0. Template has no `Custom::AWSCDKOpenIdConnectProvider` and no `AWS::IAM::OIDCProvider`. `GitHubDeployRole` trust `Federated` is `arn:aws:iam::031976263011:oidc-provider/token.actions.githubusercontent.com`. |

### Blast-radius

`git diff --stat dev...HEAD` is limited to `.github/workflows/deploy.yml`, `docs/pre-launch-checklist.md`, `scripts/test_spo200_deploy.py`, and `docs/task-summaries/SPO-201-deploy-oidc-arn.md`. Synthesized `SportsLabProd` with the existing provider ARN keeps these logical IDs:

- `Postgres9DC8BB04`
- `RawBucket0C3EE094`
- `ModelsBucketA3610ED4`
- `PublicDataBucket2EEA6267`
- `SiteBucket397A1860`
- `Vpc8378EB38`
- `MonthlyCostBudget`

## Checks

```
uv run pytest
uv run ruff check .
uv run python scripts/check_no_data.py
npx --yes aws-cdk@2.1150.0 synth SportsLabProd -c alertEmail=test@example.com -c githubOidcProviderArn="arn:aws:iam::031976263011:oidc-provider/token.actions.githubusercontent.com"
```

`docs/progress.md` is not part of this change.

## Caveats

* Live AWS deploy was not run from this environment.
* The first bootstrap on a fresh account that does not yet have the GitHub OIDC provider still omits `githubOidcProviderArn` so the stack can create it.
