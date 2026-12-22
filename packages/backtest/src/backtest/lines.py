"""Load historical median lines from Postgres or from raw snapshot JSON.

Raw files store bookmakers at ``body.data.bookmakers``. Parsing uses
``odds_history.importer.parse_snapshot``. The median uses
``odds_history.median_builder`` and ``db.median``, not a new median.
A group with no BDL-overlap book is skipped, matching
``build_historical_medians``. A malformed snapshot is skipped. Both skips
are counted. Database lines are kept only when ``available_at`` is strictly
before ``tip_utc``. When the caller supplies stored tips, a raw snapshot
whose clock is after that tip is left out of the median. A clock equal to
the tip stays. A caller that cannot name the tip keeps every parsed snapshot.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from db.median import InsufficientBdlOverlap
from odds_history.importer import PropLineObservation, SnapshotParseError, parse_snapshot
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


@dataclass(frozen=True, slots=True)
class RawMedianLoad:
    """Medians from a raw batch, plus skipped-group and skipped-file counts."""

    medians: tuple[RawMedian, ...]
    n_skipped_no_overlap: int
    n_skipped_malformed: int


def load_lines_from_db(conn: Any) -> list[dict[str, Any]]:
    """Return ``odds_median`` rows whose clock is strictly before tip."""
    rows = conn.execute(
        """
        SELECT game_id, player_id, market, snapshot_point, tip_utc,
               line, book_count, bdl_overlap_book_count, vendors, available_at
        FROM odds_median
        WHERE available_at < tip_utc
        ORDER BY game_id, player_id, market, snapshot_point, tip_utc
        """
    ).fetchall()
    return [dict(row) for row in rows]


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def medians_from_raw_payloads(
    payloads: Sequence[Mapping[str, Any]],
    *,
    game_ids: Mapping[str, int],
    player_ids: Mapping[str, int],
    tip_utc_by_game: Mapping[int, datetime] | None = None,
) -> RawMedianLoad:
    """Parse raw snapshots and median each game, player, market, and point.

    ``tip_utc_by_game`` drops a snapshot whose clock is after the stored tip.
    Omit it when the stored tip is unknown.
    """
    grouped: dict[tuple[int, int, str, str], list[PropLineObservation]] = {}
    skipped_malformed = 0
    for payload in payloads:
        try:
            parsed = parse_snapshot(payload, source="memory")
        except (SnapshotParseError, ValueError, TypeError, KeyError):
            skipped_malformed += 1
            continue
        game_id = game_ids.get(parsed.event_id)
        if game_id is None:
            continue
        if tip_utc_by_game is not None:
            tip = tip_utc_by_game.get(game_id)
            if tip is not None and _as_utc(parsed.available_at) > _as_utc(tip):
                continue
        for observation in parsed.observations:
            player_id = player_ids.get(observation.player_name)
            if player_id is None:
                continue
            resolved = replace(observation, game_id=game_id, player_id=player_id)
            key = (game_id, player_id, resolved.market, resolved.snapshot_point)
            grouped.setdefault(key, []).append(resolved)
    medians: list[RawMedian] = []
    skipped_overlap = 0
    for (game_id, player_id, market, point), observations in grouped.items():
        try:
            result = median_for_observations(observations)
        except (InsufficientBdlOverlap, ValueError):
            skipped_overlap += 1
            continue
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
    return RawMedianLoad(
        medians=tuple(medians),
        n_skipped_no_overlap=skipped_overlap,
        n_skipped_malformed=skipped_malformed,
    )
