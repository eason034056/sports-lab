"""Read the schedule.json document published by the daily ingest."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from dispatcher.points import parse_utc


class ScheduleDocumentError(ValueError):
    """The object is not a schedule document with generated_at and games."""


@dataclass(frozen=True)
class ScheduledGame:
    """One game the dispatcher can open a snapshot window for."""

    game_id: int
    tip_utc: datetime


def parse_schedule(payload: Mapping[str, Any]) -> tuple[ScheduledGame, ...]:
    """Return games ordered by tip, then id.

    ``generated_at`` is required because the ingest publisher always writes it.
    Due checks use the caller's clock, not this field. Extra game keys are ignored.
    """
    if not isinstance(payload, Mapping):
        raise ScheduleDocumentError("schedule document must be an object")
    generated_at = payload.get("generated_at")
    if not isinstance(generated_at, str) or not generated_at.strip():
        raise ScheduleDocumentError("generated_at is missing")
    games = payload.get("games")
    if not isinstance(games, list):
        raise ScheduleDocumentError("games must be a list")
    parsed: list[ScheduledGame] = []
    for raw in games:
        parsed.append(_game(raw))
    parsed.sort(key=lambda item: (item.tip_utc, item.game_id))
    return tuple(parsed)


def _game(raw: object) -> ScheduledGame:
    if not isinstance(raw, Mapping):
        raise ScheduleDocumentError("game must be an object")
    game_id = raw.get("game_id")
    if type(game_id) is not int:
        raise ScheduleDocumentError("game_id must be an integer")
    tip_raw = raw.get("tip_utc")
    if not isinstance(tip_raw, str) or not tip_raw.strip():
        raise ScheduleDocumentError(f"game {game_id} is missing tip_utc")
    try:
        tip = parse_utc(tip_raw)
    except ValueError:
        raise ScheduleDocumentError(f"game {game_id} has an invalid tip_utc") from None
    return ScheduledGame(game_id=game_id, tip_utc=tip)
