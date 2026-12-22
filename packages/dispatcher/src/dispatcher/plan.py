"""Choose the single snapshot point to run when several are already due."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from dispatcher.points import SNAPSHOT_POINTS, point_is_due, target_at
from dispatcher.schedule_doc import ScheduledGame


@dataclass(frozen=True)
class DuePoint:
    """One snapshot point whose window is open and whose tip is still in the future."""

    game_id: int
    tip_utc: datetime
    point: str
    target_at: datetime


@dataclass(frozen=True)
class DuePlan:
    """The latest due point per game, and the earlier due points that must not run."""

    run: tuple[DuePoint, ...]
    missed: tuple[DuePoint, ...]


def plan_due(games: Sequence[ScheduledGame], now: datetime) -> DuePlan:
    """Keep the due point closest to tip and mark every earlier due point missed.

    ``SNAPSHOT_POINTS`` is earliest-to-latest, so the last due name is the one
    closest to tip. Nothing is due once ``now`` reaches tip. Late points are
    not added back: a point that is not the latest stays in ``missed``.
    """
    run: list[DuePoint] = []
    missed: list[DuePoint] = []
    for game in games:
        due = [point for point in SNAPSHOT_POINTS if point_is_due(point, game.tip_utc, now)]
        if not due:
            continue
        for point in due[:-1]:
            missed.append(_point(game, point))
        run.append(_point(game, due[-1]))
    return DuePlan(run=tuple(run), missed=tuple(missed))


def _point(game: ScheduledGame, point: str) -> DuePoint:
    return DuePoint(
        game_id=game.game_id,
        tip_utc=game.tip_utc,
        point=point,
        target_at=target_at(point, game.tip_utc),
    )
