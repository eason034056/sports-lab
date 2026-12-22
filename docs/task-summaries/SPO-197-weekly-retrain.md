# SPO-197: Weekly retrain and gated model switch

## Summary

`run_weekly_retrain` fits one LightGBM candidate per market with the locked exam variant, scores that candidate and the live model on a seven-day holdout that ends yesterday, and registers the candidate. The live row does not change. When the candidate holdout MAE is less than or equal to the live holdout MAE, the result includes email text for Eason. The text is returned to the caller. Nothing is sent.

`switch_live_model` and `rollback_live_model` require `approved=True`. `promote_model_version` and `register_model(..., status='live')` use the same check. After an approved switch, passing labeled rows retrains the serving model on every row through yesterday. The previous live version is stored on the new live row as `previous_live_version`, and rollback promotes that version again.

The snapshot writer still pins the first `model_version` for `(game_id, market, tip_utc)`. A switch after `12h` leaves `6h`, `3h`, and `1h` on that same version.

The 2025-26 exam is not rerun. Weekly retrain does not write `holdout_test`. The prop line stays off the feature matrix.

## Locked variants

| Market | Variant |
| --- | --- |
| `stl` | `per_snapshot.median.direct.box_only` |
| `pr`, `pa`, `ra`, `pra` | `pooled.median.sum_components.box_only` |
| other markets | `pooled.median.direct.box_only` |

Family is LightGBM. Game context stays off.

## Checks

RED commit `d5d9099`, before `models.retrain` existed:

```
uv run pytest packages/models/tests/test_weekly_retrain.py packages/predictions/tests/test_snapshot_switch_pin.py --tb=line -q
collected 10 items
10 failed
ImportError: cannot import name 'locked_variant' from 'models'
```

GREEN:

```
uv sync --frozen
uv run ruff check .
uv run ruff format --check .
uv run pytest
python3 scripts/check_no_data.py .
```

`uv run pytest` reported 938 passed and 1 xfailed. Postgres was local and throwaway. Production RDS and S3 were not written. No AWS schedule was deployed. No email was sent.

## Mutation check

Each break was restored after the failing run.

1. Approval gate removed from `promote_model_version`. `test_candidate_does_not_go_live_without_approval` failed: `DID NOT RAISE ApprovalRequiredError`.
2. Candidate training kept the holdout days. `test_comparison_is_out_of_sample_only` failed: `trained_through` `2026-11-30` was not before window start `2026-11-24`.
3. Rollback returned the current live row and did not promote the previous version. `test_approved_switch_and_rollback_restore_the_previous_version` failed: live version stayed `pts-serve-2026-12-01` instead of `pts-live`.

After restore, the ten new tests passed.

## Caveats

* Email delivery is a later ticket. These tests only check that the report and the email text exist.
* The previous live version is stored in the live row metrics, because the registry table has no switch-log column.
* Tests use synthetic labeled rows. They do not retrain on a historical production database.
