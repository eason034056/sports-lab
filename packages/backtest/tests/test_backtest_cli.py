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
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("PGHOST", "127.0.0.1")
    monkeypatch.setenv("PGPORT", "1")
    monkeypatch.setenv("PGDATABASE", "missing")
    monkeypatch.setenv("PGUSER", "sports")
    monkeypatch.delenv("PGPASSWORD", raising=False)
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


def _prediction_row(**overrides: object) -> dict:
    row = {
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
    row.update(overrides)
    return row


def _pts_n(output: Path) -> int:
    report = json.loads((output / "gate.json").read_text(encoding="utf-8"))
    pts = next(
        cell
        for cell in report["cells"]
        if cell["market"] == "pts" and cell["snapshot_point"] == "12h"
    )
    return int(pts["n"])


def test_cli_reads_nested_snapshots_and_skips_events_cache(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("PGDATABASE", raising=False)
    odds_dir = tmp_path / "odds"
    nested = odds_dir / "2024-25" / "evt1"
    nested.mkdir(parents=True)
    (nested / "T-12h.json").write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    cache_dir = odds_dir / "2024-25" / "_events"
    cache_dir.mkdir()
    cached = json.loads(FIXTURE.read_text(encoding="utf-8"))
    cached["event_id"] = "evt2"
    cached["body"]["data"]["id"] = "evt2"
    (cache_dir / "2024-11-12_1d.json").write_text(json.dumps(cached), encoding="utf-8")
    predictions = tmp_path / "predictions.json"
    predictions.write_text(
        json.dumps(
            [
                _prediction_row(),
                _prediction_row(game_id=12, event_id="evt2"),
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
            "--game-id",
            "evt2=12",
            "--player-id",
            "Jayson Tatum=101",
        ]
    )
    assert code == 0
    assert _pts_n(output) == 1


def test_cli_reads_game_and_player_maps_from_json(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("PGDATABASE", raising=False)
    odds_dir = tmp_path / "odds"
    odds_dir.mkdir()
    (odds_dir / "snapshot.json").write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    predictions = tmp_path / "predictions.json"
    predictions.write_text(json.dumps([_prediction_row()]), encoding="utf-8")
    game_map = tmp_path / "game-map.json"
    player_map = tmp_path / "player-map.json"
    game_map.write_text(json.dumps({"evt1": 11}), encoding="utf-8")
    player_map.write_text(json.dumps({"Jayson Tatum": 101}), encoding="utf-8")
    output = tmp_path / "out"
    code = main(
        [
            "--output-dir",
            str(output),
            "--predictions",
            str(predictions),
            "--odds-dir",
            str(odds_dir),
            "--game-map",
            str(game_map),
            "--player-map",
            str(player_map),
        ]
    )
    assert code == 0
    assert _pts_n(output) == 1


def test_cli_reads_maps_from_database(
    conn: object, migrated_database: str, tmp_path: Path, monkeypatch
) -> None:
    tip = "2024-11-13T00:00:00+00:00"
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
        ) VALUES (11, '2024-25', 'regular', %s, 'Final', 1, 2, %s)
        """,
        (tip, tip),
    )
    conn.commit()  # type: ignore[attr-defined]
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", migrated_database)
    odds_dir = tmp_path / "odds"
    nested = odds_dir / "2024-25" / "evt1"
    nested.mkdir(parents=True)
    (nested / "T-12h.json").write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    predictions = tmp_path / "predictions.json"
    predictions.write_text(json.dumps([_prediction_row()]), encoding="utf-8")
    output = tmp_path / "out"
    try:
        code = main(
            [
                "--output-dir",
                str(output),
                "--predictions",
                str(predictions),
                "--odds-dir",
                str(odds_dir),
            ]
        )
        assert code == 0
        assert _pts_n(output) == 1
    finally:
        conn.execute("DELETE FROM games WHERE game_id = 11")  # type: ignore[attr-defined]
        conn.execute("DELETE FROM players WHERE player_id = 101")  # type: ignore[attr-defined]
        conn.execute("DELETE FROM teams WHERE team_id IN (1, 2)")  # type: ignore[attr-defined]
        conn.commit()  # type: ignore[attr-defined]


def test_cli_missing_maps_does_not_invent_a_gate(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("PGDATABASE", raising=False)
    odds_dir = tmp_path / "odds"
    nested = odds_dir / "2024-25" / "evt1"
    nested.mkdir(parents=True)
    (nested / "T-12h.json").write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    predictions = tmp_path / "predictions.json"
    predictions.write_text(json.dumps([_prediction_row()]), encoding="utf-8")
    output = tmp_path / "out"
    code = main(
        [
            "--output-dir",
            str(output),
            "--predictions",
            str(predictions),
            "--odds-dir",
            str(odds_dir),
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "live backtest was not run" in captured.out
    assert not (output / "gate.json").exists()
