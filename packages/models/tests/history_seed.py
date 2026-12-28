"""Synthetic seasons for training rows that do not require a betting line."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from db.constants import MARKETS, SNAPSHOT_POINTS

HOURS = {"12h": 12, "6h": 6, "3h": 3, "1h": 1}


def _tip(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 23, 0, tzinfo=UTC)


def seed_history_slate(
    conn: object,
    *,
    seasons: tuple[tuple[str, date, bool], ...],
    games_per_season: int = 6,
    player_id: int = 101,
    with_all_snapshots: bool = False,
) -> None:
    """Insert one player, box scores, and optional medians.

    ``seasons`` items are ``(season, start_date, has_lines)``. Training
    seasons pass ``has_lines=False``.
    """
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (10, 'HOM', 'Home Team'), (20, 'OPP', 'Opp Team')
        ON CONFLICT (team_id) DO NOTHING
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES (%s, 'Star', 'Player', 'Star Player', 10)
        ON CONFLICT (player_id) DO NOTHING
        """,
        (player_id,),
    )
    game_id = 1
    points = SNAPSHOT_POINTS if with_all_snapshots else ("12h",)
    for season, start, has_lines in seasons:
        for index in range(games_per_season):
            tip = _tip(start + timedelta(days=3 * index))
            home = 10 if index % 2 == 0 else 20
            away = 20 if home == 10 else 10
            row = conn.execute(  # type: ignore[attr-defined]
                """
                INSERT INTO games (
                    game_id, season, season_type, tip_utc, status,
                    home_team_id, away_team_id, available_at
                ) VALUES (%s, %s, 'regular', %s, 'Final', %s, %s, %s)
                RETURNING game_date_et
                """,
                (game_id, season, tip, home, away, tip - timedelta(days=2)),
            ).fetchone()
            pts = 18.0 + (index % 5)
            conn.execute(  # type: ignore[attr-defined]
                """
                INSERT INTO player_game_stats (
                    game_id, player_id, game_date_et, starter, "min",
                    pts, reb, ast, fg3m, stl, blk, available_at, team_id
                ) VALUES (
                    %s, %s, %s, true, 30,
                    %s, 5, 4, 1, 1, 0, %s,
                    (SELECT team_id FROM players WHERE player_id = %s)
                )
                """,
                (game_id, player_id, row["game_date_et"], pts, tip, player_id),
            )
            if has_lines:
                for market in MARKETS:
                    for point in points:
                        conn.execute(  # type: ignore[attr-defined]
                            """
                            INSERT INTO odds_median (
                                game_id, player_id, market, snapshot_point, tip_utc, line,
                                book_count, bdl_overlap_book_count, vendors, available_at
                            ) VALUES (%s, %s, %s, %s, %s, %s, 2, 2, %s, %s)
                            """,
                            (
                                game_id,
                                player_id,
                                market,
                                point,
                                tip,
                                Decimal("19.5"),
                                ["book_a", "book_b"],
                                tip - timedelta(hours=HOURS[point]),
                            ),
                        )
            game_id += 1
