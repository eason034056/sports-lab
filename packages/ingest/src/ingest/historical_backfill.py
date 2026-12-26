"""Backfill NBA games, box scores, and BDL opening props from 2020-21 on.

The window is the 2020-21 season through the season that contains ``now``
in America/New_York. October through December use that calendar year as the
season start. January through September use the previous year. Requested
season types are regular season, NBA Cup (``ist``), play-in, and playoffs.
Preseason is never requested. A row labeled preseason is dropped and counted.
``parse_game`` already drops the NBA Cup championship. Every other game it
returns is kept.

``game_date_et`` is the America/New_York calendar date of the game's tip.
The API ``date`` field is not stored. When that field disagrees with the tip
date, the game was postponed, rescheduled, or stamped with the UTC date, and
the tip date is the one that is kept.

Historical box scores were not observed live. ``GAME_DURATION_BUFFER`` is
three hours, a full NBA game plus overtime and a short delay before the
final line is knowable. A new ``player_game_stats`` row uses ``tip_utc`` plus
that buffer. A conflict keeps the later ``available_at``, so a live box score
posted the next morning stays hidden until that later stamp. A new game row
uses ``tip_utc`` minus twelve hours as ``available_at``. A conflict keeps the
earlier stamp, so a schedule published before tip stays visible. Opening props
use ``opened_at``.

A second run with the same checkpoint skips finished units. A dry-run file
sets ``dry_run`` true. A database run refuses that file unless ``--refresh``
replaces it. A dry run refuses a file whose ``dry_run`` flag is false, and
does not rewrite it. Writes are upserts, so a repeated unit lands on the
same rows. ``(player_id, game_date_et)`` is folded to one row before the
write. Immediately before each tip change, the higher ``game_id`` stat is
quarantined and deleted when that player already has a row on the new
Eastern date, including a row moved earlier in the same batch.

Opening props come from ``/nba/v2/odds/player_props/opening``. BDL only
keeps that history for recent seasons. HTTP 404, HTTP 422, and ``data:
null`` are a gap, not a failed backfill.

The JSON report and the checkpoint are written outside the git work tree.
The default report path is ``/workspace/reports/spo-185-backfill-report.json``.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from db.ingest import PLAYER_DATE_CONFLICT, PlayerGameStat, upsert_player_game_stat
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ingest.bdl_client import BdlApiError, BdlAuthError, BdlRetryExhausted
from ingest.box_scores import ParsedStat
from ingest.minutes import InvalidStatError, parse_counting, parse_minutes
from ingest.schedule import (
    ET,
    ScheduleGame,
    ScheduleParseError,
    Team,
    parse_game,
    parse_tip,
    path_inside_repository,
    season_label,
    season_start_year,
    upsert_teams,
)

BACKFILL_FIRST_SEASON = 2020
BACKFILL_SEASON_TYPES = ("regular", "ist", "playin", "playoffs")
# A regulation game is 48 minutes. With stoppages, overtime, and the lag
# before the final box is posted, three hours after tip is the earliest
# instant a historical final line is treated as known.
GAME_DURATION_BUFFER = timedelta(hours=3)
# The first labeled snapshot is tip minus 12 hours. A historical game must
# already be visible at that instant, so a new row is stamped that far ahead
# of tip rather than at tip itself.
SCHEDULE_ADVANCE_BUFFER = timedelta(hours=12)
DEFAULT_REPORT_PATH = Path("/workspace/reports/spo-185-backfill-report.json")
DEFAULT_CHECKPOINT_PATH = Path("/workspace/reports/spo-185-backfill-checkpoint.json")
_COUNTING = ("pts", "reb", "ast", "fg3m", "stl", "blk")
_PROP_TYPES = {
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


class BackfillPathError(ValueError):
    """A report or checkpoint path is inside a git work tree or cannot be read."""


class RetryableRequest(Exception):
    """A 429 or 5xx that the backfill may sleep and try again."""


class BackfillRetryExhausted(Exception):
    """Pacing retries ran out for one unit."""


@dataclass(frozen=True)
class StoredTip:
    """The tip clock the stat and prop writers need from a stored game."""

    game_id: int
    season: str
    season_type: str
    tip_utc: datetime
    game_date_et: date
    home_team_id: int
    away_team_id: int


@dataclass(frozen=True)
class Realignment:
    """An API date that was not the Eastern tip date."""

    game_id: int
    api_date: str
    game_date_et: date
    season: str


@dataclass(frozen=True)
class GameBatch:
    """Counting games kept from one season-type page, plus what was dropped."""

    games: tuple[ScheduleGame, ...]
    excluded_preseason: int
    realignments: tuple[Realignment, ...]
    problems: tuple[str, ...]


@dataclass(frozen=True)
class StatBatch:
    """Box-score rows ready to write, and the rows that must not become a second game."""

    keepers: tuple[ParsedStat, ...]
    collisions: tuple[ParsedStat, ...]
    rejected: int
    excluded_preseason: int


@dataclass(frozen=True)
class OpeningProp:
    """One over/under opening line."""

    game_id: int
    player_id: int
    market: str
    vendor: str
    line: Decimal
    opened_at: datetime
    over_odds: int | None
    under_odds: int | None
    available_at: datetime


@dataclass(frozen=True)
class OpeningPropsResult:
    """Rows from one game. ``unavailable`` means BDL has no history for it."""

    rows: tuple[dict[str, Any], ...]
    unavailable: bool


@dataclass
class Pace:
    """Spacing between calls, and backoff after a 429 or 5xx.

    ``max_retries`` is the number of retries after the first attempt. The
    default matches the HTTP client: four retries. ``backoff_base`` seconds
    double each retry and stop growing at ``backoff_cap``.
    """

    min_interval: float = 0.0
    max_retries: int = 4
    backoff_base: float = 2.0
    backoff_cap: float = 60.0
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic

    def backoff(self, attempt: int) -> float:
        """Seconds to sleep after attempt ``attempt``, starting at zero."""
        return min(self.backoff_base * (2**attempt), self.backoff_cap)


def estimated_stat_available_at(
    tip_utc: datetime,
    buffer: timedelta = GAME_DURATION_BUFFER,
) -> datetime:
    """Return ``tip_utc`` plus the game-duration buffer, in UTC.

    The buffer has to be positive. A naive tip is rejected. An as-of read
    with ``available_at <= as_of`` does not see the box score until this
    instant.
    """
    if tip_utc.tzinfo is None:
        raise ValueError("tip_utc must be timezone-aware")
    if buffer <= timedelta(0):
        raise ValueError("game duration buffer must be positive")
    return tip_utc.astimezone(UTC) + buffer


def current_season_start(now: datetime) -> int:
    """Return the season start year that contains ``now`` in New York."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    local = now.astimezone(ET)
    return local.year if local.month >= 10 else local.year - 1


def season_starts(now: datetime, first: int = BACKFILL_FIRST_SEASON) -> list[int]:
    """Return every start year from 2020 through the season that contains ``now``."""
    last = current_season_start(now)
    if last < first:
        return []
    return list(range(first, last + 1))


def count_duplicate_player_dates(pairs: Sequence[tuple[int, date]]) -> int:
    """Return how many ``(player_id, game_date_et)`` keys appear more than once."""
    counts = Counter(pairs)
    return sum(1 for count in counts.values() if count > 1)


def collapse_stats(rows: Sequence[ParsedStat]) -> tuple[list[ParsedStat], list[ParsedStat]]:
    """Keep one stat per player and Eastern date.

    The same ``(game_id, player_id)`` keeps the last row in input order.
    Two games on the same Eastern date keep the lower ``game_id``. The
    other game is a collision, not a second stored row.
    """
    ordered = sorted(rows, key=lambda row: (row.game_id, row.player_id))
    folded: dict[tuple[int, int], ParsedStat] = {}
    for row in ordered:
        folded[(row.game_id, row.player_id)] = row
    grouped: dict[tuple[int, date], list[ParsedStat]] = {}
    for row in folded.values():
        grouped.setdefault((row.player_id, row.game_date_et), []).append(row)
    keepers: list[ParsedStat] = []
    collisions: list[ParsedStat] = []
    for group in grouped.values():
        group.sort(key=lambda row: row.game_id)
        keepers.append(group[0])
        collisions.extend(group[1:])
    keepers.sort(key=lambda row: (row.game_date_et, row.player_id, row.game_id))
    collisions.sort(key=lambda row: (row.game_id, row.player_id))
    return keepers, collisions


def prepare_games(
    raw_rows: Sequence[object],
    requested_season_type: str,
    season_year: int,
) -> GameBatch:
    """Parse one season type. Drop preseason. Date the game from its tip.

    A row ``parse_game`` returns is kept, including NBA Cup group games.
    The Cup championship never comes back from ``parse_game``.
    """
    kept: dict[int, tuple[ScheduleGame, str | None]] = {}
    excluded = 0
    problems: list[str] = []
    for raw in raw_rows:
        if not isinstance(raw, dict):
            problems.append("game payload was not an object")
            continue
        if _labeled_type(raw, requested_season_type) == "preseason":
            excluded += 1
            continue
        try:
            parsed = parse_game(raw, requested_season_type)
        except ScheduleParseError as exc:
            problems.append(str(exc))
            continue
        if parsed is None:
            continue
        if season_start_year(parsed.season) != season_year:
            problems.append(f"game {parsed.game_id} is not in season {season_year}")
            continue
        api_date = raw.get("date") if isinstance(raw.get("date"), str) else None
        kept[parsed.game_id] = (parsed, api_date)
    games = tuple(
        item[0]
        for item in sorted(kept.values(), key=lambda item: (item[0].tip_utc, item[0].game_id))
    )
    realignments = tuple(
        Realignment(
            game_id=game.game_id,
            api_date=api_date,
            game_date_et=game.game_date_et,
            season=game.season,
        )
        for game, api_date in (kept[game.game_id] for game in games)
        if api_date is not None and api_date != game.game_date_et.isoformat()
    )
    return GameBatch(
        games=games,
        excluded_preseason=excluded,
        realignments=realignments,
        problems=tuple(problems),
    )


def prepare_stats(
    raw_rows: Sequence[object],
    games: Mapping[int, StoredTip],
) -> StatBatch:
    """Attach each stat to the Eastern tip date of its stored game.

    The stat's own ``date`` is ignored. Preseason rows are counted and
    dropped. A player who already has a row for that Eastern date, inside
    this batch, is a collision.
    """
    known_teams = {tip.home_team_id for tip in games.values()} | {
        tip.away_team_id for tip in games.values()
    }
    parsed: list[ParsedStat] = []
    rejected = 0
    excluded = 0
    for raw in raw_rows:
        if not isinstance(raw, dict):
            rejected += 1
            continue
        embedded = raw.get("game") if isinstance(raw.get("game"), dict) else {}
        if _labeled_type(embedded, "") == "preseason":
            excluded += 1
            continue
        game_id = embedded.get("id")
        if type(game_id) is not int or game_id not in games:
            continue
        tip = games[game_id]
        try:
            row = _parse_stat(raw, tip, known_teams)
        except InvalidStatError:
            rejected += 1
            continue
        parsed.append(row)
    keepers, collisions = collapse_stats(parsed)
    return StatBatch(
        keepers=tuple(keepers),
        collisions=tuple(collisions),
        rejected=rejected,
        excluded_preseason=excluded,
    )


def prepare_opening_props(raw_rows: Sequence[object], game_id: int) -> tuple[OpeningProp, ...]:
    """Keep the earliest over/under line per player, market, and book.

    Milestone props and partial-game props are skipped. A repeated key keeps
    the earlier ``opened_at``, then the lower line.
    """
    chosen: dict[tuple[int, str, str], OpeningProp] = {}
    for raw in raw_rows:
        if not isinstance(raw, dict):
            continue
        prop = _parse_prop(raw, game_id)
        if prop is None:
            continue
        key = (prop.player_id, prop.market, prop.vendor)
        current = chosen.get(key)
        if current is None or (prop.opened_at, prop.line) < (current.opened_at, current.line):
            chosen[key] = prop
    return tuple(
        sorted(chosen.values(), key=lambda item: (item.player_id, item.market, item.vendor))
    )


class PacedSource:
    """Call a historical source with a gap between attempts and backoff on 429/5xx."""

    def __init__(self, inner: Any, pace: Pace) -> None:
        self._inner = inner
        self._pace = pace
        self._last: float | None = None

    def season_games(self, season: int, season_type: str) -> list[dict[str, Any]]:
        """Fetch games, pacing and retrying the inner call."""
        return self._call(self._inner.season_games, season, season_type)

    def season_stats(self, season: int, season_type: str) -> list[dict[str, Any]]:
        """Fetch stats, pacing and retrying the inner call."""
        return self._call(self._inner.season_stats, season, season_type)

    def opening_player_props(self, game_id: int) -> OpeningPropsResult:
        """Fetch opening props, pacing and retrying the inner call."""
        return self._call(self._inner.opening_player_props, game_id)

    def _wait_turn(self) -> None:
        if self._last is None or self._pace.min_interval <= 0:
            return
        wait = self._pace.min_interval - (self._pace.clock() - self._last)
        if wait > 0:
            self._pace.sleep(wait)

    def _call(self, fn: Callable[..., Any], *args: Any) -> Any:
        last_problem = "no attempt made"
        for attempt in range(self._pace.max_retries + 1):
            self._wait_turn()
            try:
                result = fn(*args)
            except BdlAuthError:
                raise
            except (RetryableRequest, BdlRetryExhausted) as exc:
                self._last = self._pace.clock()
                last_problem = str(exc)
            else:
                self._last = self._pace.clock()
                return result
            if attempt < self._pace.max_retries:
                self._pace.sleep(self._pace.backoff(attempt))
        raise BackfillRetryExhausted(
            f"gave up after {self._pace.max_retries} retries ({last_problem})"
        )


class BdlHistoricalSource:
    """Adapt ``BdlClient`` to the three backfill reads."""

    def __init__(self, client: Any) -> None:
        self._client = client

    def season_games(self, season: int, season_type: str) -> list[dict[str, Any]]:
        """Return ``client.season_games``."""
        return self._client.season_games(season, season_type)

    def season_stats(self, season: int, season_type: str) -> list[dict[str, Any]]:
        """Return ``client.season_stats``."""
        return self._client.season_stats(season, season_type)

    def opening_player_props(self, game_id: int) -> OpeningPropsResult:
        """Translate the client's ``(rows, unavailable)`` pair."""
        try:
            rows, unavailable = self._client.opening_player_props(game_id)
        except BdlApiError as exc:
            if exc.status in (404, 422):
                return OpeningPropsResult(rows=(), unavailable=True)
            raise
        return OpeningPropsResult(rows=tuple(rows), unavailable=unavailable)


class Checkpoint:
    """JSON file of finished unit keys. Missing file means nothing is finished.

    ``dry_run`` records whether the file was produced without a database.
    A later database run refuses a dry-run file unless the caller refreshes.
    """

    def __init__(
        self,
        path: Path,
        units: dict[str, dict[str, Any]],
        *,
        dry_run: bool = False,
    ) -> None:
        self.path = path
        self.units = units
        self.dry_run = dry_run

    @classmethod
    def load(cls, path: Path) -> Checkpoint:
        """Read a checkpoint. A missing file is an empty run. Bad JSON raises."""
        if not path.exists():
            return cls(path, {})
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise BackfillPathError(f"checkpoint could not be read: {path}") from exc
        if not isinstance(data, dict):
            raise BackfillPathError(f"checkpoint units must be an object: {path}")
        units = data.get("units")
        if not isinstance(units, dict):
            raise BackfillPathError(f"checkpoint units must be an object: {path}")
        dry_run = data.get("dry_run", False)
        if not isinstance(dry_run, bool):
            raise BackfillPathError(f"checkpoint dry_run must be a boolean: {path}")
        return cls(path, units, dry_run=dry_run)

    def save(self) -> None:
        """Replace the file. A path inside a git checkout is refused."""
        _atomic_json(
            self.path,
            {"version": 1, "dry_run": self.dry_run, "units": self.units},
        )


def run_backfill(
    conn: Any | None,
    source: Any,
    *,
    seasons: Sequence[int],
    report_path: Path,
    checkpoint_path: Path,
    now: datetime,
    pace: Pace | None = None,
    buffer: timedelta = GAME_DURATION_BUFFER,
    refresh: bool = False,
    commit: bool = False,
) -> dict[str, Any]:
    """Fetch, upsert, and write the coverage report.

    ``conn`` None is a dry run: nothing is written to Postgres. Finished
    units in the checkpoint are skipped unless ``refresh`` is set. A
    database run refuses a checkpoint whose ``dry_run`` flag is true unless
    ``refresh`` replaces that file. A dry run refuses a checkpoint whose
    ``dry_run`` flag is false and leaves that file unchanged. Each database
    unit commits when ``commit`` is true, and otherwise runs inside a
    savepoint so a failed unit does not abort earlier units.
    """
    _refuse_inside_repo(report_path)
    _refuse_inside_repo(checkpoint_path)
    if buffer <= timedelta(0):
        raise ValueError("game duration buffer must be positive")
    store = _open_checkpoint(checkpoint_path, dry_run=conn is None, refresh=refresh)
    paced = source if isinstance(source, PacedSource) else PacedSource(source, pace or Pace())
    errors: list[dict[str, str]] = []
    try:
        for season_year in seasons:
            for season_type in BACKFILL_SEASON_TYPES:
                _run_games_unit(
                    conn,
                    paced,
                    store,
                    season_year,
                    season_type,
                    commit=commit,
                    errors=errors,
                )
                _run_stats_unit(
                    conn,
                    paced,
                    store,
                    season_year,
                    season_type,
                    buffer=buffer,
                    commit=commit,
                    errors=errors,
                )
            _run_prop_units(
                conn,
                paced,
                store,
                season_year,
                commit=commit,
                errors=errors,
            )
    except BdlAuthError as exc:
        errors.append({"unit": "auth", "error": str(exc)})
        report = _build_report(
            conn,
            store,
            seasons=list(seasons),
            buffer=buffer,
            errors=errors,
            now=now,
            dry_run=conn is None,
        )
        write_backfill_report(report, report_path)
        raise
    report = _build_report(
        conn,
        store,
        seasons=list(seasons),
        buffer=buffer,
        errors=errors,
        now=now,
        dry_run=conn is None,
    )
    write_backfill_report(report, report_path)
    return report


def write_backfill_report(report: Mapping[str, Any], path: Path) -> None:
    """Write the report JSON. Refuse a path inside a git work tree."""
    _atomic_json(path, report)


def render_report(report: Mapping[str, Any]) -> str:
    """Serialize a report with stable key order."""
    return json.dumps(report, indent=2, sort_keys=True) + "\n"


class DryRunSource:
    """A tiny 2020-21 sample used by ``--dry-run``. No network and no database.

    The sample has a UTC-midnight rollover, a postponed tip, a preseason row,
    a duplicate stat payload, a doubleheader, one opening line, and games
    with no stored prop history.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        regular_late = _sample_game(
            81001,
            "2021-01-16T03:30:00Z",
            "2021-01-16",
            "regular",
        )
        regular_postponed = _sample_game(
            81005,
            "2021-01-22T00:30:00Z",
            "2021-01-20",
            "regular",
        )
        regular_second = _sample_game(
            81006,
            "2021-01-16T02:00:00Z",
            "2021-01-15",
            "regular",
        )
        preseason = _sample_game(
            81002,
            "2020-12-15T00:00:00Z",
            "2020-12-14",
            "preseason",
        )
        playin = _sample_game(81003, "2021-05-19T02:00:00Z", "2021-05-18", "playin")
        playoffs = _sample_game(81004, "2021-06-01T00:00:00Z", "2021-05-31", "playoffs")
        self._games = {
            "regular": [regular_late, preseason, regular_postponed, regular_second],
            "playin": [playin],
            "playoffs": [playoffs],
        }
        late_stat = _sample_stat(regular_late, 91001, "Casey", "Sample")
        self._stats = {
            "regular": [
                late_stat,
                late_stat,
                _sample_stat(regular_postponed, 91002, "Riley", "Sample"),
                _sample_stat(regular_second, 91001, "Casey", "Sample"),
            ],
            "playin": [_sample_stat(playin, 91003, "Jordan", "Sample")],
            "playoffs": [_sample_stat(playoffs, 91004, "Avery", "Sample")],
        }
        self._props = {81001: tuple(_load_synthetic("dry_run_opening_props.json"))}

    def season_games(self, season: int, season_type: str) -> list[dict[str, Any]]:
        """Return the 2020 sample for one requested season type, else nothing."""
        self.calls.append(("games", season, season_type))
        if season != 2020:
            return []
        return list(self._games.get(season_type, []))

    def season_stats(self, season: int, season_type: str) -> list[dict[str, Any]]:
        """Return the 2020 sample stats for one requested season type."""
        self.calls.append(("stats", season, season_type))
        if season != 2020:
            return []
        return list(self._stats.get(season_type, []))

    def opening_player_props(self, game_id: int) -> OpeningPropsResult:
        """Return the sample line for game 81001. Every other game has no history."""
        self.calls.append(("props", game_id))
        rows = self._props.get(game_id)
        if rows is None:
            return OpeningPropsResult(rows=(), unavailable=True)
        return OpeningPropsResult(rows=tuple(rows), unavailable=False)


def _load_synthetic(name: str) -> Any:
    """Read a packaged synthetic JSON file next to this module."""
    path = Path(__file__).resolve().parent / "synthetic" / name
    return json.loads(path.read_text(encoding="utf-8"))


def _sample_game(
    game_id: int,
    tip: str,
    api_date: str,
    season_type: str,
) -> dict[str, Any]:
    """Fill the packaged game shape with one sample tip and season type."""
    payload = _load_synthetic("dry_run_game.json")
    payload["id"] = game_id
    payload["date"] = api_date
    payload["season"] = 2020
    payload["status"] = "Final"
    payload["postseason"] = season_type == "playoffs"
    payload["datetime"] = tip
    payload["season_type"] = season_type
    payload["ist_stage"] = None
    return payload


def _sample_stat(game: Mapping[str, Any], player_id: int, first: str, last: str) -> dict[str, Any]:
    """Fill the packaged stat shape for one player on one sample game."""
    payload = _load_synthetic("dry_run_stat.json")
    player = dict(payload["player"])
    player["id"] = player_id
    player["first_name"] = first
    player["last_name"] = last
    payload["player"] = player
    payload["game"] = dict(game)
    return payload


def _labeled_type(raw: Mapping[str, Any], requested: str) -> str:
    labeled = raw.get("season_type")
    if isinstance(labeled, str) and labeled.strip():
        return labeled.strip().casefold()
    return requested.strip().casefold()


def _parse_stat(raw: Mapping[str, Any], tip: StoredTip, known_teams: set[int]) -> ParsedStat:
    player = raw.get("player") if isinstance(raw.get("player"), dict) else {}
    player_id = player.get("id")
    if type(player_id) is not int:
        raise InvalidStatError("player id is missing")
    player_team_id = player.get("team_id") if type(player.get("team_id")) is int else None
    side = raw.get("team") if isinstance(raw.get("team"), dict) else {}
    game_team_id = side.get("id") if type(side.get("id")) is int else None
    team_id = game_team_id if game_team_id is not None else player_team_id
    if team_id is not None and team_id not in known_teams:
        raise InvalidStatError("player team is not on the game")
    values = {name: parse_counting(raw.get(name), name) for name in _COUNTING}
    position = player.get("position")
    return ParsedStat(
        game_id=tip.game_id,
        player_id=player_id,
        game_date_et=tip.game_date_et,
        starter=None,
        minutes=parse_minutes(raw.get("min")),
        pts=values["pts"],
        reb=values["reb"],
        ast=values["ast"],
        fg3m=values["fg3m"],
        stl=values["stl"],
        blk=values["blk"],
        first_name=str(player.get("first_name") or ""),
        last_name=str(player.get("last_name") or ""),
        position=None if position is None else str(position),
        team_id=team_id,
        player_team_id=player_team_id if player_team_id is not None else game_team_id,
    )


def _parse_prop(raw: Mapping[str, Any], game_id: int) -> OpeningProp | None:
    if raw.get("game_id") != game_id:
        return None
    player_id = raw.get("player_id")
    if type(player_id) is not int:
        return None
    market = _PROP_TYPES.get(raw.get("prop_type"))  # type: ignore[arg-type]
    if market is None:
        return None
    body = raw.get("market")
    if not isinstance(body, dict) or body.get("type") != "over_under":
        return None
    line = _parse_line(raw.get("line_value"))
    if line is None:
        return None
    over_odds = _legal_american(body.get("over_odds"))
    under_odds = _legal_american(body.get("under_odds"))
    if over_odds is None and under_odds is None:
        return None
    vendor = raw.get("vendor")
    if not isinstance(vendor, str) or not vendor.strip():
        return None
    opened_raw = raw.get("opened_at")
    if not isinstance(opened_raw, str):
        return None
    try:
        opened = parse_tip(opened_raw)
    except ValueError:
        return None
    return OpeningProp(
        game_id=game_id,
        player_id=player_id,
        market=market,
        vendor=vendor.strip(),
        line=line,
        opened_at=opened,
        over_odds=over_odds,
        under_odds=under_odds,
        available_at=opened,
    )


def _parse_line(value: object) -> Decimal | None:
    """Return a finite line. Floats go through ``str`` so 21.5 stays 21.5."""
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


def _legal_american(price: object) -> int | None:
    """Return a price at or outside 100. Anything inside (-100, 100) is dropped."""
    if isinstance(price, bool) or price is None:
        return None
    number: int | None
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


def _tip_from_game(game: ScheduleGame) -> StoredTip:
    return StoredTip(
        game_id=game.game_id,
        season=game.season,
        season_type=game.season_type,
        tip_utc=game.tip_utc,
        game_date_et=game.game_date_et,
        home_team_id=game.home.team_id,
        away_team_id=game.away.team_id,
    )


def _dump_tip(tip: StoredTip) -> dict[str, Any]:
    return {
        "game_id": tip.game_id,
        "season": tip.season,
        "season_type": tip.season_type,
        "tip_utc": tip.tip_utc.astimezone(UTC).isoformat(),
        "game_date_et": tip.game_date_et.isoformat(),
        "home_team_id": tip.home_team_id,
        "away_team_id": tip.away_team_id,
    }


def _load_tip(payload: Mapping[str, Any]) -> StoredTip:
    return StoredTip(
        game_id=int(payload["game_id"]),
        season=str(payload["season"]),
        season_type=str(payload["season_type"]),
        tip_utc=parse_tip(str(payload["tip_utc"])),
        game_date_et=date.fromisoformat(str(payload["game_date_et"])),
        home_team_id=int(payload["home_team_id"]),
        away_team_id=int(payload["away_team_id"]),
    )


def _run_games_unit(
    conn: Any | None,
    source: PacedSource,
    store: Checkpoint,
    season_year: int,
    season_type: str,
    *,
    commit: bool,
    errors: list[dict[str, str]],
) -> None:
    key = f"games:{season_year}:{season_type}"
    if key in store.units:
        return
    try:
        raw = source.season_games(season_year, season_type)
        batch = prepare_games(raw, season_type, season_year)
        tips = tuple(_tip_from_game(game) for game in batch.games)
        if conn is not None:
            _run_unit(conn, commit, lambda: _write_games(conn, batch.games))
        record: dict[str, Any] = {
            "excluded_preseason": batch.excluded_preseason,
            "realignments": [_dump_realignment(item) for item in batch.realignments],
            "game_ids": [tip.game_id for tip in tips],
            "problems": list(batch.problems),
        }
        if conn is None:
            record["games"] = [_dump_tip(tip) for tip in tips]
        _remember(store, key, record)
    except BdlAuthError:
        raise
    except Exception as exc:
        errors.append({"unit": key, "error": str(exc)})


def _run_stats_unit(
    conn: Any | None,
    source: PacedSource,
    store: Checkpoint,
    season_year: int,
    season_type: str,
    *,
    buffer: timedelta,
    commit: bool,
    errors: list[dict[str, str]],
) -> None:
    games_key = f"games:{season_year}:{season_type}"
    key = f"stats:{season_year}:{season_type}"
    if games_key not in store.units or key in store.units:
        return
    try:
        games = _tips_for_unit(conn, store.units[games_key], season_label(season_year), season_type)
        raw = source.season_stats(season_year, season_type)
        batch = prepare_stats(raw, games)
        quarantined = 0
        if conn is not None:
            quarantined = _run_unit(
                conn,
                commit,
                lambda: _write_stats(conn, batch, games, buffer),
            )
        stat_keys = [
            [
                row.player_id,
                row.game_date_et.isoformat(),
                row.game_id,
                games[row.game_id].tip_utc.astimezone(UTC).isoformat(),
                estimated_stat_available_at(games[row.game_id].tip_utc, buffer).isoformat(),
            ]
            for row in batch.keepers
        ]
        collisions = len(batch.collisions) + (quarantined or 0)
        if conn is None:
            collisions += _drop_existing_dry_keys(store, stat_keys)
        record = {
            "rejected": batch.rejected,
            "excluded_preseason": batch.excluded_preseason,
            "collisions": collisions,
            "stat_rows": len(stat_keys),
        }
        if conn is None:
            record["stat_keys"] = stat_keys
        _remember(store, key, record)
    except BdlAuthError:
        raise
    except Exception as exc:
        errors.append({"unit": key, "error": str(exc)})


def _run_prop_units(
    conn: Any | None,
    source: PacedSource,
    store: Checkpoint,
    season_year: int,
    *,
    commit: bool,
    errors: list[dict[str, str]],
) -> None:
    label = season_label(season_year)
    seen: set[int] = set()
    for season_type in BACKFILL_SEASON_TYPES:
        unit = store.units.get(f"games:{season_year}:{season_type}")
        if not unit:
            continue
        for game_id in unit.get("game_ids", []):
            if game_id in seen:
                continue
            seen.add(game_id)
            key = f"props:{game_id}"
            if key in store.units:
                continue
            try:
                result = source.opening_player_props(game_id)
                props = () if result.unavailable else prepare_opening_props(result.rows, game_id)
                if conn is not None and props:
                    _run_unit(conn, commit, lambda props=props: _write_props(conn, props))
                _remember(
                    store,
                    key,
                    {
                        "game_id": game_id,
                        "season": label,
                        "unavailable": result.unavailable,
                        "stored": len(props),
                    },
                )
            except BdlAuthError:
                raise
            except Exception as exc:
                errors.append({"unit": key, "error": str(exc)})


def _drop_existing_dry_keys(store: Checkpoint, stat_keys: list[list[Any]]) -> int:
    """Remove keepers whose player and date were already kept. Return how many moved."""
    owned = {
        (item[0], item[1])
        for key, unit in store.units.items()
        if key.startswith("stats:")
        for item in unit.get("stat_keys", [])
    }
    kept: list[list[Any]] = []
    moved = 0
    for item in stat_keys:
        pair = (item[0], item[1])
        if pair in owned:
            moved += 1
            continue
        owned.add(pair)
        kept.append(item)
    stat_keys[:] = kept
    return moved


def _tips_for_unit(
    conn: Any | None,
    unit: Mapping[str, Any],
    season: str,
    season_type: str,
) -> dict[int, StoredTip]:
    if conn is not None:
        return _load_tips(conn, season, season_type)
    return {tip.game_id: tip for tip in (_load_tip(item) for item in unit.get("games", []))}


def _remember(store: Checkpoint, key: str, record: dict[str, Any]) -> None:
    store.units[key] = record
    try:
        store.save()
    except Exception:
        store.units.pop(key, None)
        raise


def _run_unit(conn: Any, commit: bool, write: Callable[[], int]) -> int:
    """Run ``write`` in a committed transaction or a savepoint. Return its count."""
    if commit:
        try:
            count = write()
        except Exception:
            conn.rollback()
            raise
        conn.commit()
        return count
    conn.execute("SAVEPOINT backfill_unit")
    try:
        count = write()
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT backfill_unit")
        raise
    conn.execute("RELEASE SAVEPOINT backfill_unit")
    return count


def _open_checkpoint(path: Path, *, dry_run: bool, refresh: bool) -> Checkpoint:
    """Load or start a checkpoint. A dry run never rewrites a database file."""
    existed = path.exists()
    if existed and dry_run:
        loaded = Checkpoint.load(path)
        if not loaded.dry_run:
            raise BackfillPathError(
                f"checkpoint was written by a database run; use a separate checkpoint path: {path}"
            )
        if refresh:
            return Checkpoint(path, {}, dry_run=True)
        return loaded
    if refresh:
        return Checkpoint(path, {}, dry_run=dry_run)
    store = Checkpoint.load(path)
    if not dry_run and store.dry_run:
        raise BackfillPathError(
            "checkpoint was written by a dry run; use a separate checkpoint path "
            f"or --refresh: {path}"
        )
    if not existed:
        store.dry_run = dry_run
    return store


def _release_player_date_conflicts(conn: Any, game: ScheduleGame) -> None:
    """Quarantine the higher game when a new tip lands on an occupied ET date.

    Call this immediately before that game's ``tip_utc`` update. Another game
    earlier in the same batch may already have moved onto the target date.
    ``games.game_date_et`` is generated from ``tip_utc`` and cascades onto
    ``player_game_stats``. The unique player/date key would abort that update
    when the player already has another game on the target date. The higher
    ``game_id`` row is removed first. The lower row stays.
    """
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT game_date_et, game_date_et_from_tip(%s) AS target_date
            FROM games
            WHERE game_id = %s
            """,
            (game.tip_utc, game.game_id),
        )
        current = cur.fetchone()
        if current is None or current["game_date_et"] == current["target_date"]:
            return
        target = current["target_date"]
        cur.execute(
            """
            SELECT other.game_id AS other_game_id, moving.player_id
            FROM player_game_stats AS moving
            JOIN player_game_stats AS other
              ON other.player_id = moving.player_id
             AND other.game_date_et = %s
             AND other.game_id <> moving.game_id
            WHERE moving.game_id = %s
            """,
            (target, game.game_id),
        )
        conflicts = list(cur.fetchall())
    for conflict in conflicts:
        loser = max(game.game_id, int(conflict["other_game_id"]))
        _quarantine_replaced_stat(conn, int(conflict["player_id"]), loser, target)


def _quarantine_replaced_stat(conn: Any, player_id: int, game_id: int, on: date) -> None:
    """Move one stat into ``stats_quarantine`` and delete it."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT game_id, player_id, starter, "min" AS minutes,
                   pts, reb, ast, fg3m, stl, blk, available_at
            FROM player_game_stats
            WHERE game_id = %s AND player_id = %s
            """,
            (game_id, player_id),
        )
        row = cur.fetchone()
        if row is None:
            return
        cur.execute(
            """
            INSERT INTO stats_quarantine (
                player_id, game_date_et, game_id, conflict_reason, source, raw_payload
            ) VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (player_id, game_date_et, game_id) DO UPDATE
            SET conflict_reason = EXCLUDED.conflict_reason,
                source = EXCLUDED.source,
                raw_payload = EXCLUDED.raw_payload
            """,
            (
                player_id,
                on,
                game_id,
                PLAYER_DATE_CONFLICT,
                "bdl_historical",
                Jsonb(_quarantine_payload(row, on)),
            ),
        )
        cur.execute(
            "DELETE FROM player_game_stats WHERE game_id = %s AND player_id = %s",
            (game_id, player_id),
        )


def _quarantine_payload(row: Mapping[str, Any], on: date) -> dict[str, Any]:
    def _number(value: object) -> str | None:
        if value is None:
            return None
        return format(value, "f")

    available = row["available_at"]
    return {
        "game_id": row["game_id"],
        "player_id": row["player_id"],
        "game_date_et": on.isoformat(),
        "starter": row["starter"],
        "min": format(row["minutes"], "f"),
        "pts": _number(row["pts"]),
        "reb": _number(row["reb"]),
        "ast": _number(row["ast"]),
        "fg3m": _number(row["fg3m"]),
        "stl": _number(row["stl"]),
        "blk": _number(row["blk"]),
        "available_at": available.isoformat(),
    }


def _write_games(conn: Any, games: Sequence[ScheduleGame]) -> int:
    teams: dict[int, Team] = {}
    for game in games:
        teams[game.home.team_id] = game.home
        teams[game.away.team_id] = game.away
    upsert_teams(conn, list(teams.values()))
    for game in games:
        _release_player_date_conflicts(conn, game)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO games (
                    game_id, season, season_type, tip_utc, status,
                    home_team_id, away_team_id, available_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (game_id) DO UPDATE SET
                    season = EXCLUDED.season,
                    season_type = EXCLUDED.season_type,
                    tip_utc = EXCLUDED.tip_utc,
                    status = EXCLUDED.status,
                    home_team_id = EXCLUDED.home_team_id,
                    away_team_id = EXCLUDED.away_team_id,
                    available_at = LEAST(games.available_at, EXCLUDED.available_at)
                """,
                (
                    game.game_id,
                    game.season,
                    game.season_type,
                    game.tip_utc,
                    game.status,
                    game.home.team_id,
                    game.away.team_id,
                    game.tip_utc - SCHEDULE_ADVANCE_BUFFER,
                ),
            )
    return len(games)


def _write_stats(
    conn: Any,
    batch: StatBatch,
    games: Mapping[int, StoredTip],
    buffer: timedelta,
) -> int:
    quarantined = 0
    for row in (*batch.keepers, *batch.collisions):
        _upsert_player(conn, row)
    for row in batch.keepers:
        outcome = upsert_player_game_stat(
            conn,
            _to_player_stat(row, games[row.game_id], buffer),
            source="bdl_historical",
        )
        if outcome.outcome == "quarantined":
            quarantined += 1
    for row in batch.collisions:
        upsert_player_game_stat(
            conn,
            _to_player_stat(row, games[row.game_id], buffer),
            source="bdl_historical",
        )
    return quarantined


def _write_props(conn: Any, props: Sequence[OpeningProp]) -> int:
    with conn.cursor() as cur:
        for prop in props:
            cur.execute(
                """
                INSERT INTO players (player_id, first_name, last_name, full_name)
                VALUES (%s, '', '', %s)
                ON CONFLICT (player_id) DO NOTHING
                """,
                (prop.player_id, str(prop.player_id)),
            )
            cur.execute(
                """
                INSERT INTO bdl_opening_props (
                    game_id, player_id, market, vendor, line, opened_at,
                    over_odds, under_odds, market_type, available_at
                ) VALUES (
                    %(game_id)s, %(player_id)s, %(market)s, %(vendor)s, %(line)s,
                    %(opened_at)s, %(over_odds)s, %(under_odds)s, 'over_under',
                    %(available_at)s
                )
                ON CONFLICT (game_id, player_id, market, vendor) DO UPDATE SET
                    line = EXCLUDED.line,
                    opened_at = EXCLUDED.opened_at,
                    over_odds = EXCLUDED.over_odds,
                    under_odds = EXCLUDED.under_odds,
                    available_at = EXCLUDED.available_at
                """,
                {
                    "game_id": prop.game_id,
                    "player_id": prop.player_id,
                    "market": prop.market,
                    "vendor": prop.vendor,
                    "line": prop.line,
                    "opened_at": prop.opened_at,
                    "over_odds": prop.over_odds,
                    "under_odds": prop.under_odds,
                    "available_at": prop.available_at,
                },
            )
    return len(props)


def _to_player_stat(row: ParsedStat, tip: StoredTip, buffer: timedelta) -> PlayerGameStat:
    return PlayerGameStat(
        game_id=row.game_id,
        player_id=row.player_id,
        game_date_et=tip.game_date_et,
        starter=row.starter,
        minutes=row.minutes,
        pts=row.pts,
        reb=row.reb,
        ast=row.ast,
        fg3m=row.fg3m,
        stl=row.stl,
        blk=row.blk,
        available_at=estimated_stat_available_at(tip.tip_utc, buffer),
        team_id=row.team_id,
    )


def _upsert_player(conn: Any, row: ParsedStat) -> None:
    full_name = f"{row.first_name} {row.last_name}".strip() or str(row.player_id)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO players (
                player_id, first_name, last_name, full_name, position, team_id
            ) VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (player_id) DO UPDATE SET
                first_name = EXCLUDED.first_name,
                last_name = EXCLUDED.last_name,
                full_name = EXCLUDED.full_name,
                position = EXCLUDED.position,
                team_id = EXCLUDED.team_id
            """,
            (
                row.player_id,
                row.first_name,
                row.last_name,
                full_name,
                row.position,
                row.player_team_id if row.player_team_id is not None else row.team_id,
            ),
        )


def _load_tips(conn: Any, season: str, season_type: str) -> dict[int, StoredTip]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT game_id, season, season_type, tip_utc, game_date_et,
                   home_team_id, away_team_id
            FROM games
            WHERE season = %s AND season_type = %s
            ORDER BY game_id
            """,
            (season, season_type),
        )
        rows = cur.fetchall()
    return {
        row["game_id"]: StoredTip(
            game_id=row["game_id"],
            season=row["season"],
            season_type=row["season_type"],
            tip_utc=row["tip_utc"],
            game_date_et=row["game_date_et"],
            home_team_id=row["home_team_id"],
            away_team_id=row["away_team_id"],
        )
        for row in rows
    }


def _dump_realignment(item: Realignment) -> dict[str, Any]:
    return {
        "game_id": item.game_id,
        "api_date": item.api_date,
        "game_date_et": item.game_date_et.isoformat(),
        "season": item.season,
    }


def _build_report(
    conn: Any | None,
    store: Checkpoint,
    *,
    seasons: Sequence[int],
    buffer: timedelta,
    errors: list[dict[str, str]],
    now: datetime,
    dry_run: bool,
) -> dict[str, Any]:
    labels = [season_label(year) for year in seasons]
    per_season = [
        _season_row(conn, store, year, label) for year, label in zip(seasons, labels, strict=True)
    ]
    realignments = _realignments(store)
    gaps = _gaps(store)
    excluded = sum(row["excluded_preseason"] for row in per_season)
    collisions = sum(row["player_date_collisions"] for row in per_season)
    rejected = sum(row["rejected_stats"] for row in per_season)
    if conn is None:
        available = _dry_available(store, buffer)
        duplicates = available.pop("duplicates")
    else:
        available = _sql_available(conn, labels, buffer)
        duplicates = _sql_duplicates(conn, labels)
    available["ok"] = (
        duplicates == 0
        and available["mismatch_tip_plus_buffer"] == 0
        and available["visible_at_or_before_tip"] == 0
        and available["opening_prop_available_at_mismatch"] == 0
    )
    totals = {
        "games": sum(row["games"] for row in per_season),
        "box_scores": sum(row["box_scores"] for row in per_season),
        "opening_prop_rows": sum(row["opening_prop_rows"] for row in per_season),
        "games_with_opening_props": sum(row["games_with_opening_props"] for row in per_season),
        "games_without_opening_props": sum(
            row["games_without_opening_props"] for row in per_season
        ),
        "excluded_preseason": excluded,
        "postponed_realignments": len(realignments),
    }
    return {
        "task": "SPO-185",
        "dry_run": dry_run,
        "generated_at": now.astimezone(UTC).isoformat(),
        "first_season": season_label(BACKFILL_FIRST_SEASON),
        "through_season": labels[-1] if labels else None,
        "season_types": list(BACKFILL_SEASON_TYPES),
        "preseason_requested": False,
        "game_duration_buffer_hours": buffer.total_seconds() / 3600,
        "per_season": per_season,
        "totals": totals,
        "excluded_preseason": excluded,
        "postponed_realignments": realignments,
        "duplicate_player_game_dates": duplicates,
        "player_date_collisions": collisions,
        "rejected_stats": rejected,
        "available_at": available,
        "gaps": gaps,
        "errors": sorted(errors, key=lambda item: item["unit"]),
    }


def _season_row(
    conn: Any | None,
    store: Checkpoint,
    season_year: int,
    label: str,
) -> dict[str, Any]:
    excluded = 0
    realignments = 0
    game_ids: list[int] = []
    collisions = 0
    rejected = 0
    dry_stats = 0
    for season_type in BACKFILL_SEASON_TYPES:
        games_unit = store.units.get(f"games:{season_year}:{season_type}", {})
        stats_unit = store.units.get(f"stats:{season_year}:{season_type}", {})
        excluded += int(games_unit.get("excluded_preseason", 0))
        excluded += int(stats_unit.get("excluded_preseason", 0))
        realignments += sum(
            1 for item in games_unit.get("realignments", []) if item.get("season") == label
        )
        game_ids.extend(games_unit.get("game_ids", []))
        collisions += int(stats_unit.get("collisions", 0))
        rejected += int(stats_unit.get("rejected", 0))
        dry_stats += int(stats_unit.get("stat_rows", 0))
    prop_units = [
        unit
        for key, unit in store.units.items()
        if key.startswith("props:") and unit.get("season") == label
    ]
    props_stored = sum(int(unit.get("stored", 0)) for unit in prop_units)
    games_with_props = sum(1 for unit in prop_units if int(unit.get("stored", 0)) > 0)
    if conn is None:
        games = len(set(game_ids))
        box_scores = dry_stats
    else:
        games = _sql_count(
            conn,
            "SELECT COUNT(*) AS n FROM games WHERE season = %s AND season_type = ANY(%s)",
            (label, list(BACKFILL_SEASON_TYPES)),
        )
        box_scores = _sql_count(
            conn,
            """
            SELECT COUNT(*) AS n
            FROM player_game_stats AS s
            JOIN games AS g ON g.game_id = s.game_id
            WHERE g.season = %s AND g.season_type = ANY(%s)
            """,
            (label, list(BACKFILL_SEASON_TYPES)),
        )
        props_stored = _sql_count(
            conn,
            """
            SELECT COUNT(*) AS n
            FROM bdl_opening_props AS p
            JOIN games AS g ON g.game_id = p.game_id
            WHERE g.season = %s
            """,
            (label,),
        )
        games_with_props = _sql_count(
            conn,
            """
            SELECT COUNT(DISTINCT p.game_id) AS n
            FROM bdl_opening_props AS p
            JOIN games AS g ON g.game_id = p.game_id
            WHERE g.season = %s
            """,
            (label,),
        )
    return {
        "season": label,
        "games": games,
        "box_scores": box_scores,
        "opening_prop_rows": props_stored,
        "games_with_opening_props": games_with_props,
        "games_without_opening_props": games - games_with_props,
        "excluded_preseason": excluded,
        "postponed_realignments": realignments,
        "player_date_collisions": collisions,
        "rejected_stats": rejected,
    }


def _realignments(store: Checkpoint) -> list[dict[str, Any]]:
    rows = [
        item
        for key, unit in store.units.items()
        if key.startswith("games:")
        for item in unit.get("realignments", [])
    ]
    return sorted(rows, key=lambda item: (item["season"], item["game_id"]))


def _gaps(store: Checkpoint) -> list[dict[str, Any]]:
    gaps: list[dict[str, Any]] = []
    for key, unit in store.units.items():
        if not key.startswith("games:"):
            continue
        for problem in unit.get("problems", []):
            gaps.append({"kind": "game_problem", "unit": key, "message": problem})
    for key, unit in store.units.items():
        if not key.startswith("props:"):
            continue
        stored = int(unit.get("stored", 0))
        if stored > 0:
            continue
        kind = "opening_props_unavailable" if unit.get("unavailable") else "opening_props_empty"
        gaps.append(
            {
                "kind": kind,
                "game_id": unit.get("game_id"),
                "season": unit.get("season"),
            }
        )
    return sorted(
        gaps, key=lambda item: (str(item.get("season")), str(item.get("game_id")), item["kind"])
    )


def _dry_available(store: Checkpoint, buffer: timedelta) -> dict[str, Any]:
    keys = [
        item
        for key, unit in store.units.items()
        if key.startswith("stats:")
        for item in unit.get("stat_keys", [])
    ]
    mismatch = 0
    early = 0
    for item in keys:
        tip = parse_tip(item[3])
        available = parse_tip(item[4])
        if available < estimated_stat_available_at(tip, buffer):
            mismatch += 1
        if available <= tip:
            early += 1
    prop_mismatch = 0
    prop_rows = 0
    for key, unit in store.units.items():
        if key.startswith("props:") and int(unit.get("stored", 0)) > 0:
            prop_rows += int(unit["stored"])
    duplicates = count_duplicate_player_dates(
        [(item[0], date.fromisoformat(item[1])) for item in keys]
    )
    return {
        "box_score_rows_checked": len(keys),
        "mismatch_tip_plus_buffer": mismatch,
        "visible_at_or_before_tip": early,
        "opening_prop_rows_checked": prop_rows,
        "opening_prop_available_at_mismatch": prop_mismatch,
        "duplicates": duplicates,
    }


def _sql_available(conn: Any, labels: Sequence[str], buffer: timedelta) -> dict[str, Any]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT COUNT(*) AS checked,
                   COUNT(*) FILTER (
                       WHERE s.available_at < (g.tip_utc + %(buffer)s)
                   ) AS mismatch,
                   COUNT(*) FILTER (
                       WHERE s.available_at <= g.tip_utc
                   ) AS early
            FROM player_game_stats AS s
            JOIN games AS g ON g.game_id = s.game_id
            WHERE g.season = ANY(%(seasons)s)
            """,
            {"buffer": buffer, "seasons": list(labels)},
        )
        stats = cur.fetchone()
        cur.execute(
            """
            SELECT COUNT(*) AS checked,
                   COUNT(*) FILTER (
                       WHERE p.available_at IS DISTINCT FROM p.opened_at
                   ) AS mismatch
            FROM bdl_opening_props AS p
            JOIN games AS g ON g.game_id = p.game_id
            WHERE g.season = ANY(%s)
            """,
            (list(labels),),
        )
        props = cur.fetchone()
    return {
        "box_score_rows_checked": stats["checked"],
        "mismatch_tip_plus_buffer": stats["mismatch"],
        "visible_at_or_before_tip": stats["early"],
        "opening_prop_rows_checked": props["checked"],
        "opening_prop_available_at_mismatch": props["mismatch"],
    }


def _sql_duplicates(conn: Any, labels: Sequence[str]) -> int:
    return _sql_count(
        conn,
        """
        SELECT COUNT(*) AS n FROM (
            SELECT s.player_id, s.game_date_et
            FROM player_game_stats AS s
            JOIN games AS g ON g.game_id = s.game_id
            WHERE g.season = ANY(%s)
            GROUP BY s.player_id, s.game_date_et
            HAVING COUNT(*) > 1
        ) AS duplicate_dates
        """,
        (list(labels),),
    )


def _sql_count(conn: Any, sql: str, params: object) -> int:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return int(row["n"])


def _refuse_inside_repo(path: Path) -> None:
    if path_inside_repository(path):
        raise BackfillPathError(f"refusing to write inside the git repository: {path}")


def _atomic_json(path: Path, payload: object) -> None:
    _refuse_inside_repo(path)
    destination = Path(os.path.abspath(Path(os.path.expanduser(path))))
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".spo-185-", suffix=".tmp", dir=destination.parent)
    temp_path = Path(temporary)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(render_report(payload))  # type: ignore[arg-type]
        os.replace(temp_path, destination)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise
