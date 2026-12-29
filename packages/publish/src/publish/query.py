"""Read active snapshot rows and the game logs a form block may use."""

from __future__ import annotations

from collections.abc import Collection
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from db.constants import MARKETS
from db.median import VendorQuote, select_main_quote
from gamelog.query import COUNTING_SEASON_TYPES
from gamelog.teams import STAT_COMPONENTS
from odds_history.books import is_bdl_overlap_vendor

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
       ps.status,
       g.game_date_et,
       g.season,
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
  AND g.game_date_et = ANY(%(dates)s)
ORDER BY g.game_date_et, ps.game_id, ps.snapshot_point, ps.player_id, ps.market
"""

_PREDICTION_DATES_SQL = """
SELECT DISTINCT g.game_date_et
FROM games g
WHERE EXISTS (
    SELECT 1
    FROM prediction_snapshots ps
    WHERE ps.game_id = g.game_id
      AND ps.tip_utc = g.tip_utc
      AND ps.status = 'active'
)
"""

_GAME_DATES_SQL = """
SELECT DISTINCT game_date_et
FROM games
WHERE game_id = ANY(%(game_ids)s)
"""

_FORM_SQL = """
SELECT pgs.player_id,
       g.game_id,
       g.game_date_et AS date_et,
       g.season,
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
  AND g.season = %(season)s
  AND g.season_type = ANY(%(season_types)s)
  AND g.tip_utc < %(tip)s
  AND g.available_at <= %(as_of)s
  AND pgs.available_at <= %(as_of)s
  AND (
        g.status IS NULL
        OR lower(split_part(g.status, '/', 1)) = 'final'
      )
ORDER BY g.tip_utc DESC, g.game_id DESC
"""

_LIVE_BOOKS_EXIST_SQL = """
SELECT 1
FROM prop_line_observations
WHERE game_id = %(game_id)s
  AND player_id = %(player_id)s
  AND market = %(market)s
  AND snapshot_point = %(snapshot_point)s
  AND tip_utc = %(tip)s
LIMIT 1
"""

_MEDIAN_CLOCK_SQL = """
SELECT available_at
FROM odds_median
WHERE game_id = %(game_id)s
  AND player_id = %(player_id)s
  AND market = %(market)s
  AND snapshot_point = %(snapshot_point)s
  AND tip_utc = %(tip)s
"""

_LIVE_BOOKS_SQL = """
SELECT vendor,
       line,
       over_odds,
       under_odds
FROM prop_line_observations
WHERE game_id = %(game_id)s
  AND player_id = %(player_id)s
  AND market = %(market)s
  AND snapshot_point = %(snapshot_point)s
  AND tip_utc = %(tip)s
  AND available_at <= %(visible_until)s
  AND available_at < %(tip)s
"""

_HISTORICAL_BOOKS_SQL = """
SELECT r.vendor,
       r.line,
       r.over_odds,
       r.under_odds
FROM odds_raw r
JOIN games g ON g.game_id = r.game_id
WHERE r.game_id = %(game_id)s
  AND r.player_id = %(player_id)s
  AND r.market = %(market)s
  AND r.snapshot_point = %(snapshot_point)s
  AND g.tip_utc = %(tip)s
  AND r.available_at <= %(visible_until)s
  AND r.available_at < %(tip)s
"""

_LATEST_GATE_SQL = """
SELECT DISTINCT ON (market, snapshot_point)
       market,
       snapshot_point,
       decided_at,
       passed,
       n,
       hit_rate
FROM market_gate
ORDER BY market, snapshot_point, decided_at DESC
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


def load_read_time(conn: Any) -> datetime:
    """Return the database clock. Every publisher shares it, unlike a task's own clock."""
    return conn.execute("SELECT clock_timestamp() AS read_at").fetchone()["read_at"]


def load_prediction_dates(conn: Any) -> set[date]:
    """Return the Eastern dates that have an active prediction for the current tip."""
    return {row["game_date_et"] for row in conn.execute(_PREDICTION_DATES_SQL).fetchall()}


def load_game_dates(conn: Any, game_ids: Collection[int]) -> set[date]:
    """Return the Eastern dates of ``game_ids``."""
    rows = conn.execute(_GAME_DATES_SQL, {"game_ids": list(game_ids)}).fetchall()
    return {row["game_date_et"] for row in rows}


def load_active_predictions(conn: Any, dates: Collection[date]) -> list[dict[str, Any]]:
    """Return ``active`` rows of ``prediction_snapshots`` for games on ``dates``.

    A row is kept only when its ``tip_utc`` matches the current ``games``
    tip. Superseded tips stay in the table and are not returned.
    """
    rows = conn.execute(_ACTIVE_SQL, {"dates": list(dates)}).fetchall()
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
    season: str,
) -> dict[int, list[dict[str, Any]]]:
    """Return finished current-season games knowable at ``as_of``, newest first.

    ``season`` is the target game's ``games.season``. Counting season types
    match ``gamelog.query``: regular, NBA Cup, play-in, and playoffs.
    Preseason and every earlier season stay out. Point-in-time rules are
    unchanged: ``tip_utc < tip``, and both ``available_at`` stamps are at
    or before ``as_of``.
    """
    if not player_ids:
        return {}
    rows = conn.execute(
        _FORM_SQL,
        {
            "player_ids": player_ids,
            "tip": tip,
            "as_of": as_of,
            "season": season,
            "season_types": list(COUNTING_SEASON_TYPES),
        },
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
    """Return one main quote per book from the table that produced the stored median.

    Live snapshots store the ladder in ``prop_line_observations``. Historical
    medians are rebuilt from ``odds_raw``. A quote is kept when
    ``available_at`` is at or before the stored median clock and the publish
    clock, and before tip, for this snapshot point and tip only. A live stamp
    a few minutes after the scheduled instant is kept. A quote that arrived
    after the stored line was written is left out. Each book contributes the
    main rung chosen by ``select_main_quote``.
    """
    params: dict[str, Any] = {
        "game_id": game_id,
        "player_id": player_id,
        "market": market,
        "snapshot_point": snapshot_point,
        "tip": tip,
        "now": now,
    }
    visible_until = now
    median = conn.execute(_MEDIAN_CLOCK_SQL, params).fetchone()
    if median is not None and median["available_at"] < visible_until:
        visible_until = median["available_at"]
    params["visible_until"] = visible_until
    live = conn.execute(_LIVE_BOOKS_EXIST_SQL, params).fetchone()
    sql = _LIVE_BOOKS_SQL if live is not None else _HISTORICAL_BOOKS_SQL
    rows = conn.execute(sql, params).fetchall()
    grouped: dict[str, list[VendorQuote]] = {}
    for row in rows:
        vendor = str(row["vendor"])
        grouped.setdefault(vendor, []).append(
            VendorQuote(
                vendor=vendor,
                line=_as_decimal(row["line"]),
                over_odds=row["over_odds"],
                under_odds=row["under_odds"],
                bdl_overlap=is_bdl_overlap_vendor(vendor),
            )
        )
    books: list[dict[str, Any]] = []
    for vendor in sorted(grouped):
        try:
            picked = select_main_quote(grouped[vendor])
        except ValueError:
            continue
        books.append(
            {
                "bookmaker": vendor,
                "line": float(picked.line),
                "over_odds": picked.over_odds,
                "under_odds": picked.under_odds,
            }
        )
    return books


def load_latest_gate(conn: Any) -> dict[tuple[str, str], dict[str, Any]]:
    """Return the newest ``market_gate`` decision per market and snapshot point."""
    rows = conn.execute(_LATEST_GATE_SQL).fetchall()
    return {(row["market"], row["snapshot_point"]): dict(row) for row in rows}


def load_check_games(conn: Any) -> list[dict[str, Any]]:
    """Return the games the daily data check inspects."""
    return [dict(row) for row in conn.execute(_GAMES_SQL).fetchall()]


def _as_decimal(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _form_game(row: dict[str, Any]) -> dict[str, Any]:
    stats = {
        market: float(sum(float(row[part] or 0) for part in parts))
        for market, parts in STAT_COMPONENTS.items()
    }
    date_et = row["date_et"]
    return {
        "date_et": date_et.isoformat() if hasattr(date_et, "isoformat") else str(date_et),
        "season": str(row["season"]),
        "minutes": float(row["minutes"]),
        "stats": stats,
    }
