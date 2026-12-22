"""Pre-publish checks fail closed and surface quarantine counts."""

from __future__ import annotations

import pytest
from ingest.checks import DataQualityError, publish_schedule, run_checks
from synthetic import NOW, TIP, MemoryPublisher


def _empty():
    return {"generated_at": NOW.isoformat(), "games": []}


def _teams(conn) -> None:
    conn.execute(
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (501, 'NSQ', 'North Squad'), (502, 'SSQ', 'South Squad')
        """
    )
    conn.execute(
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES (9001, 'Alex', 'Zero', 'Alex Zero', 501)
        """
    )


def _game(conn, game_id: int, season_type: str = "regular"):
    conn.execute(
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (%s, '2025-26', %s, %s, 'Final', 501, 502, %s)
        """,
        (game_id, season_type, NOW, NOW),
    )
    return conn.execute(
        "SELECT game_date_et FROM games WHERE game_id = %s",
        (game_id,),
    ).fetchone()["game_date_et"]


def test_clean_database_passes(conn):
    report = run_checks(conn, _empty())
    assert report.ok is True
    assert report.duplicate_player_dates == 0
    assert report.non_finite_stats == 0
    assert report.quarantine_count == 0
    assert report.violations == ()


def test_preseason_row_fails_and_blocks_publish(conn):
    _teams(conn)
    _game(conn, 7001, "preseason")
    report = run_checks(conn, _empty())
    assert report.ok is False
    publisher = MemoryPublisher()
    with pytest.raises(DataQualityError):
        publish_schedule(publisher, _empty(), report)
    assert publisher.payloads == []


def test_championship_stage_and_date_mismatch_fail(conn):
    payload = {
        "generated_at": NOW.isoformat(),
        "games": [
            {
                "game_id": 7002,
                "tip_utc": TIP,
                "game_date_et": "2026-01-16",
                "home_team": {"team_id": 501, "abbreviation": "NSQ", "full_name": "North Squad"},
                "away_team": {"team_id": 502, "abbreviation": "SSQ", "full_name": "South Squad"},
                "status": "Final",
                "postseason": False,
                "stage": "Championship",
            }
        ],
    }
    report = run_checks(conn, payload)
    assert report.ok is False
    text = " ".join(report.violations)
    assert "Championship" in text
    assert "game_date_et" in text
    publisher = MemoryPublisher()
    with pytest.raises(DataQualityError):
        publish_schedule(publisher, payload, report)
    assert publisher.payloads == []


def test_missing_tip_in_the_payload_fails(conn):
    payload = {
        "generated_at": NOW.isoformat(),
        "games": [
            {
                "game_id": 7001,
                "tip_utc": None,
                "game_date_et": "2026-01-15",
                "stage": "regular",
                "postseason": False,
            }
        ],
    }
    report = run_checks(conn, payload)
    assert report.ok is False
    assert any("tip_utc" in item for item in report.violations)


def test_duplicate_active_rows_fail(conn):
    _teams(conn)
    game_date = _game(conn, 7001)
    _game(conn, 7002)
    conn.execute(
        "ALTER TABLE player_game_stats DROP CONSTRAINT player_game_stats_one_game_per_player_date"
    )
    for game_id in (7001, 7002):
        conn.execute(
            """
            INSERT INTO player_game_stats (
                game_id, player_id, game_date_et, starter, "min", available_at
            ) VALUES (%s, 9001, %s, NULL, 0, %s)
            """,
            (game_id, game_date, NOW),
        )
    report = run_checks(conn, _empty())
    assert report.duplicate_player_dates == 1
    assert report.ok is False


def test_non_finite_stats_fail(conn):
    _teams(conn)
    game_date = _game(conn, 7001)
    conn.execute(
        "ALTER TABLE player_game_stats DROP CONSTRAINT player_game_stats_counting_stats_finite"
    )
    conn.execute(
        """
        INSERT INTO player_game_stats (
            game_id, player_id, game_date_et, starter, "min", pts, available_at
        ) VALUES (%s, 9001, %s, NULL, 0, 'NaN'::numeric, %s)
        """,
        (7001, game_date, NOW),
    )
    report = run_checks(conn, _empty())
    assert report.non_finite_stats >= 1
    assert report.ok is False


def test_quarantine_count_is_surfaced_and_publish_still_runs(conn):
    _teams(conn)
    game_date = _game(conn, 7001)
    conn.execute(
        """
        INSERT INTO player_game_stats (
            game_id, player_id, game_date_et, starter, "min", available_at
        ) VALUES (7001, 9001, %s, NULL, 0, %s)
        """,
        (game_date, NOW),
    )
    conn.execute(
        """
        INSERT INTO stats_quarantine (
            player_id, game_date_et, game_id, conflict_reason, source
        ) VALUES (9001, %s, 7002, 'player_date_game_id_collision', 'bdl')
        """,
        (game_date,),
    )
    report = run_checks(conn, _empty())
    assert report.duplicate_player_dates == 0
    assert report.quarantine_count == 1
    assert report.ok is True
    publisher = MemoryPublisher()
    publish_schedule(publisher, _empty(), report)
    assert publisher.payloads == [_empty()]
