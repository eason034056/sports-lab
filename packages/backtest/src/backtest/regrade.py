"""Recompute gate scores when official stats are corrected within 30 days.

A correction is accepted when the America/New_York date of ``corrected_at``
falls on the game date or within the next 30 calendar days. Later
corrections are ignored and counted.
The accepted set is recorded on the result so a caller can store it next to
the gate report.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from backtest.gate import ComboScore
from backtest.report import build_combo_results

REGRADE_WINDOW_DAYS = 30
_ET = ZoneInfo("America/New_York")


@dataclass(frozen=True, slots=True)
class StatCorrection:
    """One official-stat correction for a player, game, and market."""

    game_id: int
    player_id: int
    market: str
    actual: float
    corrected_at: datetime
    game_date_et: date


@dataclass(frozen=True, slots=True)
class RegradeResult:
    """Rows after accepted corrections, plus the ignored-late count."""

    rows: tuple[object, ...]
    scores: dict[tuple[str, str], ComboScore]
    accepted: tuple[StatCorrection, ...]
    ignored_late: tuple[StatCorrection, ...]
    n_accepted: int
    n_ignored_late: int


def within_regrade_window(game_date_et: date, corrected_at: datetime) -> bool:
    """True when the correction is dated on the game day or within 30 days after."""
    if corrected_at.tzinfo is None or corrected_at.utcoffset() is None:
        raise ValueError("corrected_at must be timezone-aware")
    last_day = game_date_et + timedelta(days=REGRADE_WINDOW_DAYS)
    corrected_day = corrected_at.astimezone(_ET).date()
    return game_date_et <= corrected_day <= last_day


def regrade(rows: Sequence[object], corrections: Sequence[StatCorrection]) -> RegradeResult:
    """Apply in-window corrections, record them, and rescore every combo."""
    accepted: list[StatCorrection] = []
    ignored: list[StatCorrection] = []
    updates: dict[tuple[int, int, str], float] = {}
    for correction in corrections:
        if within_regrade_window(correction.game_date_et, correction.corrected_at):
            accepted.append(correction)
            updates[(correction.game_id, correction.player_id, correction.market)] = float(
                correction.actual
            )
        else:
            ignored.append(correction)
    updated = []
    for row in rows:
        key = (row.game_id, row.player_id, row.market)
        if key in updates:
            updated.append(replace(row, actual=updates[key]))
        else:
            updated.append(row)
    results = build_combo_results(updated)
    scores = {(item.market, item.snapshot_point): item.score for item in results}
    return RegradeResult(
        rows=tuple(updated),
        scores=scores,
        accepted=tuple(accepted),
        ignored_late=tuple(ignored),
        n_accepted=len(accepted),
        n_ignored_late=len(ignored),
    )
