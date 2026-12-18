"""Build labeled rows from ``features.build_features``.

Each cutoff is strictly before tip. The feature map is the point-in-time
map from the feature builder. The realized total is joined afterwards from
``player_game_stats`` and is not fed back into the features.

Skip rules, applied after the feature row exists:

* no box score for that player and game: the row is unlabeled and dropped
* ``skip_zero_minutes`` (default true) and ``min == 0``: dropped, because
  the player did not play and the prop has no realized total
* any component in ``MARKET_COMPONENTS`` for the market is null: dropped.
  A null component is not treated as zero, so a combo with one null piece
  is dropped while a single-stat market with a present value is kept

``actual`` is the sum of the market's components. ``line`` is copied from
the feature row and is not inserted into ``features``.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from db.constants import MARKETS, SNAPSHOT_POINTS
from features import MARKET_COMPONENTS, build_features

from models.contract import EvalPoint, LabeledRow, require_market


def build_labeled_rows(
    conn,
    *,
    points: Sequence[EvalPoint] | None = None,
    markets: Sequence[str] | None = None,
    skip_zero_minutes: bool = True,
) -> tuple[LabeledRow, ...]:
    """Return labeled rows for ``markets`` at each cutoff.

    When ``points`` is omitted, the cutoffs are the distinct
    ``(game_id, snapshot_point, available_at)`` rows in ``odds_median``
    whose ``available_at`` is strictly before ``games.tip_utc``. ``as_of``
    for that call is ``available_at``.
    """
    chosen = _require_markets(markets)
    if points is None:
        resolved = _points_from_odds(conn, chosen)
    else:
        resolved = _validate_points(conn, points)
    if not resolved:
        return ()
    needed = _fetch_markets(chosen)
    index = _feature_index(conn, resolved, needed)
    game_ids = sorted({point.game_id for point in resolved})
    games = _load_games(conn, game_ids)
    stats = _load_stats(conn, game_ids)
    labeled: list[LabeledRow] = []
    seen: set[tuple] = set()
    for key, feature_row in index.items():
        game_id, player_id, market, snapshot, as_of = key
        if market not in chosen:
            continue
        identity = (game_id, player_id, market, snapshot, as_of)
        if identity in seen:
            continue
        stat = stats.get((game_id, player_id))
        if stat is None:
            continue
        minutes = float(stat["minutes"])
        if skip_zero_minutes and minutes == 0.0:
            continue
        parts = _parts(stat, market)
        if parts is None:
            continue
        seen.add(identity)
        game = games[game_id]
        labeled.append(
            LabeledRow(
                game_id=game_id,
                player_id=player_id,
                market=market,
                snapshot_point=snapshot,
                season=str(game["season"]),
                tip_utc=game["tip_utc"],
                as_of=as_of,
                game_date_et=game["game_date_et"],
                line=float(feature_row.line),
                actual=float(sum(parts.values())),
                minutes=minutes,
                features={name: float(feature_row.features[name]) for name in feature_row.features},
                component_features=_component_features(index, key),
                components=parts,
            )
        )
    labeled.sort(
        key=lambda row: (
            row.season,
            row.tip_utc,
            row.game_id,
            row.player_id,
            row.market,
            row.snapshot_point,
            row.as_of,
        )
    )
    return tuple(labeled)


def _require_markets(markets: Sequence[str] | None) -> tuple[str, ...]:
    if markets is None:
        return MARKETS
    chosen: list[str] = []
    for market in markets:
        require_market(market)
        if market not in chosen:
            chosen.append(market)
    return tuple(chosen)


def _fetch_markets(markets: Sequence[str]) -> tuple[str, ...]:
    needed: list[str] = []
    for market in markets:
        if market not in needed:
            needed.append(market)
        for name in MARKET_COMPONENTS[market]:
            if name not in needed:
                needed.append(name)
    return tuple(needed)


def _points_from_odds(conn, markets: Sequence[str]) -> tuple[EvalPoint, ...]:
    rows = conn.execute(
        """
        SELECT DISTINCT om.game_id, om.snapshot_point, om.available_at AS as_of
        FROM odds_median om
        JOIN games g ON g.game_id = om.game_id
        WHERE om.available_at < g.tip_utc
          AND om.market = ANY(%(markets)s)
        """,
        {"markets": list(markets)},
    ).fetchall()
    points = []
    for row in rows:
        points.append(
            EvalPoint(int(row["game_id"]), str(row["snapshot_point"]), _utc(row["as_of"]))
        )
    return tuple(points)


def _validate_points(conn, points: Sequence[EvalPoint]) -> tuple[EvalPoint, ...]:
    game_ids = sorted({point.game_id for point in points})
    games = _load_games(conn, game_ids)
    checked: list[EvalPoint] = []
    for point in points:
        if point.snapshot_point not in SNAPSHOT_POINTS:
            allowed = ", ".join(SNAPSHOT_POINTS)
            raise ValueError(f"snapshot_point must be one of {allowed}, not {point.snapshot_point}")
        as_of = _utc(point.as_of)
        tip = _utc(games[point.game_id]["tip_utc"])
        if as_of >= tip:
            raise ValueError("as_of must be strictly before tip")
        checked.append(EvalPoint(point.game_id, point.snapshot_point, as_of))
    return tuple(checked)


def _feature_index(conn, points: Sequence[EvalPoint], markets: Sequence[str]):
    grouped: dict[tuple[datetime, str], list[EvalPoint]] = {}
    for point in points:
        grouped.setdefault((point.as_of, point.snapshot_point), []).append(point)
    index: dict[tuple, object] = {}
    for (as_of, snapshot), group in grouped.items():
        built = build_features(conn, as_of, snapshot_point=snapshot, markets=markets)
        wanted = {point.game_id for point in group}
        for row in built:
            if row.game_id not in wanted or row.snapshot_point != snapshot:
                continue
            index[(row.game_id, row.player_id, row.market, snapshot, as_of)] = row
    return index


def _component_features(index: dict[tuple, object], key: tuple) -> dict[str, dict[str, float]]:
    game_id, player_id, market, snapshot, as_of = key
    names = MARKET_COMPONENTS[market]
    if len(names) <= 1:
        return {}
    features: dict[str, dict[str, float]] = {}
    for name in names:
        component = index.get((game_id, player_id, name, snapshot, as_of))
        if component is None:
            return {}
        copied = {column: float(component.features[column]) for column in component.features}
        features[name] = copied
    return features


def _parts(stat: dict, market: str) -> dict[str, float] | None:
    parts: dict[str, float] = {}
    for name in MARKET_COMPONENTS[market]:
        raw = stat[name]
        if raw is None:
            return None
        parts[name] = float(raw)
    return parts


def _load_games(conn, game_ids: Sequence[int]) -> dict[int, dict]:
    if not game_ids:
        return {}
    rows = conn.execute(
        """
        SELECT game_id, season, tip_utc, game_date_et
        FROM games
        WHERE game_id = ANY(%(game_ids)s)
        """,
        {"game_ids": list(game_ids)},
    ).fetchall()
    found = {int(row["game_id"]): row for row in rows}
    missing = [game_id for game_id in game_ids if game_id not in found]
    if missing:
        raise ValueError(f"unknown game_id {missing[0]}")
    return found


def _load_stats(conn, game_ids: Sequence[int]) -> dict[tuple[int, int], dict]:
    if not game_ids:
        return {}
    rows = conn.execute(
        """
        SELECT game_id,
               player_id,
               "min" AS minutes,
               pts, reb, ast, fg3m, stl, blk
        FROM player_game_stats
        WHERE game_id = ANY(%(game_ids)s)
        """,
        {"game_ids": list(game_ids)},
    ).fetchall()
    return {(int(row["game_id"]), int(row["player_id"])): row for row in rows}


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    return value.astimezone(UTC)
