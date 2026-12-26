"""Turn stat rows into the thirty team logs the Event page can filter.

``build_team_log`` is a pure function. It does not read the database or the
clock. Pass the rows that were knowable on ``through`` and the Eastern date
those rows stop at. The return value always has one entry for every club in
``NBA_TEAMS``, including a club with no games.

A row is grouped on ``team``, the player's current club, so the Event page
finds that player on ``gamelog/<CURRENT_TEAM>.json``. ``home`` and
``opponent`` use ``played_for`` when the row carries it, otherwise ``team``.
``played_for`` is the club from that box score. ``home`` is true when that
club is ``home_abbr``, and ``opponent`` is the other club. A pre-trade game
against the current club therefore keeps the old club's home flag, and the
opponent is the current club. A row whose venue club is neither home nor
away is dropped instead of inventing a venue. When ``played_for`` is missing
and ``team`` did not play, the row is dropped the same way.

Zero-minute rows are kept. ``playedOn`` in ``game-log.ts`` treats
``minutes > 0`` as played and a missing date as a DNP, so the file has to
carry the zero-minute line for the teammate filter. ``forms_for`` then
ignores those lines when it scores L10.

The document from ``to_document`` is the object ``gamelogSchema`` parses:
``through``, ``team``, and ``players`` of ``player``, ``position``, and
``games``. ``form`` stays on the Python object and is not written into the
file, because the frontend schema rejects unknown keys.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from gamelog.form import LogForm, forms_for, json_number
from gamelog.teams import (
    COUNTING_STATS,
    NBA_TEAMS,
    POSITION_ALIASES,
    POSITIONS,
    STAT_COMPONENTS,
)

_TEAM_SET = set(NBA_TEAMS)


@dataclass(frozen=True)
class PlayerLog:
    """One player on a team file, plus the L10 form that is not published.

    ``games`` is newest first. ``player_id`` is not written to JSON. It keeps
    two players who share a display name distinct while sorting.
    """

    player: str
    position: str
    player_id: int | None
    games: tuple[dict[str, Any], ...]
    form: dict[str, LogForm]


@dataclass(frozen=True)
class TeamLog:
    """The log for one of the thirty clubs on a single ``through`` date."""

    through: str
    team: str
    players: tuple[PlayerLog, ...]


@dataclass(frozen=True)
class _Kept:
    """One row that survived the sparse-row checks."""

    team: str
    player: str
    player_id: int | None
    position: str
    game_id: int
    date_et: str
    opponent: str
    home: bool
    minutes: int | float
    starter: bool | None
    stats: dict[str, int | float]

    @property
    def identity(self) -> int | str:
        """Group rows for one person. An id wins over the display name."""
        if self.player_id is None:
            return self.player
        return self.player_id


def parse_through(value: date | str) -> date:
    """Accept a ``datetime.date`` or an ``YYYY-MM-DD`` string.

    A ``datetime`` is rejected so a timestamp cannot be read as the UTC
    calendar date instead of the Eastern game date. An impossible day such
    as February 31 is rejected by ``date.fromisoformat``.
    """
    if isinstance(value, datetime) or not isinstance(value, date | str):
        raise TypeError("through must be a date or an YYYY-MM-DD string")
    if isinstance(value, date):
        return value
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"through is not a calendar date: {value}") from exc
    if parsed.isoformat() != value:
        raise ValueError(f"through is not a calendar date: {value}")
    return parsed


def build_team_log(
    rows: Sequence[Mapping[str, Any]],
    through: date | str,
) -> dict[str, TeamLog]:
    """Build all thirty team logs from ``rows`` through ``through``.

    ``rows`` is a sequence of mappings. A mapping that is missing a name, a
    known position, a club, a game date, or a finite minute total is skipped.
    Callers that already filtered on ``available_at`` can pass the query
    result straight in. Dates after ``through`` are skipped here as well, so
    a query that over-fetches cannot leak a later game into the file.
    """
    day = parse_through(through)
    label = day.isoformat()
    kept = _dedupe(_parse_rows(rows, day))
    grouped: dict[tuple[str, int | str], list[_Kept]] = {}
    for item in kept:
        grouped.setdefault((item.team, item.identity), []).append(item)
    by_team: dict[str, list[PlayerLog]] = {team: [] for team in NBA_TEAMS}
    for (team, _identity), items in grouped.items():
        by_team[team].append(_player(items))
    logs: dict[str, TeamLog] = {}
    for team in NBA_TEAMS:
        players = tuple(
            sorted(by_team[team], key=lambda player: (player.player, player.player_id or 0))
        )
        logs[team] = TeamLog(through=label, team=team, players=players)
    return logs


def to_document(log: TeamLog) -> dict[str, Any]:
    """Return the JSON object ``gamelogSchema`` accepts for one team.

    ``form`` and ``player_id`` are omitted on purpose. The frontend schema
    is strict, and the filters read ``date_et``, ``opponent``, ``home``,
    ``minutes``, ``starter``, and ``stats`` only.
    """
    players: list[dict[str, Any]] = []
    for player in log.players:
        games = [
            {
                "date_et": game["date_et"],
                "opponent": game["opponent"],
                "home": game["home"],
                "minutes": game["minutes"],
                "starter": game["starter"],
                "stats": {market: game["stats"][market] for market in STAT_COMPONENTS},
            }
            for game in player.games
        ]
        players.append(
            {
                "player": player.player,
                "position": player.position,
                "games": games,
            }
        )
    return {"through": log.through, "team": log.team, "players": players}


def _player(items: list[_Kept]) -> PlayerLog:
    """Sort one player's games newest first and score every market."""
    ordered = sorted(items, key=lambda item: (item.date_et, item.game_id), reverse=True)
    newest = ordered[0]
    games = [
        {
            "date_et": item.date_et,
            "opponent": item.opponent,
            "home": item.home,
            "minutes": item.minutes,
            "starter": item.starter,
            "stats": dict(item.stats),
            "game_id": item.game_id,
        }
        for item in ordered
    ]
    return PlayerLog(
        player=newest.player,
        position=newest.position,
        player_id=newest.player_id,
        games=tuple(games),
        form=forms_for(games),
    )


def _parse_rows(rows: Sequence[Mapping[str, Any]], through: date) -> list[_Kept]:
    """Keep the rows that can become a published game. Skip the rest."""
    kept: list[_Kept] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        parsed = _parse_row(row, through)
        if parsed is not None:
            kept.append(parsed)
    return kept


def _dedupe(items: list[_Kept]) -> list[_Kept]:
    """Last input row wins for one player, one club, and one Eastern date."""
    chosen: dict[tuple[str, int | str, str], _Kept] = {}
    for item in items:
        chosen[(item.team, item.identity, item.date_et)] = item
    return list(chosen.values())


def _parse_row(row: Mapping[str, Any], through: date) -> _Kept | None:
    """Return one kept game, or ``None`` when the row cannot be published."""
    player = row.get("player")
    if not isinstance(player, str) or not player.strip():
        return None
    position = _position(row.get("position"))
    if position is None:
        return None
    team = _abbr(row.get("team"))
    if team not in _TEAM_SET:
        return None
    played_for = _abbr(row.get("played_for")) if "played_for" in row else None
    venue = played_for if played_for is not None else team
    if venue not in _TEAM_SET:
        return None
    home_abbr = _abbr(row.get("home_abbr"))
    away_abbr = _abbr(row.get("away_abbr"))
    if home_abbr is None or away_abbr is None or home_abbr == away_abbr:
        return None
    if venue == home_abbr:
        home = True
        opponent = away_abbr
    elif venue == away_abbr:
        home = False
        opponent = home_abbr
    else:
        return None
    played_on = _as_date(row.get("date_et"))
    if played_on is None or played_on > through:
        return None
    minutes = _number(row.get("minutes"))
    if minutes is None or minutes < 0:
        return None
    counting: dict[str, Decimal] = {}
    for name in COUNTING_STATS:
        parsed = _counting(row, name)
        if parsed is None:
            return None
        counting[name] = parsed
    stats = _stats(counting)
    game_id = _game_id(row.get("game_id"))
    return _Kept(
        team=team,
        player=player.strip(),
        player_id=_player_id(row.get("player_id")),
        position=position,
        game_id=game_id,
        date_et=played_on.isoformat(),
        opponent=opponent,
        home=home,
        minutes=json_number(float(minutes)),
        starter=_starter(row.get("starter")),
        stats=stats,
    )


def _stats(counting: Mapping[str, Decimal]) -> dict[str, int | float]:
    """Add the four combo markets from the six counting columns."""
    stats: dict[str, int | float] = {}
    for market, parts in STAT_COMPONENTS.items():
        total = sum((counting[part] for part in parts), Decimal(0))
        stats[market] = json_number(float(total))
    return stats


def _position(value: object) -> str | None:
    """Map a BDL position onto ``G``, ``F``, ``C``, ``G-F``, or ``F-C``."""
    if not isinstance(value, str):
        return None
    token = value.strip().upper().replace(" ", "")
    token = POSITION_ALIASES.get(token, token)
    if token in POSITIONS:
        return token
    return None


def _starter(value: object) -> bool | None:
    """Return the stored flag. Null means no lineup was recorded, not the bench."""
    return value if isinstance(value, bool) else None


def _abbr(value: object) -> str | None:
    """Return an uppercase abbreviation, or ``None`` when it is not text."""
    if not isinstance(value, str):
        return None
    token = value.strip().upper()
    if not token:
        return None
    return token


def _as_date(value: object) -> date | None:
    """Read a date. A timestamp is not accepted, so the Eastern date is explicit."""
    if isinstance(value, datetime) or not isinstance(value, date | str):
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _player_id(value: object) -> int | None:
    """Read an integer id. A missing id is allowed and groups by name."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    return None


def _game_id(value: object) -> int:
    """Read a game id used only as a tie break. A missing id sorts as zero."""
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return value


def _counting(row: Mapping[str, Any], name: str) -> Decimal | None:
    """Read one counting stat. A missing value is zero. Garbage is rejected."""
    if name not in row or row[name] is None:
        return Decimal(0)
    return _number(row[name])


def _number(value: object) -> Decimal | None:
    """Parse a finite number. Booleans and NaN are rejected."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            return None
        parsed = Decimal(str(value))
    elif isinstance(value, str):
        try:
            parsed = Decimal(value)
        except InvalidOperation:
            return None
    else:
        return None
    if not parsed.is_finite():
        return None
    return parsed
