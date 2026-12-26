"""Load the stat rows a nightly publish is allowed to see.

``load_log_rows`` reads completed games whose Eastern date is on or before
``through``. A row is knowable only when both ``games.available_at`` and
``player_game_stats.available_at`` are strictly earlier than the next
Eastern midnight after ``through``. That is the same ``available_at`` rule
as the feature builder, with the cutoff pinned to the end of the through
date instead of a separate clock. A stamp at that midnight belongs to the
next date and stays hidden.

The season is the one that contains ``through``. October through December
use that calendar year as the start year. January through September use the
previous year. That is the rule ``current_season_start`` uses for backfill.
Season types are the counting set: regular, NBA Cup, play-in, and playoffs.
Preseason is left out. A status of ``Final`` or ``Final/OT`` counts as
complete. A null status is kept so a historical row that never stored one
still publishes. ``Scheduled`` does not.

``team`` is the player's current club, ``players.team_id``. The Event page
loads ``/data/v1/public/latest/gamelog/<CURRENT_TEAM>.json``, so a traded
player has to appear on that file. ``played_for`` is
``COALESCE(player_game_stats.team_id, players.team_id)``: the club from
that box score when it is stored, otherwise the current club.
``build_team_log`` uses ``played_for`` for ``home`` and ``opponent``. A
NULL ``player_game_stats.team_id`` whose current club did not play that
game is left unmatched, the same safe drop as before the backfill.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")

COUNTING_SEASON_TYPES: tuple[str, ...] = ("regular", "ist", "playin", "playoffs")

_SQL = """
SELECT p.player_id,
       p.full_name AS player,
       p.position,
       t.abbreviation AS team,
       played.abbreviation AS played_for,
       g.game_id,
       g.game_date_et AS date_et,
       home.abbreviation AS home_abbr,
       away.abbreviation AS away_abbr,
       pgs.starter,
       pgs."min" AS minutes,
       pgs.pts,
       pgs.reb,
       pgs.ast,
       pgs.fg3m,
       pgs.stl,
       pgs.blk
FROM player_game_stats pgs
JOIN games g ON g.game_id = pgs.game_id
JOIN players p ON p.player_id = pgs.player_id
LEFT JOIN teams t ON t.team_id = p.team_id
LEFT JOIN teams played ON played.team_id = COALESCE(pgs.team_id, p.team_id)
JOIN teams home ON home.team_id = g.home_team_id
JOIN teams away ON away.team_id = g.away_team_id
WHERE g.game_date_et <= %(through)s
  AND g.available_at < %(cutoff)s
  AND pgs.available_at < %(cutoff)s
  AND g.season = %(season)s
  AND g.season_type = ANY(%(season_types)s)
  AND (
        g.status IS NULL
        OR lower(split_part(g.status, '/', 1)) = 'final'
      )
ORDER BY g.game_date_et, g.game_id, p.player_id
"""


def season_label_for(through: date) -> str:
    """Return the ``2025-26`` label of the season that contains ``through``."""
    start = through.year if through.month >= 10 else through.year - 1
    return f"{start}-{str(start + 1)[-2:]}"


def visibility_cutoff(through: date) -> datetime:
    """Return the first Eastern instant that is no longer part of ``through``.

    Rows must be strictly earlier than this instant. Midnight at the start
    of the next Eastern date is the cutoff, including across the March and
    November daylight-saving changes.
    """
    nxt = through + timedelta(days=1)
    return datetime(nxt.year, nxt.month, nxt.day, tzinfo=ET)


def load_log_rows(conn: Any, through: date) -> list[dict[str, Any]]:
    """Return knowable stat rows for ``through`` as plain dicts.

    ``conn`` must yield dict rows, the same convention the feature builder
    uses. The list is ordered by Eastern date, game id, and player id.

    ``team`` on each row is the current ``players.team_id``. ``played_for``
    is the club from that game, ``COALESCE(pgs.team_id, p.team_id)``. A
    traded player's pre-trade games stay on the current club's file, with
    ``home`` and ``opponent`` taken from ``played_for``.
    """
    cursor = conn.execute(
        _SQL,
        {
            "through": through,
            "cutoff": visibility_cutoff(through),
            "season": season_label_for(through),
            "season_types": list(COUNTING_SEASON_TYPES),
        },
    )
    return [dict(row) for row in cursor.fetchall()]
