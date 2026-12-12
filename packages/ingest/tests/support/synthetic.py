"""Synthetic builders. Names and ids are fictional.

Base BallDontLie response shapes live in ``tests/fixtures/synthetic``.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

NOW = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)
TIP = "2026-01-15T17:00:00Z"
GAME_DATE = date(2026, 1, 15)
_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "synthetic"
_SIDES = tuple(json.loads((_FIXTURES / "shape.json").read_text(encoding="utf-8"))["sides"])


def _load(name: str) -> dict:
    return json.loads((_FIXTURES / name).read_text(encoding="utf-8"))


def team(team_id: int = 501, abbr: str = "NSQ", name: str = "North Squad") -> dict:
    payload = _load("team.json")
    payload["id"] = team_id
    payload["abbreviation"] = abbr
    payload["full_name"] = name
    return payload


def game(
    game_id: int = 7001,
    *,
    tip: str = TIP,
    season: int = 2025,
    postseason: bool = False,
    ist_stage: str | None = None,
    status: str = "Final",
    home: dict | None = None,
    away: dict | None = None,
    api_date: str = "1999-01-01",
) -> dict:
    payload = _load("game.json")
    home_key, away_key = _SIDES
    payload["id"] = game_id
    payload["date"] = api_date
    payload["season"] = season
    payload["status"] = status
    payload["postseason"] = postseason
    payload["datetime"] = tip
    payload["ist_stage"] = ist_stage
    if home is not None:
        payload[home_key] = home
    if away is not None:
        payload[away_key] = away
    return payload


def player(
    player_id: int = 9001,
    first: str = "Alex",
    last: str = "Zero",
    team_id: int = 501,
    position: str = "F",
) -> dict:
    payload = _load("player.json")
    payload["id"] = player_id
    payload["first_name"] = first
    payload["last_name"] = last
    payload["position"] = position
    payload["team_id"] = team_id
    return payload


def stat_line(
    player_id: int = 9001,
    minutes: object = "0",
    pts: object = 0,
    reb: object = 0,
    ast: object = 0,
    fg3m: object = 0,
    stl: object = 0,
    blk: object = 0,
    first: str = "Alex",
    last: str = "Zero",
    team_id: int = 501,
) -> dict:
    payload = _load("stat_line.json")
    payload["min"] = minutes
    payload["pts"] = pts
    payload["reb"] = reb
    payload["ast"] = ast
    payload["fg3m"] = fg3m
    payload["stl"] = stl
    payload["blk"] = blk
    payload["player"] = player(player_id, first, last, team_id)
    return payload


def box(
    game_id: int | None = 7001,
    *,
    players_home: list | None = None,
    players_away: list | None = None,
    ist_stage: str | None = None,
    season: int = 2025,
    on: str = "2026-01-15",
    home: dict | None = None,
    away: dict | None = None,
    postseason: bool = False,
) -> dict:
    payload = _load("box.json")
    home_key, away_key = _SIDES
    home_side = dict(home or team())
    away_side = dict(away or team(502, "SSQ", "South Squad"))
    home_side["players"] = [stat_line()] if players_home is None else players_home
    away_side["players"] = [] if players_away is None else players_away
    payload["date"] = on
    payload["season"] = season
    payload["status"] = "Final"
    payload["postseason"] = postseason
    payload["ist_stage"] = ist_stage
    payload[home_key] = home_side
    payload[away_key] = away_side
    if game_id is not None:
        payload["id"] = game_id
    else:
        payload.pop("id", None)
    return payload


class FakeBdl:
    """In-memory stand-in for the BallDontLie client."""

    def __init__(self, games=None, boxes=None, lineups=None, lineup_error=None):
        self._games = games or {}
        self._boxes = boxes or {}
        self._lineups = lineups or []
        self._lineup_error = lineup_error
        self.game_calls: list[tuple] = []
        self.box_calls: list[tuple] = []
        self.lineup_calls: list[tuple] = []

    def games(self, dates, season_type: str):
        self.game_calls.append((tuple(dates), season_type))
        return list(self._games.get(season_type, []))

    def box_scores(self, on, season_type: str):
        self.box_calls.append((on, season_type))
        return list(self._boxes.get((on, season_type), []))

    def lineups(self, game_ids):
        self.lineup_calls.append(tuple(game_ids))
        if self._lineup_error is not None:
            raise self._lineup_error
        return list(self._lineups)


class MemoryPublisher:
    def __init__(self) -> None:
        self.payloads: list[dict] = []

    def publish(self, payload: dict) -> None:
        self.payloads.append(payload)
