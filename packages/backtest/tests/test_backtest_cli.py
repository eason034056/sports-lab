"""CLI exits and the missing-data path."""

from __future__ import annotations

import json
from pathlib import Path

from backtest.cli import main

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "synthetic" / "snapshot.json"


def test_cli_missing_data_exits_zero(capsys, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("PGDATABASE", raising=False)
    code = main(["--output-dir", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 0
    assert "live backtest was not run" in captured.out
    assert not (tmp_path / "gate.json").exists()


def test_cli_bad_arguments_exit_nonzero() -> None:
    try:
        code = main(["--not-a-real-flag"])
    except SystemExit as exc:
        code = int(exc.code or 0)
    assert code != 0


def test_cli_database_error_exits_nonzero(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://sports:sports@127.0.0.1:1/missing")
    code = main(["--output-dir", str(tmp_path)])
    assert code != 0


def test_cli_runs_pipeline_from_predictions_and_raw_odds(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("PGDATABASE", raising=False)
    odds_dir = tmp_path / "odds"
    odds_dir.mkdir()
    (odds_dir / "snapshot.json").write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    predictions = tmp_path / "predictions.json"
    predictions.write_text(
        json.dumps(
            [
                {
                    "game_id": 11,
                    "player_id": 101,
                    "market": "pts",
                    "snapshot_point": "12h",
                    "season": "2024-25",
                    "tip_utc": "2024-11-13T00:00:00+00:00",
                    "as_of": "2024-11-12T12:00:00+00:00",
                    "game_date_et": "2024-11-12",
                    "actual": 29.0,
                    "prediction": 28.0,
                    "naive": 26.0,
                    "event_id": "evt1",
                    "player_name": "Jayson Tatum",
                }
            ]
        ),
        encoding="utf-8",
    )
    output = tmp_path / "out"
    code = main(
        [
            "--output-dir",
            str(output),
            "--predictions",
            str(predictions),
            "--odds-dir",
            str(odds_dir),
            "--game-id",
            "evt1=11",
            "--player-id",
            "Jayson Tatum=101",
        ]
    )
    assert code == 0
    report = json.loads((output / "gate.json").read_text(encoding="utf-8"))
    assert len(report["cells"]) == 40
    pts = next(
        cell
        for cell in report["cells"]
        if cell["market"] == "pts" and cell["snapshot_point"] == "12h"
    )
    assert pts["n"] == 1
