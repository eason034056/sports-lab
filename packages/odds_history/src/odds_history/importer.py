"""Read historical Odds API snapshots and append them to ``odds_raw``.

``odds_raw`` is the append-only prop-line table. Its primary key is the dedupe
key. Inserts use ``ON CONFLICT DO NOTHING``, so a second import does not update
or delete a row. Updates and deletes are what the append-only triggers reject.

``available_at`` and ``observed_at`` are the snapshot clock: ``body.timestamp``,
or ``visible_time`` when the body has no timestamp. ``requested_at`` is when
the downloader asked, and it is never stored as the observation time. A clock
after ``commence_time`` is not a pre-game row. One unreadable S3 object is a
``ParseIssue`` and the rest of the batch continues.

``run_import`` reads files in bounded batches so a full season does not sit in
memory. Mapped rows land in a temp staging table with ``COPY``, then one
``INSERT ... SELECT ... ON CONFLICT DO NOTHING`` appends them to ``odds_raw``.
Each file batch commits before the next batch starts. Medians rebuild in
committed chunks of ``MEDIAN_GAME_BATCH_SIZE`` games.
"""

from __future__ import annotations

import gc
import json
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from db.constants import MARKETS as CANONICAL_MARKETS
from psycopg.rows import dict_row

from .books import ODDS_API_MARKETS, classify_bookmaker, normalize_name

# The schema name for a prop-line observation. There is no separate table.
OBSERVATIONS_TABLE = "odds_raw"

# Files parsed, resolved, and staged together. Peak RAM stays near one batch.
IMPORT_FILE_BATCH_SIZE = 32

# Session temp table for one import. Dropped and rebuilt so a re-run starts empty.
STAGING_TABLE = "odds_raw_import_stage"

_POINT = re.compile(r"^(?:t-)?(12|6|3|1)h$", re.IGNORECASE)
_POINT_HOURS = {12, 6, 3, 1}

# Stored tips usually equal commence_time or sit 10 minutes earlier. Fifteen
# minutes covers that pair and the nearby -15..0 cluster, and stays short of
# the rare +20 minute shifts.
TIP_MATCH_TOLERANCE = timedelta(minutes=15)

# Odds API files use the city name. The teams table stores the short form.
_TEAM_NAME_ALIASES = {
    "los angeles clippers": "la clippers",
}


class SnapshotParseError(ValueError):
    """One file cannot be turned into a snapshot. The rest of the batch continues."""


class SourceNotFoundError(FileNotFoundError):
    """The local snapshot directory or file does not exist."""


class GamePlayerResolver(Protocol):
    """Map an Odds API event and a player description onto stored ids."""

    def resolve_game(
        self,
        *,
        event_id: str,
        commence_time: datetime | None,
        home_team: str,
        away_team: str,
        season: str,
    ) -> int | None:
        """Return ``games.game_id``, or None when the tip and teams do not match."""

    def resolve_player(self, *, name: str, game_id: int | None) -> int | None:
        """Return ``players.player_id``, or None when the name does not match."""


@dataclass(frozen=True)
class GameCandidate:
    """One game the matcher can choose. Loaded from Postgres or passed in tests."""

    game_id: int
    tip_utc: datetime
    season: str
    home_full_name: str
    home_abbreviation: str
    away_full_name: str
    away_abbreviation: str


@dataclass(frozen=True)
class PlayerCandidate:
    """One player the name matcher can choose."""

    player_id: int
    full_name: str
    first_name: str
    last_name: str


@dataclass(frozen=True)
class PropLineObservation:
    """One over/under rung from one book, before or after id resolution."""

    season: str
    event_id: str
    snapshot_point: str
    market: str
    vendor: str
    vendor_key: str
    player_name: str
    line: Decimal
    over_odds: int | None
    under_odds: int | None
    available_at: datetime
    observed_at: datetime
    bdl_overlap: bool
    bookmaker_updated_at: datetime | None = None
    game_id: int | None = None
    player_id: int | None = None
    home_team: str = ""
    away_team: str = ""
    commence_time: datetime | None = None


@dataclass(frozen=True)
class ParsedSnapshot:
    """One historical file after parsing, with zero or more over/under rows."""

    source: str
    season: str
    event_id: str
    snapshot_point: str
    available_at: datetime
    commence_time: datetime | None
    home_team: str
    away_team: str
    markets: tuple[str, ...]
    observations: tuple[PropLineObservation, ...]
    game_id: int | None = None


@dataclass(frozen=True)
class UnmappedEvent:
    """A snapshot whose tip and team names did not match one game."""

    season: str
    event_id: str
    snapshot_point: str
    home_team: str
    away_team: str
    commence_time: datetime | None
    reason: str


@dataclass(frozen=True)
class UnmappedPlayer:
    """A player description on a game that did match, with no player row."""

    season: str
    event_id: str
    snapshot_point: str
    player_name: str
    game_id: int | None
    reason: str


@dataclass(frozen=True)
class ParseIssue:
    """A file that was skipped. ``source`` is the path or the S3 key."""

    source: str
    message: str


@dataclass(frozen=True)
class ImportBatch:
    """Everything read from a directory or an S3 prefix."""

    snapshots: tuple[ParsedSnapshot, ...]
    observations: tuple[PropLineObservation, ...]
    unmapped_events: tuple[UnmappedEvent, ...]
    unmapped_players: tuple[UnmappedPlayer, ...]
    issues: tuple[ParseIssue, ...]
    resolved: bool


@dataclass(frozen=True)
class InsertResult:
    """How many observation rows were appended, skipped, or already stored."""

    inserted: int
    already_stored: int
    skipped_unmapped: int


@dataclass(frozen=True)
class ImportRun:
    """The batch plus the write counts from one ``run_import`` call."""

    batch: ImportBatch
    insert: InsertResult
    medians_stored: int
    snapshot_count: int = 0
    observation_count: int = 0


def parse_utc(value: object) -> datetime | None:
    """Parse an ISO-8601 instant as UTC. Naive values are read as UTC."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def canonical_snapshot_point(value: object) -> str | None:
    """Return ``12h``, ``6h``, ``3h``, or ``1h``. Accept ``T-12h`` and ``T-12h.json``."""
    if not isinstance(value, str):
        return None
    stem = PurePosixPath(value.replace("\\", "/")).stem
    match = _POINT.fullmatch(stem.strip())
    if match is None:
        return None
    return f"{int(match.group(1))}h"


def legal_american(price: object) -> int | None:
    """Return a price at or outside 100. Anything inside (-100, 100) is None."""
    number: int | None
    if isinstance(price, bool) or price is None:
        return None
    if isinstance(price, int):
        number = price
    elif isinstance(price, float):
        if not price.is_integer():
            return None
        number = int(price)
    elif isinstance(price, str):
        text = price.strip()
        if text.startswith("+"):
            text = text[1:]
        try:
            number = int(text)
        except ValueError:
            return None
    else:
        return None
    if number <= -100 or number >= 100:
        return number
    return None


def parse_line(value: object) -> Decimal | None:
    """Return a finite points total. Floats go through ``str`` so 25.5 stays 25.5."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        if isinstance(value, Decimal):
            number = value
        elif isinstance(value, int):
            number = Decimal(value)
        elif isinstance(value, float):
            number = Decimal(str(value))
        elif isinstance(value, str):
            number = Decimal(value.strip())
        else:
            return None
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite():
        return None
    return number


def _team_token(label: str) -> str:
    token = normalize_name(label)
    return _TEAM_NAME_ALIASES.get(token, token)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _same_team(label: str, full_name: str, abbreviation: str) -> bool:
    token = _team_token(label)
    if not token:
        return False
    return token in {_team_token(full_name), _team_token(abbreviation)}


def match_game_id(
    candidates: Sequence[GameCandidate],
    *,
    commence_time: datetime | None,
    home_team: str,
    away_team: str,
    season: str,
) -> int | None:
    """Match one game on tip time plus home and away. Two matches return None.

    ``season`` is accepted so callers can pass the snapshot season. The stored
    tip may differ from ``commence_time`` by up to ``TIP_MATCH_TOLERANCE``.
    The two team names still decide the row. Swapped home and away do not match.
    """
    del season
    if commence_time is None:
        return None
    commence = _as_utc(commence_time)
    found: list[int] = []
    for game in candidates:
        game_tip = _as_utc(game.tip_utc)
        if abs(game_tip - commence) > TIP_MATCH_TOLERANCE:
            continue
        if not _same_team(home_team, game.home_full_name, game.home_abbreviation):
            continue
        if not _same_team(away_team, game.away_full_name, game.away_abbreviation):
            continue
        if game.game_id not in found:
            found.append(game.game_id)
    if len(found) == 1:
        return found[0]
    return None


def match_player_id(players: Sequence[PlayerCandidate], name: str) -> int | None:
    """Match a description to one player. Two players with the same name return None."""
    token = normalize_name(name)
    if not token:
        return None
    found: list[int] = []
    for player in players:
        names = {
            normalize_name(player.full_name),
            normalize_name(f"{player.first_name} {player.last_name}"),
        }
        if token in names and player.player_id not in found:
            found.append(player.player_id)
    if len(found) == 1:
        return found[0]
    return None


def _identity_from_source(source: str) -> tuple[str | None, str | None, str | None]:
    path = PurePosixPath(source.replace("\\", "/"))
    point = canonical_snapshot_point(path.name)
    event_id = path.parent.name if path.parent.name not in {"", "."} else None
    season_name = path.parent.parent.name
    if season_name in {"", ".", "basketball_nba"}:
        season = None
    else:
        season = season_name
    return season, event_id, point


def _api_body(payload: Mapping[str, Any]) -> dict[str, Any]:
    body = payload.get("body")
    if isinstance(body, dict):
        return body
    if "timestamp" in payload or "data" in payload:
        return dict(payload)
    return {}


def _string_list(payload: Mapping[str, Any], key: str) -> list[str]:
    raw = payload.get(key)
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, str)]


def _pair_outcomes(
    book: Mapping[str, Any],
    *,
    season: str,
    event_id: str,
    snapshot_point: str,
    available_at: datetime,
    home_team: str,
    away_team: str,
    commence_time: datetime | None,
) -> list[PropLineObservation]:
    vendor_key = book.get("key") if isinstance(book.get("key"), str) else ""
    title = book.get("title") if isinstance(book.get("title"), str) else ""
    vendor, overlap = classify_bookmaker(vendor_key or None, title or None)
    updated = parse_utc(book.get("last_update"))
    rows: list[PropLineObservation] = []
    markets = book.get("markets")
    if not isinstance(markets, list):
        return rows
    for raw_market in markets:
        if not isinstance(raw_market, dict):
            continue
        market_key = raw_market.get("key")
        if not isinstance(market_key, str):
            continue
        code = ODDS_API_MARKETS.get(market_key)
        if code is None:
            continue
        outcomes = raw_market.get("outcomes")
        if not isinstance(outcomes, list):
            continue
        grouped: dict[tuple[str, Decimal], dict[str, int | None]] = {}
        for outcome in outcomes:
            if not isinstance(outcome, dict):
                continue
            label = str(outcome.get("name") or "").strip().casefold()
            if label not in {"over", "under"}:
                continue
            player_name = str(outcome.get("description") or "").strip()
            line = parse_line(outcome.get("point"))
            if not player_name or line is None:
                continue
            slot = grouped.setdefault((player_name, line), {"over": None, "under": None})
            price = legal_american(outcome.get("price"))
            if price is None or slot[label] is not None:
                continue
            slot[label] = price
        market_updated = parse_utc(raw_market.get("last_update")) or updated
        for (player_name, line), sides in grouped.items():
            over = sides["over"]
            under = sides["under"]
            if over is None and under is None:
                continue
            rows.append(
                PropLineObservation(
                    season=season,
                    event_id=event_id,
                    snapshot_point=snapshot_point,
                    market=code,
                    vendor=vendor,
                    vendor_key=vendor_key,
                    player_name=player_name,
                    line=line,
                    over_odds=over,
                    under_odds=under,
                    available_at=available_at,
                    observed_at=available_at,
                    bdl_overlap=overlap,
                    bookmaker_updated_at=market_updated,
                    home_team=home_team,
                    away_team=away_team,
                    commence_time=commence_time,
                )
            )
    return rows


def _canonical_markets(codes: set[str]) -> tuple[str, ...]:
    return tuple(code for code in CANONICAL_MARKETS if code in codes)


def parse_snapshot(payload: Mapping[str, Any], *, source: str = "") -> ParsedSnapshot:
    """Parse one envelope or one raw Odds API body.

    ``data: null`` and an empty bookmaker list are an empty snapshot. A missing
    snapshot clock, event id, or point raises ``SnapshotParseError``. A clock
    later than ``commence_time`` raises the same error so post-tip odds stay
    out of ``odds_raw``.
    """
    if "schema_version" in payload and payload.get("schema_version") != 1:
        found = payload.get("schema_version")
        raise SnapshotParseError(f"unsupported schema_version {found}")
    body = _api_body(payload)
    available = parse_utc(body.get("timestamp"))
    if available is None and "visible_time" in payload:
        available = parse_utc(payload.get("visible_time"))
    if available is None:
        raise SnapshotParseError("snapshot timestamp is missing")

    path_season, path_event, path_point = _identity_from_source(source)
    event_id = payload.get("event_id") if isinstance(payload.get("event_id"), str) else None
    data = body.get("data")
    if not event_id and isinstance(data, dict) and isinstance(data.get("id"), str):
        event_id = data["id"]
    if not event_id:
        event_id = path_event
    if not event_id:
        raise SnapshotParseError("event id is missing")

    season = payload.get("season") if isinstance(payload.get("season"), str) else None
    if not season:
        season = path_season or ""

    point = canonical_snapshot_point(payload.get("point"))
    if point is None and payload.get("offset_hours") in _POINT_HOURS:
        point = f"{payload['offset_hours']}h"
    if point is None:
        point = path_point
    if point is None:
        raise SnapshotParseError("snapshot point is missing")

    home = ""
    away = ""
    commence = parse_utc(payload.get("commence_time"))
    if isinstance(data, dict):
        if isinstance(data.get("home_team"), str):
            home = data["home_team"]
        if isinstance(data.get("away_team"), str):
            away = data["away_team"]
        data_tip = parse_utc(data.get("commence_time"))
        if data_tip is not None:
            commence = data_tip

    if commence is not None and available > commence:
        raise SnapshotParseError("snapshot timestamp is after commence_time")

    books = data.get("bookmakers") if isinstance(data, dict) else None
    observations: list[PropLineObservation] = []
    if isinstance(books, list):
        for book in books:
            if isinstance(book, dict):
                observations.extend(
                    _pair_outcomes(
                        book,
                        season=season,
                        event_id=event_id,
                        snapshot_point=point,
                        available_at=available,
                        home_team=home,
                        away_team=away,
                        commence_time=commence,
                    )
                )

    codes = {
        ODDS_API_MARKETS[key]
        for key in _string_list(payload, "markets_requested")
        if key in ODDS_API_MARKETS
    }
    codes.update(
        ODDS_API_MARKETS[key]
        for key in _string_list(payload, "markets_returned")
        if key in ODDS_API_MARKETS
    )
    codes.update(row.market for row in observations)
    return ParsedSnapshot(
        source=source,
        season=season,
        event_id=event_id,
        snapshot_point=point,
        available_at=available,
        commence_time=commence,
        home_team=home,
        away_team=away,
        markets=_canonical_markets(codes),
        observations=tuple(observations),
    )


def _is_events_cache(source: str) -> bool:
    parts = PurePosixPath(source.replace("\\", "/")).parts
    return "_events" in parts


def _load_json_file(path: Path) -> tuple[dict[str, Any] | None, ParseIssue | None]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return None, ParseIssue(str(path), str(exc))
    if not isinstance(payload, dict):
        return None, ParseIssue(str(path), "snapshot JSON must be an object")
    return payload, None


def _iter_local(root: Path) -> Iterator[tuple[str, dict[str, Any] | ParseIssue]]:
    if root.is_file():
        payload, issue = _load_json_file(root)
        if issue is not None:
            yield str(root), issue
        elif payload is not None:
            yield str(root), payload
        return
    paths = sorted(path for path in root.rglob("*.json") if path.is_file())
    for path in paths:
        if _is_events_cache(str(path)):
            continue
        payload, issue = _load_json_file(path)
        if issue is not None:
            yield str(path), issue
        elif payload is not None:
            yield str(path), payload


def split_s3_uri(uri: str) -> tuple[str, str]:
    """Split ``s3://bucket/prefix`` into the bucket and the prefix."""
    rest = uri[5:]
    bucket, _sep, prefix = rest.partition("/")
    if not bucket:
        raise SourceNotFoundError(f"s3 uri has no bucket: {uri}")
    return bucket, prefix


def _s3_client(client: Any) -> Any:
    if client is not None:
        return client
    try:
        import boto3
    except ImportError as exc:
        raise RuntimeError("reading an s3:// source needs boto3 or an injected S3 client") from exc
    return boto3.client("s3")


def _iter_s3(uri: str, client: Any) -> Iterator[tuple[str, dict[str, Any] | ParseIssue]]:
    bucket, prefix = split_s3_uri(uri)
    s3 = _s3_client(client)
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
    keys: list[str] = []
    for page in pages:
        for item in page.get("Contents") or []:
            key = item.get("Key")
            if isinstance(key, str) and key.endswith(".json") and not _is_events_cache(key):
                keys.append(key)
    for key in sorted(keys):
        try:
            body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
        except OSError as exc:
            yield key, ParseIssue(key, str(exc))
            continue
        try:
            payload = json.loads(body)
        except (UnicodeError, json.JSONDecodeError) as exc:
            yield key, ParseIssue(key, str(exc))
            continue
        if not isinstance(payload, dict):
            yield key, ParseIssue(key, "snapshot JSON must be an object")
            continue
        yield key, payload


def _pregame_game_id(
    resolver: GamePlayerResolver,
    game_id: int,
    available_at: datetime,
) -> int | None:
    """Keep the match only when the snapshot clock is at or before the stored tip.

    Parse already rejects a clock after ``commence_time``. The stored tip can
    be earlier than that commence time, so a wider match window must still drop
    a snapshot taken after tip. Resolvers that cannot name the tip leave the
    parse-time check in place.
    """
    tip_lookup = getattr(resolver, "game_tip_utc", None)
    if not callable(tip_lookup):
        return game_id
    game_tip = tip_lookup(game_id)
    if game_tip is None:
        return game_id
    if _as_utc(available_at) > _as_utc(game_tip):
        return None
    return game_id


def _resolve(snapshots: list[ParsedSnapshot], resolver: GamePlayerResolver) -> ImportBatch:
    resolved_snapshots: list[ParsedSnapshot] = []
    observations: list[PropLineObservation] = []
    unmapped_events: list[UnmappedEvent] = []
    unmapped_players: list[UnmappedPlayer] = []
    seen_events: set[tuple[str, str]] = set()
    seen_players: set[tuple[str, str, str]] = set()
    for snapshot in snapshots:
        game_id = resolver.resolve_game(
            event_id=snapshot.event_id,
            commence_time=snapshot.commence_time,
            home_team=snapshot.home_team,
            away_team=snapshot.away_team,
            season=snapshot.season,
        )
        if game_id is not None:
            game_id = _pregame_game_id(resolver, game_id, snapshot.available_at)
        if game_id is None:
            marker = (snapshot.season, snapshot.event_id)
            if marker not in seen_events:
                seen_events.add(marker)
                unmapped_events.append(
                    UnmappedEvent(
                        season=snapshot.season,
                        event_id=snapshot.event_id,
                        snapshot_point=snapshot.snapshot_point,
                        home_team=snapshot.home_team,
                        away_team=snapshot.away_team,
                        commence_time=snapshot.commence_time,
                        reason="no game matched commence_time and home/away teams",
                    )
                )
        updated: list[PropLineObservation] = []
        for row in snapshot.observations:
            player_id = None
            if game_id is not None:
                player_id = resolver.resolve_player(name=row.player_name, game_id=game_id)
                if player_id is None:
                    marker = (snapshot.season, snapshot.event_id, row.player_name)
                    if marker not in seen_players:
                        seen_players.add(marker)
                        unmapped_players.append(
                            UnmappedPlayer(
                                season=snapshot.season,
                                event_id=snapshot.event_id,
                                snapshot_point=snapshot.snapshot_point,
                                player_name=row.player_name,
                                game_id=game_id,
                                reason="no player matched the description",
                            )
                        )
            updated.append(replace(row, game_id=game_id, player_id=player_id))
        observations.extend(updated)
        resolved_snapshots.append(replace(snapshot, game_id=game_id, observations=tuple(updated)))
    return ImportBatch(
        snapshots=tuple(resolved_snapshots),
        observations=tuple(observations),
        unmapped_events=tuple(unmapped_events),
        unmapped_players=tuple(unmapped_players),
        issues=(),
        resolved=True,
    )


def import_snapshots(
    source: str | Path,
    resolver: GamePlayerResolver | None = None,
    *,
    s3_client: Any = None,
) -> ImportBatch:
    """Read every snapshot under ``source``. A resolver fills game and player ids.

    Without a resolver, ids stay empty and ``resolved`` is false. Unmapped rows
    are recorded and do not stop the batch. Event-list caches under ``_events``
    are skipped.
    """
    text = str(source)
    if text.startswith("s3://"):
        items = _iter_s3(text, s3_client)
    else:
        root = Path(text)
        if not root.exists():
            raise SourceNotFoundError(text)
        items = _iter_local(root)

    snapshots: list[ParsedSnapshot] = []
    issues: list[ParseIssue] = []
    for location, payload in items:
        if isinstance(payload, ParseIssue):
            issues.append(payload)
            continue
        try:
            snapshots.append(parse_snapshot(payload, source=location))
        except SnapshotParseError as exc:
            issues.append(ParseIssue(location, str(exc)))
    if resolver is None:
        observations = tuple(row for snapshot in snapshots for row in snapshot.observations)
        return ImportBatch(
            snapshots=tuple(snapshots),
            observations=observations,
            unmapped_events=(),
            unmapped_players=(),
            issues=tuple(issues),
            resolved=False,
        )
    resolved = _resolve(snapshots, resolver)
    return replace(resolved, issues=tuple(issues))


class PostgresResolver:
    """Resolve games by tip plus team names, and players by normalized name."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn
        self._games: list[GameCandidate] | None = None
        self._players: list[PlayerCandidate] | None = None
        self._player_index: dict[str, int | None] | None = None
        self._player_memo: dict[str, int | None] = {}
        self._tips_by_game_id: dict[int, datetime] | None = None
        self._games_by_date: dict[date, list[GameCandidate]] | None = None

    def _load_games(self) -> list[GameCandidate]:
        if self._games is None:
            with self._conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """
                    SELECT g.game_id, g.tip_utc, g.season,
                           home.full_name AS home_full_name,
                           home.abbreviation AS home_abbreviation,
                           away.full_name AS away_full_name,
                           away.abbreviation AS away_abbreviation
                    FROM games g
                    JOIN teams home ON home.team_id = g.home_team_id
                    JOIN teams away ON away.team_id = g.away_team_id
                    """
                )
                self._games = [
                    GameCandidate(
                        row["game_id"],
                        row["tip_utc"],
                        row["season"],
                        row["home_full_name"],
                        row["home_abbreviation"],
                        row["away_full_name"],
                        row["away_abbreviation"],
                    )
                    for row in cur.fetchall()
                ]
            tips: dict[int, datetime] = {}
            by_date: dict[date, list[GameCandidate]] = {}
            for game in self._games:
                tip = _as_utc(game.tip_utc)
                tips[game.game_id] = tip
                by_date.setdefault(tip.date(), []).append(game)
            self._tips_by_game_id = tips
            self._games_by_date = by_date
        return self._games

    def _load_players(self) -> list[PlayerCandidate]:
        if self._players is None:
            with self._conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """
                    SELECT player_id, full_name, first_name, last_name
                    FROM players
                    """
                )
                self._players = [
                    PlayerCandidate(
                        row["player_id"],
                        row["full_name"],
                        row["first_name"],
                        row["last_name"],
                    )
                    for row in cur.fetchall()
                ]
            index: dict[str, int | None] = {}
            for player in self._players:
                names = {
                    normalize_name(player.full_name),
                    normalize_name(f"{player.first_name} {player.last_name}"),
                }
                for token in names:
                    if not token:
                        continue
                    current = index.get(token, player.player_id)
                    if token not in index:
                        index[token] = player.player_id
                    elif current != player.player_id:
                        index[token] = None
            self._player_index = index
        return self._players

    def _games_near(self, commence: datetime) -> list[GameCandidate]:
        """Games whose UTC date is the commence date or one day either side."""
        self._load_games()
        buckets = self._games_by_date or {}
        day = commence.date()
        found: list[GameCandidate] = []
        seen: set[int] = set()
        for delta in (-1, 0, 1):
            for game in buckets.get(day + timedelta(days=delta), []):
                if game.game_id not in seen:
                    seen.add(game.game_id)
                    found.append(game)
        return found

    def resolve_game(
        self,
        *,
        event_id: str,
        commence_time: datetime | None,
        home_team: str,
        away_team: str,
        season: str,
    ) -> int | None:
        """Look up ``game_id`` from ``commence_time`` and the home and away names."""
        del event_id
        if commence_time is None:
            return None
        commence = _as_utc(commence_time)
        return match_game_id(
            self._games_near(commence),
            commence_time=commence,
            home_team=home_team,
            away_team=away_team,
            season=season,
        )

    def game_tip_utc(self, game_id: int) -> datetime | None:
        """Return ``games.tip_utc`` for a matched id, or None when the id is unknown."""
        self._load_games()
        tips = self._tips_by_game_id or {}
        return tips.get(game_id)

    def resolve_player(self, *, name: str, game_id: int | None) -> int | None:
        """Look up ``player_id`` from the description. ``game_id`` is not filtered."""
        del game_id
        cached = self._player_memo.get(name)
        if name in self._player_memo:
            return cached
        self._load_players()
        token = normalize_name(name)
        matched = None if not token or self._player_index is None else self._player_index.get(token)
        self._player_memo[name] = matched
        return matched


def _insert_rank(row: PropLineObservation) -> tuple[int, int, int]:
    two_sided = int(row.over_odds is not None and row.under_odds is not None)
    return (two_sided, int(row.over_odds is not None), int(row.under_odds is not None))


def _dedupe(rows: Sequence[PropLineObservation]) -> list[PropLineObservation]:
    """One row per primary key. A two-sided price beats a one-sided price."""
    chosen: dict[tuple[Any, ...], PropLineObservation] = {}
    for row in rows:
        if row.game_id is None or row.player_id is None:
            continue
        key = (row.game_id, row.player_id, row.market, row.vendor, row.line, row.observed_at)
        current = chosen.get(key)
        if current is None or _insert_rank(row) > _insert_rank(current):
            chosen[key] = row
    return list(chosen.values())


def _legal_sides(row: PropLineObservation) -> bool:
    """True when each present price is a legal American quote."""
    if row.over_odds is None and row.under_odds is None:
        return False
    if legal_american(row.over_odds) != row.over_odds and row.over_odds is not None:
        return False
    if legal_american(row.under_odds) != row.under_odds and row.under_odds is not None:
        return False
    return True


def _writable_rows(observations: Sequence[PropLineObservation]) -> list[PropLineObservation]:
    """Mapped rows with at least one legal price, after two-sided dedupe."""
    return [row for row in _dedupe(observations) if _legal_sides(row)]


def _stageable_rows(observations: Iterable[PropLineObservation]) -> list[PropLineObservation]:
    """Mapped legal rows. Cross-file dedupe happens later in SQL."""
    rows: list[PropLineObservation] = []
    for row in observations:
        if row.game_id is None or row.player_id is None:
            continue
        if _legal_sides(row):
            rows.append(row)
    return rows


def _row_values(row: PropLineObservation) -> tuple[Any, ...]:
    return (
        row.game_id,
        row.player_id,
        row.market,
        row.vendor,
        row.line,
        row.observed_at,
        row.over_odds,
        row.under_odds,
        row.bookmaker_updated_at,
        row.snapshot_point,
        row.available_at,
    )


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


def _reset_staging(conn: Any) -> None:
    conn.execute(f"DROP TABLE IF EXISTS {STAGING_TABLE}")
    conn.execute(
        f"""
        CREATE TEMP TABLE {STAGING_TABLE} (
            game_id bigint NOT NULL,
            player_id bigint NOT NULL,
            market text NOT NULL,
            vendor text NOT NULL,
            line numeric NOT NULL,
            observed_at timestamptz NOT NULL,
            over_odds integer,
            under_odds integer,
            bdl_updated_at timestamptz,
            snapshot_point text NOT NULL,
            available_at timestamptz NOT NULL
        )
        """
    )


def _copy_rows(conn: Any, rows: Sequence[PropLineObservation]) -> None:
    if not rows:
        return
    columns = (
        "game_id, player_id, market, vendor, line, observed_at, "
        "over_odds, under_odds, bdl_updated_at, snapshot_point, available_at"
    )
    with conn.cursor() as cur:
        with cur.copy(f"COPY {STAGING_TABLE} ({columns}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(_row_values(row))


def _staged_unique_count(conn: Any) -> int:
    unique_row = conn.execute(
        f"""
        SELECT count(*) AS n FROM (
            SELECT DISTINCT game_id, player_id, market, vendor, line, observed_at
            FROM {STAGING_TABLE}
        ) AS keys
        """
    ).fetchone()
    return _count_value(unique_row)


def _insert_staged(conn: Any, unique: int | None = None) -> InsertResult:
    """Dedupe the staging table and append unseen keys to ``odds_raw``."""
    if unique is None:
        unique = _staged_unique_count(conn)
    if unique == 0:
        return InsertResult(inserted=0, already_stored=0, skipped_unmapped=0)
    cursor = conn.execute(
        f"""
        INSERT INTO {OBSERVATIONS_TABLE} (
            game_id, player_id, market, vendor, line, observed_at,
            over_odds, under_odds, bdl_updated_at, snapshot_point,
            market_type, available_at
        )
        SELECT
            game_id, player_id, market, vendor, line, observed_at,
            over_odds, under_odds, bdl_updated_at, snapshot_point,
            'over_under', available_at
        FROM (
            SELECT DISTINCT ON (game_id, player_id, market, vendor, line, observed_at)
                game_id, player_id, market, vendor, line, observed_at,
                over_odds, under_odds, bdl_updated_at, snapshot_point, available_at
            FROM {STAGING_TABLE}
            ORDER BY
                game_id, player_id, market, vendor, line, observed_at,
                (over_odds IS NOT NULL AND under_odds IS NOT NULL) DESC,
                (over_odds IS NOT NULL) DESC,
                (under_odds IS NOT NULL) DESC
        ) AS chosen
        ON CONFLICT (game_id, player_id, market, vendor, line, observed_at) DO NOTHING
        """
    )
    inserted = int(cursor.rowcount or 0)
    if inserted < 0:
        inserted = 0
    already = unique - inserted
    if already < 0:
        already = 0
    return InsertResult(inserted=inserted, already_stored=already, skipped_unmapped=0)


def _count_value(row: Any) -> int:
    if row is None:
        return 0
    if isinstance(row, Mapping):
        if "n" in row:
            return int(row["n"])
        return int(next(iter(row.values())))
    return int(row[0])


_INSERT_SQL = f"""
INSERT INTO {OBSERVATIONS_TABLE} (
    game_id, player_id, market, vendor, line, observed_at,
    over_odds, under_odds, bdl_updated_at, snapshot_point,
    market_type, available_at
) VALUES (
    %(game_id)s, %(player_id)s, %(market)s, %(vendor)s, %(line)s, %(observed_at)s,
    %(over_odds)s, %(under_odds)s, %(bdl_updated_at)s, %(snapshot_point)s,
    'over_under', %(available_at)s
)
ON CONFLICT (game_id, player_id, market, vendor, line, observed_at) DO NOTHING
"""


def _insert_row_by_row(conn: Any, rows: Sequence[PropLineObservation]) -> InsertResult:
    """Fallback for connections that cannot ``COPY``. Still ``ON CONFLICT DO NOTHING``."""
    inserted = 0
    already = 0
    for row in rows:
        cursor = conn.execute(
            _INSERT_SQL,
            {
                "game_id": row.game_id,
                "player_id": row.player_id,
                "market": row.market,
                "vendor": row.vendor,
                "line": row.line,
                "observed_at": row.observed_at,
                "over_odds": row.over_odds,
                "under_odds": row.under_odds,
                "bdl_updated_at": row.bookmaker_updated_at,
                "snapshot_point": row.snapshot_point,
                "available_at": row.available_at,
            },
        )
        if cursor.rowcount == 1:
            inserted += 1
        else:
            already += 1
    return InsertResult(inserted=inserted, already_stored=already, skipped_unmapped=0)


def insert_observations(conn: Any, observations: Sequence[PropLineObservation]) -> InsertResult:
    """Append mapped rows to ``odds_raw``. Conflicts are left untouched.

    Rows without a game id or a player id are counted and not written. Postgres
    connections ``COPY`` into a temp staging table, then
    ``INSERT ... SELECT ... ON CONFLICT DO NOTHING``, which does not fire the
    append-only update and delete triggers. An empty batch writes nothing.
    """
    skipped = sum(1 for row in observations if row.game_id is None or row.player_id is None)
    rows = _writable_rows(observations)
    if not rows:
        return InsertResult(inserted=0, already_stored=0, skipped_unmapped=skipped)
    if _supports_copy(conn):
        _reset_staging(conn)
        _copy_rows(conn, rows)
        staged = _insert_staged(conn, unique=len(rows))
        return InsertResult(
            inserted=staged.inserted,
            already_stored=staged.already_stored,
            skipped_unmapped=skipped,
        )
    written = _insert_row_by_row(conn, rows)
    return InsertResult(
        inserted=written.inserted,
        already_stored=written.already_stored,
        skipped_unmapped=skipped,
    )


def _source_items(
    source: str | Path, s3_client: Any
) -> Iterator[tuple[str, dict[str, Any] | ParseIssue]]:
    text = str(source)
    if text.startswith("s3://"):
        yield from _iter_s3(text, s3_client)
        return
    root = Path(text)
    if not root.exists():
        raise SourceNotFoundError(text)
    yield from _iter_local(root)


def _parse_item(
    location: str, payload: dict[str, Any] | ParseIssue
) -> tuple[ParsedSnapshot | None, ParseIssue | None]:
    if isinstance(payload, ParseIssue):
        return None, payload
    try:
        return parse_snapshot(payload, source=location), None
    except SnapshotParseError as exc:
        return None, ParseIssue(location, str(exc))


def _accumulate_unmapped(
    batch: ImportBatch,
    unmapped_events: list[UnmappedEvent],
    unmapped_players: list[UnmappedPlayer],
    seen_events: set[tuple[str, str]],
    seen_players: set[tuple[str, str, str]],
) -> None:
    for event in batch.unmapped_events:
        marker = (event.season, event.event_id)
        if marker not in seen_events:
            seen_events.add(marker)
            unmapped_events.append(event)
    for player in batch.unmapped_players:
        marker = (player.season, player.event_id, player.player_name)
        if marker not in seen_players:
            seen_players.add(marker)
            unmapped_players.append(player)


def _commit_if_supported(conn: Any) -> None:
    commit = getattr(conn, "commit", None)
    if callable(commit):
        commit()


def run_import(
    source: str | Path,
    conn: Any,
    *,
    s3_client: Any = None,
    resolver: GamePlayerResolver | None = None,
) -> ImportRun:
    """Resolve, append observations, and refresh medians for the touched games.

    Files are read in batches of ``IMPORT_FILE_BATCH_SIZE``. Each batch is
    parsed, resolved, copied into a temp staging table, appended to
    ``odds_raw``, and committed, then dropped from memory. Duplicate keys
    across batches count as already stored. After every file batch is durable,
    medians rebuild from ``odds_raw`` in committed chunks of
    ``MEDIAN_GAME_BATCH_SIZE`` games. A re-run that does not add rows does not
    change the stored line.
    """
    from .median_builder import rebuild_and_persist_medians

    if resolver is None:
        resolver = PostgresResolver(conn)

    snapshot_count = 0
    observation_count = 0
    skipped_unmapped = 0
    inserted_count = 0
    already_stored = 0
    files_read = 0
    batch_number = 0
    game_ids: set[int] = set()
    issues: list[ParseIssue] = []
    unmapped_events: list[UnmappedEvent] = []
    unmapped_players: list[UnmappedPlayer] = []
    seen_events: set[tuple[str, str]] = set()
    seen_players: set[tuple[str, str, str]] = set()
    pending: list[ParsedSnapshot] = []
    use_copy = _supports_copy(conn)

    def flush_batch() -> None:
        nonlocal batch_number, skipped_unmapped, pending, inserted_count, already_stored
        if not pending:
            return
        batch_number += 1
        resolved = _resolve(pending, resolver)
        skipped_unmapped += sum(
            1 for row in resolved.observations if row.game_id is None or row.player_id is None
        )
        for row in resolved.observations:
            if row.game_id is not None:
                game_ids.add(row.game_id)
        _accumulate_unmapped(resolved, unmapped_events, unmapped_players, seen_events, seen_players)
        if use_copy:
            writable = _stageable_rows(resolved.observations)
            _copy_rows(conn, writable)
            unique = _staged_unique_count(conn)
            staged = _insert_staged(conn, unique=unique)
            conn.execute(f"TRUNCATE {STAGING_TABLE}")
            inserted_count += staged.inserted
            already_stored += staged.already_stored
        else:
            written = _insert_row_by_row(conn, _writable_rows(resolved.observations))
            inserted_count += written.inserted
            already_stored += written.already_stored
        print(
            f"import batch {batch_number}: {len(pending)} files, "
            f"{files_read} files read, {observation_count} observations",
            flush=True,
        )
        _commit_if_supported(conn)
        pending = []
        gc.collect()

    if use_copy:
        _reset_staging(conn)
    for location, payload in _source_items(source, s3_client):
        files_read += 1
        snapshot, issue = _parse_item(location, payload)
        if issue is not None:
            issues.append(issue)
        elif snapshot is not None:
            snapshot_count += 1
            observation_count += len(snapshot.observations)
            pending.append(snapshot)
        if len(pending) >= IMPORT_FILE_BATCH_SIZE:
            flush_batch()
    flush_batch()
    stored = rebuild_and_persist_medians(conn, game_ids=sorted(game_ids))
    inserted = InsertResult(
        inserted=inserted_count,
        already_stored=already_stored,
        skipped_unmapped=skipped_unmapped,
    )

    batch = ImportBatch(
        snapshots=(),
        observations=(),
        unmapped_events=tuple(unmapped_events),
        unmapped_players=tuple(unmapped_players),
        issues=tuple(issues),
        resolved=True,
    )
    return ImportRun(
        batch=batch,
        insert=inserted,
        medians_stored=stored,
        snapshot_count=snapshot_count,
        observation_count=observation_count,
    )
