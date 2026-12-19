"""The 40-combo gate is the 2025-26 exam, not the selection seasons."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from backtest.assemble import assemble_scored_rows, run_gate_pipeline


def _prediction(*, game_id: int, season: str, prediction: float, actual: float) -> dict:
    year = int(season[:4])
    return {
        "game_id": game_id,
        "player_id": 101,
        "market": "pts",
        "snapshot_point": "12h",
        "season": season,
        "tip_utc": f"{year}-11-13T00:00:00+00:00",
        "as_of": f"{year}-11-12T12:00:00+00:00",
        "game_date_et": f"{year}-11-12",
        "actual": actual,
        "prediction": prediction,
        "naive": 18.0,
    }


def _lines_for(predictions: list[dict]) -> dict[tuple[int, int, str, str], float]:
    return {
        (int(row["game_id"]), 101, "pts", "12h"): 19.5
        for row in predictions
    }


def _cells(path: Path) -> list[dict]:
    report = json.loads(path.read_text(encoding="utf-8"))
    return list(report["cells"])


def test_gate_scores_only_the_2025_26_exam(tmp_path: Path) -> None:
    predictions = [
        _prediction(game_id=1, season="2023-24", prediction=22.0, actual=22.0),
        _prediction(game_id=2, season="2024-25", prediction=21.0, actual=21.0),
        _prediction(game_id=3, season="2025-26", prediction=24.0, actual=24.0),
    ]
    lines = _lines_for(predictions)
    assembled = assemble_scored_rows(predictions, lines)
    assert {row.season for row in assembled} == {"2025-26"}
    written = run_gate_pipeline(
        predictions,
        lines,
        output_dir=tmp_path,
        as_of=datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
        decided_at=datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
    )
    pts = next(
        cell
        for cell in _cells(Path(written["report_path"]))
        if cell["market"] == "pts" and cell["snapshot_point"] == "12h"
    )
    assert pts["n"] == 1


def test_changing_a_selection_season_row_cannot_change_the_gate(tmp_path: Path) -> None:
    base = [
        _prediction(game_id=1, season="2023-24", prediction=22.0, actual=22.0),
        _prediction(game_id=2, season="2024-25", prediction=21.0, actual=21.0),
        _prediction(game_id=3, season="2025-26", prediction=24.0, actual=24.0),
    ]
    changed = [
        _prediction(game_id=1, season="2023-24", prediction=2.0, actual=40.0),
        _prediction(game_id=2, season="2024-25", prediction=3.0, actual=41.0),
        _prediction(game_id=3, season="2025-26", prediction=24.0, actual=24.0),
    ]
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"
    stamp = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)
    first = run_gate_pipeline(
        base,
        _lines_for(base),
        output_dir=first_dir,
        as_of=stamp,
        decided_at=stamp,
    )
    second = run_gate_pipeline(
        changed,
        _lines_for(changed),
        output_dir=second_dir,
        as_of=stamp,
        decided_at=stamp,
    )
    assert _cells(Path(first["report_path"])) == _cells(Path(second["report_path"]))
