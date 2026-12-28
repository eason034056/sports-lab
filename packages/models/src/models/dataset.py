"""Build labeled rows from point-in-time roster features.

Each cutoff is strictly before tip. The feature map does not include the
prop line. The realized total is joined afterwards from ``player_game_stats``
and is not fed back into the features.

When ``points`` is omitted, every game from ``2020-21`` onward with a box
score is scored at the four scheduled snapshot instants: tip minus 12, 6, 3,
and 1 hours. A betting line is not required.

Skip rules, applied after the feature row exists:

* no box score for that player and game: the row is unlabeled and dropped
* ``skip_zero_minutes`` (default true) and ``min == 0``: dropped, because
  the player did not play and the prop has no realized total
* any component in ``MARKET_COMPONENTS`` for the market is null: dropped.
  A null component is not treated as zero, so a combo with one null piece
  is dropped while a single-stat market with a present value is kept

Each player is placed on the club from that box score, not the club today.
The club is the only feature input taken from the target game, and it is
public before tip.

``actual`` is the sum of the market's components. ``line`` is the visible
median for that snapshot when one exists, otherwise ``None``. The line is
not inserted into ``features``.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from db.constants import MARKETS, SNAPSHOT_POINTS
from features import MARKET_COMPONENTS, iter_roster_features_for_cutoffs

from models.contract import EvalPoint, LabeledRow, require_market

TRAINING_START_SEASON = "2020-21"
SNAPSHOT_HOURS = {"12h": 12, "6h": 6, "3h": 3, "1h": 1}


def build_labeled_rows(
    conn,
    *,
    points: Sequence[EvalPoint] | None = None,
    markets: Sequence[str] | None = None,
    skip_zero_minutes: bool = True,
) -> tuple[LabeledRow, ...]:
    """Return labeled rows for ``markets`` at each cutoff.

    When ``points`` is omitted, the cutoffs are the scheduled snapshot
    instants for games that already have a box score. ``as_of`` is tip minus
    the snapshot lead time, and it must be strictly before tip.
    """
    chosen = _require_markets(markets)
    if points is None:
        resolved = _points_from_box_scores(conn)
    else:
        resolved = _validate_points(conn, points)
    if not resolved:
        return ()
    needed = _fetch_markets(chosen)
    game_ids = sorted({point.game_id for point in resolved})
    games = _load_games(conn, game_ids)
    stats = _load_stats(conn, game_ids)
    extras = _box_players(stats)
    clubs = _box_clubs(stats)
    cutoffs = tuple((point.game_id, point.as_of, point.snapshot_point) for point in resolved)
    points_for: dict[tuple[int, datetime, str], list[EvalPoint]] = {}
    for point in resolved:
        points_for.setdefault((point.game_id, _utc(point.as_of), point.snapshot_point), []).append(
            point
        )
    lines = _visible_lines(conn, resolved, chosen)
    labeled: list[LabeledRow] = []
    seen: set[tuple] = set()
    for batch in iter_roster_features_for_cutoffs(
        conn,
        cutoffs,
        markets=needed,
        extra_player_ids_by_game=extras,
        clubs_by_game=clubs,
    ):
        if not batch:
            continue
        index = {
            (row.game_id, row.player_id, row.market, row.snapshot_point, row.as_of): row
            for row in batch
        }
        sample = batch[0]
        for point in points_for.get((sample.game_id, sample.as_of, sample.snapshot_point), ()):
            game = games[point.game_id]
            if _season_year(str(game["season"])) < _season_year(TRAINING_START_SEASON):
                continue
            game_stats = [
                (player_id, stat)
                for (game_id, player_id), stat in stats.items()
                if game_id == point.game_id
            ]
            for player_id, stat in game_stats:
                minutes = float(stat["minutes"])
                if skip_zero_minutes and minutes == 0.0:
                    continue
                for market in chosen:
                    key = (point.game_id, player_id, market, point.snapshot_point, point.as_of)
                    if key in seen:
                        continue
                    feature_row = index.get(key)
                    if feature_row is None:
                        continue
                    parts = _parts(stat, market)
                    if parts is None:
                        continue
                    seen.add(key)
                    labeled.append(
                        LabeledRow(
                            game_id=point.game_id,
                            player_id=player_id,
                            market=market,
                            snapshot_point=point.snapshot_point,
                            season=str(game["season"]),
                            tip_utc=game["tip_utc"],
                            as_of=point.as_of,
                            game_date_et=game["game_date_et"],
                            line=lines.get(
                                (
                                    point.game_id,
                                    player_id,
                                    market,
                                    point.snapshot_point,
                                    point.as_of,
                                )
                            ),
                            actual=float(sum(parts.values())),
                            minutes=minutes,
                            features=feature_row.features,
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


def _points_from_box_scores(conn) -> tuple[EvalPoint, ...]:
    rows = conn.execute(
        """
        SELECT DISTINCT g.game_id, g.tip_utc, g.available_at, g.season
        FROM games g
        JOIN player_game_stats pgs ON pgs.game_id = g.game_id
        """
    ).fetchall()
    points: list[EvalPoint] = []
    for row in rows:
        if _season_year(str(row["season"])) < _season_year(TRAINING_START_SEASON):
            continue
        tip = _utc(row["tip_utc"])
        available = _utc(row["available_at"])
        for snapshot in SNAPSHOT_POINTS:
            as_of = tip - timedelta(hours=SNAPSHOT_HOURS[snapshot])
            if as_of >= tip or available > as_of:
                continue
            points.append(EvalPoint(int(row["game_id"]), snapshot, as_of))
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


def _component_features(index: dict[tuple, object], key: tuple) -> dict[str, object]:
    game_id, player_id, market, snapshot, as_of = key
    names = MARKET_COMPONENTS[market]
    if len(names) <= 1:
        return {}
    features: dict[str, object] = {}
    for name in names:
        component = index.get((game_id, player_id, name, snapshot, as_of))
        if component is None:
            return {}
        features[name] = component.features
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
               team_id,
               "min" AS minutes,
               pts, reb, ast, fg3m, stl, blk
        FROM player_game_stats
        WHERE game_id = ANY(%(game_ids)s)
        """,
        {"game_ids": list(game_ids)},
    ).fetchall()
    return {(int(row["game_id"]), int(row["player_id"])): row for row in rows}


def _box_players(stats: dict[tuple[int, int], dict]) -> dict[int, tuple[int, ...]]:
    grouped: dict[int, list[int]] = {}
    for game_id, player_id in stats:
        grouped.setdefault(game_id, []).append(player_id)
    return {game_id: tuple(sorted(player_ids)) for game_id, player_ids in grouped.items()}


def _box_clubs(stats: dict[tuple[int, int], dict]) -> dict[int, dict[int, int]]:
    grouped: dict[int, dict[int, int]] = {}
    for (game_id, player_id), stat in stats.items():
        if stat["team_id"] is None:
            raise ValueError(f"game {game_id} player {player_id} has no club")
        grouped.setdefault(game_id, {})[player_id] = int(stat["team_id"])
    return grouped


def _visible_lines(
    conn,
    points: Sequence[EvalPoint],
    markets: Sequence[str],
) -> dict[tuple[int, int, str, str, datetime], float]:
    game_ids = sorted({point.game_id for point in points})
    if not game_ids:
        return {}
    rows = conn.execute(
        """
        SELECT game_id, player_id, market, snapshot_point, line, available_at, tip_utc
        FROM odds_median
        WHERE game_id = ANY(%(game_ids)s)
          AND market = ANY(%(markets)s)
        """,
        {"game_ids": list(game_ids), "markets": list(markets)},
    ).fetchall()
    by_key: dict[tuple[int, int, str, str], list[dict]] = {}
    for row in rows:
        key = (
            int(row["game_id"]),
            int(row["player_id"]),
            str(row["market"]),
            str(row["snapshot_point"]),
        )
        by_key.setdefault(key, []).append(row)
    found: dict[tuple[int, int, str, str, datetime], float] = {}
    for point in points:
        for (game_id, player_id, market, snapshot), group in by_key.items():
            if game_id != point.game_id or snapshot != point.snapshot_point:
                continue
            visible = [
                row
                for row in group
                if _utc(row["available_at"]) <= point.as_of
                and _utc(row["available_at"]) < _utc(row["tip_utc"])
            ]
            if not visible:
                continue
            chosen = max(visible, key=lambda row: _utc(row["available_at"]))
            found[(game_id, player_id, market, snapshot, point.as_of)] = float(chosen["line"])
    return found


def _season_year(season: str) -> int:
    head, _, _tail = season.partition("-")
    if len(head) != 4 or not head.isdigit():
        raise ValueError(f"season must look like 2024-25, not {season}")
    return int(head)


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    return value.astimezone(UTC)
