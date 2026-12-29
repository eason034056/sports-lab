"""Post-publish checks for the public slate, gate, and team game logs.

The checker reads either a local publish tree or a CloudFront base URL. It
does not open Postgres. Each invariant is named for the task that fixed the
live contract: SPO-210 through SPO-214.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from db.constants import MARKETS, SNAPSHOT_POINTS
from gamelog.query import season_label_for
from gamelog.schema import GameLogSchemaError, validate_team_log
from gamelog.teams import NBA_TEAMS

from publish.form import form_at_line
from publish.schema import PublishSchemaError, validate_gate

DEFAULT_TIMEOUT = 15.0
MAX_UNIQUE_PLAYERS_PER_GAME = 60
PUBLIC_PREFIX = "data/v1/public"
L10_FIELDS = ("l10_hits", "l10_pushes", "l10_n")
NBA_TEAM_SET = set(NBA_TEAMS)
INVARIANT_ORDER = ("SPO-210", "SPO-211", "SPO-212", "SPO-213", "SPO-214")
INVARIANT_NAMES = {
    "SPO-210": "gamelog availability",
    "SPO-211": "active candidate roster sanity",
    "SPO-212": "L10 season window",
    "SPO-213": "slate vs gamelog L10 consistency",
    "SPO-214": "gate single source of truth",
}


@dataclass
class LoadedFile:
    """One published JSON document, or the reason it could not be read."""

    path: str
    document: dict[str, Any] | None = None
    error: str | None = None


@dataclass
class Snapshot:
    """The public files the five invariants inspect."""

    slate: LoadedFile
    gate: LoadedFile
    gamelogs: dict[str, LoadedFile] = field(default_factory=dict)
    game_points: list[LoadedFile] = field(default_factory=list)


class DirectorySource:
    """Read ``data/v1/public`` from a local publish directory."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.public = _resolve_public_root(self.root)

    def read_json(self, relative: str) -> LoadedFile:
        path = self.public / relative
        label = f"{PUBLIC_PREFIX}/{relative}"
        if not path.is_file():
            return LoadedFile(path=label, error=f"missing {label}")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return LoadedFile(path=label, error=f"{label} is not valid JSON: {exc}")
        if not isinstance(payload, dict):
            return LoadedFile(path=label, error=f"{label} is not a JSON object")
        return LoadedFile(path=label, document=payload)

    def list_game_points(self) -> list[str]:
        found: list[str] = []
        for folder in ("latest/games", "games"):
            base = self.public / folder
            if not base.is_dir():
                continue
            for path in sorted(base.rglob("*.json")):
                found.append(path.relative_to(self.public).as_posix())
        return found


class HttpSource:
    """Fetch ``/data/v1/public/...`` from a CloudFront or test base URL."""

    def __init__(self, base_url: str, timeout: float) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def read_json(self, relative: str) -> LoadedFile:
        label = f"{PUBLIC_PREFIX}/{relative}"
        url = f"{self.base_url}/{label}"
        request = Request(url, headers={"Accept": "application/json"})
        try:
            with urlopen(request, timeout=self.timeout) as response:
                status = getattr(response, "status", 200)
                body = response.read()
        except HTTPError as exc:
            return LoadedFile(path=label, error=f"{label} HTTP {exc.code}")
        except URLError as exc:
            return LoadedFile(path=label, error=f"{label} request failed: {exc.reason}")
        except TimeoutError:
            return LoadedFile(path=label, error=f"{label} timed out after {self.timeout}s")
        if status != 200:
            return LoadedFile(path=label, error=f"{label} HTTP {status}")
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return LoadedFile(path=label, error=f"{label} is not valid JSON: {exc}")
        if not isinstance(payload, dict):
            return LoadedFile(path=label, error=f"{label} is not a JSON object")
        return LoadedFile(path=label, document=payload)

    def list_game_points(self) -> list[str]:
        return []


def check_published(
    *,
    directory: Path | str | None = None,
    base_url: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Return a pass/fail report for the five post-publish invariants."""
    source = _source(directory=directory, base_url=base_url, timeout=timeout)
    snapshot = _load_snapshot(source)
    results = [
        _result("SPO-210", _check_gamelog_availability(snapshot)),
        _result("SPO-211", _check_active_roster(snapshot)),
        _result("SPO-212", _check_l10_season_window(snapshot)),
        _result("SPO-213", _check_slate_gamelog_l10(snapshot)),
        _result("SPO-214", _check_gate_source(snapshot)),
    ]
    return {"ok": all(item["passed"] for item in results), "invariants": results}


def verify_main(argv: Sequence[str] | None = None) -> int:
    """Run ``publish verify`` against ``--dir`` or ``--base-url``."""
    parser = argparse.ArgumentParser(prog="publish verify")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--dir", type=Path, help="local publish output directory")
    source.add_argument("--base-url", help="CloudFront or HTTP origin for /data/v1/public")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="HTTP timeout")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        return int(exc.code or 0)
    try:
        report = check_published(directory=args.dir, base_url=args.base_url, timeout=args.timeout)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        _print_report(report)
    return 0 if report["ok"] else 1


def _source(
    *,
    directory: Path | str | None,
    base_url: str | None,
    timeout: float,
) -> DirectorySource | HttpSource:
    if (directory is None) == (base_url is None):
        raise ValueError("pass exactly one of directory or base_url")
    if directory is not None:
        return DirectorySource(Path(directory))
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    return HttpSource(str(base_url), timeout)


def _resolve_public_root(root: Path) -> Path:
    candidates = (
        root / "data" / "v1" / "public",
        root / "public",
        root,
    )
    for candidate in candidates:
        if (candidate / "latest" / "slate.json").is_file() or (candidate / "gate.json").is_file():
            return candidate
    return root / "data" / "v1" / "public"


def _load_snapshot(source: DirectorySource | HttpSource) -> Snapshot:
    slate = source.read_json("latest/slate.json")
    gate = source.read_json("gate.json")
    teams = _slate_teams(slate.document)
    gamelogs = {team: source.read_json(f"latest/gamelog/{team}.json") for team in teams}
    game_points = [source.read_json(relative) for relative in source.list_game_points()]
    if isinstance(source, HttpSource) and slate.document is not None:
        game_points.extend(_http_game_points(source, slate.document))
    return Snapshot(slate=slate, gate=gate, gamelogs=gamelogs, game_points=game_points)


def _http_game_points(source: HttpSource, slate: Mapping[str, Any]) -> list[LoadedFile]:
    loaded: list[LoadedFile] = []
    games = slate.get("games")
    props = slate.get("props")
    if not isinstance(games, list) or not isinstance(props, list):
        return loaded
    points_by_game: dict[str, set[str]] = defaultdict(set)
    for prop in props:
        if isinstance(prop, Mapping):
            game_id = prop.get("game_id")
            point = prop.get("snapshot_point")
            if isinstance(game_id, str) and isinstance(point, str):
                points_by_game[game_id].add(point)
    for game in games:
        if not isinstance(game, Mapping):
            continue
        game_id = game.get("game_id")
        if not isinstance(game_id, str):
            continue
        for point in sorted(points_by_game.get(game_id, ())):
            loaded.append(source.read_json(f"latest/games/{game_id}/{point}.json"))
    return loaded


def _slate_teams(slate: Mapping[str, Any] | None) -> list[str]:
    teams: set[str] = set()
    if not isinstance(slate, Mapping):
        return []
    games = slate.get("games")
    if isinstance(games, list):
        for game in games:
            if not isinstance(game, Mapping):
                continue
            for key in ("home_abbr", "away_abbr"):
                value = game.get(key)
                if isinstance(value, str) and value:
                    teams.add(value)
    props = slate.get("props")
    if isinstance(props, list):
        for prop in props:
            if isinstance(prop, Mapping):
                team = prop.get("team")
                if isinstance(team, str) and team:
                    teams.add(team)
    return sorted(teams)


def _result(invariant_id: str, failures: list[str]) -> dict[str, Any]:
    return {
        "id": invariant_id,
        "name": INVARIANT_NAMES[invariant_id],
        "passed": not failures,
        "failures": failures,
    }


def _print_report(report: Mapping[str, Any]) -> None:
    for item in report["invariants"]:
        status = "PASS" if item["passed"] else "FAIL"
        print(f"{item['id']} {item['name']}: {status}")
        failures = list(item["failures"])
        shown = failures[:25]
        for failure in shown:
            print(f"  {failure}")
        hidden = len(failures) - len(shown)
        if hidden:
            print(f"  ... {hidden} more")
    print("all invariants passed" if report["ok"] else "one or more invariants failed")


def _check_gamelog_availability(snapshot: Snapshot) -> list[str]:
    failures: list[str] = []
    if snapshot.slate.error:
        failures.append(snapshot.slate.error)
        return failures
    assert snapshot.slate.document is not None
    teams = _slate_teams(snapshot.slate.document)
    if not teams:
        failures.append("latest/slate.json names no teams")
    for team in teams:
        loaded = snapshot.gamelogs.get(team)
        if loaded is None or loaded.error:
            failures.append(
                loaded.error if loaded is not None else f"missing latest/gamelog/{team}.json"
            )
            continue
        document = loaded.document
        assert document is not None
        through = document.get("through")
        if not isinstance(through, str) or not through.strip():
            failures.append(f"latest/gamelog/{team}.json has an empty through date")
            continue
        try:
            date.fromisoformat(through)
        except ValueError:
            failures.append(f"latest/gamelog/{team}.json through is not a calendar date")
            continue
        try:
            validate_team_log(document)
        except GameLogSchemaError as exc:
            failures.append(f"latest/gamelog/{team}.json: {exc}")
        if document.get("team") != team:
            failures.append(f"latest/gamelog/{team}.json is labeled {document.get('team')}")
    return failures


def _check_active_roster(snapshot: Snapshot) -> list[str]:
    failures: list[str] = []
    slate = snapshot.slate.document
    if slate is None:
        return [snapshot.slate.error or "latest/slate.json is missing"]
    props = slate.get("props")
    if not isinstance(props, list):
        return ["latest/slate.json props must be a list"]
    players_by_game: dict[str, set[str]] = defaultdict(set)
    for prop in props:
        if not isinstance(prop, Mapping):
            continue
        game_id = prop.get("game_id")
        player = prop.get("player")
        if isinstance(game_id, str) and isinstance(player, str):
            players_by_game[game_id].add(player)
    for game_id, players in sorted(players_by_game.items()):
        if len(players) > MAX_UNIQUE_PLAYERS_PER_GAME:
            failures.append(
                f"game {game_id} has {len(players)} slate players; "
                f"active candidates stay at or below {MAX_UNIQUE_PLAYERS_PER_GAME}"
            )
    logs = _valid_logs(snapshot)
    for prop in props:
        if not isinstance(prop, Mapping):
            continue
        team = prop.get("team")
        player = prop.get("player")
        if not isinstance(team, str) or not isinstance(player, str):
            continue
        document = logs.get(team)
        if document is None:
            continue
        if not _log_has_games(document):
            continue
        if _player_games(logs, team, player) is not None:
            continue
        if prop.get("line") is None:
            failures.append(
                f"{player} ({team}) is on the slate with no line and no current-season game log"
            )
    return failures


def _check_l10_season_window(snapshot: Snapshot) -> list[str]:
    failures: list[str] = []
    logs = _valid_logs(snapshot)
    for team, document in logs.items():
        through = _parse_date(document.get("through"))
        if through is None:
            failures.append(f"latest/gamelog/{team}.json through is not a calendar date")
            continue
        season = season_label_for(through)
        for player in document.get("players", []):
            if not isinstance(player, Mapping):
                continue
            name = player.get("player")
            games = player.get("games")
            if not isinstance(games, list):
                continue
            for game in games:
                if not isinstance(game, Mapping):
                    continue
                played_on = _parse_date(game.get("date_et"))
                if played_on is None:
                    failures.append(f"{team} {name} has a game with no calendar date_et")
                    continue
                if played_on > through:
                    failures.append(f"{team} {name} game {played_on.isoformat()} is after through")
                if season_label_for(played_on) != season:
                    failures.append(
                        f"{team} {name} game {played_on.isoformat()} is outside season {season}"
                    )
    slate = snapshot.slate.document
    if slate is None:
        failures.append(snapshot.slate.error or "latest/slate.json is missing")
        return failures
    props = slate.get("props")
    if not isinstance(props, list):
        failures.append("latest/slate.json props must be a list")
        return failures
    if _is_from_another_season(slate, logs):
        return failures
    for prop in props:
        if not isinstance(prop, Mapping):
            continue
        team = prop.get("team")
        player = prop.get("player")
        l10_n = prop.get("l10_n")
        if not isinstance(team, str) or not isinstance(player, str) or not isinstance(l10_n, int):
            continue
        allowed = min(10, len(_played(_player_games(logs, team, player) or [])))
        if l10_n > allowed:
            failures.append(
                f"{player} ({team}) slate l10_n={l10_n} exceeds {allowed} current-season games"
            )
    return failures


def _check_slate_gamelog_l10(snapshot: Snapshot) -> list[str]:
    failures: list[str] = []
    logs = _valid_logs(snapshot)
    for team, loaded in snapshot.gamelogs.items():
        if loaded.document is None:
            failures.append(loaded.error or f"missing latest/gamelog/{team}.json")
    for team, document in logs.items():
        for player in document.get("players", []):
            if not isinstance(player, Mapping):
                continue
            name = player.get("player")
            games = player.get("games")
            if not isinstance(games, list):
                continue
            for index, game in enumerate(games):
                if not isinstance(game, Mapping):
                    failures.append(f"{team} {name} games[{index}] is not an object")
                    continue
                opponent = game.get("opponent")
                home = game.get("home")
                if not isinstance(opponent, str) or not opponent.strip():
                    failures.append(f"{team} {name} games[{index}] has an invalid opponent")
                elif opponent not in NBA_TEAM_SET:
                    failures.append(f"{team} {name} games[{index}] opponent {opponent} is unknown")
                if not isinstance(home, bool):
                    failures.append(f"{team} {name} games[{index}] home must be a boolean")
    slate = snapshot.slate.document
    if slate is None:
        failures.append(snapshot.slate.error or "latest/slate.json is missing")
        return failures
    props = slate.get("props")
    if not isinstance(props, list):
        failures.append("latest/slate.json props must be a list")
        return failures
    slate_day = _parse_date(slate.get("date_et"))
    if slate_day is None:
        failures.append("latest/slate.json date_et is not a calendar date")
        return failures
    if _is_from_another_season(slate, logs):
        return failures
    for prop in props:
        if not isinstance(prop, Mapping):
            continue
        team = prop.get("team")
        player = prop.get("player")
        market = prop.get("market")
        if not isinstance(team, str) or not isinstance(player, str) or not isinstance(market, str):
            continue
        games = _player_games(logs, team, player)
        if games is None:
            continue
        line = prop.get("line")
        possible = _possible_l10(games, market, None if line is None else float(line), slate_day)
        shown = {name: prop.get(name) for name in L10_FIELDS}
        if shown in possible:
            continue
        failures.extend(
            f"{player} ({team}) {market} {name} slate={shown[name]} gamelog={possible[0][name]}"
            for name in L10_FIELDS
            if shown[name] != possible[0][name]
        )
    return failures


def _possible_l10(
    games: Sequence[Mapping[str, Any]],
    market: str,
    line: float | None,
    slate_day: date,
) -> list[dict[str, int]]:
    """Return each L10 the slate may show. The one the log gives now comes first.

    The slate is frozen when a prediction is made, and the log keeps moving.
    Games on the slate's day or later are never in it. Last night's game can
    be stored or corrected after the prediction, so the slate may lack it or
    count an earlier value. Every older game has to match.
    """
    before = [game for game in games if str(game.get("date_et")) < slate_day.isoformat()]
    current = _l10(before, market, line)
    last_night = (slate_day - timedelta(days=1)).isoformat()
    older = [game for game in before if game.get("date_et") != last_night]
    if len(older) == len(before):
        return [current]
    center = 0.0 if line is None else line
    earlier_values = [
        {"minutes": 1, "stats": {market: value}} for value in (center - 1, center, center + 1)
    ]
    return [
        current,
        _l10(older, market, line),
        *(_l10([earlier, *older], market, line) for earlier in earlier_values),
    ]


def _l10(games: Sequence[Mapping[str, Any]], market: str, line: float | None) -> dict[str, int]:
    scored = form_at_line([dict(game) for game in _played(games)], market, line, as_of="")
    return {name: scored[name] for name in L10_FIELDS}


def _check_gate_source(snapshot: Snapshot) -> list[str]:
    failures: list[str] = []
    if snapshot.gate.error:
        failures.append(snapshot.gate.error)
    elif snapshot.gate.document is not None:
        try:
            validate_gate(snapshot.gate.document)
        except PublishSchemaError as exc:
            failures.append(f"gate.json: {exc}")
        cells = snapshot.gate.document.get("cells")
        if isinstance(cells, list):
            seen: set[tuple[str, str]] = set()
            for cell in cells:
                if not isinstance(cell, Mapping):
                    failures.append("gate.json cell is not an object")
                    continue
                market = cell.get("market")
                point = cell.get("snapshot_point")
                passed = cell.get("passed")
                if not isinstance(passed, bool):
                    failures.append(f"gate.json {market} {point} passed is not a boolean")
                if isinstance(market, str) and isinstance(point, str):
                    seen.add((market, point))
            expected = {(market, point) for market in MARKETS for point in SNAPSHOT_POINTS}
            missing = sorted(expected - seen)
            if missing:
                failures.append(
                    "gate.json missing "
                    + ", ".join(f"{market} {point}" for market, point in missing)
                )
            if len(cells) != 40:
                failures.append(f"gate.json has {len(cells)} cells, expected 40")
    failures.extend(_gate_open_failures("latest/slate.json", snapshot.slate.document))
    for loaded in snapshot.game_points:
        if loaded.document is None:
            continue
        failures.extend(_gate_open_failures(loaded.path, loaded.document))
    return failures


def _gate_open_failures(label: str, document: Mapping[str, Any] | None) -> list[str]:
    if document is None:
        return []
    props = document.get("props")
    if not isinstance(props, list):
        return []
    failures: list[str] = []
    for prop in props:
        if isinstance(prop, Mapping) and "gate_open" in prop:
            player = prop.get("player")
            market = prop.get("market")
            failures.append(f"{label} prop {player} {market} emits gate_open")
    return failures


def _valid_logs(snapshot: Snapshot) -> dict[str, dict[str, Any]]:
    logs: dict[str, dict[str, Any]] = {}
    for team, loaded in snapshot.gamelogs.items():
        if loaded.document is not None:
            logs[team] = loaded.document
    return logs


def _log_has_games(document: Mapping[str, Any]) -> bool:
    players = document.get("players")
    if not isinstance(players, list):
        return False
    for player in players:
        if isinstance(player, Mapping) and player.get("games"):
            return True
    return False


def _is_from_another_season(
    slate: Mapping[str, Any],
    logs: Mapping[str, Mapping[str, Any]],
) -> bool:
    """True in October, when the logs restart but the home page is still last June's."""
    slate_day = _parse_date(slate.get("date_et"))
    log_days = [_parse_date(document.get("through")) for document in logs.values()]
    log_seasons = {season_label_for(day) for day in log_days if day is not None}
    return (
        slate_day is not None
        and bool(log_seasons)
        and season_label_for(slate_day) not in log_seasons
    )


def _player_games(
    logs: Mapping[str, Mapping[str, Any]],
    team: str,
    name: str,
) -> list[dict[str, Any]] | None:
    """Find a player on the slate's club, then on the others.

    A box score moves a traded player to the new club's log, while the slate
    keeps the club from the time of the prediction.
    """
    own_club_first = sorted(logs, key=lambda club: club != team)
    for club in own_club_first:
        games = _games_in(logs[club], name)
        if games is not None:
            return games
    return None


def _games_in(document: Mapping[str, Any], name: str) -> list[dict[str, Any]] | None:
    players = document.get("players")
    if not isinstance(players, list):
        return None
    for player in players:
        if isinstance(player, Mapping) and player.get("player") == name:
            games = player.get("games")
            if isinstance(games, list):
                return [game for game in games if isinstance(game, dict)]
            return []
    return None


def _played(games: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [game for game in games if float(game.get("minutes") or 0) > 0]


def _parse_date(value: object) -> date | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    if parsed.isoformat() != value:
        return None
    return parsed
