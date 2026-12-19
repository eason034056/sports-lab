"""``python -m models`` writes historical predictions and does not invent them."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from history_seed import seed_history_slate
from models.cli import main


def test_models_cli_missing_database_does_not_invent_predictions(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("PGDATABASE", raising=False)
    output = tmp_path / "predictions.json"
    code = main(["predict-history", "--output", str(output)])
    captured = capsys.readouterr()
    assert code == 0
    assert "historical predictions were not generated" in captured.out
    assert not output.exists()


def test_models_cli_writes_backtest_predictions(
    conn: object, migrated_database: str, tmp_path: Path
) -> None:
    seed_history_slate(
        conn,
        seasons=(
            ("2020-21", date(2020, 12, 23), False),
            ("2021-22", date(2021, 11, 1), False),
            ("2022-23", date(2022, 11, 1), False),
            ("2023-24", date(2023, 11, 1), True),
            ("2024-25", date(2024, 11, 1), True),
            ("2025-26", date(2025, 11, 1), True),
        ),
        games_per_season=4,
        with_all_snapshots=True,
    )
    conn.commit()
    output = tmp_path / "predictions.json"
    artifacts = tmp_path / "artifacts"
    code = main(
        [
            "predict-history",
            "--output",
            str(output),
            "--database-url",
            migrated_database,
            "--experiment-id",
            "cli-hist",
            "--code-sha",
            "cli",
            "--artifact-dir",
            str(artifacts),
            "--n-estimators",
            "1",
            "--max-depth",
            "1",
            "--variant",
            "pooled.mean.direct.box_only",
        ]
    )
    assert code == 0
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload
    assert {row["season"] for row in payload} == {"2025-26"}
    assert {row["snapshot_point"] for row in payload} == {"12h", "6h", "3h", "1h"}
    assert len({row["market"] for row in payload}) == 10
    holdout = conn.execute(
        "SELECT count(*) AS n FROM experiment_ledger WHERE split = 'holdout_test'"
    ).fetchone()
    selection = conn.execute(
        """
        SELECT count(*) AS n FROM experiment_ledger
        WHERE split = 'walk_forward_val' AND ewma->>'eval_season' = '2025-26'
        """
    ).fetchone()
    assert int(holdout["n"]) == 10
    assert int(selection["n"]) == 0
    conn.execute("DELETE FROM experiment_ledger")
    conn.execute("DELETE FROM model_versions")
    conn.execute("DELETE FROM odds_median")
    conn.execute("DELETE FROM player_game_stats")
    conn.execute("DELETE FROM games")
    conn.execute("DELETE FROM players")
    conn.execute("DELETE FROM teams")
    conn.commit()
