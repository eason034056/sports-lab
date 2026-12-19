"""Write the 40-cell gate report and ``market_gate`` rows.

The JSON file matches ``gateReportSchema`` in ``apps/web/src/lib/schema.ts``:
40 cells with ``market``, ``snapshot_point``, ``passed``, ``n``, and
``hit_rate``. Extra evidence (MAE, CLV, counts) goes in a sibling file named
by ``evidence_uri``. Writing these files does not publish
``/data/v1/public/gate.json`` and does not change
``prediction_snapshots.gate_open``. The site keeps every market open.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from db.constants import MARKETS, SNAPSHOT_POINTS

from backtest.clv import ClvScore, score_clv
from backtest.gate import ComboScore, combo_passed, gate_combos, score_combo

SITE_GATE_PATH = "/data/v1/public/gate.json"
_REPO_ROOT = Path(__file__).resolve().parents[4]
_SITE_PUBLIC = _REPO_ROOT / "apps" / "web" / "public"


@dataclass(frozen=True, slots=True)
class ComboResult:
    """Gate score, CLV, and pass flag for one combo."""

    market: str
    snapshot_point: str
    score: ComboScore
    clv: ClvScore
    passed: bool

    @property
    def n(self) -> int:
        return self.score.n

    @property
    def hit_rate(self) -> float | None:
        return self.score.hit_rate

    @property
    def ci_low(self) -> float:
        return self.score.ci_low

    @property
    def mae(self) -> float | None:
        return self.score.mae

    @property
    def naive_mae(self) -> float | None:
        return self.score.naive_mae


def build_combo_results(rows: Sequence[object], *, seed: int = 0) -> tuple[ComboResult, ...]:
    """Score every market and snapshot pair, including empty combos."""
    grouped: dict[tuple[str, str], list[object]] = {key: [] for key in gate_combos()}
    for row in rows:
        key = (str(row.market), str(row.snapshot_point))
        if key not in grouped:
            raise ValueError(f"unknown combo {key}")
        grouped[key].append(row)
    results: list[ComboResult] = []
    for market, point in gate_combos():
        combo_rows = grouped[(market, point)]
        if combo_rows:
            score = score_combo(combo_rows, seed=seed)
        else:
            score = ComboScore(
                market=market,
                snapshot_point=point,
                n=0,
                n_decided=0,
                n_push=0,
                n_equal_line=0,
                hit_rate=None,
                ci_low=0.0,
                mae=None,
                naive_mae=None,
            )
        clv = score_clv(combo_rows)
        results.append(
            ComboResult(
                market=market,
                snapshot_point=point,
                score=score,
                clv=clv,
                passed=combo_passed(score),
            )
        )
    return tuple(results)


def build_gate_report(results: Sequence[ComboResult], *, as_of: datetime) -> dict:
    """Return the frontend gate report. ``sample`` is false: this is not a fixture."""
    cells = []
    seen: set[tuple[str, str]] = set()
    by_key = {(item.market, item.snapshot_point): item for item in results}
    for market in MARKETS:
        for point in SNAPSHOT_POINTS:
            item = by_key[(market, point)]
            seen.add((market, point))
            cells.append(
                {
                    "market": market,
                    "snapshot_point": point,
                    "passed": bool(item.passed),
                    "n": int(item.n),
                    "hit_rate": item.hit_rate,
                }
            )
    if len(cells) != 40 or len(seen) != 40:
        raise ValueError("gate report must contain the 40 market and snapshot pairs")
    return {
        "sample": False,
        "as_of": _iso(as_of),
        "cells": cells,
    }


def write_gate_outputs(
    output_dir: Path | str,
    results: Sequence[ComboResult],
    *,
    as_of: datetime,
    decided_at: datetime,
    conn: object | None = None,
) -> dict[str, str]:
    """Write ``gate.json`` and evidence under ``output_dir``. Never write the site path."""
    directory = Path(output_dir).resolve()
    _reject_site_output(directory)
    directory.mkdir(parents=True, exist_ok=True)
    report = build_gate_report(results, as_of=as_of)
    report_path = directory / "gate.json"
    evidence_path = directory / "gate-evidence.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    evidence = {
        "as_of": _iso(as_of),
        "decided_at": _iso(decided_at),
        "n_definition": "recommendations",
        "prediction_equals_line": "excluded from recommendations and counted",
        "ci_method": "date-clustered bootstrap ci_low from models.metrics, no Holm correction",
        "close_definition": "latest available pre-tip median; 1h is the last snapshot",
        "combos": [_evidence_cell(item) for item in results],
    }
    evidence_path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    evidence_uri = evidence_path.resolve().as_uri()
    if conn is not None:
        write_market_gate(conn, results, decided_at=decided_at, evidence_uri=evidence_uri)
    return {
        "report_path": str(report_path),
        "evidence_path": str(evidence_path),
        "evidence_uri": evidence_uri,
    }


def write_market_gate(
    conn: object,
    results: Sequence[ComboResult],
    *,
    decided_at: datetime,
    evidence_uri: str,
) -> int:
    """Insert one ``market_gate`` row per combo. Snapshot ``gate_open`` is left alone."""
    written = 0
    for item in results:
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO market_gate (
                market, snapshot_point, decided_at, passed, n,
                hit_rate, ci_low, mae, naive_mae, evidence_uri
            ) VALUES (
                %(market)s, %(snapshot_point)s, %(decided_at)s, %(passed)s, %(n)s,
                %(hit_rate)s, %(ci_low)s, %(mae)s, %(naive_mae)s, %(evidence_uri)s
            )
            ON CONFLICT (market, snapshot_point, decided_at) DO UPDATE SET
                passed = EXCLUDED.passed,
                n = EXCLUDED.n,
                hit_rate = EXCLUDED.hit_rate,
                ci_low = EXCLUDED.ci_low,
                mae = EXCLUDED.mae,
                naive_mae = EXCLUDED.naive_mae,
                evidence_uri = EXCLUDED.evidence_uri
            """,
            {
                "market": item.market,
                "snapshot_point": item.snapshot_point,
                "decided_at": decided_at,
                "passed": item.passed,
                "n": item.n,
                "hit_rate": item.hit_rate,
                "ci_low": item.ci_low,
                "mae": item.mae,
                "naive_mae": item.naive_mae,
                "evidence_uri": evidence_uri,
            },
        )
        written += 1
    return written


def _evidence_cell(item: ComboResult) -> dict:
    return {
        "market": item.market,
        "snapshot_point": item.snapshot_point,
        "passed": item.passed,
        "n": item.n,
        "n_decided": item.score.n_decided,
        "n_push": item.score.n_push,
        "n_equal_line": item.score.n_equal_line,
        "hit_rate": item.hit_rate,
        "ci_low": item.ci_low,
        "mae": item.mae,
        "naive_mae": item.naive_mae,
        "mean_clv": item.clv.mean_clv,
        "share_positive_clv": item.clv.share_positive,
        "n_clv": item.clv.n_clv,
        "n_missing_close": item.clv.n_missing_close,
    }


def _reject_site_output(directory: Path) -> None:
    site = _SITE_PUBLIC.resolve()
    if directory == site or site in directory.parents:
        raise ValueError("gate output must not be written under the site public directory")
    public_gate = (_REPO_ROOT / "apps" / "web" / "public" / "data" / "v1" / "public").resolve()
    if directory == public_gate or public_gate in directory.parents:
        raise ValueError("gate output must not be written to the published gate path")


def _iso(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(UTC).isoformat()
