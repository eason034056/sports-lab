"""import and coverage sit beside download. A dry run does not open Postgres."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest
from builders import bookmaker, envelope, market, ou, write_snapshot
from odds_history.cli import main

REPO = Path(__file__).resolve().parents[3]


def test_download_dry_run_still_estimates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from conftest import NOW

    code = main(
        ["download", "--out", str(tmp_path), "--season", "2024-25", "--dry-run"],
        env={},
        sleep=lambda _s: None,
        now=NOW,
    )
    assert code == 0
    assert "dry run" in capsys.readouterr().out


def test_import_dry_run_prints_counts_and_does_not_connect(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    write_snapshot(
        tmp_path,
        envelope(
            [
                bookmaker(
                    "draftkings",
                    "DraftKings",
                    [market("player_points", ou("Jayson Tatum", 25.5, -110, -110))],
                )
            ]
        ),
        season="2024-25",
        event_id="evt1",
        filename="T-12h.json",
    )

    def boom(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("dry run must not open Postgres")

    monkeypatch.setattr(psycopg, "connect", boom)
    code = main(["import", "--source", str(tmp_path), "--dry-run"])
    out = capsys.readouterr().out
    assert code == 0
    assert "observations: 1" in out
    assert "snapshots: 1" in out


def test_missing_source_is_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["import", "--source", str(tmp_path / "missing"), "--dry-run"])
    assert code == 2
    assert "missing" in capsys.readouterr().err


def test_coverage_writes_outside_the_repo_and_refuses_inside(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_snapshot(
        tmp_path,
        envelope(
            [
                bookmaker(
                    "draftkings",
                    "DraftKings",
                    [market("player_steals", ou("Jayson Tatum", 1.5, -110, -110))],
                )
            ]
        ),
        season="2024-25",
        event_id="evt1",
        filename="T-12h.json",
    )
    destination = tmp_path / "report.json"
    code = main(
        ["coverage", "--source", str(tmp_path), "--output", str(destination), "--format", "json"]
    )
    assert code == 0
    assert destination.is_file()
    assert "stl" in destination.read_text()
    blocked = REPO / "docs" / "spo180-cli-coverage.json"
    try:
        refused = main(
            ["coverage", "--source", str(tmp_path), "--output", str(blocked), "--format", "json"]
        )
        captured = capsys.readouterr()
        assert refused == 2
        assert not blocked.exists()
        assert "refusing" in captured.err.lower()
    finally:
        blocked.unlink(missing_ok=True)
