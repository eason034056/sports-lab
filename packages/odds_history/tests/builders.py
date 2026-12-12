"""Synthetic historical snapshots. Built in tests and written under tmp, never committed."""

from __future__ import annotations

import json
from pathlib import Path

TIMESTAMP = "2024-11-12T11:57:20Z"
REQUESTED_AT = "2024-11-12T12:05:00Z"
COMMENCE = "2024-11-13T00:00:00Z"


class MapResolver:
    """Test double: games by event id, players by the description string."""

    def __init__(self, games: dict[str, int], players: dict[str, int]) -> None:
        self.games = games
        self.players = players

    def resolve_game(
        self,
        *,
        event_id: str,
        commence_time: object,
        home_team: str,
        away_team: str,
        season: str,
    ) -> int | None:
        return self.games.get(event_id)

    def resolve_player(self, *, name: str, game_id: int | None) -> int | None:
        if game_id is None:
            return None
        return self.players.get(name)


def ou(player: str, line: float, over: int | None, under: int | None) -> list[dict]:
    """One ladder rung as Over and Under outcomes. A missing price omits that side."""
    rows = []
    if over is not None:
        rows.append({"name": "Over", "description": player, "price": over, "point": line})
    if under is not None:
        rows.append({"name": "Under", "description": player, "price": under, "point": line})
    return rows


def market(key: str, outcomes: list[dict]) -> dict:
    return {"key": key, "last_update": "2024-11-12T11:50:00Z", "outcomes": outcomes}


def bookmaker(key: str, title: str, markets: list[dict]) -> dict:
    return {
        "key": key,
        "title": title,
        "last_update": "2024-11-12T11:50:00Z",
        "markets": markets,
    }


def envelope(
    bookmakers: list[dict],
    *,
    event_id: str = "evt1",
    season: str = "2024-25",
    point: str = "12h",
    timestamp: str = TIMESTAMP,
    requested_at: str = REQUESTED_AT,
    visible_time: str | None = None,
    commence_time: str = COMMENCE,
    home: str = "Boston Celtics",
    away: str = "New York Knicks",
    markets_requested: list[str] | None = None,
    data: dict | None | str = "auto",
    schema_version: int | None = 1,
    wrap: bool = True,
) -> dict:
    """Phase A envelope. ``wrap=False`` is a raw Odds API body. ``data=None`` is an empty pull."""
    if data == "auto":
        body_data: dict | None = {
            "id": event_id,
            "sport_key": "basketball_nba",
            "sport_title": "NBA",
            "commence_time": commence_time,
            "home_team": home,
            "away_team": away,
            "bookmakers": bookmakers,
        }
    else:
        body_data = data  # type: ignore[assignment]
    body = {
        "timestamp": timestamp,
        "previous_timestamp": "2024-11-12T11:52:20Z",
        "next_timestamp": "2024-11-12T12:02:20Z",
        "data": body_data,
    }
    if not wrap:
        return body
    payload: dict = {
        "sport": "basketball_nba",
        "season": season,
        "event_id": event_id,
        "point": point,
        "offset_hours": _offset(point),
        "commence_time": commence_time,
        "requested_date": "2024-11-12T12:00:00Z",
        "requested_at": requested_at,
        "visible_time": timestamp if visible_time is None else visible_time,
        "previous_timestamp": body["previous_timestamp"],
        "next_timestamp": body["next_timestamp"],
        "headers": {},
        "regions": ["us"],
        "markets_requested": markets_requested
        if markets_requested is not None
        else sorted({row["key"] for book in bookmakers for row in book["markets"]}),
        "markets_returned": sorted({row["key"] for book in bookmakers for row in book["markets"]}),
        "bookmaker_count": len(bookmakers),
        "body": body,
    }
    if schema_version is not None:
        payload["schema_version"] = schema_version
    return payload


def _offset(point: str) -> int | None:
    text = point.lower().removeprefix("t-").removesuffix("h")
    return int(text) if text.isdigit() else None


def write_snapshot(root: Path, payload: dict, *, season: str, event_id: str, filename: str) -> Path:
    path = root / "basketball_nba" / season / event_id / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path
