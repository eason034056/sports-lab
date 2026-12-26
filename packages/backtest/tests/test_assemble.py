"""Assemble scored rows from predictions, snapshot lines, and the last-10 naive."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from backtest.assemble import assemble_scored_rows, run_gate_pipeline
from backtest.clv import closing_line

REPO = Path(__file__).resolve().parents[3]


def _prediction(**overrides: object) -> dict:
    row = {
        "game_id": 11,
        "player_id": 101,
        "market": "pts",
        "snapshot_point": "12h",
        "season": "2025-26",
        "tip_utc": "2025-11-13T00:00:00+00:00",
        "as_of": "2025-11-12T12:00:00+00:00",
        "game_date_et": "2025-11-12",
        "actual": 29.0,
        "prediction": 28.0,
        "naive": 26.0,
    }
    row.update(overrides)
    return row


def test_assembler_uses_snapshot_line_and_closing_line() -> None:
    lines = {
        (11, 101, "pts", "12h"): 27.5,
        (11, 101, "pts", "1h"): 28.5,
    }
    rows = assemble_scored_rows([_prediction()], lines)
    assert len(rows) == 1
    assert rows[0].line == 27.5
    assert rows[0].close_line == closing_line({"12h": 27.5, "1h": 28.5})
    assert rows[0].naive == 26.0
    assert rows[0].prediction == 28.0


def test_pipeline_writes_report_without_touching_the_site(tmp_path: Path) -> None:
    lines = {(11, 101, "pts", "12h"): 27.5, (11, 101, "pts", "1h"): 28.0}
    written = run_gate_pipeline(
        [_prediction()],
        lines,
        output_dir=tmp_path,
        as_of=datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
        decided_at=datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
    )
    report = json.loads(Path(written["report_path"]).read_text(encoding="utf-8"))
    assert len(report["cells"]) == 40
    evidence = json.loads(Path(written["evidence_path"]).read_text(encoding="utf-8"))
    assert evidence["combos"]
    public = REPO / "apps" / "web" / "public" / "data" / "v1" / "public" / "gate.json"
    assert not public.exists()
    board = (REPO / "apps" / "web" / "src" / "lib" / "board-rules.ts").read_text(encoding="utf-8")
    assert "OPEN_MARKET_IDS" in board
    assert "gate" not in board.lower()


def test_pipeline_writes_market_gate_and_leaves_predictions(conn: object, tmp_path: Path) -> None:
    tip = datetime(2025, 11, 13, 0, 0, tzinfo=UTC)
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
    lines = {(11, 101, "pts", "12h"): 27.5}
    run_gate_pipeline(
        [_prediction()],
        lines,
        output_dir=tmp_path,
        as_of=datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
        decided_at=datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
        conn=conn,
    )
    stored = conn.execute("SELECT count(*) AS n FROM market_gate").fetchone()  # type: ignore[attr-defined]
    assert stored["n"] == 40
    snapshot = conn.execute(  # type: ignore[attr-defined]
        "SELECT prediction, status FROM prediction_snapshots WHERE game_id = 11"
    ).fetchone()
    assert snapshot["prediction"] == 28.0
    assert snapshot["status"] == "active"
