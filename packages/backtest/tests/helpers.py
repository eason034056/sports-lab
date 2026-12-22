"""In-memory scored rows for backtest tests that do not need Postgres."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from backtest.rows import ScoredRow


def scored_row(
    *,
    game_id: int = 1,
    player_id: int = 101,
    market: str = "pts",
    snapshot_point: str = "12h",
    season: str = "2025-26",
    game_date_et: date | None = None,
    line: float = 10.5,
    actual: float = 12.0,
    prediction: float = 12.0,
    naive: float = 9.0,
    close_line: float | None = 11.5,
) -> ScoredRow:
    """Build one scored row. Dates default to a unique tip from ``game_id``."""
    day = game_date_et or date(2025, 11, 1) + timedelta(days=game_id)
    tip = datetime(day.year, day.month, day.day, 23, 0, tzinfo=UTC)
    hours = {"12h": 12, "6h": 6, "3h": 3, "1h": 1}[snapshot_point]
    return ScoredRow(
        game_id=game_id,
        player_id=player_id,
        market=market,
        snapshot_point=snapshot_point,
        season=season,
        tip_utc=tip,
        as_of=tip - timedelta(hours=hours),
        game_date_et=day,
        line=line,
        actual=actual,
        prediction=prediction,
        naive=naive,
        close_line=close_line,
    )


def many_hits(
    n: int,
    *,
    market: str = "pts",
    snapshot_point: str = "12h",
    start_game_id: int = 1,
) -> list[ScoredRow]:
    """``n`` over hits on distinct dates, with MAE better than the naive mean."""
    rows: list[ScoredRow] = []
    for index in range(n):
        rows.append(
            scored_row(
                game_id=start_game_id + index,
                market=market,
                snapshot_point=snapshot_point,
                actual=12.0,
                prediction=12.0,
                naive=8.0,
                line=10.5,
            )
        )
    return rows
