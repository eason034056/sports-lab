"""Write player-game rows, and quarantine a same-day game-id collision.

``upsert_player_game_stat`` is the ingest write path. ``minutes`` is stored
in the ``min`` column and may be zero. ``starter`` may be null for seasons
that did not track it.

When ``(player_id, game_date_et)`` already belongs to a different
``game_id``, the new row is inserted into ``stats_quarantine`` instead of
replacing the stored stat or aborting the surrounding batch. The same
``(game_id, player_id)`` updates the stored row. A primary-key conflict
updates that one row and checks that the update changed it. Call
``upsert_player_game_stats`` with the whole batch. ``minutes`` and the
counting stats must be finite; ``NaN`` and infinities are rejected before
the write.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

PLAYER_DATE_CONFLICT = "player_date_game_id_collision"
_DATE_CONSTRAINT = "player_game_stats_one_game_per_player_date"
_PK_CONSTRAINT = "player_game_stats_pkey"
_COUNTING_STATS = ("pts", "reb", "ast", "fg3m", "stl", "blk")


@dataclass(frozen=True)
class PlayerGameStat:
    """One box-score row to write.

    ``minutes`` maps to column ``min``. Pass ``Decimal('0')`` for a
    zero-minute row. ``starter`` is ``None`` when the source did not say
    whether the player started. ``game_date_et`` must be the game's ET date.
    ``team_id`` is the club from that box score. ``None`` leaves a stored
    club in place on update and writes NULL on insert.
    """

    game_id: int
    player_id: int
    game_date_et: date
    starter: bool | None
    minutes: Decimal
    pts: Decimal | None
    reb: Decimal | None
    ast: Decimal | None
    fg3m: Decimal | None
    stl: Decimal | None
    blk: Decimal | None
    available_at: datetime
    team_id: int | None = None


@dataclass(frozen=True)
class UpsertResult:
    """What happened to one stat row.

    ``outcome`` is ``inserted``, ``updated``, or ``quarantined``.
    """

    game_id: int
    player_id: int
    game_date_et: date
    outcome: Literal["inserted", "updated", "quarantined"]


def _require_finite_stats(stat: PlayerGameStat) -> None:
    """Reject NaN and infinities before they can pass a ``>= 0`` check.

    ``Decimal('NaN')`` is not finite. ``None`` is allowed on the counting
    stats. A negative minute value is left for the database check.
    """
    values: list[tuple[str, Decimal | None]] = [("minutes", stat.minutes)]
    values.extend((name, getattr(stat, name)) for name in _COUNTING_STATS)
    for name, value in values:
        if value is None:
            continue
        if not isinstance(value, Decimal) or not value.is_finite():
            raise ValueError(f"{name} must be a finite number")


def payload_for(stat: PlayerGameStat) -> dict[str, Any]:
    """Build the JSON object stored beside a quarantined row.

    Numbers are strings so a zero minute value cannot be dropped or rounded.
    """

    def _number(value: Decimal | None) -> str | None:
        if value is None:
            return None
        return format(value, "f")

    return {
        "game_id": stat.game_id,
        "player_id": stat.player_id,
        "game_date_et": stat.game_date_et.isoformat(),
        "starter": stat.starter,
        "min": format(stat.minutes, "f"),
        "pts": _number(stat.pts),
        "reb": _number(stat.reb),
        "ast": _number(stat.ast),
        "fg3m": _number(stat.fg3m),
        "stl": _number(stat.stl),
        "blk": _number(stat.blk),
        "available_at": stat.available_at.isoformat(),
        "team_id": stat.team_id,
    }


def _bind(stat: PlayerGameStat) -> dict[str, Any]:
    return {
        "game_id": stat.game_id,
        "player_id": stat.player_id,
        "game_date_et": stat.game_date_et,
        "starter": stat.starter,
        "minutes": stat.minutes,
        "pts": stat.pts,
        "reb": stat.reb,
        "ast": stat.ast,
        "fg3m": stat.fg3m,
        "stl": stat.stl,
        "blk": stat.blk,
        "available_at": stat.available_at,
        "team_id": stat.team_id,
    }


def _insert(cur: psycopg.Cursor[Any], stat: PlayerGameStat) -> None:
    cur.execute(
        """
        INSERT INTO player_game_stats (
            game_id, player_id, game_date_et, starter, "min",
            pts, reb, ast, fg3m, stl, blk, available_at, team_id
        ) VALUES (
            %(game_id)s, %(player_id)s, %(game_date_et)s, %(starter)s, %(minutes)s,
            %(pts)s, %(reb)s, %(ast)s, %(fg3m)s, %(stl)s, %(blk)s, %(available_at)s,
            %(team_id)s
        )
        """,
        _bind(stat),
    )


def _update(cur: psycopg.Cursor[Any], stat: PlayerGameStat) -> None:
    """Update one stored row. ``available_at`` only moves later.

    ``GREATEST`` keeps a live next-morning stamp when a historical estimate
    at ``tip_utc`` plus the game-duration buffer is written again.
    """
    cur.execute(
        """
        UPDATE player_game_stats
        SET game_date_et = %(game_date_et)s,
            starter = %(starter)s,
            "min" = %(minutes)s,
            pts = %(pts)s,
            reb = %(reb)s,
            ast = %(ast)s,
            fg3m = %(fg3m)s,
            stl = %(stl)s,
            blk = %(blk)s,
            available_at = GREATEST(player_game_stats.available_at, %(available_at)s),
            team_id = COALESCE(%(team_id)s, player_game_stats.team_id)
        WHERE game_id = %(game_id)s AND player_id = %(player_id)s
        """,
        _bind(stat),
    )
    if cur.rowcount != 1:
        raise RuntimeError(
            "player_game_stats update changed "
            f"{cur.rowcount} rows for game_id={stat.game_id} player_id={stat.player_id}"
        )


def _quarantine(
    cur: psycopg.Cursor[Any],
    stat: PlayerGameStat,
    *,
    source: str,
    conflict_reason: str,
    raw_payload: dict[str, Any],
) -> None:
    cur.execute(
        """
        INSERT INTO stats_quarantine (
            player_id, game_date_et, game_id, conflict_reason, source, raw_payload
        ) VALUES (
            %(player_id)s, %(game_date_et)s, %(game_id)s,
            %(conflict_reason)s, %(source)s, %(raw_payload)s
        )
        ON CONFLICT (player_id, game_date_et, game_id) DO UPDATE
        SET conflict_reason = EXCLUDED.conflict_reason,
            source = EXCLUDED.source,
            raw_payload = EXCLUDED.raw_payload
        """,
        {
            "player_id": stat.player_id,
            "game_date_et": stat.game_date_et,
            "game_id": stat.game_id,
            "conflict_reason": conflict_reason,
            "source": source,
            "raw_payload": Jsonb(raw_payload),
        },
    )


def _apply(conn: psycopg.Connection[Any], stat: PlayerGameStat) -> str:
    """Insert, update, or report that the row must be quarantined."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT game_id
            FROM player_game_stats
            WHERE player_id = %(player_id)s AND game_date_et = %(game_date_et)s
            FOR UPDATE
            """,
            _bind(stat),
        )
        date_row = cur.fetchone()
        cur.execute(
            """
            SELECT game_id
            FROM player_game_stats
            WHERE game_id = %(game_id)s AND player_id = %(player_id)s
            FOR UPDATE
            """,
            _bind(stat),
        )
        pk_row = cur.fetchone()
        if date_row is not None and date_row["game_id"] != stat.game_id:
            return "quarantine"
        if pk_row is None:
            _insert(cur, stat)
            return "inserted"
        _update(cur, stat)
        return "updated"


def _result(
    stat: PlayerGameStat,
    outcome: Literal["inserted", "updated", "quarantined"],
) -> UpsertResult:
    return UpsertResult(
        game_id=stat.game_id,
        player_id=stat.player_id,
        game_date_et=stat.game_date_et,
        outcome=outcome,
    )


def upsert_player_game_stat(
    conn: psycopg.Connection[Any],
    stat: PlayerGameStat,
    *,
    source: str,
    conflict_reason: str = PLAYER_DATE_CONFLICT,
    raw_payload: dict[str, Any] | None = None,
) -> UpsertResult:
    """Insert or update one stat, or quarantine a different game on the same ET date.

    ``source`` is stored on the quarantine row, for example ``"bdl"``.
    ``conflict_reason`` defaults to ``player_date_game_id_collision``.
    A check failure, such as a negative ``minutes`` value, is raised and is
    not written to quarantine. The write runs inside a savepoint when the
    caller already has a transaction open.
    """
    _require_finite_stats(stat)
    payload = payload_for(stat) if raw_payload is None else raw_payload
    try:
        with conn.transaction():
            outcome = _apply(conn, stat)
            if outcome == "quarantine":
                with conn.cursor() as cur:
                    _quarantine(
                        cur,
                        stat,
                        source=source,
                        conflict_reason=conflict_reason,
                        raw_payload=payload,
                    )
                return _result(stat, "quarantined")
            if outcome == "inserted":
                return _result(stat, "inserted")
            return _result(stat, "updated")
    except UniqueViolation as exc:
        constraint = exc.diag.constraint_name
        with conn.transaction():
            with conn.cursor() as cur:
                if constraint == _PK_CONSTRAINT:
                    _update(cur, stat)
                    return _result(stat, "updated")
                if constraint not in {None, _DATE_CONSTRAINT}:
                    raise
                _quarantine(
                    cur,
                    stat,
                    source=source,
                    conflict_reason=conflict_reason,
                    raw_payload=payload,
                )
        return _result(stat, "quarantined")


def upsert_player_game_stats(
    conn: psycopg.Connection[Any],
    stats: list[PlayerGameStat] | tuple[PlayerGameStat, ...],
    *,
    source: str,
    conflict_reason: str = PLAYER_DATE_CONFLICT,
) -> list[UpsertResult]:
    """Write each stat. A quarantined collision does not stop the later rows."""
    return [
        upsert_player_game_stat(
            conn,
            stat,
            source=source,
            conflict_reason=conflict_reason,
        )
        for stat in stats
    ]
