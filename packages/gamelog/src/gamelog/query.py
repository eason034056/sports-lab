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

``player_game_stats`` has no ``team_id`` column. The only club stored for a
player is ``players.team_id``, the current club. ``load_log_rows`` stamps
that abbreviation on every row, and ``build_team_log`` keeps the row only
when that club is home or away in the game. Until the box score records the
club the player actually suited up for:

- a pre-trade game against the current club is misfiled onto the current
  club, with that club's home flag and opponent;
- a pre-trade game against any other club is omitted, because the current
  club did not play.

A per-game ``team_id`` plus a backfill belongs in a later ticket. This
publisher does not migrate the schema.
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

    ``team`` on each row is ``players.team_id``, not the club from that
    game. ``player_game_stats`` has no per-game ``team_id``. A traded
    player's pre-trade game against his current club is misfiled onto that
    current club. A pre-trade game against any other club is omitted. Both
    stay wrong until the box score stores the club he played for.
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
