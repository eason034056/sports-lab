"""Record one claimed snapshot's live over/under props and the cross-book median.

``_main_book_line`` is ``db.median.select_main_line``. ``cross_book_median``
is ``db.median.main_ou_median`` after that same pick. An even count of books
averages the two middle lines and rounds half up, so 24.75 becomes the whole
number ``25.0``. That whole number is a push line: the result can land on it.

Rows are written to ``prop_line_observations``. The primary key includes
``line`` and ``tip_utc``. A second run of the same point updates that key.
Consensus rows are written to ``odds_median``. A market that is missing, or
a payload whose ``data`` is empty, leaves that market out and does not raise.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from typing import Any

from db.constants import MARKETS, SNAPSHOT_POINTS
from db.median import (
    InsufficientBdlOverlap,
    MainOuMedian,
    VendorQuote,
    even_vig_distance,
    main_ou_median,
    select_main_line,
    select_main_quote,
)
from odds_history.books import classify_bookmaker
from odds_history.importer import legal_american, parse_line, parse_utc
from odds_history.median_builder import HistoricalMedian, persist_medians

# Documented full-game prop_type values. Quarter, first-three-minute, and
# achievement props are not in this map, so they are left out.
PROP_TYPES: dict[str, str] = {
    "points": "pts",
    "rebounds": "reb",
    "assists": "ast",
    "threes": "fg3m",
    "steals": "stl",
    "blocks": "blk",
    "points_rebounds": "pr",
    "points_assists": "pa",
    "rebounds_assists": "ra",
    "points_rebounds_assists": "pra",
}


@dataclass(frozen=True)
class SnapshotJob:
    """One item from the ``SNAPSHOT_BATCH`` object the dispatcher sends."""

    game_id: int
    tip_utc: datetime
    point: str
    claim_key: str
    target_at: datetime


@dataclass(frozen=True)
class LiveObservation:
    """One over/under rung to store for this snapshot point."""

    game_id: int
    player_id: int
    market: str
    vendor: str
    line: Decimal
    tip_utc: datetime
    snapshot_point: str
    over_odds: int | None
    under_odds: int | None
    observed_at: datetime
    bdl_updated_at: datetime | None
    bdl_overlap: bool
    available_at: datetime


@dataclass(frozen=True)
class RecordResult:
    """How many observation and consensus rows this point holds after the write."""

    observations: int
    medians: int


def _main_book_line(quotes: Sequence[VendorQuote]) -> Decimal:
    """Return one sportsbook's main line.

    This is ``select_main_line``. Two-sided prices win, then the price closest
    to even money after the vig is removed, then the lower line. Call it with
    every rung that book posted for one player and market.
    """
    return select_main_line(quotes)


def cross_book_median(quotes: Sequence[VendorQuote]) -> MainOuMedian:
    """Median one main line from each book.

    ``_main_book_line`` picks the rung. ``main_ou_median`` then keeps overlap
    books, averages an even count, and rounds half up to the next 0.5. A
    non-overlap book with no legal price is left out. An overlap book with no
    legal price raises, which is the same rule as ``main_ou_median``.
    """
    grouped: dict[str, list[VendorQuote]] = {}
    for quote in quotes:
        grouped.setdefault(quote.vendor, []).append(quote)
    chosen: list[VendorQuote] = []
    for group in grouped.values():
        try:
            line = _main_book_line(group)
        except ValueError:
            if any(quote.bdl_overlap for quote in group):
                raise
            continue
        picked = select_main_quote(group)
        if picked.line != line:
            raise RuntimeError("main book line disagreed with the selected quote")
        chosen.append(picked)
    return main_ou_median(chosen)


def parse_live_props(
    payload: object,
    *,
    game_id: int,
    tip_utc: datetime,
    snapshot_point: str,
    available_at: datetime,
) -> tuple[LiveObservation, ...]:
    """Turn a live props payload into over/under rows for the ten full-game markets.

    ``payload`` may be the documented ``{"data", "meta"}`` object or the
    ``data`` list itself. ``data: null`` and ``data: []`` return no rows.
    Milestone rows, partial-game props, and a market that is not in the
    payload are skipped. Two rungs with the same primary key keep the price
    closer to even money.
    """
    if snapshot_point not in SNAPSHOT_POINTS:
        raise ValueError(f"unknown snapshot point {snapshot_point}")
    chosen: dict[tuple[int, str, str, Decimal], LiveObservation] = {}
    for item in _prop_items(payload):
        row = _observation(
            item,
            game_id=game_id,
            tip_utc=tip_utc,
            snapshot_point=snapshot_point,
            available_at=available_at,
        )
        if row is None:
            continue
        key = (row.player_id, row.market, row.vendor, row.line)
        current = chosen.get(key)
        if current is None or _rank(row) < _rank(current):
            chosen[key] = row
    return tuple(chosen.values())


def record_snapshot(
    conn: Any,
    job: SnapshotJob,
    payload: object,
    *,
    now: datetime,
) -> RecordResult:
    """Upsert this point's ladder and replace its consensus rows.

    Players that are not in ``players`` are skipped. The write does not
    commit. A second call with the same point updates prices and deletes a
    line or market that the new payload no longer contains.
    """
    if job.point not in SNAPSHOT_POINTS:
        raise ValueError(f"unknown snapshot point {job.point}")
    parsed = parse_live_props(
        payload,
        game_id=job.game_id,
        tip_utc=job.tip_utc,
        snapshot_point=job.point,
        available_at=now,
    )
    known = _known_players(conn, [row.player_id for row in parsed])
    rows = [row for row in parsed if row.player_id in known]
    for row in rows:
        _upsert_observation(conn, row)
    _delete_stale_observations(conn, job, rows)
    medians = _medians(rows, job, now)
    persist_medians(conn, medians)
    _delete_stale_medians(conn, job, medians)
    return RecordResult(
        observations=_count(conn, "prop_line_observations", job),
        medians=_count(conn, "odds_median", job),
    )


def _prop_items(payload: object) -> list[Mapping[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, Mapping)]
    if isinstance(payload, Mapping):
        data = payload.get("data", [])
        if data is None:
            return []
        if not isinstance(data, list):
            raise ValueError("player prop data was not a list")
        return [item for item in data if isinstance(item, Mapping)]
    raise ValueError("player prop payload was not an object")


def _observation(
    item: Mapping[str, Any],
    *,
    game_id: int,
    tip_utc: datetime,
    snapshot_point: str,
    available_at: datetime,
) -> LiveObservation | None:
    if _as_int(item.get("game_id")) != game_id:
        return None
    player_id = _as_int(item.get("player_id"))
    if player_id is None:
        return None
    market = PROP_TYPES.get(item.get("prop_type"))  # type: ignore[arg-type]
    if market not in MARKETS:
        return None
    market_body = item.get("market")
    if not isinstance(market_body, Mapping) or market_body.get("type") != "over_under":
        return None
    line = parse_line(item.get("line_value"))
    if line is None:
        return None
    over_odds = legal_american(market_body.get("over_odds"))
    under_odds = legal_american(market_body.get("under_odds"))
    if over_odds is None and under_odds is None:
        return None
    vendor_raw = item.get("vendor")
    if not isinstance(vendor_raw, str) or not vendor_raw.strip():
        return None
    vendor, overlap = classify_bookmaker(vendor_raw, None)
    if not vendor:
        return None
    updated = parse_utc(item.get("updated_at"))
    return LiveObservation(
        game_id=game_id,
        player_id=player_id,
        market=market,
        vendor=vendor,
        line=line,
        tip_utc=tip_utc,
        snapshot_point=snapshot_point,
        over_odds=over_odds,
        under_odds=under_odds,
        observed_at=updated or available_at,
        bdl_updated_at=updated,
        bdl_overlap=overlap,
        available_at=available_at,
    )


def _as_int(value: object) -> int | None:
    if type(value) is not int:
        return None
    return value


def _rank(row: LiveObservation) -> tuple[int, Fraction, Decimal]:
    """Lower rank wins when two API rows share a primary key.

    The order is the main-line order: a two-sided price, then the vig
    distance, then the line. The line is part of the key, so it only
    separates rows the caller has already grouped together.
    """
    quote = VendorQuote(
        vendor=row.vendor,
        line=row.line,
        over_odds=row.over_odds,
        under_odds=row.under_odds,
        bdl_overlap=row.bdl_overlap,
    )
    two_sided = 0 if row.over_odds is not None and row.under_odds is not None else 1
    try:
        distance = even_vig_distance(quote)
    except ValueError:
        distance = Fraction(2)
    return (two_sided, distance, row.line)


def _known_players(conn: Any, player_ids: Sequence[int]) -> set[int]:
    unique = sorted(set(player_ids))
    if not unique:
        return set()
    rows = conn.execute(
        "SELECT player_id FROM players WHERE player_id = ANY(%(player_ids)s)",
        {"player_ids": unique},
    ).fetchall()
    return {int(row["player_id"]) for row in rows}


def _upsert_observation(conn: Any, row: LiveObservation) -> None:
    conn.execute(
        """
        INSERT INTO prop_line_observations (
            game_id, player_id, market, vendor, line, tip_utc, snapshot_point,
            observed_at, over_odds, under_odds, bdl_updated_at, market_type,
            available_at
        ) VALUES (
            %(game_id)s, %(player_id)s, %(market)s, %(vendor)s, %(line)s,
            %(tip_utc)s, %(snapshot_point)s, %(observed_at)s, %(over_odds)s,
            %(under_odds)s, %(bdl_updated_at)s, 'over_under', %(available_at)s
        )
        ON CONFLICT (game_id, player_id, market, vendor, line, tip_utc, snapshot_point)
        DO UPDATE SET
            observed_at = EXCLUDED.observed_at,
            over_odds = EXCLUDED.over_odds,
            under_odds = EXCLUDED.under_odds,
            bdl_updated_at = EXCLUDED.bdl_updated_at,
            available_at = EXCLUDED.available_at
        """,
        {
            "game_id": row.game_id,
            "player_id": row.player_id,
            "market": row.market,
            "vendor": row.vendor,
            "line": row.line,
            "tip_utc": row.tip_utc,
            "snapshot_point": row.snapshot_point,
            "observed_at": row.observed_at,
            "over_odds": row.over_odds,
            "under_odds": row.under_odds,
            "bdl_updated_at": row.bdl_updated_at,
            "available_at": row.available_at,
        },
    )


def _delete_stale_observations(
    conn: Any, job: SnapshotJob, rows: Sequence[LiveObservation]
) -> None:
    _delete_stale(
        conn,
        """
        DELETE FROM prop_line_observations
        WHERE game_id = %(game_id)s
          AND snapshot_point = %(snapshot_point)s
          AND tip_utc = %(tip_utc)s
        """,
        """
        DELETE FROM prop_line_observations
        WHERE game_id = %(game_id)s
          AND snapshot_point = %(snapshot_point)s
          AND tip_utc = %(tip_utc)s
          AND (player_id, market, vendor, line) NOT IN (
              SELECT *
              FROM unnest(
                  %(player_ids)s::bigint[],
                  %(markets)s::text[],
                  %(vendors)s::text[],
                  %(lines)s::numeric[]
              )
          )
        """,
        job,
        {
            "player_ids": [row.player_id for row in rows],
            "markets": [row.market for row in rows],
            "vendors": [row.vendor for row in rows],
            "lines": [row.line for row in rows],
        },
        empty=not rows,
    )


def _delete_stale_medians(conn: Any, job: SnapshotJob, medians: Sequence[HistoricalMedian]) -> None:
    _delete_stale(
        conn,
        """
        DELETE FROM odds_median
        WHERE game_id = %(game_id)s
          AND snapshot_point = %(snapshot_point)s
          AND tip_utc = %(tip_utc)s
        """,
        """
        DELETE FROM odds_median
        WHERE game_id = %(game_id)s
          AND snapshot_point = %(snapshot_point)s
          AND tip_utc = %(tip_utc)s
          AND (player_id, market) NOT IN (
              SELECT *
              FROM unnest(%(player_ids)s::bigint[], %(markets)s::text[])
          )
        """,
        job,
        {
            "player_ids": [row.player_id for row in medians],
            "markets": [row.market for row in medians],
        },
        empty=not medians,
    )


def _delete_stale(
    conn: Any,
    clear_sql: str,
    keep_sql: str,
    job: SnapshotJob,
    keys: Mapping[str, list[Any]],
    *,
    empty: bool,
) -> None:
    params: dict[str, Any] = {
        "game_id": job.game_id,
        "snapshot_point": job.point,
        "tip_utc": job.tip_utc,
    }
    if empty:
        conn.execute(clear_sql, params)
        return
    params.update(keys)
    conn.execute(keep_sql, params)


def _medians(
    rows: Sequence[LiveObservation],
    job: SnapshotJob,
    now: datetime,
) -> list[HistoricalMedian]:
    grouped: dict[tuple[int, str], list[LiveObservation]] = {}
    for row in rows:
        grouped.setdefault((row.player_id, row.market), []).append(row)
    medians: list[HistoricalMedian] = []
    for (player_id, market), group in grouped.items():
        quotes = [
            VendorQuote(
                vendor=row.vendor,
                line=row.line,
                over_odds=row.over_odds,
                under_odds=row.under_odds,
                bdl_overlap=row.bdl_overlap,
            )
            for row in group
        ]
        try:
            result = cross_book_median(quotes)
        except (InsufficientBdlOverlap, ValueError):
            continue
        medians.append(
            HistoricalMedian(
                game_id=job.game_id,
                player_id=player_id,
                market=market,
                snapshot_point=job.point,
                tip_utc=job.tip_utc,
                line=result.line,
                book_count=result.book_count,
                bdl_overlap_book_count=result.bdl_overlap_book_count,
                vendors=result.vendors,
                available_at=now,
            )
        )
    return medians


def _count(conn: Any, table: str, job: SnapshotJob) -> int:
    if table not in {"prop_line_observations", "odds_median"}:
        raise ValueError(f"unsupported count table {table}")
    row = conn.execute(
        f"""
        SELECT count(*) AS n
        FROM {table}
        WHERE game_id = %(game_id)s
          AND snapshot_point = %(snapshot_point)s
          AND tip_utc = %(tip_utc)s
        """,
        {
            "game_id": job.game_id,
            "snapshot_point": job.point,
            "tip_utc": job.tip_utc,
        },
    ).fetchone()
    return int(row["n"])
