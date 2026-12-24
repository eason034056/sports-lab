"""Fetch today and tomorrow in Eastern Time and upsert counting games.

Published games are regular season, play-in, playoffs, and NBA Cup games
other than the championship. Preseason is never requested. A row labeled
``preseason``, or an NBA Cup row whose ``ist_stage`` is ``Championship``,
is dropped. Group, quarterfinal, and semifinal Cup games count. A missing
``ist_stage`` is not treated as the championship.

``game_date_et`` is the America/New_York calendar date of ``tip_utc``. The
API ``date`` field is not stored. Updating ``tip_utc`` lets the generated
column and the ``player_game_stats`` foreign key cascade the new date.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
COUNTING_SEASON_TYPES = ("regular", "ist", "playin", "playoffs")
NBA_CUP_CHAMPIONSHIP_STAGE = "championship"


class ScheduleParseError(Exception):
    """A counting game is missing a tip or a team and cannot be stored."""

    def __init__(self, game_id: int | None, message: str) -> None:
        self.game_id = game_id
        super().__init__(message)


@dataclass(frozen=True)
class Team:
    """One team row."""

    team_id: int
    abbreviation: str
    full_name: str
    conference: str | None = None
    division: str | None = None


@dataclass(frozen=True)
class ScheduleGame:
    """One counting game ready to upsert and publish."""

    game_id: int
    season: str
    season_type: str
    tip_utc: datetime
    game_date_et: date
    status: str | None
    home: Team
    away: Team
    postseason: bool
    stage: str
    ist_stage: str | None


class SchedulePublisher(Protocol):
    """Writes the schedule payload. Called only after checks pass."""

    def publish(self, payload: dict[str, Any]) -> None:
        """Store ``payload``."""


def game_date_et_from_tip(tip_utc: datetime) -> date:
    """Return the America/New_York calendar date of ``tip_utc``."""
    if tip_utc.tzinfo is None:
        raise ValueError("tip_utc must be timezone-aware")
    return tip_utc.astimezone(ET).date()


def schedule_window(now: datetime) -> tuple[date, date]:
    """Return today and tomorrow in America/New_York."""
    today = game_date_et_from_tip(now)
    return today, today + timedelta(days=1)


def recent_game_dates(today: date, days: int = 3) -> list[date]:
    """Return ``days`` Eastern dates ending on ``today``, oldest first."""
    if days < 1:
        raise ValueError("days must be at least 1")
    return [today - timedelta(days=offset) for offset in range(days - 1, -1, -1)]


def season_label(start_year: int) -> str:
    """Turn a season start year into ``2025-26``."""
    return f"{start_year}-{str(start_year + 1)[-2:]}"


def season_start_year(season: str) -> int:
    """Return the start year of a ``2025-26`` label."""
    return int(season.split("-", 1)[0])


def is_nba_cup_championship(ist_stage: str | None) -> bool:
    """True when ``ist_stage`` is the NBA Cup championship label."""
    if not isinstance(ist_stage, str):
        return False
    return ist_stage.strip().casefold() == NBA_CUP_CHAMPIONSHIP_STAGE


def counts_for_publish(season_type: str, ist_stage: str | None) -> bool:
    """True for regular season, play-in, playoffs, and counting Cup games.

    Preseason and the NBA Cup championship return False. Other Cup stages
    return True.
    """
    kind = season_type.strip().casefold()
    if kind not in COUNTING_SEASON_TYPES:
        return False
    if is_nba_cup_championship(ist_stage):
        return False
    return True


def parse_tip(value: str) -> datetime:
    """Parse an ISO tip timestamp and return UTC."""
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    tip = datetime.fromisoformat(text)
    if tip.tzinfo is None:
        raise ValueError("tip_utc must be timezone-aware")
    return tip.astimezone(UTC)


def parse_game(raw: Mapping[str, Any], requested_season_type: str) -> ScheduleGame | None:
    """Parse one API game. Return None when the game is not published."""
    labeled = raw.get("season_type")
    if isinstance(labeled, str) and labeled.strip():
        season_type = labeled.strip().casefold()
    else:
        season_type = requested_season_type.strip().casefold()
    ist_stage = raw.get("ist_stage")
    if ist_stage is not None and not isinstance(ist_stage, str):
        ist_stage = str(ist_stage)
    if not counts_for_publish(season_type, ist_stage if isinstance(ist_stage, str) else None):
        return None
    game_id = raw.get("id")
    if type(game_id) is not int:
        raise ScheduleParseError(None, "game is missing an id")
    tip_raw = raw.get("datetime")
    if not isinstance(tip_raw, str) or not tip_raw.strip():
        raise ScheduleParseError(game_id, f"game {game_id} is missing tip_utc")
    try:
        tip = parse_tip(tip_raw)
    except ValueError:
        raise ScheduleParseError(game_id, f"game {game_id} has an invalid tip_utc") from None
    home = parse_team(raw.get("home_team"))
    away = parse_team(raw.get("visitor_team"))
    if home is None or away is None:
        raise ScheduleParseError(game_id, f"game {game_id} is missing a team")
    if home.team_id == away.team_id:
        raise ScheduleParseError(game_id, f"game {game_id} has the same home and away team")
    season_year = raw.get("season")
    if type(season_year) is not int:
        raise ScheduleParseError(game_id, f"game {game_id} is missing a season")
    status = raw.get("status")
    stage = season_type
    if season_type == "ist" and isinstance(ist_stage, str) and ist_stage.strip():
        stage = ist_stage.strip()
    return ScheduleGame(
        game_id=game_id,
        season=season_label(season_year),
        season_type=season_type,
        tip_utc=tip,
        game_date_et=game_date_et_from_tip(tip),
        status=None if status is None else str(status),
        home=home,
        away=away,
        postseason=season_type == "playoffs" or raw.get("postseason") is True,
        stage=stage,
        ist_stage=ist_stage.strip() if isinstance(ist_stage, str) and ist_stage.strip() else None,
    )


def parse_team(raw: object) -> Team | None:
    """Build a team from an API object. Return None when the id or name is absent."""
    if not isinstance(raw, dict):
        return None
    team_id = raw.get("id")
    if type(team_id) is not int:
        return None
    abbreviation = str(raw.get("abbreviation") or "").strip()
    full_name = str(raw.get("full_name") or "").strip()
    if not full_name:
        full_name = f"{raw.get('city') or ''} {raw.get('name') or ''}".strip()
    if not abbreviation or not full_name:
        return None
    conference = raw.get("conference")
    division = raw.get("division")
    return Team(
        team_id=team_id,
        abbreviation=abbreviation,
        full_name=full_name,
        conference=None if conference is None else str(conference),
        division=None if division is None else str(division),
    )


def fetch_schedule(client: Any, dates: Sequence[date]) -> tuple[list[ScheduleGame], list[str]]:
    """Request each counting season type and drop excluded rows.

    ``client.games(dates, season_type)`` is called for regular, ist, play-in,
    and playoffs. Problems are counting games that cannot be stored.
    """
    kept: dict[int, ScheduleGame] = {}
    excluded: set[int] = set()
    problems: list[str] = []
    for season_type in COUNTING_SEASON_TYPES:
        for raw in client.games(dates, season_type):
            if not isinstance(raw, dict):
                continue
            raw_id = raw.get("id")
            game_id = raw_id if type(raw_id) is int else None
            try:
                parsed = parse_game(raw, season_type)
            except ScheduleParseError as exc:
                problems.append(str(exc))
                drop_id = exc.game_id if exc.game_id is not None else game_id
                if drop_id is not None:
                    excluded.add(drop_id)
                    kept.pop(drop_id, None)
                continue
            if parsed is None:
                if game_id is not None:
                    excluded.add(game_id)
                    kept.pop(game_id, None)
                continue
            if parsed.game_id in excluded or parsed.game_id in kept:
                continue
            kept[parsed.game_id] = parsed
    games = sorted(kept.values(), key=lambda item: (item.tip_utc, item.game_id))
    return games, problems


def ingest_schedule(
    conn: Any,
    client: Any,
    dates: Sequence[date],
    *,
    available_at: datetime,
) -> tuple[list[ScheduleGame], list[str]]:
    """Upsert teams and counting games for ``dates``."""
    games, problems = fetch_schedule(client, dates)
    teams: dict[int, Team] = {}
    for game in games:
        teams[game.home.team_id] = game.home
        teams[game.away.team_id] = game.away
    upsert_teams(conn, list(teams.values()))
    upsert_games(conn, games, available_at=available_at)
    return games, problems


def upsert_teams(conn: Any, teams: Sequence[Team]) -> None:
    """Insert or update teams by ``team_id``."""
    with conn.cursor() as cur:
        for team in teams:
            cur.execute(
                """
                INSERT INTO teams (team_id, abbreviation, full_name, conference, division)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (team_id) DO UPDATE SET
                    abbreviation = EXCLUDED.abbreviation,
                    full_name = EXCLUDED.full_name,
                    conference = EXCLUDED.conference,
                    division = EXCLUDED.division
                """,
                (
                    team.team_id,
                    team.abbreviation,
                    team.full_name,
                    team.conference,
                    team.division,
                ),
            )


def upsert_games(conn: Any, games: Sequence[ScheduleGame], *, available_at: datetime) -> None:
    """Insert or update games. ``tip_utc`` is the only source of the ET date."""
    with conn.cursor() as cur:
        for game in games:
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
                    available_at,
                ),
            )


def schedule_payload(games: Sequence[ScheduleGame], generated_at: datetime) -> dict[str, Any]:
    """Build the schedule document. Games are ordered by tip, then id."""
    ordered = sorted(games, key=lambda item: (item.tip_utc, item.game_id))
    return {
        "generated_at": _iso(generated_at),
        "games": [_game_payload(game) for game in ordered],
    }


def _game_payload(game: ScheduleGame) -> dict[str, Any]:
    return {
        "game_id": game.game_id,
        "tip_utc": _iso(game.tip_utc),
        "game_date_et": game.game_date_et.isoformat(),
        "home_team": _team_payload(game.home),
        "away_team": _team_payload(game.away),
        "status": game.status,
        "postseason": game.postseason,
        "stage": game.stage,
    }


def _team_payload(team: Team) -> dict[str, Any]:
    return {
        "team_id": team.team_id,
        "abbreviation": team.abbreviation,
        "full_name": team.full_name,
    }


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(UTC).isoformat()


def dump_schedule(payload: dict[str, Any]) -> str:
    """Serialize a payload with stable key order."""
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def _path_views(path: Path) -> tuple[Path, Path]:
    """Return the absolute path and the symlink-resolved path."""
    expanded = Path(os.path.expanduser(path))
    return Path(os.path.abspath(expanded)), expanded.resolve(strict=False)


def _under_git_root(path: Path) -> bool:
    """True when ``path`` is a git work tree or sits inside one.

    The path itself is included. A checkout root contains ``.git`` directly,
    so checking only ``path.parents`` would treat that root as outside the repo.
    """
    for candidate in (path, *path.parents):
        if (candidate / ".git").exists():
            return True
    return False


def path_inside_repository(path: Path) -> bool:
    """True when ``path``, a ``..`` form of it, or its symlink target is in a git work tree."""
    return any(_under_git_root(view) for view in _path_views(path))


class LocalSchedulePublisher:
    """Write ``schedule.json`` to a path outside the repository.

    The file is written to a temporary sibling and installed with ``os.replace``.
    A path inside the git work tree, including one reached through ``..`` or a
    symlink, raises ``ValueError`` and creates no file.
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def publish(self, payload: dict[str, Any]) -> None:
        if path_inside_repository(self.path):
            raise ValueError("schedule path is inside the git repository")
        destination = Path(os.path.abspath(Path(os.path.expanduser(self.path))))
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".schedule-", suffix=".tmp", dir=destination.parent)
        temp_path = Path(temporary)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(dump_schedule(payload))
            os.replace(temp_path, destination)
        except Exception:
            temp_path.unlink(missing_ok=True)
            raise


class S3SchedulePublisher:
    """Put the schedule document with an injected S3 client."""

    def __init__(self, client: Any, bucket: str, key: str) -> None:
        self._client = client
        self._bucket = bucket
        self._key = key

    def publish(self, payload: dict[str, Any]) -> None:
        self._client.put_object(
            Bucket=self._bucket,
            Key=self._key,
            Body=dump_schedule(payload).encode("utf-8"),
            ContentType="application/json",
        )


class CompositePublisher:
    """Publish to each destination, in order."""

    def __init__(self, publishers: Sequence[SchedulePublisher]) -> None:
        self._publishers = list(publishers)

    def publish(self, payload: dict[str, Any]) -> None:
        for publisher in self._publishers:
            publisher.publish(payload)
