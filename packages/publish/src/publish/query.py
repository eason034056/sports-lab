"""Read active snapshot rows and the game logs a form block may use."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from db.constants import MARKETS
from gamelog.teams import STAT_COMPONENTS

_ACTIVE_SQL = """
SELECT ps.game_id,
       ps.player_id,
       ps.market,
       ps.snapshot_point,
       ps.tip_utc,
       ps.as_of,
       ps.model_version,
       ps.prediction,
       ps.line,
       ps.edge,
       ps.gate_open,
       ps.status,
       g.game_date_et,
       g.tip_utc AS game_tip_utc,
       home.abbreviation AS home_abbr,
       home.full_name AS home_name,
       away.abbreviation AS away_abbr,
       away.full_name AS away_name,
       p.full_name AS player,
       p.position,
       t.abbreviation AS team
FROM prediction_snapshots ps
JOIN games g ON g.game_id = ps.game_id
JOIN players p ON p.player_id = ps.player_id
LEFT JOIN teams t ON t.team_id = p.team_id
JOIN teams home ON home.team_id = g.home_team_id
JOIN teams away ON away.team_id = g.away_team_id
WHERE ps.status = 'active'
  AND ps.tip_utc = g.tip_utc
ORDER BY g.game_date_et, ps.game_id, ps.snapshot_point, ps.player_id, ps.market
"""

_FORM_SQL = """
SELECT pgs.player_id,
       g.game_id,
       g.game_date_et AS date_et,
       g.tip_utc,
       pgs."min" AS minutes,
       pgs.pts,
       pgs.reb,
       pgs.ast,
       pgs.fg3m,
       pgs.stl,
       pgs.blk
FROM player_game_stats pgs
JOIN games g ON g.game_id = pgs.game_id
WHERE pgs.player_id = ANY(%(player_ids)s)
  AND g.tip_utc < %(tip)s
  AND g.available_at <= %(as_of)s
  AND pgs.available_at <= %(as_of)s
  AND (
        g.status IS NULL
        OR lower(split_part(g.status, '/', 1)) = 'final'
      )
ORDER BY g.tip_utc DESC, g.game_id DESC
"""

_BOOKS_SQL = """
SELECT DISTINCT ON (vendor)
       vendor AS bookmaker,
       line,
       over_odds,
       under_odds
FROM odds_raw
WHERE game_id = %(game_id)s
  AND player_id = %(player_id)s
  AND market = %(market)s
  AND snapshot_point = %(snapshot_point)s
  AND available_at <= %(now)s
  AND available_at < %(tip)s
ORDER BY vendor, available_at DESC, observed_at DESC
"""

_GAMES_SQL = """
SELECT g.game_id,
       g.tip_utc,
       g.game_date_et,
       g.season_type,
       g.status
FROM games g
ORDER BY g.game_id
"""


def load_active_predictions(conn: Any) -> list[dict[str, Any]]:
    """Return ``prediction_snapshots`` rows whose status is ``active``.

    A row is kept only when its ``tip_utc`` matches the current ``games``
    tip. Superseded tips stay in the table and are not returned.
    """
    rows = conn.execute(_ACTIVE_SQL).fetchall()
    kept: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        if item["market"] not in MARKETS:
            continue
        kept.append(item)
    return kept


def load_form_games(
    conn: Any,
    player_ids: list[int],
    *,
    tip: datetime,
    as_of: datetime,
) -> dict[int, list[dict[str, Any]]]:
    """Return finished games knowable at ``as_of``, newest first, per player."""
    if not player_ids:
        return {}
    rows = conn.execute(
        _FORM_SQL,
        {"player_ids": player_ids, "tip": tip, "as_of": as_of},
    ).fetchall()
    grouped: dict[int, list[dict[str, Any]]] = {player_id: [] for player_id in player_ids}
    for row in rows:
        grouped[int(row["player_id"])].append(_form_game(dict(row)))
    return grouped


def load_books(
    conn: Any,
    *,
    game_id: int,
    player_id: int,
    market: str,
    snapshot_point: str,
    tip: datetime,
    now: datetime,
) -> list[dict[str, Any]]:
    """Return the latest quote per book using the writer's median visibility.

    A quote is kept when ``available_at <= now`` and ``available_at < tip``,
    for this snapshot point only. A live stamp a few minutes after the
    scheduled instant is kept. A quote for a different point is ignored.
    """
    rows = conn.execute(
        _BOOKS_SQL,
        {
            "game_id": game_id,
            "player_id": player_id,
            "market": market,
            "snapshot_point": snapshot_point,
            "tip": tip,
            "now": now,
        },
    ).fetchall()
    books: list[dict[str, Any]] = []
    for row in rows:
        books.append(
            {
                "bookmaker": row["bookmaker"],
                "line": None if row["line"] is None else float(row["line"]),
                "over_odds": row["over_odds"],
                "under_odds": row["under_odds"],
            }
        )
    return books


def load_check_games(conn: Any) -> list[dict[str, Any]]:
    """Return the games the daily data check inspects."""
    return [dict(row) for row in conn.execute(_GAMES_SQL).fetchall()]


def _form_game(row: dict[str, Any]) -> dict[str, Any]:
    stats = {
        market: float(sum(float(row[part] or 0) for part in parts))
        for market, parts in STAT_COMPONENTS.items()
    }
    date_et = row["date_et"]
    return {
        "date_et": date_et.isoformat() if hasattr(date_et, "isoformat") else str(date_et),
        "minutes": float(row["minutes"]),
        "stats": stats,
    }
