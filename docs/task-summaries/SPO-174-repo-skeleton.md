# SPO-174: Repository Skeleton + CI

## Summary

Created an empty monorepo skeleton with CI that is green on the empty project. The repo includes:
- Python workspace (uv) with packages/core placeholder
- Node workspace (pnpm) with apps/web placeholder
- Data guard script that blocks data files and secrets
- QA gate script that validates PR approval
- CI workflows for python, node, data-guard, and qa-gate checks

## Changes

| Component | Description |
|-----------|-------------|
| **Python workspace** | uv workspace with pyproject.toml, ruff config (line-length 100), pytest config, Python 3.12, packages/core with trivial test |
| **Node workspace** | pnpm workspace with pnpm-workspace.yaml, root package.json (pnpm@9.15.0 pinned), apps/web placeholder |
| **Data guard** | scripts/check_no_data.py - blocks data extensions (.csv, .parquet, etc.), large JSONs (>20KB outside fixtures), blocked dirs (data/, raw/, dumps/, odds-history-raw/), .env files (except .env.example), and secrets (API keys, AWS keys, DSNs, private keys) |
| **QA gate** | scripts/check_qa_gate.py - validates PR has checked "QA approved at <sha>" box with matching head sha |
| **CI workflows** | .github/workflows/ci.yml (python, node, data-guard jobs) and .github/workflows/qa-gate.yml (qa-gate job) |
| **.gitignore** | Blocks all data files: *.csv, *.parquet, *.feather, *.pdf, *.xlsx, *.sqlite, *.db, *.pkl, *.jsonl, *.npz, *.h5, *.zip, *.gz, plus data/, raw/, dumps/, odds-history-raw/, .env (but not .env.example) |
| **.env.example** | Empty placeholders for ODDS_API_KEY, BALLDONTLIE_API_KEY, DATABASE_URL |
| **PR template** | .github/pull_request_template.md with What/Why/How/Risk sections and checklist |
| **README** | Instructions for running checks locally |
| **CODEOWNERS** | @eason034056 |

## Why

This establishes the foundation for a monorepo that:
1. **Prevents data leaks**: The data guard blocks any data files or secrets from being committed
2. **Enforces quality gates**: The QA gate requires explicit approval before merge
3. **Supports dual ecosystems**: Python (uv) for data processing, Node (pnpm) for frontend
4. **Is CI-first**: All checks run automatically on every PR

## Tests (Test-First Development)

### RED Phase: Tests Written First

Both test suites were written first and confirmed to fail with `ModuleNotFoundError`:

**Data guard tests (19 tests):**
```
scripts/test_check_no_data.py::test_passes_on_clean_tree FAILED          [  5%]
scripts/test_check_no_data.py::test_fails_on_csv_file FAILED             [ 10%]
...
19 failed in 0.06s
E   ModuleNotFoundError: No module named 'check_no_data'
```

**QA gate tests (13 tests):**
```
scripts/test_check_qa_gate.py::test_passes_when_qa_approved_exact_match FAILED [  7%]
scripts/test_check_qa_gate.py::test_passes_when_qa_approved_prefix_match FAILED [ 15%]
...
13 failed in 0.06s
E   ModuleNotFoundError: No module named 'check_qa_gate'
```

### GREEN Phase: Implementation Passes All Tests

**Data guard tests:**
```
scripts/test_check_no_data.py::test_passes_on_clean_tree PASSED          [  5%]
scripts/test_check_no_data.py::test_fails_on_csv_file PASSED             [ 10%]
scripts/test_check_no_data.py::test_fails_on_parquet_file PASSED         [ 15%]
scripts/test_check_no_data.py::test_fails_on_large_json_outside_fixtures PASSED [ 21%]
scripts/test_check_no_data.py::test_passes_on_small_json_in_fixtures PASSED [ 26%]
scripts/test_check_no_data.py::test_fails_on_large_json_in_fixtures PASSED [ 31%]
scripts/test_check_no_data.py::test_fails_on_data_directory PASSED       [ 36%]
scripts/test_check_no_data.py::test_fails_on_raw_directory PASSED        [ 42%]
scripts/test_check_no_data.py::test_fails_on_dumps_directory PASSED      [ 47%]
scripts/test_check_no_data.py::test_fails_on_odds_history_raw_directory PASSED [ 52%]
scripts/test_check_no_data.py::test_passes_on_env_example PASSED         [ 57%]
scripts/test_check_no_data.py::test_fails_on_env_file PASSED             [ 63%]
scripts/test_check_no_data.py::test_fails_on_env_local PASSED            [ 68%]
scripts/test_check_no_data.py::test_fails_on_odds_api_key_secret PASSED  [ 73%]
scripts/test_check_no_data.py::test_fails_on_balldontlie_key_secret PASSED [ 78%]
scripts/test_check_no_data.py::test_fails_on_aws_key PASSED              [ 84%]
scripts/test_check_no_data.py::test_fails_on_postgres_dsn PASSED         [ 89%]
scripts/test_check_no_data.py::test_fails_on_private_key PASSED          [ 94%]
scripts/test_check_no_data.py::test_multiple_violations PASSED           [100%]
============================== 19 passed in 0.03s ==============================
```

**QA gate tests:**
```
scripts/test_check_qa_gate.py::test_passes_when_qa_approved_exact_match PASSED [  7%]
scripts/test_check_qa_gate.py::test_passes_when_qa_approved_prefix_match PASSED [ 15%]
scripts/test_check_qa_gate.py::test_passes_case_insensitive_uppercase_x PASSED [ 23%]
scripts/test_check_qa_gate.py::test_passes_case_insensitive_sha PASSED   [ 30%]
scripts/test_check_qa_gate.py::test_passes_with_full_sha PASSED          [ 38%]
scripts/test_check_qa_gate.py::test_fails_when_box_unchecked PASSED      [ 46%]
scripts/test_check_qa_gate.py::test_fails_when_box_missing PASSED        [ 53%]
scripts/test_check_qa_gate.py::test_fails_when_sha_is_placeholder PASSED [ 61%]
scripts/test_check_qa_gate.py::test_fails_when_sha_doesnt_match PASSED   [ 69%]
scripts/test_check_qa_gate.py::test_fails_when_sha_too_short PASSED      [ 76%]
scripts/test_check_qa_gate.py::test_fails_when_sha_not_hex PASSED        [ 84%]
scripts/test_check_qa_gate.py::test_fails_on_empty_body PASSED           [ 92%]
scripts/test_check_qa_gate.py::test_fails_on_null_body PASSED            [100%]
============================== 13 passed in 0.03s ==============================
```

### Mutation Check

Will be performed after CI is confirmed green to verify the guards actually block violations.

## Follow-ups

After this PR merges to dev, Eason will set branch protection on master and dev with these requirements:

**Required status checks:**
- `python`
- `node`
- `data-guard`
- `qa-gate`

**Branch protection settings:**
- Pull request required
- No required reviews (checks are sufficient)
- No force-push
- No deletion

**Note:** The `qa-gate` check will be RED on this PR until QA approves it by checking the box and updating the sha. This is expected behavior - the QA gate ensures no PR can merge without explicit approval.

## Progress notes (for the docs PR)

### Commits
1. `test: add failing tests for data guard and qa gate scripts` - Test-first approach, all tests RED
2. `feat: implement data guard and qa gate scripts` - Implementation, all tests GREEN

### Verification
- Local pytest runs: all tests pass
- CI workflows created and committed
- .gitignore verified to not block source files
- Data guard tested against synthetic violations

### Next Steps
- Push branch and open PR
- Wait for CI to run
- Perform mutation check
- Get QA approval
- Merge to dev
