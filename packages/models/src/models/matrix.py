"""Feature columns for a variant. The prop line never enters the matrix."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence

import numpy as np
from db.constants import SNAPSHOT_POINTS
from features.contract import FEATURE_NAMES, assert_line_free

from models.contract import VariantSpec

SNAPSHOT_HOURS: dict[str, float] = {"12h": 12.0, "6h": 6.0, "3h": 3.0, "1h": 1.0}
CONTEXT_COLUMNS: tuple[str, ...] = (
    "game_context_available",
    "game_spread_home",
    "game_total_points",
)


def feature_columns(variant: VariantSpec) -> tuple[str, ...]:
    """Column order for ``variant``. Pooled mode appends hours before tip.

    Game context, when requested, appends ``game_context_available``,
    ``game_spread_home``, and ``game_total_points``. Those names are checked
    with ``assert_line_free`` along with ``FEATURE_NAMES``.
    """
    columns = list(FEATURE_NAMES)
    if variant.time_point_mode == "pooled":
        columns.append("snapshot_hours_before_tip")
    if variant.include_game_context:
        columns.extend(CONTEXT_COLUMNS)
    assert_line_free(columns)
    return tuple(columns)


def feature_hash(names: Sequence[str]) -> str:
    """SHA-256 of the canonical JSON list of column names."""
    payload = json.dumps(list(names), separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def design_matrix(
    rows: Sequence[object],
    variant: VariantSpec,
    features_of,
    game_context: Mapping[int, Mapping[str, float]] | None,
) -> np.ndarray:
    """Build the float matrix used by ``fit`` and ``predict``.

    ``features_of(row)`` returns the base feature map. Its keys are checked
    before the snapshot or context columns are added. A missing game-context
    entry is ``0.0`` on every context column, with ``game_context_available``
    at ``0.0``.
    """
    columns = feature_columns(variant)
    assert_line_free(columns)
    matrix: list[list[float]] = []
    for row in rows:
        raw = dict(features_of(row))
        assert_line_free(raw.keys())
        if variant.time_point_mode == "pooled":
            try:
                raw["snapshot_hours_before_tip"] = SNAPSHOT_HOURS[row.snapshot_point]
            except KeyError as exc:
                allowed = ", ".join(SNAPSHOT_POINTS)
                raise ValueError(f"snapshot_point must be one of {allowed}") from exc
        if variant.include_game_context:
            available, spread, total = _context_values(row.game_id, game_context)
            raw["game_context_available"] = available
            raw["game_spread_home"] = spread
            raw["game_total_points"] = total
        values: list[float] = []
        for name in columns:
            try:
                number = float(raw[name])
            except KeyError as exc:
                raise ValueError(f"missing feature {name}") from exc
            if not math.isfinite(number):
                raise ValueError(f"feature {name} must be finite")
            values.append(number)
        matrix.append(values)
    if not matrix:
        return np.zeros((0, len(columns)), dtype=np.float64)
    return np.asarray(matrix, dtype=np.float64)


def _context_values(
    game_id: int,
    game_context: Mapping[int, Mapping[str, float]] | None,
) -> tuple[float, float, float]:
    if game_context is None or game_id not in game_context:
        return 0.0, 0.0, 0.0
    ctx = game_context[game_id]
    assert_line_free(ctx.keys())
    if "game_spread_home" not in ctx or "game_total_points" not in ctx:
        raise ValueError(
            f"game context for game {game_id} must include game_spread_home and game_total_points"
        )
    available = float(ctx.get("game_context_available", 1.0))
    spread = float(ctx["game_spread_home"])
    total = float(ctx["game_total_points"])
    if not all(math.isfinite(value) for value in (available, spread, total)):
        raise ValueError("game context values must be finite")
    return available, spread, total
