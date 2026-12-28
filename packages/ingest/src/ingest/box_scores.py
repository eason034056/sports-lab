"""Upsert box scores and rewrite a row only when its content hash changes.

Only a final box is stored. A game still being played is counted as unfinished
and left for the next run, because its box is a partial line that looks like a
complete one. Zero-minute rows are stored. Non-finite and negative minutes are
counted as rejected and are not written. A box that does not match a stored
game is skipped: an excluded Cup championship, or a lookback date whose game
was never scheduled, is not a rejected row. A second game for the same player
and Eastern date is quarantined through ``db.ingest``. The hash covers the
stored stat fields and ignores ``available_at``. A matching hash still
refreshes the player row. A lineup that is not posted keeps a starter that is
already stored.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from db.ingest import PlayerGameStat, upsert_player_game_stat
from psycopg.rows import dict_row

from ingest.lineups import fetch_starters
from ingest.minutes import InvalidStatError, canonical_number, parse_counting, parse_minutes
from ingest.schedule import COUNTING_SEASON_TYPES, counts_for_publish

_COUNTING = ("pts", "reb", "ast", "fg3m", "stl", "blk")


@dataclass(frozen=True)
class ParsedStat:
    """One player row resolved to a stored game."""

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
    first_name: str
    last_name: str
    position: str | None
    team_id: int | None
    player_team_id: int | None = None


@dataclass(frozen=True)
class StoredGame:
    """The columns box scores need from ``games``."""

    game_id: int
    season: str
    game_date_et: date
    home_team_id: int
    away_team_id: int


@dataclass(frozen=True)
class BoxScoreDiff:
    """How many stat rows were written or skipped, and how many games were not final."""

    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    quarantined: int = 0
    rejected: int = 0
    unfinished: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "inserted": self.inserted,
            "updated": self.updated,
            "unchanged": self.unchanged,
            "quarantined": self.quarantined,
            "rejected": self.rejected,
            "unfinished": self.unfinished,
        }


def content_hash(stat: ParsedStat) -> str:
    """Hash the stat payload. ``available_at`` is not part of the hash."""
    return _hash_fields(
        game_id=stat.game_id,
        player_id=stat.player_id,
        game_date_et=stat.game_date_et,
        starter=stat.starter,
        minutes=stat.minutes,
        pts=stat.pts,
        reb=stat.reb,
        ast=stat.ast,
        fg3m=stat.fg3m,
        stl=stat.stl,
        blk=stat.blk,
        team_id=stat.team_id,
    )


def ingest_box_scores(
    conn: Any,
    client: Any,
    dates: Sequence[date],
    *,
    available_at: datetime,
) -> BoxScoreDiff:
    """Fetch box scores for ``dates`` and upsert changed rows.

    ``starter`` comes from lineups when the game's season is 2025-26 or
    later. A 404 or 422 keeps a non-null ``starter`` already in the table.
    """
    stored = _load_games(conn, dates)
    by_id = {game.game_id: game for game in stored}
    by_match: dict[tuple[int, int, date], list[int]] = {}
    for game in stored:
        by_match.setdefault((game.home_team_id, game.away_team_id, game.game_date_et), []).append(
            game.game_id
        )
    parsed: list[ParsedStat] = []
    rejected = 0
    unfinished = 0
    for day in dates:
        for season_type in COUNTING_SEASON_TYPES:
            for box in client.box_scores(day, season_type):
                if not isinstance(box, dict) or not _counts(box, season_type):
                    continue
                game = _resolve(box, day, by_id, by_match)
                if game is None:
                    continue
                if not _is_final(box):
                    unfinished += 1
                    continue
                rows, bad = _players(box, game)
                rejected += bad
                parsed.extend(rows)
    seasons = {row.game_id: by_id[row.game_id].season for row in parsed if row.game_id in by_id}
    fetched = fetch_starters(client, seasons)
    preserve_starter = fetched is None
    starters = {} if fetched is None else fetched
    applied = [
        replace(row, starter=starters[(row.game_id, row.player_id)])
        if (row.game_id, row.player_id) in starters
        else row
        for row in parsed
    ]
    diff = _write(
        conn,
        applied,
        available_at=available_at,
        rejected=rejected,
        preserve_starter=preserve_starter,
    )
    return replace(diff, unfinished=unfinished)


def _is_final(box: Mapping[str, Any]) -> bool:
    status = box.get("status")
    return isinstance(status, str) and status.split("/")[0].strip().casefold() == "final"


def _counts(box: Mapping[str, Any], season_type: str) -> bool:
    labeled = box.get("season_type")
    if isinstance(labeled, str) and labeled.strip():
        kind = labeled.strip().casefold()
    else:
        kind = season_type
    ist_stage = box.get("ist_stage")
    stage = ist_stage if isinstance(ist_stage, str) else None
    return counts_for_publish(kind, stage)


def _resolve(
    box: Mapping[str, Any],
    day: date,
    by_id: Mapping[int, StoredGame],
    by_match: Mapping[tuple[int, int, date], Sequence[int]],
) -> StoredGame | None:
    raw_id = box.get("id")
    if type(raw_id) is int and raw_id in by_id:
        return by_id[raw_id]
    home = box.get("home_team") if isinstance(box.get("home_team"), dict) else {}
    away = box.get("visitor_team") if isinstance(box.get("visitor_team"), dict) else {}
    home_id = home.get("id")
    away_id = away.get("id")
    if type(home_id) is not int or type(away_id) is not int:
        return None
    matches = list(by_match.get((home_id, away_id, day), ()))
    if len(matches) == 1:
        return by_id[matches[0]]
    return None


def _players(box: Mapping[str, Any], game: StoredGame) -> tuple[list[ParsedStat], int]:
    parsed: list[ParsedStat] = []
    rejected = 0
    for side_name in ("home_team", "visitor_team"):
        side = box.get(side_name) if isinstance(box.get(side_name), dict) else {}
        side_team = side.get("id") if type(side.get("id")) is int else None
        rows = side.get("players") if isinstance(side.get("players"), list) else []
        for raw in rows:
            if not isinstance(raw, dict):
                rejected += 1
                continue
            try:
                parsed.append(_parse_player(raw, game, side_team))
            except InvalidStatError:
                rejected += 1
    return parsed, rejected


def _parse_player(raw: Mapping[str, Any], game: StoredGame, side_team: int | None) -> ParsedStat:
    player = raw.get("player") if isinstance(raw.get("player"), dict) else {}
    player_id = player.get("id")
    if type(player_id) is not int:
        raise InvalidStatError("player id is missing")
    player_team_id = player.get("team_id") if type(player.get("team_id")) is int else None
    team_id = side_team if side_team is not None else player_team_id
    position = player.get("position")
    values = {name: parse_counting(raw.get(name), name) for name in _COUNTING}
    return ParsedStat(
        game_id=game.game_id,
        player_id=player_id,
        game_date_et=game.game_date_et,
        starter=None,
        minutes=parse_minutes(raw.get("min")),
        pts=values["pts"],
        reb=values["reb"],
        ast=values["ast"],
        fg3m=values["fg3m"],
        stl=values["stl"],
        blk=values["blk"],
        first_name=str(player.get("first_name") or ""),
        last_name=str(player.get("last_name") or ""),
        position=None if position is None else str(position),
        team_id=team_id,
        player_team_id=player_team_id if player_team_id is not None else side_team,
    )


def _write(
    conn: Any,
    rows: Sequence[ParsedStat],
    *,
    available_at: datetime,
    rejected: int,
    preserve_starter: bool = False,
) -> BoxScoreDiff:
    inserted = updated = unchanged = quarantined = 0
    game_ids = sorted({row.game_id for row in rows})
    player_ids = sorted({row.player_id for row in rows})
    existing = _existing_stats(conn, game_ids)
    owners = _date_owners(conn, player_ids)
    teams = _team_ids(conn)
    for row in rows:
        if row.team_id is not None and row.team_id not in teams:
            rejected += 1
            continue
        owner = owners.get((row.player_id, row.game_date_et))
        current = existing.get((row.game_id, row.player_id))
        if (
            preserve_starter
            and current is not None
            and row.starter is None
            and current["starter"] is not None
        ):
            row = replace(row, starter=bool(current["starter"]))
        if owner is None or owner == row.game_id:
            if current is not None and _hash_db(current) == content_hash(row):
                _upsert_player(conn, row)
                unchanged += 1
                continue
        _upsert_player(conn, row)
        result = upsert_player_game_stat(conn, _to_stat(row, available_at), source="bdl")
        if result.outcome == "quarantined":
            quarantined += 1
            continue
        owners[(row.player_id, row.game_date_et)] = row.game_id
        existing[(row.game_id, row.player_id)] = {
            "game_id": row.game_id,
            "player_id": row.player_id,
            "game_date_et": row.game_date_et,
            "starter": row.starter,
            "minutes": row.minutes,
            "pts": row.pts,
            "reb": row.reb,
            "ast": row.ast,
            "fg3m": row.fg3m,
            "stl": row.stl,
            "blk": row.blk,
            "team_id": row.team_id,
        }
        if result.outcome == "inserted":
            inserted += 1
        else:
            updated += 1
    return BoxScoreDiff(
        inserted=inserted,
        updated=updated,
        unchanged=unchanged,
        quarantined=quarantined,
        rejected=rejected,
    )


def _to_stat(row: ParsedStat, available_at: datetime) -> PlayerGameStat:
    return PlayerGameStat(
        game_id=row.game_id,
        player_id=row.player_id,
        game_date_et=row.game_date_et,
        starter=row.starter,
        minutes=row.minutes,
        pts=row.pts,
        reb=row.reb,
        ast=row.ast,
        fg3m=row.fg3m,
        stl=row.stl,
        blk=row.blk,
        available_at=available_at,
        team_id=row.team_id,
    )


def _upsert_player(conn: Any, row: ParsedStat) -> None:
    full_name = f"{row.first_name} {row.last_name}".strip() or str(row.player_id)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO players (
                player_id, first_name, last_name, full_name, position, team_id
            ) VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (player_id) DO UPDATE SET
                first_name = EXCLUDED.first_name,
                last_name = EXCLUDED.last_name,
                full_name = EXCLUDED.full_name,
                position = EXCLUDED.position,
                team_id = EXCLUDED.team_id
            """,
            (
                row.player_id,
                row.first_name,
                row.last_name,
                full_name,
                row.position,
                row.player_team_id if row.player_team_id is not None else row.team_id,
            ),
        )


def _load_games(conn: Any, dates: Sequence[date]) -> list[StoredGame]:
    if not dates:
        return []
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT game_id, season, game_date_et, home_team_id, away_team_id
            FROM games
            WHERE game_date_et = ANY(%s)
            """,
            (list(dates),),
        )
        return [
            StoredGame(
                game_id=row["game_id"],
                season=row["season"],
                game_date_et=row["game_date_et"],
                home_team_id=row["home_team_id"],
                away_team_id=row["away_team_id"],
            )
            for row in cur.fetchall()
        ]


def _existing_stats(conn: Any, game_ids: Sequence[int]) -> dict[tuple[int, int], Mapping[str, Any]]:
    if not game_ids:
        return {}
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT game_id, player_id, game_date_et, starter,
                   "min" AS minutes, pts, reb, ast, fg3m, stl, blk, team_id
            FROM player_game_stats
            WHERE game_id = ANY(%s)
            """,
            (list(game_ids),),
        )
        return {(row["game_id"], row["player_id"]): row for row in cur.fetchall()}


def _date_owners(conn: Any, player_ids: Sequence[int]) -> dict[tuple[int, date], int]:
    if not player_ids:
        return {}
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT player_id, game_date_et, game_id
            FROM player_game_stats
            WHERE player_id = ANY(%s)
            """,
            (list(player_ids),),
        )
        return {(row["player_id"], row["game_date_et"]): row["game_id"] for row in cur.fetchall()}


def _team_ids(conn: Any) -> set[int]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT team_id FROM teams")
        return {row["team_id"] for row in cur.fetchall()}


def _hash_db(row: Mapping[str, Any]) -> str:
    return _hash_fields(
        game_id=row["game_id"],
        player_id=row["player_id"],
        game_date_et=row["game_date_et"],
        starter=row["starter"],
        minutes=row["minutes"],
        pts=row["pts"],
        reb=row["reb"],
        ast=row["ast"],
        fg3m=row["fg3m"],
        stl=row["stl"],
        blk=row["blk"],
        team_id=row.get("team_id"),
    )


def _hash_fields(**fields: Any) -> str:
    payload = {
        "game_id": fields["game_id"],
        "player_id": fields["player_id"],
        "game_date_et": fields["game_date_et"].isoformat(),
        "starter": fields["starter"],
        "min": canonical_number(fields["minutes"]),
        "pts": canonical_number(fields["pts"]),
        "reb": canonical_number(fields["reb"]),
        "ast": canonical_number(fields["ast"]),
        "fg3m": canonical_number(fields["fg3m"]),
        "stl": canonical_number(fields["stl"]),
        "blk": canonical_number(fields["blk"]),
        "team_id": fields.get("team_id"),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
