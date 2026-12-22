"""Walk-forward selection through 2024-25 and one 2025-26 holdout exam.

Selection reuses ``models.walkforward.run_walk_forward_selection``. The
holdout reuses ``run_holdout_evaluation``. A second holdout call does not
refit. It returns the ledger count as ``retest_count``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from models.contract import CandidateSpec, HoldoutAlreadyEvaluatedError
from models.ledger import count_holdout_runs
from models.walkforward import (
    HoldoutResult,
    SelectionResult,
    run_holdout_evaluation,
    run_walk_forward_selection,
)

VALIDATION_END_SEASON = "2024-25"
HOLDOUT_SEASON = "2025-26"
SELECTION_LINE_SEASONS = ("2023-24", "2024-25")


def _season_year(season: str) -> int:
    head, _, _tail = season.partition("-")
    if len(head) != 4 or not head.isdigit():
        raise ValueError(f"season must look like 2024-25, not {season}")
    return int(head)


@dataclass(frozen=True, slots=True)
class HoldoutExam:
    """The holdout result, or the retest count when the exam already ran."""

    result: HoldoutResult | None
    retest_count: int
    already_evaluated: bool


def run_selection(
    conn,
    rows: Sequence[object],
    *,
    market: str,
    candidates: Sequence[CandidateSpec],
    experiment_id: str,
    code_sha: str,
    bootstrap_seed: int = 0,
) -> SelectionResult:
    """Select ``H*`` by walk-forward through ``2024-25``. Holdout rows stay out."""
    # Hit rate is scored on 2023-24 and 2024-25. Earlier seasons train the
    # fold and are not selection seasons. Holdout 2025-26 stays out.
    usable = [
        row
        for row in rows
        if row.market == market
        and _season_year("2020-21")
        <= _season_year(row.season)
        <= _season_year(VALIDATION_END_SEASON)
    ]
    return run_walk_forward_selection(
        conn,
        usable,
        market=market,
        candidates=candidates,
        experiment_id=experiment_id,
        validation_end_season=VALIDATION_END_SEASON,
        holdout_season=HOLDOUT_SEASON,
        eval_seasons=SELECTION_LINE_SEASONS,
        code_sha=code_sha,
        bootstrap_seed=bootstrap_seed,
    )


def run_holdout_exam(
    conn,
    rows: Sequence[object],
    *,
    selection: SelectionResult,
    store,
    artifact_key: str,
    version: str,
) -> HoldoutExam:
    """Score ``2025-26`` once. A rerun surfaces the ledger count and does not refit."""
    existing = count_holdout_runs(
        conn, experiment_id=selection.experiment_id, market=selection.market
    )
    if existing > 0:
        return HoldoutExam(result=None, retest_count=existing, already_evaluated=True)
    try:
        result = run_holdout_evaluation(
            conn,
            rows,
            selection=selection,
            store=store,
            artifact_key=artifact_key,
            version=version,
        )
    except HoldoutAlreadyEvaluatedError:
        again = count_holdout_runs(
            conn, experiment_id=selection.experiment_id, market=selection.market
        )
        return HoldoutExam(result=None, retest_count=again, already_evaluated=True)
    return HoldoutExam(result=result, retest_count=0, already_evaluated=False)
