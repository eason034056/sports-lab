"""Gate report file, market_gate rows, and site output that must stay open."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from backtest.gate import GATE_CI_THRESHOLD, MIN_RECOMMENDATIONS, score_combo
from backtest.report import (
    SITE_GATE_PATH,
    build_combo_results,
    build_gate_report,
    write_gate_outputs,
)
from db.constants import MARKETS
from helpers import many_hits, scored_row

REPO = Path(__file__).resolve().parents[3]


def test_gate_report_has_forty_frontend_cells() -> None:
    rows = many_hits(3, market="pts", snapshot_point="12h")
    results = build_combo_results(rows)
    report = build_gate_report(results, as_of=datetime(2026, 4, 1, 12, 0, tzinfo=UTC))
    assert report["sample"] is False
    assert report["as_of"] == "2026-04-01T12:00:00+00:00"
    assert len(report["cells"]) == 40
    keys = {(cell["market"], cell["snapshot_point"]) for cell in report["cells"]}
    assert len(keys) == 40
    first = report["cells"][0]
    assert set(first) == {"market", "snapshot_point", "passed", "n", "hit_rate"}
    pts_12h = next(
        cell
        for cell in report["cells"]
        if cell["market"] == "pts" and cell["snapshot_point"] == "12h"
    )
    assert pts_12h["n"] == 3
    assert pts_12h["passed"] is False
    empty = next(
        cell
        for cell in report["cells"]
        if cell["market"] == "blk" and cell["snapshot_point"] == "1h"
    )
    assert empty["n"] == 0
    assert empty["hit_rate"] is None
    assert empty["passed"] is False


def test_write_gate_outputs_stays_out_of_the_site(tmp_path: Path) -> None:
    rows = [
        scored_row(game_id=1, prediction=12.0, actual=12.0, line=10.5),
        scored_row(game_id=2, prediction=9.0, actual=8.0, line=10.5),
    ]
    results = build_combo_results(rows)
    written = write_gate_outputs(
        tmp_path,
        results,
        as_of=datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
        decided_at=datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
    )
    report_path = Path(written["report_path"])
    assert report_path.is_file()
    assert tmp_path in report_path.parents or report_path.parent == tmp_path
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    assert len(payload["cells"]) == 40
    public = REPO / "apps" / "web" / "public" / "data" / "v1" / "public" / "gate.json"
    assert not public.exists()
    assert SITE_GATE_PATH == "/data/v1/public/gate.json"
    board = (REPO / "apps" / "web" / "src" / "lib" / "board-rules.ts").read_text(encoding="utf-8")
    assert "OPEN_MARKET_IDS" in board
    assert "gate" not in board.lower()


def test_failed_report_does_not_close_site_markets(tmp_path: Path) -> None:
    rows = many_hits(2)
    results = build_combo_results(rows)
    assert all(result.passed is False for result in results)
    write_gate_outputs(
        tmp_path,
        results,
        as_of=datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
        decided_at=datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
    )
    board = (REPO / "apps" / "web" / "src" / "lib" / "board-rules.ts").read_text(encoding="utf-8")
    assert "gate" not in board.lower()
    for market in MARKETS:
        assert f'"{market}"' in board
    method = (REPO / "apps" / "web" / "src" / "components" / "method-page.tsx").read_text(
        encoding="utf-8"
    )
    assert "The Unvalidated label never hides a pick or changes its rank." in method
    assert f"at least {MIN_RECOMMENDATIONS} picks" in method
    assert f"beats {GATE_CI_THRESHOLD:.1%}" in method
    score = score_combo(rows)
    assert score.n == 2
