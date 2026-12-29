"""Synthetic rows of a live season. No real season data."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

TIP = datetime(2026, 11, 12, 0, 0, tzinfo=UTC)
PLAYER_ID = 101
GAME_ID = 11
FIRST_DAY = date(2026, 12, 26)
HOURS = {"12h": 12, "6h": 6, "3h": 3, "1h": 1}


def seed_identity(conn: Any) -> None:
    conn.execute(
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (1, 'BOS', 'Boston Celtics'), (2, 'NYK', 'New York Knicks')
        """
    )
    conn.execute(
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES (101, 'Jayson', 'Tatum', 'Jayson Tatum', 1)
        """
    )


def seed_game(conn: Any, game_id: int, tip: datetime, *, season: str = "2026-27") -> None:
    conn.execute(
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (%s, %s, 'regular', %s, 'Final', 1, 2, %s)
        """,
        (game_id, season, tip, tip),
    )


@dataclass(frozen=True)
class Game:
    """One evening game on ``day``."""

    game_id: int
    day: date

    @property
    def tip(self) -> datetime:
        return datetime(self.day.year, self.day.month, self.day.day, tzinfo=UTC) + timedelta(days=1)


def play(
    conn: Any,
    day: date = FIRST_DAY,
    *,
    season: str = "2026-27",
    minutes: float | None = 32.0,
    pts: float = 30.0,
    reb: float = 8.0,
    ast: float = 4.0,
) -> Game:
    """Store one game. ``minutes=None`` stores no box score."""
    game = Game(day.toordinal(), day)
    seed_game(conn, game.game_id, game.tip, season=season)
    if minutes is not None:
        conn.execute(
            """
            INSERT INTO player_game_stats (
                game_id, player_id, game_date_et, starter, "min",
                pts, reb, ast, fg3m, stl, blk, available_at
            ) VALUES (%s, %s, %s, true, %s, %s, %s, %s, 2, 1, 1, %s)
            """,
            (game.game_id, PLAYER_ID, day, minutes, pts, reb, ast, game.tip + timedelta(hours=7)),
        )
    return game


def predict(
    conn: Any,
    game: Game,
    prediction: float = 28.0,
    line: float | None = 27.5,
    *,
    model: str = "new",
    market: str = "pts",
    point: str = "12h",
    odds: tuple[int, int] | None = (-110, -110),
    status: str = "active",
    tip: datetime | None = None,
) -> None:
    """Store one prediction, with its median line and one book's prices when there is a line."""
    tip = tip or game.tip
    clock = tip - timedelta(hours=HOURS[point])
    version = f"{model}:{market}:holdout"
    conn.execute(
        """
        INSERT INTO model_versions (
            version, market, family, trained_through, code_sha, feature_hash,
            metrics, s3_uri, status
        ) VALUES (
            %s, %s, 'lightgbm', '2026-01-01', 'abc', 'def', '{}', 's3://models/x', 'candidate'
        ) ON CONFLICT DO NOTHING
        """,
        (version, market),
    )
    conn.execute(
        """
        INSERT INTO prediction_snapshots (
            game_id, player_id, market, snapshot_point, tip_utc, as_of,
            model_version, prediction, line, edge, status
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            game.game_id,
            PLAYER_ID,
            market,
            point,
            tip,
            clock,
            version,
            prediction,
            line,
            None if line is None else prediction - line,
            status,
        ),
    )
    if line is None:
        return
    conn.execute(
        """
        INSERT INTO odds_median (
            game_id, player_id, market, snapshot_point, tip_utc,
            line, book_count, bdl_overlap_book_count, vendors, available_at
        ) VALUES (%s, %s, %s, %s, %s, %s, 1, 1, ARRAY['draftkings'], %s)
        """,
        (game.game_id, PLAYER_ID, market, point, tip, line, clock),
    )
    if odds is None:
        return
    conn.execute(
        """
        INSERT INTO prop_line_observations (
            game_id, player_id, market, vendor, line, tip_utc, snapshot_point,
            observed_at, over_odds, under_odds, market_type, available_at
        ) VALUES (%s, %s, %s, 'draftkings', %s, %s, %s, %s, %s, %s, 'over_under', %s)
        """,
        (game.game_id, PLAYER_ID, market, line, tip, point, clock, *odds, clock),
    )
