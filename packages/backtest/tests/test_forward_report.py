"""2026-27 forward-test report: gate definitions, missing data, and refresh."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from backtest.clv import closing_line
from backtest.forward import (
    FORWARD_SEASON,
    assemble_forward_rows,
    build_forward_report,
    load_forward_inputs,
    load_latest_market_gate,
    refresh_forward_report,
)
from backtest.gate import GATE_CI_THRESHOLD, gate_combos, label_side, score_combo
from db.constants import MARKETS, SNAPSHOT_POINTS
from forward_seed import (
    AS_OF_12H,
    DECIDED_AT,
    GAME_ID,
    REPORT_AS_OF,
    TIP,
    seed_box,
    seed_game,
    seed_identity,
    seed_market_gate,
    seed_median,
    seed_prediction,
    seed_scored_pts_game,
)
from helpers import scored_row
from models.contract import BREAK_EVEN_HIT_RATE

REPO = Path(__file__).resolve().parents[3]


def _cell(report: dict, market: str, point: str) -> dict:
    return next(
        cell
        for cell in report["cells"]
        if cell["market"] == market and cell["snapshot_point"] == point
    )


def test_forward_season_is_2026_27() -> None:
    assert FORWARD_SEASON == "2026-27"


def test_report_shows_all_forty_cells_including_failed_gate(conn: object, tmp_path: Path) -> None:
    seed_scored_pts_game(conn)
    seed_market_gate(conn, passed_pts_12h=False)
    written = refresh_forward_report(conn, output_dir=tmp_path, as_of=REPORT_AS_OF)
    report = json.loads(Path(written["report_path"]).read_text(encoding="utf-8"))
    assert report["season"] == "2026-27"
    assert len(report["cells"]) == 40
    keys = {(cell["market"], cell["snapshot_point"]) for cell in report["cells"]}
    assert keys == set(gate_combos())
    assert MARKETS == (
        "pts",
        "reb",
        "ast",
        "fg3m",
        "stl",
        "blk",
        "pr",
        "pa",
        "ra",
        "pra",
    )
    assert SNAPSHOT_POINTS == ("12h", "6h", "3h", "1h")
    failed = _cell(report, "pts", "12h")
    assert failed["passed"] is False
    empty = _cell(report, "blk", "1h")
    assert empty["passed"] is False
    assert empty["n"] == 0
    assert empty["hit_rate"] is None


def test_pass_fail_matches_stored_market_gate(conn: object, tmp_path: Path) -> None:
    seed_scored_pts_game(conn)
    seed_market_gate(conn, passed_pts_12h=True)
    written = refresh_forward_report(conn, output_dir=tmp_path, as_of=REPORT_AS_OF)
    report = json.loads(Path(written["report_path"]).read_text(encoding="utf-8"))
    stored = load_latest_market_gate(conn)
    assert len(stored) == 40
    for cell in report["cells"]:
        gate = stored[(cell["market"], cell["snapshot_point"])]
        assert cell["passed"] is bool(gate["passed"])
        assert cell["gate_n"] == int(gate["n"])
        assert cell["gate_hit_rate"] == gate["hit_rate"]
        assert cell["gate_decided_at"] == gate["decided_at"].astimezone(UTC).isoformat()
    pts = _cell(report, "pts", "12h")
    assert pts["passed"] is True
    reb = _cell(report, "reb", "12h")
    assert reb["passed"] is False


def test_later_market_gate_decision_is_the_one_matched(conn: object, tmp_path: Path) -> None:
    seed_scored_pts_game(conn)
    seed_market_gate(conn, passed_pts_12h=False, decided_at=DECIDED_AT)
    seed_market_gate(
        conn,
        passed_pts_12h=True,
        decided_at=DECIDED_AT + timedelta(days=1),
    )
    written = refresh_forward_report(conn, output_dir=tmp_path, as_of=REPORT_AS_OF)
    report = json.loads(Path(written["report_path"]).read_text(encoding="utf-8"))
    assert _cell(report, "pts", "12h")["passed"] is True


def test_forward_hit_rate_uses_gate_definitions(conn: object) -> None:
    seed_identity(conn)
    seed_market_gate(conn)
    seed_game(conn, 10, datetime(2026, 11, 8, 0, 0, tzinfo=UTC))
    seed_box(conn, 10, pts=20.0)
    tips = [
        datetime(2026, 11, 10, 0, 0, tzinfo=UTC),
        datetime(2026, 11, 11, 0, 0, tzinfo=UTC),
        datetime(2026, 11, 12, 0, 0, tzinfo=UTC),
        datetime(2026, 11, 13, 0, 0, tzinfo=UTC),
    ]
    actuals = [29.0, 27.5, 20.0, 20.0]
    predictions = [28.0, 28.0, 27.5, 28.0]
    for index, tip in enumerate(tips):
        game_id = 20 + index
        seed_game(conn, game_id, tip)
        seed_box(conn, game_id, pts=actuals[index])
        as_of = tip - timedelta(hours=12)
        seed_median(
            conn,
            game_id=game_id,
            snapshot_point="12h",
            line=27.5,
            tip=tip,
            available_at=as_of,
        )
        seed_prediction(
            conn,
            game_id=game_id,
            snapshot_point="12h",
            prediction=predictions[index],
            line=27.5,
            tip=tip,
            as_of=as_of,
        )
    inputs = load_forward_inputs(conn, as_of=datetime(2026, 11, 14, 12, 0, tzinfo=UTC))
    rows = assemble_forward_rows(inputs)
    pts_rows = [row for row in rows if row.market == "pts" and row.snapshot_point == "12h"]
    score = score_combo(pts_rows)
    # prediction == line is not a recommendation; push stays out of hit rate.
    assert label_side(27.5, 27.5) is None
    assert score.n == 3
    assert score.n_equal_line == 1
    assert score.n_push == 1
    assert score.n_decided == 2
    assert score.hit_rate == 0.5
    report = build_forward_report(
        rows,
        load_latest_market_gate(conn),
        as_of=datetime(2026, 11, 14, 12, 0, tzinfo=UTC),
        missing=inputs.missing,
    )
    cell = _cell(report, "pts", "12h")
    assert cell["n"] == score.n
    assert cell["n_push"] == score.n_push
    assert cell["n_equal_line"] == score.n_equal_line
    assert cell["hit_rate"] == score.hit_rate
    assert cell["ci_low"] == score.ci_low
    assert GATE_CI_THRESHOLD == BREAK_EVEN_HIT_RATE
    assert GATE_CI_THRESHOLD == 0.524


def test_close_is_latest_pre_tip_median_and_1h_is_last(conn: object) -> None:
    seed_scored_pts_game(conn, line_12h=27.5, line_1h=28.5, prediction=28.0, actual=29.0)
    inputs = load_forward_inputs(conn, as_of=REPORT_AS_OF)
    rows = assemble_forward_rows(inputs)
    assert len(rows) == 1
    assert rows[0].line == 27.5
    assert rows[0].close_line == closing_line({"12h": 27.5, "1h": 28.5})
    assert rows[0].close_line == 28.5
    report = build_forward_report(
        rows,
        {},
        as_of=REPORT_AS_OF,
        missing=inputs.missing,
    )
    cell = _cell(report, "pts", "12h")
    # Over pick: CLV = close - pick = 28.5 - 27.5
    assert cell["n_clv"] == 1
    assert cell["mean_clv"] == 1.0
    assert cell["share_positive_clv"] == 1.0


def test_snapshot_pick_does_not_use_a_later_line(conn: object) -> None:
    seed_scored_pts_game(conn, line_12h=27.5, line_1h=30.5)
    inputs = load_forward_inputs(conn, as_of=REPORT_AS_OF)
    rows = assemble_forward_rows(inputs)
    assert rows[0].line == 27.5
    assert rows[0].as_of == AS_OF_12H
    assert rows[0].close_line == 30.5


def test_line_available_after_snapshot_as_of_is_not_the_pick(conn: object) -> None:
    seed_identity(conn)
    seed_game(conn, 10, datetime(2026, 11, 10, 0, 0, tzinfo=UTC))
    seed_box(conn, 10, pts=20.0)
    seed_game(conn, GAME_ID, TIP)
    seed_box(conn, GAME_ID, pts=29.0)
    seed_prediction(
        conn,
        game_id=GAME_ID,
        snapshot_point="12h",
        prediction=28.0,
        line=None,
        tip=TIP,
        as_of=AS_OF_12H,
    )
    seed_median(
        conn,
        game_id=GAME_ID,
        snapshot_point="12h",
        line=27.5,
        tip=TIP,
        available_at=AS_OF_12H + timedelta(minutes=30),
    )
    inputs = load_forward_inputs(conn, as_of=REPORT_AS_OF)
    rows = assemble_forward_rows(inputs)
    assert rows == ()
    assert inputs.missing["n_missing_line"] >= 1


def test_2025_26_rows_stay_out_of_the_forward_report(conn: object) -> None:
    seed_identity(conn)
    seed_game(conn, 11, datetime(2025, 11, 12, 0, 0, tzinfo=UTC), season="2025-26")
    seed_box(conn, 11, pts=29.0)
    tip = datetime(2025, 11, 12, 0, 0, tzinfo=UTC)
    seed_median(
        conn,
        game_id=11,
        snapshot_point="12h",
        line=27.5,
        tip=tip,
        available_at=tip - timedelta(hours=12),
    )
    seed_prediction(
        conn,
        game_id=11,
        snapshot_point="12h",
        prediction=28.0,
        line=27.5,
        tip=tip,
        as_of=tip - timedelta(hours=12),
    )
    inputs = load_forward_inputs(conn, as_of=datetime(2026, 4, 1, 12, 0, tzinfo=UTC))
    rows = assemble_forward_rows(inputs)
    assert rows == ()
    assert inputs.missing["n_games"] == 0


def test_missing_result_is_reported_and_not_invented(conn: object, tmp_path: Path) -> None:
    seed_identity(conn)
    seed_game(conn, 10, datetime(2026, 11, 10, 0, 0, tzinfo=UTC))
    seed_box(conn, 10, pts=20.0)
    seed_game(conn, GAME_ID, TIP)
    seed_median(
        conn,
        game_id=GAME_ID,
        snapshot_point="12h",
        line=27.5,
        tip=TIP,
        available_at=AS_OF_12H,
    )
    seed_prediction(
        conn,
        game_id=GAME_ID,
        snapshot_point="12h",
        prediction=28.0,
        line=27.5,
        tip=TIP,
        as_of=AS_OF_12H,
    )
    written = refresh_forward_report(conn, output_dir=tmp_path, as_of=REPORT_AS_OF)
    report = json.loads(Path(written["report_path"]).read_text(encoding="utf-8"))
    evidence = json.loads(Path(written["evidence_path"]).read_text(encoding="utf-8"))
    assert _cell(report, "pts", "12h")["n"] == 0
    assert _cell(report, "pts", "12h")["hit_rate"] is None
    assert evidence["missing"]["n_missing_result"] >= 1
    assert (
        "result" in evidence["missing"]["detail"].lower() or evidence["missing"]["n_missing_result"]
    )


def test_missing_prediction_is_counted(conn: object) -> None:
    seed_identity(conn)
    seed_game(conn, GAME_ID, TIP)
    seed_box(conn, GAME_ID, pts=29.0)
    seed_median(
        conn,
        game_id=GAME_ID,
        snapshot_point="12h",
        line=27.5,
        tip=TIP,
        available_at=AS_OF_12H,
    )
    inputs = load_forward_inputs(conn, as_of=REPORT_AS_OF)
    assert assemble_forward_rows(inputs) == ()
    assert inputs.missing["n_missing_prediction"] >= 1


def test_missing_market_gate_is_reported_not_invented(conn: object, tmp_path: Path) -> None:
    seed_scored_pts_game(conn)
    written = refresh_forward_report(conn, output_dir=tmp_path, as_of=REPORT_AS_OF)
    report = json.loads(Path(written["report_path"]).read_text(encoding="utf-8"))
    evidence = json.loads(Path(written["evidence_path"]).read_text(encoding="utf-8"))
    assert evidence["missing"]["n_missing_market_gate"] == 40
    for cell in report["cells"]:
        assert cell["passed"] is None
        assert cell["gate_n"] is None


def test_refresh_is_idempotent_and_later_day_does_not_duplicate(
    conn: object, tmp_path: Path
) -> None:
    seed_scored_pts_game(conn)
    seed_market_gate(conn)
    first = refresh_forward_report(conn, output_dir=tmp_path, as_of=REPORT_AS_OF)
    second = refresh_forward_report(conn, output_dir=tmp_path, as_of=REPORT_AS_OF)
    report_a = json.loads(Path(first["report_path"]).read_text(encoding="utf-8"))
    report_b = json.loads(Path(second["report_path"]).read_text(encoding="utf-8"))
    assert report_a["cells"] == report_b["cells"]
    history = json.loads(Path(first["history_path"]).read_text(encoding="utf-8"))
    assert len(history["days"]) == 1
    assert len(history["days"][0]["cells"]) == 40
    later = REPORT_AS_OF + timedelta(days=1)
    third = refresh_forward_report(conn, output_dir=tmp_path, as_of=later)
    history_later = json.loads(Path(third["history_path"]).read_text(encoding="utf-8"))
    assert len(history_later["days"]) == 2
    assert [day["as_of_date"] for day in history_later["days"]] == [
        REPORT_AS_OF.date().isoformat(),
        later.date().isoformat(),
    ]
    refresh_forward_report(conn, output_dir=tmp_path, as_of=later)
    history_again = json.loads(Path(third["history_path"]).read_text(encoding="utf-8"))
    assert len(history_again["days"]) == 2
    current = json.loads(Path(third["report_path"]).read_text(encoding="utf-8"))
    assert len(current["cells"]) == 40


def test_refresh_does_not_write_market_gate_or_rerun_holdout(conn: object, tmp_path: Path) -> None:
    seed_scored_pts_game(conn)
    seed_market_gate(conn, passed_pts_12h=True)
    before = conn.execute("SELECT count(*) AS n FROM market_gate").fetchone()
    holdout_before = conn.execute(
        "SELECT count(*) AS n FROM experiment_ledger WHERE split = 'holdout_test'"
    ).fetchone()
    refresh_forward_report(conn, output_dir=tmp_path, as_of=REPORT_AS_OF)
    after = conn.execute("SELECT count(*) AS n FROM market_gate").fetchone()
    holdout_after = conn.execute(
        "SELECT count(*) AS n FROM experiment_ledger WHERE split = 'holdout_test'"
    ).fetchone()
    assert after["n"] == before["n"]
    assert holdout_after["n"] == holdout_before["n"]
    snapshot = conn.execute(
        "SELECT prediction, status FROM prediction_snapshots WHERE game_id = %s",
        (GAME_ID,),
    ).fetchone()
    assert snapshot["status"] == "active"
    public = REPO / "apps" / "web" / "public" / "data" / "v1" / "public" / "gate.json"
    assert not public.exists()


def test_naive_uses_only_boxes_available_at_snapshot(conn: object) -> None:
    seed_scored_pts_game(conn, prior_pts=26.0)
    inputs = load_forward_inputs(conn, as_of=REPORT_AS_OF)
    rows = assemble_forward_rows(inputs)
    assert rows[0].naive == 26.0
    # A box that arrives after the 12h snapshot must not move the naive mean.
    conn.execute(
        """
        UPDATE player_game_stats
        SET available_at = %s
        WHERE game_id = 10
        """,
        (AS_OF_12H + timedelta(hours=1),),
    )
    later = assemble_forward_rows(load_forward_inputs(conn, as_of=REPORT_AS_OF))
    assert later[0].naive == 0.0


def test_combo_market_actual_is_the_sum_of_components(conn: object) -> None:
    seed_identity(conn)
    conn.execute(
        """
        INSERT INTO model_versions (
            version, market, family, trained_through, code_sha, feature_hash,
            metrics, s3_uri, status
        ) VALUES (
            'forward-pra', 'pra', 'lightgbm', DATE '2026-01-01', 'abc', 'def',
            '{"mae": 1.0}'::jsonb, 's3://models/example', 'candidate'
        )
        """
    )
    seed_game(conn, 10, datetime(2026, 11, 10, 0, 0, tzinfo=UTC))
    seed_box(conn, 10, pts=20.0, reb=5.0, ast=3.0)
    seed_game(conn, GAME_ID, TIP)
    seed_box(conn, GAME_ID, pts=29.0, reb=8.0, ast=4.0)
    seed_median(
        conn,
        game_id=GAME_ID,
        snapshot_point="12h",
        line=38.5,
        tip=TIP,
        available_at=AS_OF_12H,
        market="pra",
    )
    seed_prediction(
        conn,
        game_id=GAME_ID,
        snapshot_point="12h",
        prediction=40.0,
        line=38.5,
        tip=TIP,
        as_of=AS_OF_12H,
        market="pra",
    )
    rows = assemble_forward_rows(load_forward_inputs(conn, as_of=REPORT_AS_OF))
    pra = [row for row in rows if row.market == "pra"]
    assert len(pra) == 1
    assert pra[0].actual == 41.0


def test_future_game_after_report_as_of_is_not_scored(conn: object) -> None:
    seed_scored_pts_game(conn)
    early = TIP - timedelta(hours=2)
    inputs = load_forward_inputs(conn, as_of=early)
    assert assemble_forward_rows(inputs) == ()


def test_score_combo_is_the_hit_rate_source() -> None:
    rows = [
        scored_row(
            game_id=1,
            season="2026-27",
            prediction=12.0,
            actual=12.0,
            line=10.5,
        ),
        scored_row(
            game_id=2,
            season="2026-27",
            prediction=12.0,
            actual=10.5,
            line=10.5,
        ),
    ]
    score = score_combo(rows)
    assert score.n_decided == 1
    assert score.hit_rate == 1.0
