"""Build scored rows from predictions, snapshot medians, and the last-10 naive.

Each prediction is joined to the median for the same game, player, market,
and snapshot. The close is ``closing_line`` of every pre-tip median for that
game, player, and market. A prediction with no snapshot line is left out.
Only ``2025-26`` rows enter the gate. 2023-24 and 2024-25 select the model
and are not mixed into the exam. The pipeline then scores the 40 combos and
writes the gate files. It does not publish the site gate and does not
change ``gate_open``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from pathlib import Path

from backtest.clv import closing_line
from backtest.report import build_combo_results, write_gate_outputs
from backtest.rows import ScoredRow

LineKey = tuple[int, int, str, str]
GATE_SEASON = "2025-26"


def assemble_scored_rows(
    predictions: Sequence[Mapping[str, object] | object],
    lines: Mapping[LineKey, float],
) -> tuple[ScoredRow, ...]:
    """Join predictions to snapshot lines and attach the closing line."""
    by_market: dict[tuple[int, int, str], dict[str, float]] = {}
    for (game_id, player_id, market, point), line in lines.items():
        by_market.setdefault((int(game_id), int(player_id), str(market)), {})[str(point)] = float(
            line
        )
    scored: list[ScoredRow] = []
    for raw in predictions:
        row = raw if isinstance(raw, Mapping) else raw.__dict__
        game_id = int(row["game_id"])
        player_id = int(row["player_id"])
        market = str(row["market"])
        point = str(row["snapshot_point"])
        if str(row["season"]) != GATE_SEASON:
            continue
        key = (game_id, player_id, market, point)
        if key not in lines:
            continue
        closes = by_market.get((game_id, player_id, market), {})
        scored.append(
            ScoredRow(
                game_id=game_id,
                player_id=player_id,
                market=market,
                snapshot_point=point,
                season=str(row["season"]),
                tip_utc=_as_datetime(row["tip_utc"]),
                as_of=_as_datetime(row["as_of"]),
                game_date_et=_as_date(row["game_date_et"]),
                line=float(lines[key]),
                actual=float(row["actual"]),
                prediction=float(row["prediction"]),
                naive=float(row["naive"]),
                close_line=closing_line(closes),
            )
        )
    return tuple(scored)


def run_gate_pipeline(
    predictions: Sequence[Mapping[str, object] | object],
    lines: Mapping[LineKey, float],
    *,
    output_dir: Path | str,
    as_of: datetime,
    decided_at: datetime,
    conn: object | None = None,
    seed: int = 0,
) -> dict[str, str]:
    """Score assembled rows and write ``gate.json``, evidence, and ``market_gate``."""
    rows = assemble_scored_rows(predictions, lines)
    results = build_combo_results(rows, seed=seed)
    return write_gate_outputs(
        output_dir,
        results,
        as_of=as_of,
        decided_at=decided_at,
        conn=conn,
    )


def lines_from_medians(medians: Sequence[object]) -> dict[LineKey, float]:
    """Turn raw or database median rows into the assembler line map."""
    mapped: dict[LineKey, float] = {}
    for row in medians:
        if isinstance(row, Mapping):
            key = (
                int(row["game_id"]),
                int(row["player_id"]),
                str(row["market"]),
                str(row["snapshot_point"]),
            )
            mapped[key] = float(row["line"])
            continue
        key = (int(row.game_id), int(row.player_id), str(row.market), str(row.snapshot_point))
        mapped[key] = float(row.line)
    return mapped


def _as_datetime(value: object) -> datetime:
    if isinstance(value, datetime):
        return value
    text = str(value).replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return parsed


def _as_date(value: object) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    return date.fromisoformat(str(value))
