# SPO-197: Weekly retrain and gated model switch

## Summary

`run_weekly_retrain` fits one LightGBM candidate per market with the locked exam variant, removes a seven-day holdout that ends yesterday from candidate training, and registers the candidate. Both models are scored only on holdout days strictly after the live model's `trained_through` and strictly after the candidate training cutoff. The report records that scored window. The live row does not change. When scored days exist and the candidate holdout MAE is less than or equal to the live holdout MAE, the result includes email text for Eason. The text is returned to the caller. Nothing is sent. If no out-of-sample days remain, the candidate is not a winner and no email text is written.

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

`uv run pytest` reported 940 passed and 1 xfailed. Postgres was local and throwaway. Production RDS and S3 were not written. No AWS schedule was deployed. No email was sent.

## Out-of-sample live comparison

A delayed approval can retrain the serving model through days that later fall inside the next weekly holdout. Example: weekly retrain on 2026-12-01, approved switch on 2026-12-05 trains serving through 2026-12-04, next weekly retrain on 2026-12-08. The scored window is then 2026-12-05 through 2026-12-07. Days the live model trained through are left out of both MAE values.

RED commit `30a5bdb` added the delayed-approval test and the empty-window test. Both failed before the comparison change:

```
assert datetime.date(2026, 12, 1) > datetime.date(2026, 12, 4)
assert '2026-12-01' in {None, ''}
```

## Mutation check

Each break was restored after the failing run.

1. Approval gate removed from `promote_model_version`. `test_candidate_does_not_go_live_without_approval` failed: `DID NOT RAISE ApprovalRequiredError`.
2. Candidate training kept the holdout days. `test_comparison_is_out_of_sample_only` failed: `trained_through` `2026-11-30` was not before window start `2026-11-24`.
3. Rollback returned the current live row and did not promote the previous version. `test_approved_switch_and_rollback_restore_the_previous_version` failed: live version stayed `pts-serve-2026-12-01` instead of `pts-live`.
4. The live-model cutoff was dropped, so scoring used holdout days the live model had trained through. `test_delayed_approval_scores_only_days_after_live_trained_through` failed: window start `2026-12-01` was not after live `trained_through` `2026-12-04`. `test_no_out_of_sample_days_keeps_live_without_a_win` failed: window start stayed `2026-12-01`.

After restore, the eleven weekly-retrain tests passed.

## Caveats

* Email delivery is a later ticket. These tests only check that the report and the email text exist.
* The previous live version is stored in the live row metrics, because the registry table has no switch-log column.
* Tests use synthetic labeled rows. They do not retrain on a historical production database.
