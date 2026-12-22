# SPO-202: CloudFront subdirectory index.html rewrite

## Summary

The live distribution served `/` and `/picks/index.html`, but `/picks`, `/picks/`, and the same pair for `/method`, `/slip`, and `/event` returned S3 403. Origin access control plus `default_root_object = "index.html"` only rewrites `/`. This change adds a CloudFront Function on the site default behavior that appends `index.html` for directory URIs. `/data/v1/*` behaviors stay unchanged.

## Decisions

| Topic | Choice |
| --- | --- |
| Rewrite | Viewer-request CloudFront Function, JS 2.0, auto-publish. |
| Trailing slash | `/` becomes `/index.html`. `/picks/` becomes `/picks/index.html`. |
| No extension | `/picks` becomes `/picks/index.html`. `/v1.0/picks` becomes `/v1.0/picks/index.html`. |
| Files | Last path segment with a `.` is left alone, including `/_next/static/app.js`, `/favicon.ico`, and `/robots.txt`. |
| JSON paths | The function is attached only to `DefaultCacheBehavior`. `/data/v1/*` cache behaviors do not run it. |

## TDD

RED commit `79e40c7`. Command:

```
uv run pytest infra/tests/ --tb=line -q
```

collected 61 items and reported 16 failed, 45 passed. The failures were the missing `AWS::CloudFront::Function`, the missing viewer-request association, and the handler checks that need that function code.

GREEN: the same command collected 61 items and reported 61 passed.

## pstack

### Workflow

Read `infra/src/infra/stack.py` and `infra/tests/` before editing. `CLAUDE.md` is not in this repository. Tests were written first, RED was confirmed, then the CloudFront Function and this summary were added until those tests passed.

### Prove-it-works

| Command | Result |
| --- | --- |
| `uv run pytest infra/tests/` | RED: 16 failed, 45 passed. GREEN: 61 passed. |
| `uv run pytest` | Exit 0. `1012 passed, 1 xfailed`. The xfail is the existing `packages/db/tests/test_qa_probe_pr5.py::test_core_tables_carry_a_league_key`. |
| `uv run ruff check .` | Exit 0. `All checks passed!` |
| `uv run ruff format --check .` | Exit 0. `263 files already formatted` |
| `uv run python scripts/check_no_data.py` | Exit 0. `Data guard check passed` |
| `npx --yes aws-cdk@2.1150.0 synth SportsLabProd -c alertEmail=test@example.com -c githubOidcProviderArn="arn:aws:iam::031976263011:oidc-provider/token.actions.githubusercontent.com"` | Exit 0. Template includes `AWS::CloudFront::Function` `SiteIndexRewrite514B0DCF` with runtime `cloudfront-js-2.0` and `AutoPublish` true. `DefaultCacheBehavior` has a `viewer-request` association. `/data/v1/*` behaviors have no function associations. |

### Blast-radius

Synthesized `SportsLabProd` before vs after: one added resource `SiteIndexRewrite514B0DCF`. Existing resource `Cdn9963B1AD` gained `DefaultCacheBehavior.FunctionAssociations` only. `CDKMetadata` analytics payload changed with the new construct. Cache behaviors for `/data/v1/*` stayed identical. Stateful logical IDs stayed byte-identical:

- `Postgres9DC8BB04`
- `RawBucket0C3EE094`
- `ModelsBucketA3610ED4`
- `PublicDataBucket2EEA6267`
- `SiteBucket397A1860`
- `Vpc8378EB38`
- `MonthlyCostBudget`

## Checks

```
uv run pytest infra/tests/
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run python scripts/check_no_data.py
npx --yes aws-cdk@2.1150.0 synth SportsLabProd -c alertEmail=test@example.com -c githubOidcProviderArn="arn:aws:iam::031976263011:oidc-provider/token.actions.githubusercontent.com"
```

`docs/progress.md` is not part of this change.

## Caveats

* Live AWS deploy was not run from this environment. After the next production deploy, `/picks` and `/picks/` should return the picks page.
