"""Labeled rows must not retain every roster feature row across cutoffs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from features import builder
from models.dataset import build_labeled_rows

TIP0 = datetime(2024, 1, 10, 0, 0, tzinfo=UTC)
VISIBLE = datetime(2024, 1, 1, 0, 0, tzinfo=UTC)


def _seed(conn: object, games: int = 8) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (1, 'HOM', 'Home'), (2, 'AWY', 'Away')
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES
            (10, 'H1', 'P', 'H1 P', 1),
            (11, 'H2', 'P', 'H2 P', 1),
            (12, 'H3', 'P', 'H3 P', 1),
            (20, 'A1', 'P', 'A1 P', 2),
            (21, 'A2', 'P', 'A2 P', 2),
            (22, 'A3', 'P', 'A3 P', 2)
        """
    )
    for index in range(games):
        game_id = index + 1
        tip = TIP0 + timedelta(days=index)
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO games (
                game_id, season, season_type, tip_utc, status,
                home_team_id, away_team_id, available_at
            ) VALUES (%s, '2023-24', 'regular', %s, 'Final', 1, 2, %s)
            """,
            (game_id, tip, VISIBLE),
        )
        game_date = conn.execute(  # type: ignore[attr-defined]
            "SELECT game_date_et FROM games WHERE game_id = %s",
            (game_id,),
        ).fetchone()["game_date_et"]
        for player_id in (10, 11, 12, 20, 21, 22):
            conn.execute(  # type: ignore[attr-defined]
                """
                INSERT INTO player_game_stats (
                    game_id, player_id, game_date_et, starter, "min",
                    pts, reb, ast, fg3m, stl, blk, available_at, team_id
                ) VALUES (%s, %s, %s, true, 30, 10, 4, 3, 1, 1, 0, %s,
                    (SELECT team_id FROM players WHERE player_id = %s))
                """,
                (game_id, player_id, game_date, tip, player_id),
            )


def test_labeled_rows_do_not_retain_every_roster_row(conn: object, monkeypatch) -> None:
    _seed(conn)
    live = {"now": 0, "peak": 0}
    real = builder.RosterFeatureRow

    class Tracked(real):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            live["now"] += 1
            if live["now"] > live["peak"]:
                live["peak"] = live["now"]

        def __del__(self) -> None:
            live["now"] -= 1

    monkeypatch.setattr(builder, "RosterFeatureRow", Tracked)
    rows = build_labeled_rows(conn, markets=("pts",))
    assert rows
    one_cutoff = 6
    assert live["peak"] <= one_cutoff * 2
    assert live["peak"] < len(rows)
