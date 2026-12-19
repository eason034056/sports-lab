"""Closing line value: close definition, sign, and missing closes."""

from __future__ import annotations

from backtest.clv import closing_line, clv_for_pick, score_clv
from helpers import scored_row


def test_close_is_the_latest_pre_tip_line_and_1h_is_last() -> None:
    lines = {
        "12h": 20.5,
        "6h": 21.0,
        "3h": 21.5,
        "1h": 22.0,
    }
    assert closing_line(lines) == 22.0
    assert closing_line({"12h": 20.5, "6h": 21.0, "3h": 21.5}) == 21.5
    assert closing_line({"12h": 20.5}) == 20.5
    assert closing_line({}) is None


def test_over_clv_is_positive_when_the_close_is_higher() -> None:
    assert clv_for_pick("over", pick_line=20.5, close_line=21.5) == 1.0
    assert clv_for_pick("over", pick_line=20.5, close_line=19.5) == -1.0


def test_under_clv_is_positive_when_the_close_is_lower() -> None:
    assert clv_for_pick("under", pick_line=20.5, close_line=19.5) == 1.0
    assert clv_for_pick("under", pick_line=20.5, close_line=21.5) == -1.0


def test_missing_close_is_excluded_and_counted() -> None:
    rows = [
        scored_row(game_id=1, prediction=12.0, line=10.5, close_line=11.5),
        scored_row(game_id=2, prediction=9.0, line=10.5, close_line=9.5),
        scored_row(game_id=3, prediction=12.0, line=10.5, close_line=None),
        scored_row(game_id=4, prediction=10.5, line=10.5, close_line=11.0),
    ]
    report = score_clv(rows)
    assert report.n_missing_close == 1
    assert report.n_clv == 2
    assert report.mean_clv == 1.0
    assert report.share_positive == 1.0
