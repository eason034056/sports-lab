"""One scored player-game-market row used by the gate and the CLV report.

``naive`` is ``player_target_mean_10``, the last-10 average already stored on
the feature row. ``close_line`` is the latest pre-tip median for the same
game, player, and market, or ``None`` when no close exists.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class ScoredRow:
    """A labeled row plus the model prediction and the closing line."""

    game_id: int
    player_id: int
    market: str
    snapshot_point: str
    season: str
    tip_utc: datetime
    as_of: datetime
    game_date_et: object
    line: float
    actual: float
    prediction: float
    naive: float
    close_line: float | None
