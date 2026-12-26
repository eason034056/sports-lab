"""SPO-213: ingest and the team-id backfill store the club from that box score."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from ingest.box_scores import ingest_box_scores
from ingest.cli import build_parser, main
from ingest.historical_backfill import DryRunSource, run_backfill
from ingest.schedule import ingest_schedule
from synthetic import GAME_DATE, NOW, FakeBdl, box, game, stat_line

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "synthetic"


def _load(conn, payloads, boxes):
    fake = FakeBdl(games={"regular": payloads}, boxes=boxes)
    ingest_schedule(conn, fake, [GAME_DATE], available_at=NOW)
    return fake


def test_box_score_ingest_stores_the_side_team_on_player_game_stats(conn) -> None:
    """The home player's row keeps team 501, the club on that box score."""
    fake = _load(conn, [game()], {(GAME_DATE, "regular"): [box()]})
    diff = ingest_box_scores(conn, fake, [GAME_DATE], available_at=NOW)
    assert diff.inserted == 1
    row = conn.execute("SELECT team_id FROM player_game_stats WHERE player_id = 9001").fetchone()
    assert row["team_id"] == 501


def test_box_score_prefers_side_team_when_player_team_id_is_the_current_club(conn) -> None:
    """A traded player's box line keeps the side he suited up for that night."""
    line = stat_line(team_id=502)
    fake = _load(conn, [game()], {(GAME_DATE, "regular"): [box(players_home=[line])]})
    ingest_box_scores(conn, fake, [GAME_DATE], available_at=NOW)
    stored = conn.execute("SELECT team_id FROM player_game_stats WHERE player_id = 9001").fetchone()
    current = conn.execute("SELECT team_id FROM players WHERE player_id = 9001").fetchone()
    assert stored["team_id"] == 501
    assert current["team_id"] == 502


def test_box_score_reingest_fills_a_null_team_id_when_the_hash_matches(conn) -> None:
    """An unchanged stat line still writes team_id when the stored club is empty."""
    fake = _load(conn, [game()], {(GAME_DATE, "regular"): [box()]})
    ingest_box_scores(conn, fake, [GAME_DATE], available_at=NOW)
    conn.execute("UPDATE player_game_stats SET team_id = NULL WHERE player_id = 9001")
    second = ingest_box_scores(conn, fake, [GAME_DATE], available_at=NOW)
    assert second.unchanged == 0
    assert second.updated == 1
    row = conn.execute("SELECT team_id FROM player_game_stats WHERE player_id = 9001").fetchone()
    assert row["team_id"] == 501


def test_historical_backfill_stores_team_id_from_the_stat_fixture(conn, tmp_path) -> None:
    """Historical stats already carry player.team_id. The write keeps that club."""
    report = tmp_path / "report.json"
    checkpoint = tmp_path / "checkpoint.json"
    run_backfill(
        conn,
        DryRunSource(),
        seasons=[2020],
        report_path=report,
        checkpoint_path=checkpoint,
        now=NOW,
        commit=False,
    )
    row = conn.execute(
        """
        SELECT team_id
        FROM player_game_stats
        WHERE game_id = 81001 AND player_id = 91001
        """
    ).fetchone()
    assert row["team_id"] == 501
    fixture = json.loads((FIXTURES / "stat_line.json").read_text(encoding="utf-8"))
    assert fixture["player"]["team_id"] == 501


def test_historical_backfill_keeps_current_club_on_players_and_game_club_on_stats(
    conn, tmp_path
) -> None:
    """``team.id`` is the club for that game. ``player.team_id`` stays the roster club."""
    source = DryRunSource()
    for row in source._stats["regular"]:
        if row["player"]["id"] == 91001:
            row["player"]["team_id"] = 502
            row["team"] = {"id": 501}
    report = tmp_path / "report.json"
    checkpoint = tmp_path / "checkpoint.json"
    run_backfill(
        conn,
        source,
        seasons=[2020],
        report_path=report,
        checkpoint_path=checkpoint,
        now=NOW,
        commit=False,
    )
    stored = conn.execute(
        """
        SELECT team_id
        FROM player_game_stats
        WHERE game_id = 81001 AND player_id = 91001
        """
    ).fetchone()
    current = conn.execute("SELECT team_id FROM players WHERE player_id = 91001").fetchone()
    assert stored["team_id"] == 501
    assert current["team_id"] == 502


class _StatSource:
    """Season stats loaded from the packaged synthetic shape."""

    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.calls: list[tuple[int, str]] = []

    def season_stats(self, season: int, season_type: str) -> list[dict]:
        self.calls.append((season, season_type))
        if season == 2025 and season_type == "regular":
            return list(self.rows)
        return []


def _seed_null_team_row(conn) -> None:
    conn.execute(
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (501, 'NSQ', 'North Squad'), (502, 'SSQ', 'South Squad')
        """
    )
    conn.execute(
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, position, team_id)
        VALUES (9001, 'Alex', 'Zero', 'Alex Zero', 'F', 502)
        """
    )
    conn.execute(
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (
            7001, '2025-26', 'regular', %s, 'Final', 501, 502, %s
        )
        """,
        (NOW, NOW),
    )
    game_date = conn.execute("SELECT game_date_et FROM games WHERE game_id = 7001").fetchone()[
        "game_date_et"
    ]
    conn.execute(
        """
        INSERT INTO player_game_stats (
            game_id, player_id, game_date_et, starter, "min",
            pts, reb, ast, fg3m, stl, blk, available_at
        ) VALUES (
            7001, 9001, %s, TRUE, 30, 10, 4, 3, 1, 0, 0, %s
        )
        """,
        (game_date, NOW),
    )


def _stat_payload(*, team_id: int = 501, player_team_id: int | None = None) -> dict:
    payload = json.loads((FIXTURES / "stat_line.json").read_text(encoding="utf-8"))
    payload["player"]["id"] = 9001
    payload["player"]["team_id"] = team_id if player_team_id is None else player_team_id
    payload["game"] = {"id": 7001}
    payload["team"] = {"id": team_id}
    return payload


def test_stat_team_backfill_fills_null_rows_and_is_idempotent(conn) -> None:
    """Only NULL team_id rows are written. A second run leaves the club in place."""
    from ingest.stat_team_backfill import run_stat_team_backfill

    _seed_null_team_row(conn)
    source = _StatSource([_stat_payload(team_id=501)])
    first = run_stat_team_backfill(conn, source, seasons=[2025], commit=False)
    assert first["updated"] == 1
    assert first["remaining_null"] == 0
    stored = conn.execute(
        "SELECT team_id FROM player_game_stats WHERE game_id = 7001 AND player_id = 9001"
    ).fetchone()
    assert stored["team_id"] == 501

    conn.execute("UPDATE players SET team_id = 502 WHERE player_id = 9001")
    second = run_stat_team_backfill(conn, source, seasons=[2025], commit=False)
    assert second["updated"] == 0
    kept = conn.execute(
        "SELECT team_id FROM player_game_stats WHERE game_id = 7001 AND player_id = 9001"
    ).fetchone()
    assert kept["team_id"] == 501


def test_stat_team_backfill_does_not_copy_the_players_current_club(conn) -> None:
    """The stored club is the box-score team, even after players.team_id moved."""
    from ingest.stat_team_backfill import run_stat_team_backfill

    _seed_null_team_row(conn)
    source = _StatSource([_stat_payload(team_id=501)])
    run_stat_team_backfill(conn, source, seasons=[2025], commit=False)
    stored = conn.execute(
        "SELECT pgs.team_id AS game_team, p.team_id AS current_team "
        "FROM player_game_stats pgs JOIN players p ON p.player_id = pgs.player_id"
    ).fetchone()
    assert stored["game_team"] == 501
    assert stored["current_team"] == 502


def test_stat_team_backfill_prefers_team_id_over_player_team_id(conn) -> None:
    """Live ``/v1/stats`` keeps the game club on ``team.id`` after a trade."""
    from ingest.stat_team_backfill import run_stat_team_backfill

    _seed_null_team_row(conn)
    source = _StatSource([_stat_payload(team_id=501, player_team_id=502)])
    run_stat_team_backfill(conn, source, seasons=[2025], commit=False)
    stored = conn.execute(
        "SELECT team_id FROM player_game_stats WHERE game_id = 7001 AND player_id = 9001"
    ).fetchone()
    assert stored["team_id"] == 501


def test_fill_null_team_refuses_a_club_that_did_not_play_the_game(conn) -> None:
    """A club that is neither home nor away for that game_id stays unwritten."""
    from ingest.stat_team_backfill import _fill_null_team

    _seed_null_team_row(conn)
    conn.execute(
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (503, 'ESQ', 'East Squad')
        """
    )
    updated = _fill_null_team(conn, 7001, 9001, 503)
    stored = conn.execute(
        "SELECT team_id FROM player_game_stats WHERE game_id = 7001 AND player_id = 9001"
    ).fetchone()
    assert updated == 0
    assert stored["team_id"] is None


def test_backfill_stat_teams_command_is_registered() -> None:
    parser = build_parser()
    parsed = parser.parse_args(["backfill-stat-teams"])
    assert parsed.command == "backfill-stat-teams"


def test_backfill_stat_teams_cli_uses_the_injected_source(conn) -> None:
    _seed_null_team_row(conn)
    source = _StatSource([_stat_payload(team_id=501)])
    code = main(
        ["backfill-stat-teams"],
        env={},
        client=source,
        connect=lambda: conn,
        now=NOW,
        commit=False,
    )
    assert code == 0
    stored = conn.execute(
        "SELECT team_id FROM player_game_stats WHERE game_id = 7001 AND player_id = 9001"
    ).fetchone()
    assert stored["team_id"] == 501
    assert date(2026, 1, 15) == GAME_DATE
