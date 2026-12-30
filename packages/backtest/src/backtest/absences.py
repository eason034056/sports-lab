"""E2: teammate minutes ruled out now, minus those at the player's previous game.

The recent averages of a player already include the absences of the games
behind them. This change is what they do not show yet.

A team that has not filed its injury list looks the same in our data as a team
with nobody hurt. So the number is unknown when the player has no status and no
teammate is out, doubtful, or questionable.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

import numpy as np
from models.contract import LabeledRow

from backtest.edge import PricedProp, minutes_out, prop_key
from backtest.roi import QuoteKey

ABSENCE_NAMES = ("minutes_out_change",)
LAST_POINT = "1h"
LISTED = (
    "team_teammates_out",
    "team_teammates_doubtful",
    "team_teammates_questionable",
    "player_injury_out",
    "player_injury_doubtful",
    "player_injury_questionable",
    "player_injury_probable",
)


def absence_changes(rows: Iterable[LabeledRow]) -> dict[QuoteKey, float]:
    """Return the change for each row that has one.

    ``rows`` holds every game that the player played, with or without a line.
    The previous game is the last one before in the same season, read one hour
    before its tip. A row is left out when it has no previous game or when
    either number is unknown.

    Each market is read alone. A game without a value for that stat has no row,
    so the game before it is used.
    """
    games: dict[tuple[int, str, str], dict[int, dict[str, LabeledRow]]] = {}
    for row in rows:
        played = games.setdefault((row.player_id, row.market, row.season), {})
        played.setdefault(row.game_id, {})[row.snapshot_point] = row
    changes: dict[QuoteKey, float] = {}
    for played in games.values():
        before: float | None = None
        for by_point in sorted(played.values(), key=_tip):
            for row in by_point.values():
                now = _known_minutes_out(row)
                if before is not None and now is not None:
                    changes[prop_key(row)] = now - before
            last = by_point.get(LAST_POINT)
            before = None if last is None else _known_minutes_out(last)
    return changes


def absence_inputs(changes: Mapping[QuoteKey, float]):
    """Return the change as one input, empty where it is unknown."""

    def inputs(props: Sequence[PricedProp], spreads: Mapping[str, float]) -> np.ndarray:
        return np.array([[changes.get(prop.key, np.nan)] for prop in props])

    return inputs


def _known_minutes_out(row: LabeledRow) -> float | None:
    if not any(row.features[name] for name in LISTED):
        return None
    return minutes_out(row)


def _tip(by_point: Mapping[str, LabeledRow]):
    return next(iter(by_point.values())).tip_utc
