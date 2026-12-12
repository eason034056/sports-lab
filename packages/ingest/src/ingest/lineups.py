"""Starting-lineup flags from ``/v1/lineups``.

Lineups exist from the 2025-26 season onward and only after a game begins.
Earlier seasons keep ``starter`` null. A 404 or 422 leaves every starter
null and does not fail the ingest.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ingest.bdl_client import BdlApiError
from ingest.schedule import season_start_year

LINEUP_SEASON_START = 2025


def lineups_available(season: str) -> bool:
    """True when ``season`` is 2025-26 or later."""
    return season_start_year(season) >= LINEUP_SEASON_START


def fetch_starters(client: Any, seasons: Mapping[int, str]) -> dict[tuple[int, int], bool]:
    """Return ``(game_id, player_id) -> starter`` for seasons that have lineups.

    ``seasons`` maps a game id to its ``2025-26`` label. Games before 2025-26
    are omitted. An empty response or a not-posted error returns ``{}``.
    """
    eligible = tuple(
        game_id for game_id, season in sorted(seasons.items()) if lineups_available(season)
    )
    if not eligible:
        return {}
    try:
        rows = client.lineups(eligible)
    except BdlApiError as exc:
        if exc.status in {404, 422}:
            return {}
        raise
    starters: dict[tuple[int, int], bool] = {}
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        starter = raw.get("starter")
        player = raw.get("player") if isinstance(raw.get("player"), dict) else {}
        game_id = raw.get("game_id")
        player_id = player.get("id")
        if type(starter) is not bool or type(game_id) is not int or type(player_id) is not int:
            continue
        starters[(game_id, player_id)] = starter
    return starters
