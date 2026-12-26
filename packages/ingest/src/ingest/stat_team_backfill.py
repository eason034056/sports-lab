"""Fill ``player_game_stats.team_id`` from BallDontLie season stats.

The daily box-score ingest and the historical backfill write the club on
every new row. Rows stored before that column existed stay NULL until this
command runs. Only ``WHERE team_id IS NULL`` is updated, so a second run
does not rewrite a club that is already stored.

The source is ``/v1/stats`` through ``season_stats``, the same payload the
historical backfill already parses. Each row carries ``team.id`` for the
club in that game and ``player.team_id`` for the player's current club.
The command prefers ``team.id``. It does not copy ``players.team_id``:
that is the player's current club, which is wrong for a game played
before a trade.

There is no raw S3 archive of box scores in this repository. A SQL fallback
from the current club would stamp traded players with the wrong team, so
this command does not do that.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from psycopg.rows import dict_row

from ingest.historical_backfill import BACKFILL_SEASON_TYPES, season_starts


def _team_id_from_stat(raw: Mapping[str, Any]) -> int | None:
    """Read the club on one stats row. Prefer ``team.id``, then ``player.team_id``."""
    side = raw.get("team") if isinstance(raw.get("team"), dict) else {}
    if type(side.get("id")) is int:
        return side["id"]
    player = raw.get("player") if isinstance(raw.get("player"), dict) else {}
    if type(player.get("team_id")) is int:
        return player["team_id"]
    return None


def _game_id_from_stat(raw: Mapping[str, Any]) -> int | None:
    """Read the game id from ``game.id`` or a top-level ``game_id``."""
    game = raw.get("game") if isinstance(raw.get("game"), dict) else {}
    if type(game.get("id")) is int:
        return game["id"]
    if type(raw.get("game_id")) is int:
        return raw["game_id"]
    return None


def _player_id_from_stat(raw: Mapping[str, Any]) -> int | None:
    player = raw.get("player") if isinstance(raw.get("player"), dict) else {}
    if type(player.get("id")) is int:
        return player["id"]
    return None


def count_null_team_ids(conn: Any) -> int:
    """Return how many box-score rows still have a NULL ``team_id``."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT count(*) AS n FROM player_game_stats WHERE team_id IS NULL")
        row = cur.fetchone()
    return int(row["n"]) if row is not None else 0


def run_stat_team_backfill(
    conn: Any,
    source: Any,
    *,
    seasons: Sequence[int],
    season_types: Sequence[str] = BACKFILL_SEASON_TYPES,
    commit: bool = True,
) -> dict[str, int]:
    """Fill NULL ``player_game_stats.team_id`` values from ``source.season_stats``.

    ``source`` must provide ``season_stats(season, season_type)``. A row whose
    club is missing, or whose ``(game_id, player_id)`` is not stored, is
    skipped. The update matches only NULL clubs, so a second call is a no-op
    for rows the first call already filled.
    """
    remaining_before = count_null_team_ids(conn)
    updated = 0
    skipped = 0
    fetched = 0
    if remaining_before == 0:
        return {
            "updated": 0,
            "skipped": 0,
            "fetched": 0,
            "remaining_null": 0,
        }
    known_teams = _team_ids(conn)
    for season in seasons:
        for season_type in season_types:
            rows = source.season_stats(season, season_type)
            fetched += len(rows)
            for raw in rows:
                if not isinstance(raw, dict):
                    skipped += 1
                    continue
                game_id = _game_id_from_stat(raw)
                player_id = _player_id_from_stat(raw)
                team_id = _team_id_from_stat(raw)
                if game_id is None or player_id is None or team_id is None:
                    skipped += 1
                    continue
                if team_id not in known_teams:
                    skipped += 1
                    continue
                updated += _fill_null_team(conn, game_id, player_id, team_id)
    remaining = count_null_team_ids(conn)
    if commit:
        conn.commit()
    return {
        "updated": updated,
        "skipped": skipped,
        "fetched": fetched,
        "remaining_null": remaining,
    }


def run_stat_team_backfill_now(
    conn: Any,
    source: Any,
    *,
    now: Any,
    commit: bool = True,
) -> dict[str, int]:
    """Run the backfill for 2020-21 through the season that contains ``now``."""
    return run_stat_team_backfill(
        conn,
        source,
        seasons=season_starts(now),
        commit=commit,
    )


def _fill_null_team(conn: Any, game_id: int, player_id: int, team_id: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE player_game_stats
            SET team_id = %s
            WHERE game_id = %s
              AND player_id = %s
              AND team_id IS NULL
              AND EXISTS (
                    SELECT 1
                    FROM games g
                    WHERE g.game_id = player_game_stats.game_id
                      AND %s IN (g.home_team_id, g.away_team_id)
                  )
            """,
            (team_id, game_id, player_id, team_id),
        )
        return int(cur.rowcount)


def _team_ids(conn: Any) -> set[int]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT team_id FROM teams")
        return {int(row["team_id"]) for row in cur.fetchall()}
