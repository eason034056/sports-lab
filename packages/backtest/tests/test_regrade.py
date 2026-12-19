"""Thirty-day regrade window for corrected official stats."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from backtest.regrade import StatCorrection, regrade
from helpers import scored_row


def test_correction_within_thirty_days_recomputes_the_hit() -> None:
    rows = [
        scored_row(
            game_id=1,
            prediction=12.0,
            actual=12.0,
            line=10.5,
            game_date_et=date(2025, 11, 1),
        )
    ]
    correction = StatCorrection(
        game_id=1,
        player_id=101,
        market="pts",
        actual=8.0,
        corrected_at=datetime(2025, 11, 20, 15, 0, tzinfo=UTC),
        game_date_et=date(2025, 11, 1),
    )
    result = regrade(rows, [correction])
    assert result.n_accepted == 1
    assert result.n_ignored_late == 0
    assert result.rows[0].actual == 8.0
    assert result.scores[("pts", "12h")].hit_rate == 0.0


def test_correction_after_thirty_days_is_ignored_and_counted() -> None:
    game_day = date(2025, 11, 1)
    rows = [
        scored_row(
            game_id=1,
            prediction=12.0,
            actual=12.0,
            line=10.5,
            game_date_et=game_day,
        )
    ]
    late = StatCorrection(
        game_id=1,
        player_id=101,
        market="pts",
        actual=8.0,
        corrected_at=datetime(2025, 11, 1, 23, 0, tzinfo=UTC) + timedelta(days=31),
        game_date_et=game_day,
    )
    result = regrade(rows, [late])
    assert result.n_accepted == 0
    assert result.n_ignored_late == 1
    assert result.rows[0].actual == 12.0
    assert result.scores[("pts", "12h")].hit_rate == 1.0


def test_correction_on_day_thirty_is_accepted() -> None:
    game_day = date(2025, 11, 1)
    rows = [
        scored_row(
            game_id=1,
            prediction=12.0,
            actual=12.0,
            line=10.5,
            game_date_et=game_day,
        )
    ]
    on_time = StatCorrection(
        game_id=1,
        player_id=101,
        market="pts",
        actual=9.0,
        corrected_at=datetime(2025, 12, 1, 12, 0, tzinfo=UTC),
        game_date_et=game_day,
    )
    result = regrade(rows, [on_time])
    assert result.n_accepted == 1
    assert result.rows[0].actual == 9.0
