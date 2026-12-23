"""Write one finite prediction per player, market, and snapshot point.

``as_of`` on each row is the scheduled instant ``tip - 12h/6h/3h/1h``.
Features are read as of that instant. The median is the ``odds_median`` row
for the same snapshot point and current tip when ``available_at <= now`` and
``available_at < tip``, including a live stamp a few minutes after the
scheduled instant. ``gate_open`` records whether ``(market, snapshot_point)``
passed the gate report. SPO-192 is not available yet, so the flag is false
unless the caller passes a gate map. The flag does not hide a row and does
not decide what a publisher shows. There is no ``p_over``. An existing
primary key is not inserted again. A stored NULL line is filled once, with
``edge`` taken from the stored prediction. A stored line is left as it is.
Rows are never deleted.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from db.constants import MARKETS, SNAPSHOT_POINTS
from features import MARKET_COMPONENTS, assert_line_free, build_roster_features
from models import load_registered_model

_POINT_HOURS = {"12h": 12, "6h": 6, "3h": 3, "1h": 1}


def target_at(point: str, tip: datetime) -> datetime:
    """Return the scheduled snapshot instant, tip minus 12, 6, 3, or 1 hours."""
    try:
        hours = _POINT_HOURS[point]
    except KeyError:
        raise ValueError(f"unknown snapshot point {point}") from None
    return tip - timedelta(hours=hours)


class NoLiveModelError(RuntimeError):
    """The market has no pinned snapshot yet and no live model version."""

    def __init__(self, market: str) -> None:
        self.market = market
        super().__init__(f"no live model_version for market {market}")


class _ScoreRow:
    """One row passed to ``TrainedModel.predict``. The line is not on it."""

    def __init__(
        self,
        *,
        game_id: int,
        player_id: int,
        market: str,
        snapshot_point: str,
        features: Mapping[str, float],
        component_features: Mapping[str, Mapping[str, float]],
    ) -> None:
        self.game_id = game_id
        self.player_id = player_id
        self.market = market
        self.snapshot_point = snapshot_point
        self.features = features
        self.component_features = component_features


_READ_SQL = """
SELECT game_id, player_id, market, snapshot_point, tip_utc,
       as_of, model_version, prediction, line, edge, gate_open, status
FROM prediction_snapshots
WHERE game_id = %(game_id)s
  AND tip_utc = %(tip)s
  AND snapshot_point = ANY(%(points)s)
ORDER BY player_id, market, snapshot_point
"""


def write_snapshot_predictions(
    conn: Any,
    game_id: int,
    snapshot_point: str,
    *,
    now: datetime,
    store: Any,
    gate: Mapping[tuple[str, str], bool] | None = None,
) -> tuple[dict[str, Any], ...]:
    """Insert predictions for one game at ``snapshot_point``.

    ``conn`` must yield dict rows. ``now`` must be timezone-aware. A point
    whose scheduled ``as_of`` is after ``now``, and any call at or after
    tip, writes nothing.

    When stored rows use a different tip, this call marks those rows
    ``superseded`` and inserts every snapshot point whose ``as_of`` has
    arrived. When the current tip was stored and later superseded, those
    rows become ``active`` again and are not inserted a second time.

    The first row for ``(game_id, market, tip_utc)`` pins ``model_version``.
    Later points reuse it. With no row yet, the market's ``live`` version
    is used. A market with neither raises ``NoLiveModelError`` and this
    call writes nothing.

    ``gate`` maps ``(market, snapshot_point)`` to a bool. A missing key is
    false. ``store`` is the artifact store ``load_registered_model`` reads.

    The line is the median for this snapshot point and tip with
    ``available_at <= now`` and ``available_at < tip``. On a rerun, a NULL
    line on the current tip is filled from that median and the prediction
    already stored. A non-NULL line is left unchanged. Superseded rows for
    another tip are left unchanged.
    """
    point = _require_point(snapshot_point)
    now_utc = _require_aware(now, "now")
    _require_gate(gate)
    game_key = int(game_id)
    with conn.transaction():
        game = _lock_game(conn, game_key)
        tip = _require_aware(game["tip_utc"], "tip")
        if now_utc >= tip or target_at(point, tip) > now_utc:
            return ()
        existing = _lock_predictions(conn, game_key)
        points = _points_to_write(existing, tip, now_utc, point)
        versions = _resolve_versions(conn, game_key, tip, points)
        _supersede_other_tips(conn, game_key, tip)
        _reactivate_current_tip(conn, game_key, tip)
        loaded: dict[str, Any] = {}
        for snapshot in points:
            _write_point(
                conn,
                game,
                snapshot,
                tip,
                now_utc,
                versions,
                store,
                gate,
                loaded,
            )
    return _read_rows(conn, game_key, tip, points)


def _write_point(
    conn: Any,
    game: Mapping[str, Any],
    snapshot_point: str,
    tip: datetime,
    now: datetime,
    versions: Mapping[tuple[str, str], str],
    store: Any,
    gate: Mapping[tuple[str, str], bool] | None,
    loaded: dict[str, Any],
) -> None:
    as_of = target_at(snapshot_point, tip)
    game_id = int(game["game_id"])
    lines = _median_lines(conn, game_id, snapshot_point, tip, now)
    roster_ids = _roster_ids(conn, int(game["home_team_id"]), int(game["away_team_id"]))
    quoted_ids = {player_id for player_id, _market in lines}
    extra = sorted(quoted_ids - set(roster_ids))
    feature_rows = build_roster_features(
        conn,
        game_id,
        as_of,
        snapshot_point,
        markets=MARKETS,
        extra_player_ids=extra,
    )
    index = {(row.player_id, row.market): row for row in feature_rows}
    player_ids = sorted(set(roster_ids) | quoted_ids)
    for market in MARKETS:
        targets = [
            player_id
            for player_id in player_ids
            if player_id in roster_ids or (player_id, market) in lines
        ]
        if not targets:
            continue
        version = versions[(snapshot_point, market)]
        model = loaded.get(version)
        if model is None:
            model = load_registered_model(conn, version, store)
            loaded[version] = model
        score_rows: list[_ScoreRow] = []
        for player_id in targets:
            feature_row = index[(player_id, market)]
            components = _component_features(index, player_id, market)
            assert_line_free(feature_row.features)
            for component_map in components.values():
                assert_line_free(component_map)
            score_rows.append(
                _ScoreRow(
                    game_id=game_id,
                    player_id=player_id,
                    market=market,
                    snapshot_point=snapshot_point,
                    features=feature_row.features,
                    component_features=components,
                )
            )
        predictions = model.predict(score_rows)
        opened = _gate_open(gate, market, snapshot_point)
        for score_row, prediction in zip(score_rows, predictions, strict=True):
            _insert_prediction(
                conn,
                score_row=score_row,
                tip=tip,
                as_of=as_of,
                model_version=version,
                prediction=float(prediction),
                line=lines.get((score_row.player_id, market)),
                gate_open=opened,
            )
    _fill_null_lines(conn, game_id, snapshot_point, tip, lines)


def _insert_prediction(
    conn: Any,
    *,
    score_row: _ScoreRow,
    tip: datetime,
    as_of: datetime,
    model_version: str,
    prediction: float,
    line: Decimal | None,
    gate_open: bool,
) -> None:
    if not math.isfinite(prediction):
        raise ValueError("prediction is not finite")
    if line is None:
        stored_line = None
        edge = None
    else:
        stored_line = line
        edge = prediction - float(stored_line)
        if not math.isfinite(edge):
            raise ValueError("edge is not finite")
    conn.execute(
        """
        INSERT INTO prediction_snapshots (
            game_id, player_id, market, snapshot_point, tip_utc,
            as_of, model_version, prediction, line, edge, gate_open, status
        ) VALUES (
            %(game_id)s, %(player_id)s, %(market)s, %(snapshot_point)s, %(tip)s,
            %(as_of)s, %(model_version)s, %(prediction)s, %(line)s, %(edge)s,
            %(gate_open)s, 'active'
        )
        ON CONFLICT (game_id, player_id, market, snapshot_point, tip_utc)
        DO NOTHING
        """,
        {
            "game_id": score_row.game_id,
            "player_id": score_row.player_id,
            "market": score_row.market,
            "snapshot_point": score_row.snapshot_point,
            "tip": tip,
            "as_of": as_of,
            "model_version": model_version,
            "prediction": prediction,
            "line": stored_line,
            "edge": edge,
            "gate_open": gate_open,
        },
    )


def _component_features(
    index: Mapping[tuple[int, str], Any],
    player_id: int,
    market: str,
) -> dict[str, dict[str, float]]:
    """Copy component maps the way ``models.dataset`` does for labeled rows."""
    names = MARKET_COMPONENTS[market]
    if len(names) <= 1:
        return {}
    features: dict[str, dict[str, float]] = {}
    for name in names:
        component = index.get((player_id, name))
        if component is None:
            return {}
        features[name] = {
            column: float(component.features[column]) for column in component.features
        }
    return features


def _fill_null_lines(
    conn: Any,
    game_id: int,
    snapshot_point: str,
    tip: datetime,
    lines: Mapping[tuple[int, str], Decimal],
) -> None:
    """Set line and edge on an active NULL row. Keep the stored prediction."""
    for (player_id, market), line in lines.items():
        stored = conn.execute(
            """
            SELECT prediction
            FROM prediction_snapshots
            WHERE game_id = %(game_id)s
              AND player_id = %(player_id)s
              AND market = %(market)s
              AND snapshot_point = %(snapshot_point)s
              AND tip_utc = %(tip)s
              AND line IS NULL
              AND status = 'active'
            """,
            {
                "game_id": game_id,
                "player_id": player_id,
                "market": market,
                "snapshot_point": snapshot_point,
                "tip": tip,
            },
        ).fetchone()
        if stored is None:
            continue
        edge = float(stored["prediction"]) - float(line)
        if not math.isfinite(edge):
            raise ValueError("edge is not finite")
        conn.execute(
            """
            UPDATE prediction_snapshots
            SET line = %(line)s,
                edge = %(edge)s
            WHERE game_id = %(game_id)s
              AND player_id = %(player_id)s
              AND market = %(market)s
              AND snapshot_point = %(snapshot_point)s
              AND tip_utc = %(tip)s
              AND line IS NULL
              AND status = 'active'
            """,
            {
                "game_id": game_id,
                "player_id": player_id,
                "market": market,
                "snapshot_point": snapshot_point,
                "tip": tip,
                "line": line,
                "edge": edge,
            },
        )


def _median_lines(
    conn: Any,
    game_id: int,
    snapshot_point: str,
    tip: datetime,
    now: datetime,
) -> dict[tuple[int, str], Decimal]:
    """Return the median for this point when the stamp is at or before ``now`` and before tip."""
    rows = conn.execute(
        """
        SELECT player_id, market, line
        FROM odds_median
        WHERE game_id = %(game_id)s
          AND snapshot_point = %(snapshot_point)s
          AND tip_utc = %(tip)s
          AND available_at <= %(now)s
          AND available_at < %(tip)s
          AND market = ANY(%(markets)s)
        """,
        {
            "game_id": game_id,
            "snapshot_point": snapshot_point,
            "tip": tip,
            "now": now,
            "markets": list(MARKETS),
        },
    ).fetchall()
    lines: dict[tuple[int, str], Decimal] = {}
    for row in rows:
        raw = row["line"]
        lines[(int(row["player_id"]), str(row["market"]))] = (
            raw if isinstance(raw, Decimal) else Decimal(str(raw))
        )
    return lines


def _roster_ids(conn: Any, home_team_id: int, away_team_id: int) -> list[int]:
    """Players whose current team is the home or away club of this game."""
    rows = conn.execute(
        """
        SELECT player_id
        FROM players
        WHERE team_id IN (%(home)s, %(away)s)
        ORDER BY player_id
        """,
        {"home": home_team_id, "away": away_team_id},
    ).fetchall()
    return [int(row["player_id"]) for row in rows]


def _resolve_versions(
    conn: Any,
    game_id: int,
    tip: datetime,
    points: Sequence[str],
) -> dict[tuple[str, str], str]:
    versions: dict[tuple[str, str], str] = {}
    for snapshot in points:
        for market in MARKETS:
            versions[(snapshot, market)] = _pinned_or_live(conn, game_id, market, tip)
    return versions


def _pinned_or_live(conn: Any, game_id: int, market: str, tip: datetime) -> str:
    pinned = conn.execute(
        """
        SELECT model_version
        FROM prediction_snapshots
        WHERE game_id = %(game_id)s
          AND market = %(market)s
          AND tip_utc = %(tip)s
        LIMIT 1
        """,
        {"game_id": game_id, "market": market, "tip": tip},
    ).fetchone()
    if pinned is not None:
        return str(pinned["model_version"])
    live = conn.execute(
        """
        SELECT version
        FROM model_versions
        WHERE market = %(market)s AND status = 'live'
        ORDER BY created_at DESC, version
        LIMIT 1
        """,
        {"market": market},
    ).fetchone()
    if live is None:
        raise NoLiveModelError(market)
    return str(live["version"])


def _points_to_write(
    existing: Sequence[Mapping[str, Any]],
    tip: datetime,
    now: datetime,
    requested: str,
) -> tuple[str, ...]:
    other_tip = any(_require_aware(row["tip_utc"], "tip") != tip for row in existing)
    current = [row for row in existing if _require_aware(row["tip_utc"], "tip") == tip]
    restore = any(row["status"] == "superseded" for row in current)
    if other_tip or restore:
        return tuple(name for name in SNAPSHOT_POINTS if target_at(name, tip) <= now)
    return (requested,)


def _lock_game(conn: Any, game_id: int) -> Mapping[str, Any]:
    row = conn.execute(
        """
        SELECT game_id, tip_utc, home_team_id, away_team_id
        FROM games
        WHERE game_id = %(game_id)s
        FOR UPDATE
        """,
        {"game_id": game_id},
    ).fetchone()
    if row is None:
        raise ValueError(f"unknown game_id {game_id}")
    return row


def _lock_predictions(conn: Any, game_id: int) -> list[Mapping[str, Any]]:
    return list(
        conn.execute(
            """
            SELECT player_id, market, snapshot_point, tip_utc, model_version, status
            FROM prediction_snapshots
            WHERE game_id = %(game_id)s
            FOR UPDATE
            """,
            {"game_id": game_id},
        ).fetchall()
    )


def _supersede_other_tips(conn: Any, game_id: int, tip: datetime) -> None:
    conn.execute(
        """
        UPDATE prediction_snapshots
        SET status = 'superseded'
        WHERE game_id = %(game_id)s
          AND tip_utc <> %(tip)s
          AND status <> 'superseded'
        """,
        {"game_id": game_id, "tip": tip},
    )


def _reactivate_current_tip(conn: Any, game_id: int, tip: datetime) -> None:
    conn.execute(
        """
        UPDATE prediction_snapshots
        SET status = 'active'
        WHERE game_id = %(game_id)s
          AND tip_utc = %(tip)s
          AND status = 'superseded'
        """,
        {"game_id": game_id, "tip": tip},
    )


def _read_rows(
    conn: Any,
    game_id: int,
    tip: datetime,
    points: Sequence[str],
) -> tuple[dict[str, Any], ...]:
    rows = conn.execute(
        _READ_SQL,
        {"game_id": game_id, "tip": tip, "points": list(points)},
    ).fetchall()
    return tuple(dict(row) for row in rows)


def _gate_open(
    gate: Mapping[tuple[str, str], bool] | None,
    market: str,
    snapshot_point: str,
) -> bool:
    if not gate or (market, snapshot_point) not in gate:
        return False
    return bool(gate[(market, snapshot_point)])


def _require_gate(gate: Mapping[tuple[str, str], bool] | None) -> None:
    if gate is None:
        return
    for key, value in gate.items():
        if (
            not isinstance(key, tuple)
            or len(key) != 2
            or key[0] not in MARKETS
            or key[1] not in SNAPSHOT_POINTS
        ):
            raise ValueError("gate keys must be (market, snapshot_point)")
        if type(value) is not bool:
            raise ValueError("gate values must be bool")


def _require_point(snapshot_point: str) -> str:
    if snapshot_point not in SNAPSHOT_POINTS:
        listed = ", ".join(SNAPSHOT_POINTS)
        raise ValueError(f"snapshot_point must be one of {listed}, not {snapshot_point}")
    return snapshot_point


def _require_aware(value: datetime, label: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{label} must be timezone-aware")
    return value.astimezone(UTC)
