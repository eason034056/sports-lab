"""Forward-test refresh command: missing data, bad args, and a synthetic run."""

from __future__ import annotations

import json
from pathlib import Path

from backtest.cli import main
from forward_seed import REPORT_AS_OF, seed_market_gate, seed_scored_pts_game


def test_forward_cli_missing_database_exits_zero(capsys, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("PGDATABASE", raising=False)
    code = main(["forward", "--output-dir", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 0
    assert "forward test was not run" in captured.out
    assert not (tmp_path / "forward-test.json").exists()


def test_forward_cli_bad_arguments_exit_nonzero() -> None:
    try:
        code = main(["forward", "--not-a-real-flag"])
    except SystemExit as exc:
        code = int(exc.code or 0)
    assert code != 0


def test_forward_cli_database_error_exits_nonzero(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("PGHOST", "127.0.0.1")
    monkeypatch.setenv("PGPORT", "1")
    monkeypatch.setenv("PGDATABASE", "missing")
    monkeypatch.setenv("PGUSER", "sports")
    monkeypatch.delenv("PGPASSWORD", raising=False)
    code = main(["forward", "--output-dir", str(tmp_path)])
    assert code != 0


def test_forward_cli_writes_report_from_database(
    conn: object, tmp_path: Path, monkeypatch, migrated_database: str
) -> None:
    seed_scored_pts_game(conn)
    seed_market_gate(conn, passed_pts_12h=True)
    conn.commit()
    monkeypatch.setenv("DATABASE_URL", migrated_database)
    try:
        code = main(
            [
                "forward",
                "--output-dir",
                str(tmp_path),
                "--as-of",
                REPORT_AS_OF.isoformat(),
            ]
        )
        assert code == 0
        report = json.loads((tmp_path / "forward-test.json").read_text(encoding="utf-8"))
        assert len(report["cells"]) == 40
        pts = next(
            cell
            for cell in report["cells"]
            if cell["market"] == "pts" and cell["snapshot_point"] == "12h"
        )
        assert pts["passed"] is True
        assert pts["n"] == 1
        assert pts["hit_rate"] == 1.0
    finally:
        conn.execute("DELETE FROM prediction_snapshots")
        conn.execute("DELETE FROM odds_median")
        conn.execute("DELETE FROM player_game_stats")
        conn.execute("DELETE FROM market_gate")
        conn.execute("DELETE FROM games")
        conn.execute("DELETE FROM model_versions")
        conn.execute("DELETE FROM players")
        conn.execute("DELETE FROM teams")
        conn.commit()
