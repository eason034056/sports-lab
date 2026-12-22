"""Forty-combo gate: recommendations, pushes, CI, MAE, and the pass rule."""

from __future__ import annotations

from backtest.gate import (
    GATE_CI_THRESHOLD,
    MIN_RECOMMENDATIONS,
    ComboScore,
    combo_passed,
    gate_combos,
    label_side,
    score_combo,
)
from db.constants import MARKETS, SNAPSHOT_POINTS
from helpers import many_hits, scored_row
from models.contract import BREAK_EVEN_HIT_RATE
from models.metrics import score_predictions


def test_gate_covers_every_market_and_snapshot_point() -> None:
    combos = gate_combos()
    assert len(combos) == 40
    assert combos == tuple((market, point) for market in MARKETS for point in SNAPSHOT_POINTS)
    assert MARKETS == (
        "pts",
        "reb",
        "ast",
        "fg3m",
        "stl",
        "blk",
        "pr",
        "pa",
        "ra",
        "pra",
    )
    assert SNAPSHOT_POINTS == ("12h", "6h", "3h", "1h")


def test_label_side_has_no_edge_threshold() -> None:
    assert label_side(10.6, 10.5) == "over"
    assert label_side(10.4, 10.5) == "under"
    assert label_side(10.5, 10.5) is None


def test_prediction_equal_to_line_is_not_a_recommendation() -> None:
    rows = [
        scored_row(game_id=1, prediction=12.0, actual=12.0, line=10.5),
        scored_row(game_id=2, prediction=10.5, actual=12.0, line=10.5),
        scored_row(game_id=3, prediction=9.0, actual=8.0, line=10.5),
    ]
    score = score_combo(rows)
    assert score.n == 2
    assert score.n_equal_line == 1
    assert score.n_decided == 2
    assert score.hit_rate == 1.0


def test_pushes_are_left_out_of_hit_rate_but_count_as_recommendations() -> None:
    rows = [
        scored_row(game_id=1, prediction=12.0, actual=12.0, line=10.5),
        scored_row(game_id=2, prediction=12.0, actual=10.5, line=10.5),
        scored_row(game_id=3, prediction=9.0, actual=12.0, line=10.5),
    ]
    score = score_combo(rows)
    assert score.n == 3
    assert score.n_push == 1
    assert score.n_decided == 2
    assert score.hit_rate == 0.5


def test_n_is_the_recommendation_count() -> None:
    rows = many_hits(4)
    rows.append(scored_row(game_id=50, prediction=10.5, actual=12.0, line=10.5))
    rows.append(scored_row(game_id=51, prediction=12.0, actual=10.5, line=10.5))
    score = score_combo(rows)
    assert score.n == 5
    assert MIN_RECOMMENDATIONS == 500


def test_ci_low_reuses_the_date_clustered_bootstrap() -> None:
    rows = many_hits(10)
    score = score_combo(rows, seed=0)
    labeled = [_MetricRow(row) for row in rows]
    expected = score_predictions(labeled, [row.prediction for row in rows], seed=0)
    assert score.ci_low == expected["ci_low"]
    assert score.hit_rate == expected["hit_rate"]
    assert score.mae == expected["mae"]
    assert score.naive_mae == expected["naive_mae"]


def test_combo_passes_only_when_all_three_rules_hold() -> None:
    passing = score_combo(many_hits(500), seed=0)
    assert passing.n >= 500
    assert passing.ci_low > GATE_CI_THRESHOLD
    assert passing.mae < passing.naive_mae
    assert combo_passed(passing) is True

    short = score_combo(many_hits(499), seed=0)
    assert short.n == 499
    assert combo_passed(short) is False

    misses = [
        scored_row(
            game_id=index,
            prediction=12.0,
            actual=8.0,
            line=10.5,
            naive=8.0,
        )
        for index in range(1, 501)
    ]
    missed = score_combo(misses, seed=0)
    assert missed.n == 500
    assert missed.ci_low <= GATE_CI_THRESHOLD
    assert combo_passed(missed) is False

    worse_mae = [
        scored_row(
            game_id=index,
            prediction=12.0,
            actual=12.0,
            line=10.5,
            naive=12.0,
        )
        for index in range(1, 501)
    ]
    tied = score_combo(worse_mae, seed=0)
    assert tied.mae == tied.naive_mae
    assert combo_passed(tied) is False


def test_ci_threshold_is_uncorrected_break_even() -> None:
    assert GATE_CI_THRESHOLD == BREAK_EVEN_HIT_RATE
    assert GATE_CI_THRESHOLD == 0.524
    score = score_combo(many_hits(500), seed=0)
    # A Holm correction across 40 combos would raise the bar well above 0.524.
    # The gate uses the raw lower bound.
    assert score.ci_low > 0.524
    assert combo_passed(score) is True
    # A lower bound just above 0.524 still passes. A 40-combo Holm bar would not.
    borderline = ComboScore(
        market="pts",
        snapshot_point="12h",
        n=500,
        n_decided=500,
        n_push=0,
        n_equal_line=0,
        hit_rate=0.56,
        ci_low=0.525,
        mae=1.0,
        naive_mae=2.0,
    )
    assert combo_passed(borderline) is True


def test_empty_combo_fails_with_zero_n() -> None:
    score = score_combo(())
    assert score.n == 0
    assert score.hit_rate is None
    assert combo_passed(score) is False


def test_gate_mae_ignores_prediction_equal_to_line_rows() -> None:
    rows = [
        scored_row(
            game_id=index,
            prediction=12.0,
            actual=12.0,
            line=10.5,
            naive=12.1,
        )
        for index in range(1, 501)
    ]
    passing = score_combo(rows, seed=0)
    assert passing.n == 500
    assert passing.mae == 0.0
    assert abs(passing.naive_mae - 0.1) < 1e-9
    assert combo_passed(passing) is True

    for offset in range(10):
        rows.append(
            scored_row(
                game_id=600 + offset,
                prediction=10.5,
                actual=20.0,
                line=10.5,
                naive=20.0,
            )
        )
    scored = score_combo(rows, seed=0)
    assert scored.n == 500
    assert scored.n_equal_line == 10
    assert scored.mae == 0.0
    assert abs(scored.naive_mae - 0.1) < 1e-9
    assert combo_passed(scored) is True


def test_gate_mae_still_includes_pushes() -> None:
    rows = [
        scored_row(game_id=1, prediction=12.0, actual=12.0, line=10.5, naive=12.0),
        scored_row(game_id=2, prediction=12.0, actual=10.5, line=10.5, naive=10.5),
    ]
    score = score_combo(rows)
    assert score.n == 2
    assert score.n_push == 1
    assert score.mae == 0.75
    assert score.naive_mae == 0.0


class _MetricRow:
    """Adapter so ``score_predictions`` can read a ``ScoredRow``."""

    def __init__(self, row: object) -> None:
        self.actual = row.actual
        self.line = row.line
        self.game_date_et = row.game_date_et
        self.features = {"player_target_mean_10": row.naive}
