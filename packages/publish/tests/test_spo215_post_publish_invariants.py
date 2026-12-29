"""SPO-215: post-publish checks for the SPO-210 through SPO-214 contracts."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from db.constants import MARKETS, SNAPSHOT_POINTS
from publish.cli import main
from publish.form import form_at_line
from publish.invariants import check_published

DATE_ET = "2026-03-01"
THROUGH = "2026-02-28"
AS_OF = "2026-03-01T18:30:00+00:00"
GAME_ID = "100"
LINE = 25.5
HOME = "NYK"
AWAY = "BOS"


def _stats(pts: float) -> dict[str, float]:
    return {
        "pts": pts,
        "reb": 4,
        "ast": 3,
        "fg3m": 1,
        "stl": 1,
        "blk": 0,
        "pr": pts + 4,
        "pa": pts + 3,
        "ra": 7,
        "pra": pts + 7,
    }


def _game_row(
    date_et: str,
    pts: float,
    *,
    opponent: str,
    home: bool,
    minutes: float = 32,
) -> dict[str, Any]:
    return {
        "date_et": date_et,
        "opponent": opponent,
        "home": home,
        "minutes": minutes,
        "starter": True,
        "stats": _stats(pts),
    }


def _counting_games(count: int, *, opponent: str = AWAY) -> list[dict[str, Any]]:
    """Newest-first current-season games. Points alternate 30 and 20."""
    rows: list[dict[str, Any]] = []
    for index in range(count):
        day = 28 - index
        pts = 30.0 if index % 2 == 0 else 20.0
        rows.append(
            _game_row(
                f"2026-02-{day:02d}",
                pts,
                opponent=opponent,
                home=index % 2 == 0,
            )
        )
    return rows


def _form_games(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"minutes": row["minutes"], "stats": row["stats"]} for row in rows]


def _l10(
    rows: list[dict[str, Any]],
    market: str = "pts",
    line: float | None = LINE,
) -> dict[str, Any]:
    return form_at_line(_form_games(rows), market, line, as_of=AS_OF)


def _prop(
    player: str,
    team: str,
    rows: list[dict[str, Any]],
    *,
    market: str = "pts",
    point: str = "6h",
    line: float | None = LINE,
    game_id: str = GAME_ID,
) -> dict[str, Any]:
    scored = _l10(rows, market=market, line=line)
    return {
        "prop_id": f"{game_id}-{player}-{market}-{point}",
        "game_id": game_id,
        "snapshot_point": point,
        "player": player,
        "team": team,
        "position": "G",
        "market": market,
        "prediction": 28.5,
        "line": line,
        "edge": None if line is None else 3.0,
        "l10_hits": scored["l10_hits"],
        "l10_pushes": scored["l10_pushes"],
        "l10_n": scored["l10_n"],
        "std_10": 5.0,
        "as_of": AS_OF,
    }


def _gate(*, drop: tuple[str, str] | None = None, passed_value: object = True) -> dict[str, Any]:
    cells = []
    for market in MARKETS:
        for point in SNAPSHOT_POINTS:
            if drop == (market, point):
                continue
            cells.append(
                {
                    "market": market,
                    "snapshot_point": point,
                    "passed": passed_value if (market, point) == ("pts", "12h") else False,
                    "n": 120,
                    "hit_rate": 0.55,
                }
            )
    return {"sample": False, "as_of": AS_OF, "cells": cells}


def _team_log(
    team: str,
    players: list[dict[str, Any]],
    *,
    through: str = THROUGH,
) -> dict[str, Any]:
    return {"through": through, "team": team, "players": players}


def _player_log(name: str, games: list[dict[str, Any]]) -> dict[str, Any]:
    return {"player": name, "position": "G", "games": games}


def _slate(
    props: list[dict[str, Any]],
    *,
    home: str = HOME,
    away: str = AWAY,
    game_id: str = GAME_ID,
) -> dict[str, Any]:
    return {
        "date_et": DATE_ET,
        "as_of": AS_OF,
        "freshness": {"kind": "fresh"},
        "games": [
            {
                "game_id": game_id,
                "away_abbr": away,
                "home_abbr": home,
                "away_name": "Celtics",
                "home_name": "Knicks",
                "tip_et": "7:30 PM",
            }
        ],
        "props": props,
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def write_clean_tree(root: Path) -> Path:
    """Write a local publish tree that satisfies all five invariants."""
    public = root / "data" / "v1" / "public"
    home_games = _counting_games(10, opponent=AWAY)
    away_games = _counting_games(10, opponent=HOME)
    home_prop = _prop("Casey North", HOME, home_games)
    away_prop = _prop("Riley South", AWAY, away_games)
    _write_json(public / "latest" / "slate.json", _slate([home_prop, away_prop]))
    _write_json(
        public / "latest" / "games" / GAME_ID / "6h.json",
        {
            "game_id": GAME_ID,
            "date_et": DATE_ET,
            "snapshot_point": "6h",
            "as_of": AS_OF,
            "freshness": {"kind": "fresh"},
            "away_abbr": AWAY,
            "home_abbr": HOME,
            "away_name": "Celtics",
            "home_name": "Knicks",
            "tip_et": "7:30 PM",
            "props": [{**home_prop, "books": []}, {**away_prop, "books": []}],
            "form": [],
        },
    )
    _write_json(
        public / "latest" / "gamelog" / f"{HOME}.json",
        _team_log(HOME, [_player_log("Casey North", home_games)]),
    )
    _write_json(
        public / "latest" / "gamelog" / f"{AWAY}.json",
        _team_log(AWAY, [_player_log("Riley South", away_games)]),
    )
    _write_json(public / "gate.json", _gate())
    return root


def _result_map(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["id"]: item for item in report["invariants"]}


def _assert_failed(report: dict[str, Any], invariant_id: str) -> None:
    assert report["ok"] is False
    failed = _result_map(report)[invariant_id]
    assert failed["passed"] is False
    assert failed["failures"]


@contextmanager
def serve_tree(root: Path) -> Iterator[str]:
    """Serve ``root`` as CloudFront would, including ``/data/v1/public/...``."""

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, directory=str(root), **kwargs)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address[:2]
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_clean_local_tree_passes_all_five_invariants(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    report = check_published(directory=tmp_path)
    assert report["ok"] is True
    assert [item["id"] for item in report["invariants"]] == [
        "SPO-210",
        "SPO-211",
        "SPO-212",
        "SPO-213",
        "SPO-214",
    ]
    assert all(item["passed"] is True for item in report["invariants"])


def test_clean_http_tree_passes_all_five_invariants(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    with serve_tree(tmp_path) as base_url:
        report = check_published(base_url=base_url, timeout=5)
    assert report["ok"] is True
    assert all(item["passed"] is True for item in report["invariants"])


def test_cli_local_dir_exits_zero_and_json(tmp_path: Path, capsys: Any) -> None:
    write_clean_tree(tmp_path)
    code = main(["verify", "--dir", str(tmp_path), "--json"])
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["ok"] is True


def test_cli_live_base_url_exits_zero(tmp_path: Path, capsys: Any) -> None:
    write_clean_tree(tmp_path)
    with serve_tree(tmp_path) as base_url:
        code = main(["verify", "--base-url", base_url, "--timeout", "5"])
    captured = capsys.readouterr()
    assert code == 0
    assert "SPO-210" in captured.out
    assert "PASS" in captured.out


def test_missing_gamelog_fails_spo210(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    (tmp_path / "data" / "v1" / "public" / "latest" / "gamelog" / f"{HOME}.json").unlink()
    report = check_published(directory=tmp_path)
    _assert_failed(report, "SPO-210")
    assert any(HOME in failure for failure in _result_map(report)["SPO-210"]["failures"])


def test_empty_through_fails_spo210(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    path = tmp_path / "data" / "v1" / "public" / "latest" / "gamelog" / f"{AWAY}.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["through"] = ""
    _write_json(path, document)
    report = check_published(directory=tmp_path)
    _assert_failed(report, "SPO-210")


def test_http_missing_gamelog_fails_spo210(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    (tmp_path / "data" / "v1" / "public" / "latest" / "gamelog" / f"{HOME}.json").unlink()
    with serve_tree(tmp_path) as base_url:
        report = check_published(base_url=base_url, timeout=5)
    _assert_failed(report, "SPO-210")


def test_retired_roster_bloat_fails_spo211(tmp_path: Path) -> None:
    """Seventy-plus unlined slate names with no current-season log is SPO-211."""
    write_clean_tree(tmp_path)
    public = tmp_path / "data" / "v1" / "public"
    slate = json.loads((public / "latest" / "slate.json").read_text(encoding="utf-8"))
    home_games = _counting_games(10, opponent=AWAY)
    extras = []
    for index in range(72):
        extras.append(
            _prop(
                f"Retired Player {index}",
                HOME,
                [],
                line=None,
            )
        )
        extras[-1]["l10_n"] = 0
        extras[-1]["l10_hits"] = 0
        extras[-1]["l10_pushes"] = 0
    slate["props"] = [_prop("Casey North", HOME, home_games), *extras]
    _write_json(public / "latest" / "slate.json", slate)
    report = check_published(directory=tmp_path)
    _assert_failed(report, "SPO-211")


def test_zero_activity_slate_player_fails_spo211(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    public = tmp_path / "data" / "v1" / "public"
    slate = json.loads((public / "latest" / "slate.json").read_text(encoding="utf-8"))
    ghost = _prop("Inactive Tag", HOME, [], line=None)
    slate["props"].append(ghost)
    _write_json(public / "latest" / "slate.json", slate)
    report = check_published(directory=tmp_path)
    _assert_failed(report, "SPO-211")
    assert any("Inactive Tag" in failure for failure in _result_map(report)["SPO-211"]["failures"])


def test_prior_season_gamelog_dates_fail_spo212(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    path = tmp_path / "data" / "v1" / "public" / "latest" / "gamelog" / f"{HOME}.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    leaked = _game_row("2025-03-15", 22, opponent=AWAY, home=True)
    document["players"][0]["games"].append(leaked)
    _write_json(path, document)
    report = check_published(directory=tmp_path)
    _assert_failed(report, "SPO-212")


def test_career_l10_without_current_season_games_fails_spo212(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    public = tmp_path / "data" / "v1" / "public"
    slate = json.loads((public / "latest" / "slate.json").read_text(encoding="utf-8"))
    slate["props"][0]["l10_n"] = 10
    slate["props"][0]["line"] = None
    _write_json(public / "latest" / "slate.json", slate)
    path = public / "latest" / "gamelog" / f"{HOME}.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["players"][0]["games"] = []
    _write_json(path, document)
    report = check_published(directory=tmp_path)
    _assert_failed(report, "SPO-212")


def test_traded_player_l10_mismatch_fails_spo213(tmp_path: Path) -> None:
    """Dropping pre-trade games from the current club log breaks slate L10."""
    write_clean_tree(tmp_path)
    path = tmp_path / "data" / "v1" / "public" / "latest" / "gamelog" / f"{HOME}.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["players"][0]["games"] = document["players"][0]["games"][:4]
    _write_json(path, document)
    report = check_published(directory=tmp_path)
    _assert_failed(report, "SPO-213")


def _published(root: Path, relative: str) -> dict[str, Any]:
    path = root / "data" / "v1" / "public" / relative
    return json.loads(path.read_text(encoding="utf-8"))


def _publish(root: Path, relative: str, document: dict[str, Any]) -> None:
    _write_json(root / "data" / "v1" / "public" / relative, document)


def _change_home_games(root: Path, change: Any, *, through: str = THROUGH) -> None:
    """Rewrite Casey North's published games after the slate was written."""
    relative = f"latest/gamelog/{HOME}.json"
    document = _published(root, relative)
    document["through"] = through
    document["players"][0]["games"] = change(document["players"][0]["games"])
    _publish(root, relative, document)


def test_games_since_the_slate_do_not_count_against_it(tmp_path: Path) -> None:
    """The home page keeps its slate until the next prediction. Box scores keep arriving."""
    write_clean_tree(tmp_path)
    known_then = _counting_games(5)
    slate = _published(tmp_path, "latest/slate.json")
    slate["props"][0] = _prop("Casey North", HOME, known_then)
    _publish(tmp_path, "latest/slate.json", slate)
    next_day = "2026-03-02"
    since = [_game_row(day, 10.0, opponent=AWAY, home=True) for day in (next_day, DATE_ET)]
    _change_home_games(tmp_path, lambda games: [*since, *known_then], through=next_day)
    assert check_published(directory=tmp_path)["ok"] is True


def test_last_nights_game_that_arrived_after_the_prediction_passes(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    known_now = _counting_games(5)
    slate = _published(tmp_path, "latest/slate.json")
    slate["props"][0] = _prop("Casey North", HOME, known_now[1:])
    _publish(tmp_path, "latest/slate.json", slate)
    _change_home_games(tmp_path, lambda games: known_now)
    assert slate["props"][0]["l10_n"] == 4
    assert check_published(directory=tmp_path)["ok"] is True


def test_a_corrected_stat_from_last_night_passes(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    corrected = _game_row(THROUGH, 25.0, opponent=AWAY, home=True)
    _change_home_games(tmp_path, lambda games: [corrected, *games[1:]])
    assert check_published(directory=tmp_path)["ok"] is True


def test_a_changed_stat_from_an_older_game_fails_spo213(tmp_path: Path) -> None:
    """Only last night can still change. An older difference is a real mismatch."""
    write_clean_tree(tmp_path)
    changed = _game_row("2026-02-26", 20.0, opponent=AWAY, home=True)
    _change_home_games(tmp_path, lambda games: [*games[:2], changed, *games[3:]])
    _assert_failed(check_published(directory=tmp_path), "SPO-213")


def test_two_games_missing_from_the_slate_fail_spo213(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    slate = _published(tmp_path, "latest/slate.json")
    slate["props"][0] = _prop("Casey North", HOME, _counting_games(6)[2:])
    _publish(tmp_path, "latest/slate.json", slate)
    _change_home_games(tmp_path, lambda games: games[:6])
    _assert_failed(check_published(directory=tmp_path), "SPO-213")


def test_a_player_who_changed_clubs_after_the_slate_passes(tmp_path: Path) -> None:
    """Box scores move a player to the new club's file. The slate keeps the old club."""
    write_clean_tree(tmp_path)
    home, away = (_published(tmp_path, f"latest/gamelog/{team}.json") for team in (HOME, AWAY))
    away["players"].append(home["players"].pop())
    home["players"].append(_player_log("Someone Else", _counting_games(10)))
    _publish(tmp_path, f"latest/gamelog/{HOME}.json", home)
    _publish(tmp_path, f"latest/gamelog/{AWAY}.json", away)
    slate = _published(tmp_path, "latest/slate.json")
    unlined = _prop("Casey North", HOME, _counting_games(10), market="ast", line=None)
    slate["props"].append(unlined)
    _publish(tmp_path, "latest/slate.json", slate)
    assert check_published(directory=tmp_path)["ok"] is True


def test_a_moved_players_l10_is_still_compared(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    home, away = (_published(tmp_path, f"latest/gamelog/{team}.json") for team in (HOME, AWAY))
    moved = home["players"].pop()
    moved["games"] = [
        _game_row(game["date_et"], 30.0, opponent=AWAY, home=True) for game in moved["games"]
    ]
    away["players"].append(moved)
    _publish(tmp_path, f"latest/gamelog/{HOME}.json", home)
    _publish(tmp_path, f"latest/gamelog/{AWAY}.json", away)
    _assert_failed(check_published(directory=tmp_path), "SPO-213")


def test_a_namesake_on_another_club_is_not_compared(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    away = _published(tmp_path, f"latest/gamelog/{AWAY}.json")
    away["players"].append(_player_log("Casey North", _counting_games(3, opponent=HOME)))
    _publish(tmp_path, f"latest/gamelog/{AWAY}.json", away)
    assert check_published(directory=tmp_path)["ok"] is True


def test_last_seasons_slate_is_not_compared_with_new_season_logs(tmp_path: Path) -> None:
    """In October the logs start empty while the home page still shows the last Finals."""
    write_clean_tree(tmp_path)
    for team in (HOME, AWAY):
        _publish(tmp_path, f"latest/gamelog/{team}.json", _team_log(team, [], through="2026-10-05"))
    assert check_published(directory=tmp_path)["ok"] is True


def test_invalid_opponent_or_home_fails_spo213(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    path = tmp_path / "data" / "v1" / "public" / "latest" / "gamelog" / f"{HOME}.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["players"][0]["games"][0]["opponent"] = ""
    document["players"][0]["games"][1]["home"] = "yes"
    _write_json(path, document)
    report = check_published(directory=tmp_path)
    _assert_failed(report, "SPO-213")


def test_incomplete_gate_fails_spo214(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    path = tmp_path / "data" / "v1" / "public" / "gate.json"
    _write_json(path, _gate(drop=("pra", "1h")))
    report = check_published(directory=tmp_path)
    _assert_failed(report, "SPO-214")


def test_non_boolean_gate_passed_fails_spo214(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    path = tmp_path / "data" / "v1" / "public" / "gate.json"
    _write_json(path, _gate(passed_value="false"))
    report = check_published(directory=tmp_path)
    _assert_failed(report, "SPO-214")


def test_published_gate_open_fails_spo214(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    public = tmp_path / "data" / "v1" / "public"
    slate = json.loads((public / "latest" / "slate.json").read_text(encoding="utf-8"))
    slate["props"][0]["gate_open"] = False
    _write_json(public / "latest" / "slate.json", slate)
    game_path = public / "latest" / "games" / GAME_ID / "6h.json"
    game = json.loads(game_path.read_text(encoding="utf-8"))
    game["props"][0]["gate_open"] = False
    _write_json(game_path, game)
    report = check_published(directory=tmp_path)
    _assert_failed(report, "SPO-214")
    failures = " ".join(_result_map(report)["SPO-214"]["failures"])
    assert "gate_open" in failures


def test_cli_failing_tree_exits_nonzero(tmp_path: Path, capsys: Any) -> None:
    write_clean_tree(tmp_path)
    (tmp_path / "data" / "v1" / "public" / "gate.json").unlink()
    code = main(["verify", "--dir", str(tmp_path)])
    captured = capsys.readouterr()
    assert code != 0
    assert "SPO-214" in captured.out
    assert "FAIL" in captured.out
