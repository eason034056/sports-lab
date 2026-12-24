"""Historical medians from over/under observations, using ``db.median``.

``main_ou_median`` keeps one main line per vendor, then medians the books
flagged ``bdl_overlap``. One overlap book is enough. An even count averages
the two middle lines and rounds half up to the nearest 0.5. Books outside the
nine-book overlap stay in ``book_count`` and do not move ``line``.
"""

from __future__ import annotations

import gc
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from db.median import InsufficientBdlOverlap, MainOuMedian, VendorQuote, main_ou_median
from psycopg.rows import dict_row

from .books import is_bdl_overlap_vendor
from .importer import PropLineObservation

# Games whose raw quotes are loaded, medianed, and committed together.
MEDIAN_GAME_BATCH_SIZE = 25

# Session temp table for one median upsert. Dropped and rebuilt so a re-run starts empty.
MEDIAN_STAGING_TABLE = "odds_median_import_stage"

_MEDIAN_UPSERT_SQL = """
INSERT INTO odds_median (
    game_id, player_id, market, snapshot_point, tip_utc,
    line, book_count, bdl_overlap_book_count, vendors, available_at
) VALUES (
    %(game_id)s, %(player_id)s, %(market)s, %(snapshot_point)s, %(tip_utc)s,
    %(line)s, %(book_count)s, %(bdl_overlap_book_count)s, %(vendors)s,
    %(available_at)s
)
ON CONFLICT (game_id, player_id, market, snapshot_point, tip_utc)
DO UPDATE SET
    line = EXCLUDED.line,
    book_count = EXCLUDED.book_count,
    bdl_overlap_book_count = EXCLUDED.bdl_overlap_book_count,
    vendors = EXCLUDED.vendors,
    available_at = EXCLUDED.available_at
"""


@dataclass(frozen=True)
class HistoricalMedian:
    """One row for ``odds_median``. ``line`` is the value ``main_ou_median`` returned."""

    game_id: int
    player_id: int
    market: str
    snapshot_point: str
    tip_utc: datetime
    line: Decimal
    book_count: int
    bdl_overlap_book_count: int
    vendors: tuple[str, ...]
    available_at: datetime


def quotes_for(observations: Sequence[PropLineObservation]) -> list[VendorQuote]:
    """One quote per observation. ``bdl_overlap`` is the book classification."""
    return [
        VendorQuote(
            vendor=row.vendor,
            line=row.line,
            over_odds=row.over_odds,
            under_odds=row.under_odds,
            bdl_overlap=row.bdl_overlap,
        )
        for row in observations
    ]


def median_for_observations(observations: Sequence[PropLineObservation]) -> MainOuMedian:
    """Run ``db.median.main_ou_median`` on these rungs.

    A group with no BDL-overlap book raises ``InsufficientBdlOverlap``.
    """
    return main_ou_median(quotes_for(observations))


def build_historical_medians(
    observations: Sequence[PropLineObservation],
) -> list[HistoricalMedian]:
    """Group resolved rows by game, player, market, and snapshot point.

    Rows without a game id, a player id, or a tip are skipped. A group with no
    overlap book is skipped. ``available_at`` is the latest snapshot clock among
    the quotes in the group. A line that uses an 11:00 quote and a 12:00 quote
    is knowable at 12:00.
    """
    grouped: dict[tuple[int, int, str, str], list[PropLineObservation]] = {}
    for row in observations:
        if row.game_id is None or row.player_id is None or row.commence_time is None:
            continue
        key = (row.game_id, row.player_id, row.market, row.snapshot_point)
        grouped.setdefault(key, []).append(row)
    medians: list[HistoricalMedian] = []
    for (game_id, player_id, market, point), rows in grouped.items():
        try:
            result = median_for_observations(rows)
        except (InsufficientBdlOverlap, ValueError):
            continue
        medians.append(
            HistoricalMedian(
                game_id=game_id,
                player_id=player_id,
                market=market,
                snapshot_point=point,
                tip_utc=rows[0].commence_time,
                line=result.line,
                book_count=result.book_count,
                bdl_overlap_book_count=result.bdl_overlap_book_count,
                vendors=result.vendors,
                available_at=max(row.available_at for row in rows),
            )
        )
    return medians


def _as_decimal(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _observation_from_row(row: Mapping[str, Any]) -> PropLineObservation:
    vendor = str(row["vendor"])
    available = row["available_at"]
    return PropLineObservation(
        season="",
        event_id="",
        snapshot_point=str(row["snapshot_point"]),
        market=str(row["market"]),
        vendor=vendor,
        vendor_key="",
        player_name="",
        line=_as_decimal(row["line"]),
        over_odds=row["over_odds"],
        under_odds=row["under_odds"],
        available_at=available,
        observed_at=row.get("observed_at") or available,
        bdl_overlap=is_bdl_overlap_vendor(vendor),
        game_id=row["game_id"],
        player_id=row["player_id"],
        commence_time=row["tip_utc"],
    )


def rebuild_medians(
    conn: Any,
    *,
    game_ids: Sequence[int] | None = None,
) -> list[HistoricalMedian]:
    """Recompute medians from ``odds_raw`` for the given games, or for every game.

    Overlap is decided from the stored vendor name, so a re-run does not need
    the original JSON. Non-overlap names such as BetMGM stay out of ``line``.
    """
    sql = """
        SELECT r.game_id, r.player_id, r.market, r.vendor, r.line,
               r.over_odds, r.under_odds, r.snapshot_point,
               r.available_at, r.observed_at, g.tip_utc
        FROM odds_raw r
        JOIN games g ON g.game_id = r.game_id
    """
    params: dict[str, Any] = {}
    if game_ids is not None:
        unique = sorted(set(game_ids))
        if not unique:
            return []
        sql += " WHERE r.game_id = ANY(%(game_ids)s)"
        params["game_ids"] = unique
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
    return build_historical_medians([_observation_from_row(row) for row in rows])


def _supports_copy(conn: Any) -> bool:
    cursor_factory = getattr(conn, "cursor", None)
    if not callable(cursor_factory):
        return False
    cursor = cursor_factory()
    try:
        return callable(getattr(cursor, "copy", None))
    finally:
        closer = getattr(cursor, "close", None)
        if callable(closer):
            closer()


def _commit_if_supported(conn: Any) -> None:
    commit = getattr(conn, "commit", None)
    if callable(commit):
        commit()


def _median_params(median: HistoricalMedian) -> dict[str, Any]:
    return {
        "game_id": median.game_id,
        "player_id": median.player_id,
        "market": median.market,
        "snapshot_point": median.snapshot_point,
        "tip_utc": median.tip_utc,
        "line": median.line,
        "book_count": median.book_count,
        "bdl_overlap_book_count": median.bdl_overlap_book_count,
        "vendors": list(median.vendors),
        "available_at": median.available_at,
    }


def _median_copy_row(median: HistoricalMedian) -> tuple[Any, ...]:
    return (
        median.game_id,
        median.player_id,
        median.market,
        median.snapshot_point,
        median.tip_utc,
        median.line,
        median.book_count,
        median.bdl_overlap_book_count,
        list(median.vendors),
        median.available_at,
    )


def _reset_median_staging(conn: Any) -> None:
    conn.execute(f"DROP TABLE IF EXISTS {MEDIAN_STAGING_TABLE}")
    conn.execute(
        f"""
        CREATE TEMP TABLE {MEDIAN_STAGING_TABLE} (
            game_id bigint NOT NULL,
            player_id bigint NOT NULL,
            market text NOT NULL,
            snapshot_point text NOT NULL,
            tip_utc timestamptz NOT NULL,
            line numeric NOT NULL,
            book_count integer NOT NULL,
            bdl_overlap_book_count integer NOT NULL,
            vendors text[] NOT NULL,
            available_at timestamptz NOT NULL
        )
        """
    )


def _copy_medians(conn: Any, medians: Sequence[HistoricalMedian]) -> None:
    columns = (
        "game_id, player_id, market, snapshot_point, tip_utc, "
        "line, book_count, bdl_overlap_book_count, vendors, available_at"
    )
    with conn.cursor() as cur:
        with cur.copy(f"COPY {MEDIAN_STAGING_TABLE} ({columns}) FROM STDIN") as copy:
            for median in medians:
                copy.write_row(_median_copy_row(median))


def _persist_medians_copy(conn: Any, medians: Sequence[HistoricalMedian]) -> int:
    _reset_median_staging(conn)
    _copy_medians(conn, medians)
    cursor = conn.execute(
        f"""
        INSERT INTO odds_median (
            game_id, player_id, market, snapshot_point, tip_utc,
            line, book_count, bdl_overlap_book_count, vendors, available_at
        )
        SELECT
            game_id, player_id, market, snapshot_point, tip_utc,
            line, book_count, bdl_overlap_book_count, vendors, available_at
        FROM {MEDIAN_STAGING_TABLE}
        ON CONFLICT (game_id, player_id, market, snapshot_point, tip_utc)
        DO UPDATE SET
            line = EXCLUDED.line,
            book_count = EXCLUDED.book_count,
            bdl_overlap_book_count = EXCLUDED.bdl_overlap_book_count,
            vendors = EXCLUDED.vendors,
            available_at = EXCLUDED.available_at
        """
    )
    stored = int(cursor.rowcount or 0)
    if stored < 0:
        stored = len(medians)
    return stored


def _persist_medians_row_by_row(conn: Any, medians: Sequence[HistoricalMedian]) -> int:
    stored = 0
    for median in medians:
        cursor = conn.execute(_MEDIAN_UPSERT_SQL, _median_params(median))
        stored += cursor.rowcount
    return stored


def persist_medians(conn: Any, medians: Sequence[HistoricalMedian]) -> int:
    """Insert medians, or replace the line when the same key is imported again.

    ``odds_median`` is not append-only. The observation table is. Replacing the
    median keeps it equal to the rows that are actually stored. Postgres
    connections ``COPY`` into a temp staging table, then one upsert. Connections
    without ``COPY`` keep the row-by-row upsert.
    """
    if not medians:
        return 0
    if _supports_copy(conn):
        return _persist_medians_copy(conn, medians)
    return _persist_medians_row_by_row(conn, medians)


def _distinct_game_ids(conn: Any) -> list[int]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT DISTINCT game_id FROM odds_raw ORDER BY game_id")
        rows = cur.fetchall()
    ids: list[int] = []
    for row in rows:
        if isinstance(row, Mapping):
            ids.append(int(row["game_id"]))
        else:
            ids.append(int(row[0]))
    return ids


def rebuild_and_persist_medians(
    conn: Any,
    *,
    game_ids: Sequence[int] | None = None,
    batch_size: int | None = None,
) -> int:
    """Rebuild and store medians in committed chunks of ``batch_size`` games.

    ``game_ids is None`` reads every distinct ``odds_raw.game_id``. A provided
    list is deduplicated and sorted. An empty id list stores nothing. Each
    chunk queries at most ``batch_size`` games, upserts those medians, commits,
    logs progress, and drops the chunk from memory.
    """
    if batch_size is None:
        batch_size = MEDIAN_GAME_BATCH_SIZE
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    if game_ids is None:
        ids = _distinct_game_ids(conn)
    else:
        ids = sorted(set(game_ids))
    if not ids:
        return 0
    stored = 0
    chunk_count = (len(ids) + batch_size - 1) // batch_size
    for index, start in enumerate(range(0, len(ids), batch_size), start=1):
        chunk = ids[start : start + batch_size]
        medians = rebuild_medians(conn, game_ids=chunk)
        written = persist_medians(conn, medians)
        stored += written
        _commit_if_supported(conn)
        print(
            "odds_history: medians chunk "
            f"{index}/{chunk_count} (games {chunk[0]}..{chunk[-1]}, stored {written})",
            flush=True,
        )
        gc.collect()
        del medians
    return stored


def load_historical_medians(conn: Any) -> list[HistoricalMedian]:
    """Read ``odds_median`` back into ``HistoricalMedian`` rows."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT game_id, player_id, market, snapshot_point, tip_utc,
                   line, book_count, bdl_overlap_book_count, vendors, available_at
            FROM odds_median
            ORDER BY game_id, player_id, market, snapshot_point, tip_utc
            """
        )
        rows = cur.fetchall()
    loaded: list[HistoricalMedian] = []
    for row in rows:
        vendors = row["vendors"] or []
        loaded.append(
            HistoricalMedian(
                game_id=row["game_id"],
                player_id=row["player_id"],
                market=row["market"],
                snapshot_point=row["snapshot_point"],
                tip_utc=row["tip_utc"],
                line=_as_decimal(row["line"]),
                book_count=row["book_count"],
                bdl_overlap_book_count=row["bdl_overlap_book_count"],
                vendors=tuple(vendors),
                available_at=row["available_at"],
            )
        )
    return loaded
