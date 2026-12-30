"""Seasons with lines and prices, and a reader for the lines a job prints."""

from __future__ import annotations

from datetime import date
from typing import Any

from db.constants import SNAPSHOT_POINTS
from history_seed import HOURS, seed_history_slate

SEASONS = (
    ("2022-23", date(2022, 11, 1), False),
    ("2023-24", date(2023, 11, 1), True),
    ("2024-25", date(2024, 11, 1), True),
    ("2025-26", date(2025, 11, 1), True),
)
GAMES = 6


def seed_priced_slate(conn: Any) -> None:
    """Three seasons of lines, each stamped ten minutes after the decision time."""
    seed_history_slate(conn, seasons=SEASONS, games_per_season=GAMES, with_all_snapshots=True)
    conn.execute("DELETE FROM odds_median")
    for point in SNAPSHOT_POINTS:
        stamp = f"tip_utc - interval '{HOURS[point]} hours' + interval '10 minutes'"
        for vendor, over, under in (("DraftKings", -110, -110), ("FanDuel", 105, -130)):
            conn.execute(
                f"""
                INSERT INTO odds_raw (
                    game_id, player_id, market, vendor, line, observed_at,
                    over_odds, under_odds, snapshot_point, market_type, available_at
                )
                SELECT game_id, 101, 'pts', %s, 19.5, {stamp}, %s, %s, %s, 'over_under', {stamp}
                FROM games WHERE season >= '2023-24'
                """,
                (vendor, over, under, point),
            )
        conn.execute(
            f"""
            INSERT INTO odds_median (
                game_id, player_id, market, snapshot_point, tip_utc,
                line, book_count, bdl_overlap_book_count, vendors, available_at
            )
            SELECT game_id, 101, 'pts', %s, tip_utc, 19.5, 2, 2,
                   ARRAY['DraftKings', 'FanDuel'], {stamp}
            FROM games WHERE season >= '2023-24'
            """,
            (point,),
        )


def fields(line: str) -> dict[str, str]:
    return dict(item.split("=", 1) for item in line.split()[1:])


def printed(out: str, kind: str, **wanted: str) -> list[dict[str, str]]:
    found = [fields(line) for line in out.splitlines() if line.startswith(f"{kind} ")]
    return [item for item in found if wanted.items() <= item.items()]
