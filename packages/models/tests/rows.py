"""In-memory labeled rows for model tests that do not need Postgres."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta

from features.contract import FEATURE_NAMES, MARKET_COMPONENTS

from models import LabeledRow


def zero_features(mean_10: float = 0.0) -> dict[str, float]:
    """Return FEATURE_NAMES in order, with the 10-game mean set."""
    features = {name: 0.0 for name in FEATURE_NAMES}
    features["player_target_mean_10"] = mean_10
    return features


def labeled_row(
    *,
    game_id: int = 1,
    player_id: int = 101,
    market: str = "pts",
    snapshot_point: str = "12h",
    season: str = "2023-24",
    game_date_et: date | None = None,
    line: float = 10.5,
    actual: float = 12.0,
    minutes: float = 30.0,
    features: Mapping[str, float] | None = None,
    component_features: Mapping[str, Mapping[str, float]] | None = None,
    components: Mapping[str, float] | None = None,
) -> LabeledRow:
    """Build one labeled row. Dates default to a unique tip from ``game_id``."""
    day = game_date_et or date(2023, 11, 1) + timedelta(days=game_id)
    tip = datetime(day.year, day.month, day.day, 23, 0, tzinfo=UTC)
    parts = dict(components) if components is not None else {market: actual}
    return LabeledRow(
        game_id=game_id,
        player_id=player_id,
        market=market,
        snapshot_point=snapshot_point,
        season=season,
        tip_utc=tip,
        as_of=tip - timedelta(hours=12),
        game_date_et=day,
        line=line,
        actual=actual,
        minutes=minutes,
        features=dict(features) if features is not None else zero_features(actual),
        component_features={
            name: dict(values) for name, values in (component_features or {}).items()
        },
        components=parts,
    )


def signal_rows(
    n: int = 8,
    *,
    market: str = "pts",
    season: str = "2023-24",
    snapshot_points: Sequence[str] = ("12h",),
    line: float = 10.5,
) -> list[LabeledRow]:
    """Rows whose 10-game mean tracks the target, one date per game."""
    rows: list[LabeledRow] = []
    components = MARKET_COMPONENTS[market]
    for index in range(n):
        part_values = {name: float(index + 1 + offset) for offset, name in enumerate(components)}
        actual = float(sum(part_values.values()))
        comp_features = {
            name: zero_features(value) for name, value in part_values.items()
        }
        direct = zero_features(actual)
        for snapshot_point in snapshot_points:
            rows.append(
                labeled_row(
                    game_id=index + 1,
                    market=market,
                    snapshot_point=snapshot_point,
                    season=season,
                    line=line,
                    actual=actual,
                    features=direct,
                    component_features=comp_features if len(components) > 1 else {},
                    components=part_values,
                )
            )
    return rows
