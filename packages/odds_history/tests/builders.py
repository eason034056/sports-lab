"""Synthetic historical snapshots. Built in tests and written under tmp, never committed.

Odds API objects start as the JSON files in ``fixtures/synthetic``. Tests then
override ids, names, prices, and clocks. The dicts are not typed by hand.
"""

from __future__ import annotations

import json
from pathlib import Path

TIMESTAMP = "2024-11-12T11:57:20Z"
REQUESTED_AT = "2024-11-12T12:05:00Z"
COMMENCE = "2024-11-13T00:00:00Z"
_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "synthetic"


def _fixture(name: str) -> dict:
    """Load one synthetic Odds API shape. Each call returns a new dict."""
    return json.loads((_FIXTURES / name).read_text(encoding="utf-8"))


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
        row = _fixture("outcome.json")
        row["name"] = "Over"
        row["description"] = player
        row["price"] = over
        row["point"] = line
        rows.append(row)
    if under is not None:
        row = _fixture("outcome.json")
        row["name"] = "Under"
        row["description"] = player
        row["price"] = under
        row["point"] = line
        rows.append(row)
    return rows


def market(key: str, outcomes: list[dict]) -> dict:
    book = _fixture("bookmaker.json")
    return {"key": key, "last_update": book["last_update"], "outcomes": outcomes}


def bookmaker(key: str, title: str, markets: list[dict]) -> dict:
    book = _fixture("bookmaker.json")
    book["key"] = key
    book["title"] = title
    book["markets"] = markets
    return book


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
    shape = _fixture("odds_shape.json")
    if data == "auto":
        event = _fixture("event.json")
        event["id"] = event_id
        event["commence_time"] = commence_time
        event["home_team"] = home
        event["away_team"] = away
        event[shape["vendors"]] = bookmakers
        body_data: dict | None = event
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
        "headers": _fixture("quota_headers.json"),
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
