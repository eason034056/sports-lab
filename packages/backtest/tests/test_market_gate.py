"""Writing market_gate rows leaves stored prediction snapshots unchanged."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from backtest.report import build_combo_results, write_gate_outputs, write_market_gate
from helpers import many_hits


def _seed_snapshot(conn: object) -> None:
    tip = datetime(2025, 11, 12, 0, 0, tzinfo=UTC)
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (1, 'BOS', 'Boston Celtics'), (2, 'NYK', 'New York Knicks')
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES (101, 'Jayson', 'Tatum', 'Jayson Tatum', 1)
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (11, '2025-26', 'regular', %s, 'Final', 1, 2, %s)
        """,
        (tip, tip),
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO model_versions (
            version, market, family, trained_through, code_sha, feature_hash,
            metrics, s3_uri, status
        ) VALUES (
            'gate-model', 'pts', 'lightgbm', DATE '2025-01-01', 'abc', 'def',
            '{"mae": 1.0}'::jsonb, 's3://models/example', 'candidate'
        )
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO prediction_snapshots (
            game_id, player_id, market, snapshot_point, tip_utc, as_of,
            model_version, prediction, line, edge, status
        ) VALUES (
            11, 101, 'pts', '12h', %s, %s,
            'gate-model', 28.0, 27.5, 0.5, 'active'
        )
        """,
        (tip, tip.replace(hour=12)),
    )


def test_market_gate_write_leaves_snapshot_prediction_unchanged(
    conn: object, tmp_path: Path
) -> None:
    _seed_snapshot(conn)
    results = build_combo_results(many_hits(3))
    decided = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)
    written = write_gate_outputs(
        tmp_path,
        results,
        as_of=decided,
        decided_at=decided,
        conn=conn,
    )
    write_market_gate(conn, results, decided_at=decided, evidence_uri=written["evidence_uri"])
    stored = conn.execute(  # type: ignore[attr-defined]
        "SELECT count(*) AS n FROM market_gate"
    ).fetchone()
    assert stored["n"] == 40
    pts = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT n, passed, hit_rate, mae, naive_mae, evidence_uri
        FROM market_gate
        WHERE market = 'pts' AND snapshot_point = '12h'
        """
    ).fetchone()
    assert pts["n"] == 3
    assert pts["passed"] is False
    snapshot = conn.execute(  # type: ignore[attr-defined]
        "SELECT prediction, status FROM prediction_snapshots WHERE game_id = 11"
    ).fetchone()
    assert snapshot["prediction"] == 28.0
    assert snapshot["status"] == "active"
