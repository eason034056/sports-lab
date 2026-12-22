"""Daily 2026-27 forward-test report of hit rate and closing line value.

The 2025-26 exam stays in ``market_gate``. This report reads those stored
pass/fail rows and scores 2026-27 with the same gate helpers: ``score_combo``,
``score_clv``, ``closing_line``, and ``label_side``. It does not write
``market_gate``, does not refit the holdout, and does not invent a missing
line, prediction, or result.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from db.constants import MARKETS, SNAPSHOT_POINTS
from features.contract import MARKET_COMPONENTS
from features.rolling import mean

from backtest.clv import closing_line, score_clv
from backtest.gate import gate_combos, score_combo
from backtest.report import _iso, _reject_site_output
from backtest.rows import ScoredRow

FORWARD_SEASON = "2026-27"
SNAPSHOT_HOURS = {"12h": 12, "6h": 6, "3h": 3, "1h": 1}
REPORT_NAME = "forward-test.json"
EVIDENCE_NAME = "forward-test-evidence.json"
HISTORY_NAME = "forward-test-history.json"


@dataclass(frozen=True, slots=True)
class ForwardInputs:
    """Loaded 2026-27 rows plus the missing-data counts for one ``as_of``."""

    as_of: datetime
    games: tuple[dict[str, Any], ...]
    predictions: tuple[dict[str, Any], ...]
    medians: tuple[dict[str, Any], ...]
    stats: tuple[dict[str, Any], ...]
    missing: dict[str, Any]


def load_latest_market_gate(conn: Any) -> dict[tuple[str, str], dict[str, Any]]:
    """Return the newest ``market_gate`` row for each of the 40 cells."""
    rows = conn.execute(
        """
        SELECT DISTINCT ON (market, snapshot_point)
            market, snapshot_point, decided_at, passed, n,
            hit_rate, ci_low, mae, naive_mae, evidence_uri
        FROM market_gate
        ORDER BY market, snapshot_point, decided_at DESC
        """
    ).fetchall()
    return {(str(row["market"]), str(row["snapshot_point"])): dict(row) for row in rows}


def load_forward_inputs(conn: Any, *, as_of: datetime) -> ForwardInputs:
    """Read 2026-27 games, predictions, medians, and box scores visible at ``as_of``."""
    as_of_utc = _require_aware(as_of)
    games = [
        dict(row)
        for row in conn.execute(
            """
            SELECT game_id, season, tip_utc, game_date_et, available_at, status
            FROM games
            WHERE season = %(season)s
            ORDER BY tip_utc, game_id
            """,
            {"season": FORWARD_SEASON},
        ).fetchall()
    ]
    game_ids = [int(row["game_id"]) for row in games]
    predictions = _load_predictions(conn, game_ids)
    medians = _load_medians(conn, game_ids)
    stats = _load_stats(conn)
    missing = _missing_counts(
        games=games,
        predictions=predictions,
        medians=medians,
        stats=stats,
        as_of=as_of_utc,
        n_gate=0,
    )
    return ForwardInputs(
        as_of=as_of_utc,
        games=tuple(games),
        predictions=tuple(predictions),
        medians=tuple(medians),
        stats=tuple(stats),
        missing=missing,
    )


def assemble_forward_rows(
    inputs: ForwardInputs, *, as_of: datetime | None = None
) -> tuple[ScoredRow, ...]:
    """Join 2026-27 predictions to recorded lines, results, closes, and the last-10 naive."""
    report_as_of = _require_aware(as_of) if as_of is not None else inputs.as_of
    games = {int(row["game_id"]): row for row in inputs.games}
    stats_by_key = {(int(row["game_id"]), int(row["player_id"])): row for row in inputs.stats}
    pick_lines, closes = _line_maps(inputs.medians)
    scored: list[ScoredRow] = []
    for raw in inputs.predictions:
        game = games.get(int(raw["game_id"]))
        if game is None or str(game["season"]) != FORWARD_SEASON:
            continue
        if str(raw.get("status", "active")) != "active":
            continue
        tip = _as_utc(game["tip_utc"])
        snap_as_of = _as_utc(raw["as_of"])
        if snap_as_of >= tip:
            continue
        if snap_as_of > report_as_of:
            continue
        line = _pick_line(raw, pick_lines, snap_as_of, tip)
        if line is None:
            continue
        actual = _actual_at(
            stats_by_key.get((int(raw["game_id"]), int(raw["player_id"]))),
            market=str(raw["market"]),
            report_as_of=report_as_of,
        )
        if actual is None:
            continue
        close = closing_line(
            closes.get((int(raw["game_id"]), int(raw["player_id"]), str(raw["market"])), {})
        )
        naive = _naive_mean(
            inputs.stats,
            player_id=int(raw["player_id"]),
            market=str(raw["market"]),
            game_id=int(raw["game_id"]),
            tip=tip,
            as_of=snap_as_of,
        )
        scored.append(
            ScoredRow(
                game_id=int(raw["game_id"]),
                player_id=int(raw["player_id"]),
                market=str(raw["market"]),
                snapshot_point=str(raw["snapshot_point"]),
                season=FORWARD_SEASON,
                tip_utc=tip,
                as_of=snap_as_of,
                game_date_et=game["game_date_et"],
                line=float(line),
                actual=float(actual),
                prediction=float(raw["prediction"]),
                naive=float(naive),
                close_line=close,
            )
        )
    return tuple(scored)


def build_forward_report(
    rows: Sequence[object],
    market_gate: Mapping[tuple[str, str], Mapping[str, Any]],
    *,
    as_of: datetime,
    missing: Mapping[str, Any],
    seed: int = 0,
) -> dict[str, Any]:
    """Return the 40-cell forward report. Pass/fail comes from ``market_gate``."""
    grouped: dict[tuple[str, str], list[object]] = {key: [] for key in gate_combos()}
    for row in rows:
        key = (str(row.market), str(row.snapshot_point))
        if key not in grouped:
            raise ValueError(f"unknown combo {key}")
        grouped[key].append(row)
    cells = []
    missing_gate = 0
    for market, point in gate_combos():
        combo_rows = grouped[(market, point)]
        score = score_combo(combo_rows, seed=seed)
        clv = score_clv(combo_rows)
        stored = market_gate.get((market, point))
        if stored is None:
            missing_gate += 1
            passed = None
            gate_n = None
            gate_hit_rate = None
            gate_decided_at = None
        else:
            passed = bool(stored["passed"])
            gate_n = int(stored["n"])
            gate_hit_rate = stored["hit_rate"]
            decided = stored["decided_at"]
            gate_decided_at = _iso(decided) if isinstance(decided, datetime) else str(decided)
        cells.append(
            {
                "market": market,
                "snapshot_point": point,
                "passed": passed,
                "gate_n": gate_n,
                "gate_hit_rate": gate_hit_rate,
                "gate_decided_at": gate_decided_at,
                "n": int(score.n),
                "n_decided": int(score.n_decided),
                "n_push": int(score.n_push),
                "n_equal_line": int(score.n_equal_line),
                "hit_rate": score.hit_rate,
                "ci_low": float(score.ci_low),
                "mae": score.mae,
                "naive_mae": score.naive_mae,
                "mean_clv": clv.mean_clv,
                "share_positive_clv": clv.share_positive,
                "n_clv": int(clv.n_clv),
                "n_missing_close": int(clv.n_missing_close),
            }
        )
    missing_out = dict(missing)
    missing_out["n_missing_market_gate"] = missing_gate
    return {
        "season": FORWARD_SEASON,
        "as_of": _iso(as_of),
        "sample": False,
        "cells": cells,
        "missing": missing_out,
    }


def refresh_forward_report(
    conn: Any,
    *,
    output_dir: Path | str,
    as_of: datetime,
    seed: int = 0,
) -> dict[str, str]:
    """Rebuild the 2026-27 report for ``as_of`` and replace that day's history row."""
    as_of_utc = _require_aware(as_of)
    inputs = load_forward_inputs(conn, as_of=as_of_utc)
    rows = assemble_forward_rows(inputs, as_of=as_of_utc)
    gate = load_latest_market_gate(conn)
    missing = dict(inputs.missing)
    missing["n_missing_market_gate"] = sum(1 for key in gate_combos() if key not in gate)
    report = build_forward_report(rows, gate, as_of=as_of_utc, missing=missing, seed=seed)
    return write_forward_outputs(output_dir, report, as_of=as_of_utc)


def write_forward_outputs(
    output_dir: Path | str,
    report: Mapping[str, Any],
    *,
    as_of: datetime,
) -> dict[str, str]:
    """Write the current report, evidence, and idempotent daily history."""
    directory = Path(output_dir).resolve()
    _reject_site_output(directory)
    directory.mkdir(parents=True, exist_ok=True)
    report_path = directory / REPORT_NAME
    evidence_path = directory / EVIDENCE_NAME
    history_path = directory / HISTORY_NAME
    report_path.write_text(
        json.dumps(report, indent=2, default=_json_default) + "\n", encoding="utf-8"
    )
    evidence = {
        "season": FORWARD_SEASON,
        "as_of": _iso(as_of),
        "n_definition": "recommendations",
        "prediction_equals_line": "excluded from recommendations and counted",
        "push": "actual equals the line; left out of hit rate",
        "ci_method": "date-clustered bootstrap ci_low from models.metrics, no Holm correction",
        "close_definition": "latest available pre-tip median; 1h is the last snapshot",
        "pass_fail": "stored market_gate decision for the same market and snapshot",
        "missing": report["missing"],
        "combos": list(report["cells"]),
    }
    evidence_path.write_text(
        json.dumps(evidence, indent=2, default=_json_default) + "\n", encoding="utf-8"
    )
    history = _read_history(history_path)
    day_key = as_of.astimezone(UTC).date().isoformat()
    days = [day for day in history["days"] if day.get("as_of_date") != day_key]
    days.append(
        {
            "as_of_date": day_key,
            "as_of": _iso(as_of),
            "cells": list(report["cells"]),
            "missing": report["missing"],
        }
    )
    days.sort(key=lambda day: str(day["as_of_date"]))
    history_path.write_text(
        json.dumps({"season": FORWARD_SEASON, "days": days}, indent=2, default=_json_default)
        + "\n",
        encoding="utf-8",
    )
    return {
        "report_path": str(report_path),
        "evidence_path": str(evidence_path),
        "history_path": str(history_path),
    }


def _load_predictions(conn: Any, game_ids: Sequence[int]) -> list[dict[str, Any]]:
    if not game_ids:
        return []
    rows = conn.execute(
        """
        SELECT game_id, player_id, market, snapshot_point, tip_utc, as_of,
               prediction, line, status
        FROM prediction_snapshots
        WHERE game_id = ANY(%(game_ids)s)
          AND status = 'active'
        ORDER BY game_id, player_id, market, snapshot_point
        """,
        {"game_ids": list(game_ids)},
    ).fetchall()
    return [dict(row) for row in rows]


def _load_medians(conn: Any, game_ids: Sequence[int]) -> list[dict[str, Any]]:
    if not game_ids:
        return []
    rows = conn.execute(
        """
        SELECT game_id, player_id, market, snapshot_point, tip_utc, line, available_at
        FROM odds_median
        WHERE game_id = ANY(%(game_ids)s)
          AND available_at < tip_utc
        ORDER BY game_id, player_id, market, snapshot_point
        """,
        {"game_ids": list(game_ids)},
    ).fetchall()
    return [dict(row) for row in rows]


def _load_stats(conn: Any) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT pgs.game_id, pgs.player_id, pgs.game_date_et, pgs."min" AS minutes,
               pgs.pts, pgs.reb, pgs.ast, pgs.fg3m, pgs.stl, pgs.blk,
               pgs.available_at, g.tip_utc, g.season, g.available_at AS game_available_at
        FROM player_game_stats pgs
        JOIN games g ON g.game_id = pgs.game_id
        ORDER BY g.tip_utc, pgs.game_id, pgs.player_id
        """
    ).fetchall()
    return [dict(row) for row in rows]


def _missing_counts(
    *,
    games: Sequence[Mapping[str, Any]],
    predictions: Sequence[Mapping[str, Any]],
    medians: Sequence[Mapping[str, Any]],
    stats: Sequence[Mapping[str, Any]],
    as_of: datetime,
    n_gate: int,
) -> dict[str, Any]:
    started = [game for game in games if _as_utc(game["tip_utc"]) <= as_of]
    pred_keys = {
        (
            int(row["game_id"]),
            int(row["player_id"]),
            str(row["market"]),
            str(row["snapshot_point"]),
        )
        for row in predictions
    }
    pick_lines, _closes = _line_maps(medians)
    stats_by_key = {(int(row["game_id"]), int(row["player_id"])): row for row in stats}
    n_missing_prediction = 0
    n_missing_line = 0
    n_missing_result = 0
    visible_players: dict[int, set[int]] = {}
    for row in stats:
        if _as_utc(row["available_at"]) > as_of:
            continue
        visible_players.setdefault(int(row["game_id"]), set()).add(int(row["player_id"]))
    for game in started:
        game_id = int(game["game_id"])
        tip = _as_utc(game["tip_utc"])
        players = set(visible_players.get(game_id, ()))
        for raw in predictions:
            if int(raw["game_id"]) == game_id:
                players.add(int(raw["player_id"]))
        for player_id in sorted(players):
            for market in MARKETS:
                for point in SNAPSHOT_POINTS:
                    snap_as_of = tip - timedelta(hours=SNAPSHOT_HOURS[point])
                    if snap_as_of > as_of:
                        continue
                    key = (game_id, player_id, market, point)
                    if key not in pred_keys:
                        n_missing_prediction += 1
                        continue
    for raw in predictions:
        game = next((item for item in games if int(item["game_id"]) == int(raw["game_id"])), None)
        if game is None:
            continue
        tip = _as_utc(game["tip_utc"])
        snap_as_of = _as_utc(raw["as_of"])
        if snap_as_of > as_of or snap_as_of >= tip:
            continue
        line = _pick_line(raw, pick_lines, snap_as_of, tip)
        if line is None:
            n_missing_line += 1
            continue
        actual = _actual_at(
            stats_by_key.get((int(raw["game_id"]), int(raw["player_id"]))),
            market=str(raw["market"]),
            report_as_of=as_of,
        )
        if actual is None:
            n_missing_result += 1
    parts = []
    if not started:
        parts.append("no 2026-27 games have tipped by this as_of")
    if n_missing_prediction:
        parts.append(f"predictions missing: {n_missing_prediction}")
    if n_missing_line:
        parts.append(f"recorded lines missing: {n_missing_line}")
    if n_missing_result:
        parts.append(f"results missing: {n_missing_result}")
    if not parts:
        parts.append("none")
    return {
        "n_games": len(started),
        "n_missing_prediction": n_missing_prediction,
        "n_missing_line": n_missing_line,
        "n_missing_result": n_missing_result,
        "n_missing_market_gate": n_gate,
        "detail": "; ".join(parts),
    }


def _line_maps(
    medians: Sequence[Mapping[str, Any]],
) -> tuple[
    dict[tuple[int, int, str, str], list[dict[str, Any]]],
    dict[tuple[int, int, str], dict[str, float]],
]:
    by_snapshot: dict[tuple[int, int, str, str], list[dict[str, Any]]] = {}
    closes: dict[tuple[int, int, str], dict[str, float]] = {}
    for row in medians:
        snap_key = (
            int(row["game_id"]),
            int(row["player_id"]),
            str(row["market"]),
            str(row["snapshot_point"]),
        )
        by_snapshot.setdefault(snap_key, []).append(dict(row))
        close_key = (int(row["game_id"]), int(row["player_id"]), str(row["market"]))
        closes.setdefault(close_key, {})[str(row["snapshot_point"])] = float(row["line"])
    return by_snapshot, closes


def _pick_line(
    raw: Mapping[str, Any],
    pick_lines: Mapping[tuple[int, int, str, str], Sequence[Mapping[str, Any]]],
    snap_as_of: datetime,
    tip: datetime,
) -> float | None:
    stored = raw.get("line")
    if stored is not None:
        return float(stored)
    key = (
        int(raw["game_id"]),
        int(raw["player_id"]),
        str(raw["market"]),
        str(raw["snapshot_point"]),
    )
    visible = [
        row
        for row in pick_lines.get(key, ())
        if _as_utc(row["available_at"]) <= snap_as_of and _as_utc(row["available_at"]) < tip
    ]
    if not visible:
        return None
    visible.sort(key=lambda row: _as_utc(row["available_at"]))
    return float(visible[-1]["line"])


def _actual_at(
    stat: Mapping[str, Any] | None,
    *,
    market: str,
    report_as_of: datetime | None,
) -> float | None:
    if stat is None:
        return None
    if report_as_of is not None and _as_utc(stat["available_at"]) > report_as_of:
        return None
    if float(stat["minutes"]) == 0.0:
        return None
    total = 0.0
    for name in MARKET_COMPONENTS[market]:
        value = stat[name]
        if value is None:
            return None
        total += float(value)
    return total


def _naive_mean(
    stats: Sequence[Mapping[str, Any]],
    *,
    player_id: int,
    market: str,
    game_id: int,
    tip: datetime,
    as_of: datetime,
) -> float:
    prior: list[tuple[datetime, int, float]] = []
    components = MARKET_COMPONENTS[market]
    for row in stats:
        if int(row["player_id"]) != player_id:
            continue
        if int(row["game_id"]) == game_id:
            continue
        prior_tip = _as_utc(row["tip_utc"])
        if not prior_tip < tip:
            continue
        if _as_utc(row["available_at"]) > as_of:
            continue
        if float(row["minutes"]) <= 0:
            continue
        total = 0.0
        missing_component = False
        for name in components:
            value = row[name]
            if value is None:
                missing_component = True
                break
            total += float(value)
        if missing_component:
            continue
        prior.append((prior_tip, int(row["game_id"]), total))
    prior.sort()
    return mean([value for _tip, _gid, value in prior], 10)


def _read_history(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"season": FORWARD_SEASON, "days": []}
    payload = json.loads(path.read_text(encoding="utf-8"))
    days = payload.get("days") if isinstance(payload, dict) else None
    if not isinstance(days, list):
        return {"season": FORWARD_SEASON, "days": []}
    return {"season": FORWARD_SEASON, "days": days}


def _require_aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(UTC)


def _as_utc(value: object) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)
    text = str(value).replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    return _as_utc(parsed)


def _json_default(value: object) -> object:
    if isinstance(value, datetime):
        return _iso(value)
    raise TypeError(f"cannot serialize {type(value)!r}")
