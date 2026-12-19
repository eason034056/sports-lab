"""Backtest, 40-combo go-live gate, CLV, and the 30-day regrade path."""

from backtest.clv import ClvScore, closing_line, clv_for_pick, score_clv
from backtest.exam import HoldoutExam, run_holdout_exam, run_selection
from backtest.gate import (
    GATE_CI_THRESHOLD,
    MIN_RECOMMENDATIONS,
    ComboScore,
    combo_passed,
    gate_combos,
    label_side,
    score_combo,
)
from backtest.lines import RawMedian, load_lines_from_db, medians_from_raw_payloads
from backtest.regrade import REGRADE_WINDOW_DAYS, RegradeResult, StatCorrection, regrade
from backtest.report import (
    SITE_GATE_PATH,
    ComboResult,
    build_combo_results,
    build_gate_report,
    write_gate_outputs,
    write_market_gate,
)
from backtest.rows import ScoredRow

__all__ = [
    "GATE_CI_THRESHOLD",
    "MIN_RECOMMENDATIONS",
    "REGRADE_WINDOW_DAYS",
    "SITE_GATE_PATH",
    "ClvScore",
    "ComboResult",
    "ComboScore",
    "HoldoutExam",
    "RawMedian",
    "RegradeResult",
    "ScoredRow",
    "StatCorrection",
    "build_combo_results",
    "build_gate_report",
    "clv_for_pick",
    "closing_line",
    "combo_passed",
    "gate_combos",
    "label_side",
    "load_lines_from_db",
    "medians_from_raw_payloads",
    "regrade",
    "run_holdout_exam",
    "run_selection",
    "score_clv",
    "score_combo",
    "write_gate_outputs",
    "write_market_gate",
]

__version__ = "0.1.0"
