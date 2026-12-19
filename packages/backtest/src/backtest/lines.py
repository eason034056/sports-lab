"""Load historical median lines from Postgres or from raw snapshot JSON.

Raw files store bookmakers at ``body.data.bookmakers``. Parsing uses
``odds_history.importer.parse_snapshot``. The median uses
``odds_history.median_builder`` and ``db.median``, not a new median.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

from odds_history.importer import PropLineObservation, parse_snapshot
from odds_history.median_builder import median_for_observations


@dataclass(frozen=True, slots=True)
class RawMedian:
    """One median built from a raw snapshot, with the observations that fed it."""

    game_id: int
    player_id: int
    market: str
    snapshot_point: str
    line: Decimal
    observations: tuple[PropLineObservation, ...]


def load_lines_from_db(conn: Any) -> list[dict[str, Any]]:
    """Return every ``odds_median`` row as a dict."""
    rows = conn.execute(
        """
        SELECT game_id, player_id, market, snapshot_point, tip_utc,
               line, book_count, bdl_overlap_book_count, vendors, available_at
        FROM odds_median
        ORDER BY game_id, player_id, market, snapshot_point, tip_utc
        """
    ).fetchall()
    return [dict(row) for row in rows]


def medians_from_raw_payloads(
    payloads: Sequence[Mapping[str, Any]],
    *,
    game_ids: Mapping[str, int],
    player_ids: Mapping[str, int],
) -> list[RawMedian]:
    """Parse raw snapshots and median each game, player, market, and point."""
    grouped: dict[tuple[int, int, str, str], list[PropLineObservation]] = {}
    for payload in payloads:
        parsed = parse_snapshot(payload, source="memory")
        game_id = game_ids.get(parsed.event_id)
        if game_id is None:
            continue
        for observation in parsed.observations:
            player_id = player_ids.get(observation.player_name)
            if player_id is None:
                continue
            resolved = replace(observation, game_id=game_id, player_id=player_id)
            key = (game_id, player_id, resolved.market, resolved.snapshot_point)
            grouped.setdefault(key, []).append(resolved)
    medians: list[RawMedian] = []
    for (game_id, player_id, market, point), observations in grouped.items():
        result = median_for_observations(observations)
        medians.append(
            RawMedian(
                game_id=game_id,
                player_id=player_id,
                market=market,
                snapshot_point=point,
                line=result.line,
                observations=tuple(observations),
            )
        )
    return medians
