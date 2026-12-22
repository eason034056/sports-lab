"""Fargate-side copy of claim status into snapshot_runs."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from urllib.parse import quote_plus, urlsplit, urlunsplit

import pytest
from db.migrate import upgrade
from dispatcher.rds_sync import ClaimSync, sync_claims

TIP = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)
POSTPONED = datetime(2026, 1, 16, 0, 0, tzinfo=UTC)


def test_sync_copies_each_claim_status(conn: object) -> None:
    """claimed, running, completed, failed, and missed land on snapshot_runs once."""
    _insert_game(conn, 7001, TIP)
    claimed_at = TIP - timedelta(hours=12)
    for point, status in (
        ("12h", "claimed"),
        ("6h", "running"),
        ("3h", "completed"),
        ("1h", "failed"),
    ):
        sync_claims(
            conn,
            [
                ClaimSync(
                    game_id=7001,
                    snapshot_point=point,
                    tip_utc=TIP,
                    status=status,
                    claimed_at=claimed_at,
                    claim_key=f"claims/7001/{TIP.isoformat()}/{point}",
                )
            ],
        )
    sync_claims(
        conn,
        [
            ClaimSync(
                game_id=7001,
                snapshot_point="12h",
                tip_utc=TIP,
                status="missed",
                claimed_at=claimed_at,
                claim_key=f"claims/7001/{TIP.isoformat()}/12h",
            )
        ],
    )
    rows = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT snapshot_point, status, target_at, started_at, published_at, json_key
        FROM snapshot_runs
        WHERE game_id = 7001 AND tip_utc = %s
        ORDER BY snapshot_point
        """,
        (TIP,),
    ).fetchall()
    by_point = {row["snapshot_point"]: row for row in rows}
    assert set(by_point) == {"12h", "6h", "3h", "1h"}
    assert by_point["12h"]["status"] == "missed"
    assert by_point["12h"]["started_at"] is None
    assert by_point["12h"]["published_at"] is None
    assert by_point["12h"]["target_at"] == TIP - timedelta(hours=12)
    assert by_point["6h"]["status"] == "running"
    assert by_point["6h"]["started_at"] == claimed_at
    assert by_point["3h"]["status"] == "completed"
    assert by_point["3h"]["published_at"] == claimed_at
    assert by_point["1h"]["status"] == "failed"
    assert by_point["1h"]["json_key"] == f"claims/7001/{TIP.isoformat()}/1h"
    count = conn.execute("SELECT count(*) AS n FROM snapshot_runs WHERE game_id = 7001").fetchone()  # type: ignore[attr-defined]
    assert count["n"] == 4


def test_syncing_the_same_claim_twice_is_idempotent(conn: object) -> None:
    """A second copy of the same claim does not insert another row."""
    _insert_game(conn, 7001, TIP)
    claim = ClaimSync(
        game_id=7001,
        snapshot_point="1h",
        tip_utc=TIP,
        status="claimed",
        claimed_at=TIP - timedelta(hours=1),
        claim_key=f"claims/7001/{TIP.isoformat()}/1h",
    )
    sync_claims(conn, [claim])
    sync_claims(conn, [claim])
    rows = conn.execute(  # type: ignore[attr-defined]
        "SELECT status FROM snapshot_runs WHERE game_id = 7001"
    ).fetchall()
    assert [row["status"] for row in rows] == ["claimed"]


def test_tip_change_supersedes_old_runs_and_predictions(conn: object) -> None:
    """A new tip marks the previous tip's runs and predictions superseded."""
    _insert_game(conn, 7001, POSTPONED)
    _insert_game(conn, 7002, TIP)
    _insert_player(conn)
    _insert_model(conn)
    for point in ("12h", "6h"):
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO snapshot_runs (
                game_id, snapshot_point, tip_utc, target_at, status
            ) VALUES (7001, %s, %s, %s, 'done')
            """,
            (point, TIP, TIP),
        )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO snapshot_runs (
            game_id, snapshot_point, tip_utc, target_at, status
        ) VALUES (7002, '12h', %s, %s, 'done')
        """,
        (TIP, TIP),
    )
    _insert_prediction(conn, 7001, TIP, "active")
    _insert_prediction(conn, 7001, POSTPONED, "active")
    _insert_prediction(conn, 7002, TIP, "active")
    sync_claims(
        conn,
        [
            ClaimSync(
                game_id=7001,
                snapshot_point="12h",
                tip_utc=POSTPONED,
                status="claimed",
                claimed_at=POSTPONED - timedelta(hours=12),
                claim_key=f"claims/7001/{POSTPONED.isoformat()}/12h",
            )
        ],
    )
    old_runs = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT snapshot_point, status FROM snapshot_runs
        WHERE game_id = 7001 AND tip_utc = %s
        ORDER BY snapshot_point
        """,
        (TIP,),
    ).fetchall()
    assert [row["status"] for row in old_runs] == ["superseded", "superseded"]
    new_run = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT status FROM snapshot_runs
        WHERE game_id = 7001 AND tip_utc = %s
        """,
        (POSTPONED,),
    ).fetchone()
    assert new_run["status"] == "claimed"
    predictions = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT game_id, tip_utc, status FROM prediction_snapshots
        ORDER BY game_id, tip_utc
        """
    ).fetchall()
    by_key = {(row["game_id"], row["tip_utc"]): row["status"] for row in predictions}
    assert by_key[(7001, TIP)] == "superseded"
    assert by_key[(7001, POSTPONED)] == "active"
    assert by_key[(7002, TIP)] == "active"
    other = conn.execute(  # type: ignore[attr-defined]
        "SELECT status FROM snapshot_runs WHERE game_id = 7002"
    ).fetchone()
    assert other["status"] == "done"


def test_unsorted_batch_keeps_the_tip_with_the_latest_claimed_at(conn: object) -> None:
    """A newer tip listed before an older tip still wins, and the older tip is superseded."""
    _insert_game(conn, 7001, POSTPONED)
    _insert_player(conn)
    _insert_model(conn)
    older_at = TIP - timedelta(hours=12)
    newer_at = POSTPONED - timedelta(hours=1)
    for tip, status in ((TIP, "done"), (POSTPONED, "done")):
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO snapshot_runs (
                game_id, snapshot_point, tip_utc, target_at, status
            ) VALUES (7001, '12h', %s, %s, %s)
            """,
            (tip, tip, status),
        )
    _insert_prediction(conn, 7001, TIP, "active")
    _insert_prediction(conn, 7001, POSTPONED, "active")
    sync_claims(
        conn,
        [
            _claim(POSTPONED, newer_at),
            _claim(TIP, older_at),
        ],
    )
    rows = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT tip_utc, status FROM snapshot_runs
        WHERE game_id = 7001
        ORDER BY tip_utc
        """
    ).fetchall()
    by_tip = {row["tip_utc"]: row["status"] for row in rows}
    assert by_tip[TIP] == "superseded"
    assert by_tip[POSTPONED] == "claimed"
    predictions = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT tip_utc, status FROM prediction_snapshots
        WHERE game_id = 7001
        ORDER BY tip_utc
        """
    ).fetchall()
    by_prediction = {row["tip_utc"]: row["status"] for row in predictions}
    assert by_prediction[TIP] == "superseded"
    assert by_prediction[POSTPONED] == "active"


def test_equal_claimed_at_keeps_the_later_tip(conn: object) -> None:
    """When claimed_at matches, the later tip_utc wins even if it is listed first."""
    _insert_game(conn, 7001, POSTPONED)
    same_at = TIP - timedelta(hours=1)
    for tip in (TIP, POSTPONED):
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO snapshot_runs (
                game_id, snapshot_point, tip_utc, target_at, status
            ) VALUES (7001, '12h', %s, %s, 'done')
            """,
            (tip, tip),
        )
    sync_claims(conn, [_claim(POSTPONED, same_at), _claim(TIP, same_at)])
    rows = conn.execute(  # type: ignore[attr-defined]
        "SELECT tip_utc, status FROM snapshot_runs WHERE game_id = 7001 ORDER BY tip_utc"
    ).fetchall()
    by_tip = {row["tip_utc"]: row["status"] for row in rows}
    assert by_tip[TIP] == "superseded"
    assert by_tip[POSTPONED] == "claimed"


def _claim(tip: datetime, claimed_at: datetime) -> ClaimSync:
    return ClaimSync(
        game_id=7001,
        snapshot_point="12h",
        tip_utc=tip,
        status="claimed",
        claimed_at=claimed_at,
        claim_key=f"claims/7001/{tip.isoformat()}/12h",
    )


def _insert_game(conn: object, game_id: int, tip: datetime) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (501, 'NSQ', 'North Squad'), (502, 'SSQ', 'South Squad')
        ON CONFLICT (team_id) DO NOTHING
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (%s, '2025-26', 'regular', %s, 'Scheduled', 501, 502, %s)
        """,
        (game_id, tip, tip),
    )


def _insert_player(conn: object) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, position, team_id)
        VALUES (9001, 'Alex', 'Zero', 'Alex Zero', 'F', 501)
        """
    )


def _insert_model(conn: object) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO model_versions (
            version, market, family, trained_through, code_sha, feature_hash,
            metrics, s3_uri, status
        ) VALUES (
            'pts-synthetic', 'pts', 'baseline', DATE '2026-01-01', 'abc', 'def',
            '{"mae": 1.0}'::jsonb, 's3://models/synthetic', 'candidate'
        )
        """
    )


def _insert_prediction(conn: object, game_id: int, tip: datetime, status: str) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO prediction_snapshots (
            game_id, player_id, market, snapshot_point, tip_utc, as_of,
            model_version, prediction, line, edge, gate_open, status
        ) VALUES (
            %s, 9001, 'pts', '12h', %s, %s,
            'pts-synthetic', 20.0, 19.5, 0.5, TRUE, %s
        )
        """,
        (game_id, tip, tip, status),
    )


def _database_url() -> str:
    explicit = os.environ.get("DATABASE_URL")
    if explicit:
        return explicit
    user = os.environ["PGUSER"]
    password = os.environ["PGPASSWORD"]
    host = os.environ.get("PGHOST", "127.0.0.1")
    port = os.environ.get("PGPORT", "5432")
    name = os.environ.get("PGDATABASE", "sports_lab")
    scheme = "postgresql://"
    auth = quote_plus(user) + ":" + quote_plus(password) + "@"
    return scheme + auth + host + ":" + port + "/" + quote_plus(name)


def _url_for_database(url: str, dbname: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{dbname}", "", ""))


@pytest.fixture
def conn() -> Iterator[object]:
    """Apply migrations to a throwaway database and roll the test back."""
    import psycopg
    from psycopg.rows import dict_row

    admin = _url_for_database(_database_url(), "postgres")
    name = f"spo181_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(f'CREATE DATABASE "{name}"')
    url = _url_for_database(admin, name)
    upgrade(url)
    with psycopg.connect(url, row_factory=dict_row) as connection:
        connection.execute("SELECT 1")
        yield connection
        connection.rollback()
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
