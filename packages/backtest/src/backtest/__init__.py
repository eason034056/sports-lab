"""Backtest, 40-combo go-live gate, CLV, and the 30-day regrade path."""

from backtest.assemble import assemble_scored_rows, lines_from_medians, run_gate_pipeline
from backtest.clv import ClvScore, closing_line, clv_for_pick, score_clv
from backtest.exam import HoldoutExam, run_holdout_exam, run_selection
from backtest.forward import (
    FORWARD_SEASON,
    assemble_forward_rows,
    build_forward_report,
    load_forward_inputs,
    load_latest_market_gate,
    refresh_forward_report,
)
from backtest.gate import (
    GATE_CI_THRESHOLD,
    MIN_RECOMMENDATIONS,
    ComboScore,
    combo_passed,
    gate_combos,
    label_side,
    score_combo,
)
from backtest.lines import (
    RawMedian,
    RawMedianLoad,
    load_lines_from_db,
    load_quotes_from_db,
    medians_from_raw_payloads,
)
from backtest.regrade import REGRADE_WINDOW_DAYS, RegradeResult, StatCorrection, regrade
from backtest.report import (
    SITE_GATE_PATH,
    ComboResult,
    build_combo_results,
    build_gate_report,
    write_gate_outputs,
    write_market_gate,
)
from backtest.roi import RoiScore, score_roi
from backtest.rows import ScoredRow

__all__ = [
    "GATE_CI_THRESHOLD",
    "MIN_RECOMMENDATIONS",
    "REGRADE_WINDOW_DAYS",
    "SITE_GATE_PATH",
    "FORWARD_SEASON",
    "ClvScore",
    "ComboResult",
    "ComboScore",
    "HoldoutExam",
    "RawMedian",
    "RawMedianLoad",
    "RegradeResult",
    "RoiScore",
    "ScoredRow",
    "StatCorrection",
    "assemble_forward_rows",
    "assemble_scored_rows",
    "build_combo_results",
    "build_forward_report",
    "build_gate_report",
    "clv_for_pick",
    "closing_line",
    "combo_passed",
    "gate_combos",
    "label_side",
    "lines_from_medians",
    "load_forward_inputs",
    "load_latest_market_gate",
    "load_lines_from_db",
    "load_quotes_from_db",
    "medians_from_raw_payloads",
    "regrade",
    "refresh_forward_report",
    "run_gate_pipeline",
    "run_holdout_exam",
    "run_selection",
    "score_clv",
    "score_combo",
    "score_roi",
    "write_gate_outputs",
    "write_market_gate",
]

__version__ = "0.1.0"
