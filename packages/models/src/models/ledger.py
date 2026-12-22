"""Read and write ``experiment_ledger``.

``ladder_step`` stores the variant id. ``ewma`` stores the run metadata:
variant, market, hyperparameters, feature hash, train seasons, eval season,
and experiment id. ``split`` is ``walk_forward_val`` or ``holdout_test``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping

from psycopg.types.json import Jsonb

from models.contract import EXPERIMENT_SPLITS, require_family
from models.registry import _require_finite_metrics, json_ready

_COLUMNS = """
    run_id, family, ladder_step, ewma, half_life_years, split, metrics, created_at
"""


def record_experiment_run(
    conn,
    *,
    run_id: str,
    family: str,
    ladder_step: str | None,
    ewma: Mapping | None,
    half_life_years: float | None,
    split: str,
    metrics: Mapping,
) -> dict:
    """Insert one experiment run and return the stored row."""
    family = require_family(family)
    if split not in EXPERIMENT_SPLITS:
        raise ValueError(f"split must be one of {', '.join(EXPERIMENT_SPLITS)}, not {split}")
    if not run_id:
        raise ValueError("run_id is required")
    _require_half_life(half_life_years)
    _require_finite_metrics(metrics)
    if ewma is not None and not isinstance(ewma, Mapping):
        raise ValueError("ewma must be a mapping")
    try:
        conn.execute(
            """
            INSERT INTO experiment_ledger (
                run_id, family, ladder_step, ewma, half_life_years, split, metrics
            ) VALUES (
                %(run_id)s, %(family)s, %(ladder_step)s, %(ewma)s, %(half_life_years)s,
                %(split)s, %(metrics)s
            )
            """,
            {
                "run_id": run_id,
                "family": family,
                "ladder_step": ladder_step,
                "ewma": None if ewma is None else Jsonb(json_ready(ewma)),
                "half_life_years": half_life_years,
                "split": split,
                "metrics": Jsonb(json_ready(metrics)),
            },
        )
    except Exception as exc:
        if exc.__class__.__name__ == "UniqueViolation":
            raise ValueError(f"experiment run {run_id} is already recorded") from exc
        raise
    row = get_experiment_run(conn, run_id)
    if row is None:
        raise RuntimeError(f"experiment run {run_id} was not stored")
    return row


def get_experiment_run(conn, run_id: str) -> dict | None:
    """Return one experiment run, or ``None`` when ``run_id`` is absent."""
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM experiment_ledger WHERE run_id = %(run_id)s",
        {"run_id": run_id},
    ).fetchone()
    return None if row is None else _row_dict(row)


def list_experiment_runs(
    conn,
    *,
    split: str | None = None,
    experiment_id: str | None = None,
    market: str | None = None,
) -> list[dict]:
    """Return experiment runs, optionally filtered by split, experiment, or market."""
    if split is not None and split not in EXPERIMENT_SPLITS:
        raise ValueError(f"split must be one of {', '.join(EXPERIMENT_SPLITS)}, not {split}")
    rows = conn.execute(
        f"""
        SELECT {_COLUMNS}
        FROM experiment_ledger
        WHERE (%(split)s::text IS NULL OR split = %(split)s)
          AND (%(experiment_id)s::text IS NULL OR ewma->>'experiment_id' = %(experiment_id)s)
          AND (%(market)s::text IS NULL OR ewma->>'market' = %(market)s)
        ORDER BY run_id
        """,
        {"split": split, "experiment_id": experiment_id, "market": market},
    ).fetchall()
    return [_row_dict(row) for row in rows]


def count_holdout_runs(conn, *, experiment_id: str, market: str) -> int:
    """Count ``holdout_test`` rows for one experiment and market."""
    row = conn.execute(
        """
        SELECT count(*) AS n
        FROM experiment_ledger
        WHERE split = 'holdout_test'
          AND ewma->>'experiment_id' = %(experiment_id)s
          AND ewma->>'market' = %(market)s
        """,
        {"experiment_id": experiment_id, "market": market},
    ).fetchone()
    return int(row["n"])


def _require_half_life(value: float | None) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError("half_life_years must be finite")
    if not math.isfinite(float(value)):
        raise ValueError("half_life_years must be finite")


def _row_dict(row: Mapping) -> dict:
    return {
        "run_id": row["run_id"],
        "family": row["family"],
        "ladder_step": row["ladder_step"],
        "ewma": row["ewma"],
        "half_life_years": row["half_life_years"],
        "split": row["split"],
        "metrics": row["metrics"],
        "created_at": row["created_at"],
    }
