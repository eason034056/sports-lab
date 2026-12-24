"""QA probe for the SPO-185 historical backfill fixes."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from ingest.bdl_client import BdlApiError, BdlClient
from ingest.historical_backfill import (
    BACKFILL_SEASON_TYPES,
    BackfillPathError,
    BackfillRetryExhausted,
    BdlHistoricalSource,
    OpeningPropsResult,
    Pace,
    PacedSource,
    RetryableRequest,
    _sql_available,
    prepare_games,
    prepare_opening_props,
    run_backfill,
)
from ingest.schedule import season_label
from synthetic import game, stat_line

NOW = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)
REPO = Path(__file__).resolve().parents[3]
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "synthetic"
PACKAGED = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "ingest"
    / "synthetic"
    / "dry_run_opening_props.json"
)


def _fixture(name: str) -> object:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _pace() -> Pace:
    return Pace(min_interval=0, sleep=lambda _seconds: None, clock=lambda: 0.0)


def _run(conn, source, tmp_path: Path, **kwargs):
    return run_backfill(
        conn,
        source,
        seasons=kwargs.pop("seasons", [2021]),
        report_path=kwargs.pop("report_path", tmp_path / "report.json"),
        checkpoint_path=kwargs.pop("checkpoint_path", tmp_path / "checkpoint.json"),
        now=kwargs.pop("now", NOW),
        pace=kwargs.pop("pace", _pace()),
        commit=False,
        **kwargs,
    )


def _api_game(
    game_id: int,
    tip: str,
    api_date: str,
    kind: str = "regular",
    ist_stage: str | None = None,
) -> dict:
    raw = game(game_id, tip=tip, season=2021, api_date=api_date, ist_stage=ist_stage)
    raw["season_type"] = kind
    if kind == "ist":
        raw["season"] = 2023
    return raw


def _api_stat(game_id: int, player_id: int, tip: str, api_date: str) -> dict:
    raw = _api_game(game_id, tip, api_date)
    line = stat_line(player_id, minutes="22", pts=11)
    return {
        "min": line["min"],
        "pts": line["pts"],
        "reb": line["reb"],
        "ast": line["ast"],
        "fg3m": line["fg3m"],
        "stl": line["stl"],
        "blk": line["blk"],
        "player": line["player"],
        "game": raw,
    }


class _Board:
    """One season of games whose second tip can move onto the first ET date."""

    def __init__(self) -> None:
        self.moved = False
        self.calls: list[tuple] = []

    def season_games(self, season: int, season_type: str) -> list:
        self.calls.append(("games", season, season_type))
        if season != 2021 or season_type != "regular":
            return []
        later_tip = "2021-01-16T02:00:00Z" if self.moved else "2021-01-17T03:30:00Z"
        later_date = "2021-01-15" if self.moved else "2021-01-17"
        return [
            _api_game(83001, "2021-01-16T03:30:00Z", "2021-01-16"),
            _api_game(83002, later_tip, later_date),
        ]

    def season_stats(self, season: int, season_type: str) -> list:
        self.calls.append(("stats", season, season_type))
        if season != 2021 or season_type != "regular":
            return []
        later_tip = "2021-01-16T02:00:00Z" if self.moved else "2021-01-17T03:30:00Z"
        later_date = "2021-01-15" if self.moved else "2021-01-17"
        return [
            _api_stat(83001, 93001, "2021-01-16T03:30:00Z", "2021-01-16"),
            _api_stat(83002, 93001, later_tip, later_date),
        ]

    def opening_player_props(self, game_id: int) -> OpeningPropsResult:
        self.calls.append(("props", game_id))
        return OpeningPropsResult((), True)


class _OneGame:
    def __init__(self) -> None:
        self.prop_calls: list[int] = []
        self.fail = False

    def season_games(self, season: int, season_type: str) -> list:
        if season != 2021 or season_type != "regular":
            return []
        return [_api_game(85001, "2021-01-16T03:30:00Z", "2021-01-16")]

    def season_stats(self, season: int, season_type: str) -> list:
        if season != 2021 or season_type != "regular":
            return []
        return [_api_stat(85001, 95001, "2021-01-16T03:30:00Z", "2021-01-16")]

    def opening_player_props(self, game_id: int) -> OpeningPropsResult:
        self.prop_calls.append(game_id)
        if self.fail:
            raise BdlApiError(400, "bad request")
        return OpeningPropsResult((), True)


def test_nba_cup_group_games_are_kept_and_the_championship_is_dropped(tmp_path):
    """Cup group games stay. The championship and preseason do not, and ist is requested."""
    group = _api_game(84001, "2023-11-15T00:30:00Z", "2023-11-15", "ist", "East Group A")
    title = _api_game(84002, "2023-12-10T01:30:00Z", "2023-12-10", "ist", "Championship")
    preseason = _api_game(84003, "2023-10-05T00:00:00Z", "2023-10-05", "preseason")
    batch = prepare_games([group, title, preseason], "ist", 2023)
    assert [item.game_id for item in batch.games] == [84001]
    assert batch.games[0].season_type == "ist"
    assert batch.games[0].ist_stage == "East Group A"
    assert batch.excluded_preseason == 1
    assert "ist" in BACKFILL_SEASON_TYPES
    assert "preseason" not in BACKFILL_SEASON_TYPES

    class Watch:
        def __init__(self) -> None:
            self.types: list[str] = []

        def season_games(self, season: int, season_type: str) -> list:
            self.types.append(season_type)
            return []

        def season_stats(self, season: int, season_type: str) -> list:
            return []

        def opening_player_props(self, game_id: int) -> OpeningPropsResult:
            return OpeningPropsResult((), True)

    source = Watch()
    _run(None, source, tmp_path, seasons=[2023])
    assert source.types == list(BACKFILL_SEASON_TYPES)
    assert "preseason" not in source.types


def test_moving_a_tip_onto_an_occupied_et_date_keeps_the_lower_game(conn, tmp_path):
    """A postponed tip quarantines the higher game instead of aborting the unit."""
    source = _Board()
    first = _run(conn, source, tmp_path)
    assert first["errors"] == []
    source.moved = True
    second = _run(conn, source, tmp_path, refresh=True)
    assert second["errors"] == []
    assert second["duplicate_player_game_dates"] == 0
    owner = conn.execute(
        "SELECT game_id, game_date_et FROM player_game_stats WHERE player_id = 93001"
    ).fetchone()
    assert owner == {"game_id": 83001, "game_date_et": datetime(2021, 1, 15).date()}
    moved = conn.execute("SELECT game_date_et FROM games WHERE game_id = 83002").fetchone()
    assert moved["game_date_et"] == datetime(2021, 1, 15).date()
    quarantined = conn.execute(
        """
        SELECT game_id, conflict_reason, source
        FROM stats_quarantine
        WHERE player_id = 93001
        """
    ).fetchone()
    assert quarantined["game_id"] == 83002
    assert quarantined["conflict_reason"] == "player_date_game_id_collision"
    assert quarantined["source"] == "bdl_historical"
    third = _run(conn, source, tmp_path, refresh=True)
    assert third["errors"] == []
    assert third["duplicate_player_game_dates"] == 0
    assert (
        conn.execute(
            "SELECT COUNT(*) AS n FROM player_game_stats WHERE player_id = 93001"
        ).fetchone()["n"]
        == 1
    )


def test_refresh_keeps_an_early_schedule_and_a_later_box_score(conn, tmp_path):
    """Refresh must not hide a pre-tip schedule or reveal a next-morning box score early."""
    tip = datetime(2021, 1, 16, 3, 30, tzinfo=UTC)
    source = _OneGame()
    _run(conn, source, tmp_path)
    published = tip - timedelta(hours=24)
    morning = tip + timedelta(hours=14)
    conn.execute("UPDATE games SET available_at = %s WHERE game_id = 85001", (published,))
    conn.execute(
        "UPDATE player_game_stats SET available_at = %s WHERE game_id = 85001",
        (morning,),
    )
    report = _run(conn, source, tmp_path, refresh=True)
    game_row = conn.execute("SELECT available_at FROM games WHERE game_id = 85001").fetchone()
    stat_row = conn.execute(
        "SELECT available_at FROM player_game_stats WHERE game_id = 85001"
    ).fetchone()
    assert game_row["available_at"] == published
    assert stat_row["available_at"] == morning
    assert report["available_at"]["mismatch_tip_plus_buffer"] == 0
    assert report["available_at"]["ok"] is True
    assert report["errors"] == []
    conn.execute("SAVEPOINT earlier_than_buffer")
    conn.execute(
        "UPDATE player_game_stats SET available_at = %s WHERE game_id = 85001",
        (tip + timedelta(hours=1),),
    )
    early = _sql_available(conn, [season_label(2021)], timedelta(hours=3))
    assert early["mismatch_tip_plus_buffer"] == 1
    conn.execute("ROLLBACK TO SAVEPOINT earlier_than_buffer")
    assert (
        conn.execute("SELECT available_at FROM player_game_stats WHERE game_id = 85001").fetchone()[
            "available_at"
        ]
        == morning
    )


def test_a_dry_run_checkpoint_is_refused_by_a_database_run(conn, tmp_path):
    """A dry-run file must not make a database run look finished."""
    checkpoint = tmp_path / "checkpoint.json"

    class Empty:
        def season_games(self, season: int, season_type: str) -> list:
            return (
                [_api_game(86001, "2021-01-16T03:30:00Z", "2021-01-16")]
                if (season == 2021 and season_type == "regular")
                else []
            )

        def season_stats(self, season: int, season_type: str) -> list:
            return []

        def opening_player_props(self, game_id: int) -> OpeningPropsResult:
            return OpeningPropsResult((), True)

    source = Empty()
    _run(None, source, tmp_path, checkpoint_path=checkpoint)
    assert json.loads(checkpoint.read_text(encoding="utf-8"))["dry_run"] is True
    with pytest.raises(BackfillPathError, match="dry run"):
        _run(conn, source, tmp_path, checkpoint_path=checkpoint)
    assert (
        conn.execute("SELECT COUNT(*) AS n FROM games WHERE game_id = 86001").fetchone()["n"] == 0
    )
    report = _run(conn, source, tmp_path, checkpoint_path=checkpoint, refresh=True)
    assert json.loads(checkpoint.read_text(encoding="utf-8"))["dry_run"] is False
    assert report["errors"] == []
    assert (
        conn.execute("SELECT COUNT(*) AS n FROM games WHERE game_id = 86001").fetchone()["n"] == 1
    )


def test_fixtures_symlink_retry_bounds_and_client_errors(tmp_path):
    """Props come from fixtures. A 400 is an error and is tried again next run."""
    packaged = json.loads(PACKAGED.read_text(encoding="utf-8"))
    rows = _fixture("dry_run_opening_props.json")
    assert rows == packaged
    props = prepare_opening_props(rows, 81001)
    assert len(props) == 1
    assert str(props[0].line) == "21.5"
    source_text = (
        Path(__file__).resolve().parents[1] / "src" / "ingest" / "historical_backfill.py"
    ).read_text(encoding="utf-8")
    assert "2021-01-15T18:00:00Z" not in source_text
    assert "2021-01-15T20:00:00Z" not in source_text

    link = tmp_path / "into-repo"
    link.symlink_to(REPO)
    with pytest.raises(BackfillPathError):
        _run(None, _OneGame(), tmp_path, checkpoint_path=link / "spo-185-checkpoint.json")
    assert not (REPO / "spo-185-checkpoint.json").exists()

    sleeps: list[float] = []

    class Always:
        def season_games(self, season: int, season_type: str) -> list:
            raise RetryableRequest("429")

    with pytest.raises(BackfillRetryExhausted):
        PacedSource(
            Always(),
            Pace(
                min_interval=0,
                max_retries=1,
                backoff_base=100,
                backoff_cap=60,
                sleep=sleeps.append,
                clock=lambda: 0.0,
            ),
        ).season_games(2021, "regular")
    assert sleeps == [60.0]

    board = _OneGame()
    board.fail = True
    failed = _run(None, board, tmp_path / "client")
    assert any(item["unit"] == "props:85001" for item in failed["errors"])
    assert all(item.get("game_id") != 85001 for item in failed["gaps"])
    board.fail = False
    before = len(board.prop_calls)
    recovered = _run(None, board, tmp_path / "client")
    assert 85001 in board.prop_calls[before:]
    assert recovered["errors"] == []
    assert any(
        item.get("game_id") == 85001 and item["kind"] == "opening_props_unavailable"
        for item in recovered["gaps"]
    )
    again = len(board.prop_calls)
    _run(None, board, tmp_path / "client")
    assert board.prop_calls[again:] == []

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json=_fixture("bdl_client_error.json"))

    client = BdlClient("test-key", transport=httpx.MockTransport(handler), sleep=lambda _s: None)
    with pytest.raises(BdlApiError) as raised:
        BdlHistoricalSource(client).opening_player_props(85001)
    assert raised.value.status == 400
    client.close()


class _TwoOntoEmpty:
    """Two stored games that later share one Eastern date which starts empty."""

    def __init__(self) -> None:
        self.moved = False

    def _tips(self) -> list[tuple[int, str, str]]:
        if self.moved:
            return [
                (87101, "2021-02-05T00:30:00Z", "2021-02-01"),
                (87102, "2021-02-05T02:00:00Z", "2021-02-02"),
            ]
        return [
            (87101, "2021-02-02T03:30:00Z", "2021-02-01"),
            (87102, "2021-02-03T03:30:00Z", "2021-02-02"),
        ]

    def season_games(self, season: int, season_type: str) -> list:
        if season != 2021 or season_type != "regular":
            return []
        return [_api_game(game_id, tip, api_date) for game_id, tip, api_date in self._tips()]

    def season_stats(self, season: int, season_type: str) -> list:
        if season != 2021 or season_type != "regular":
            return []
        return [_api_stat(game_id, 97101, tip, api_date) for game_id, tip, api_date in self._tips()]

    def opening_player_props(self, game_id: int) -> OpeningPropsResult:
        return OpeningPropsResult((), True)


def test_two_games_can_move_onto_one_empty_et_date(conn, tmp_path):
    """A shared new date stays one row when both tips move in the same unit."""
    source = _TwoOntoEmpty()
    first = _run(conn, source, tmp_path)
    assert first["errors"] == []
    dates = {
        row["game_id"]: row["game_date_et"]
        for row in conn.execute(
            "SELECT game_id, game_date_et FROM games WHERE game_id IN (87101, 87102)"
        ).fetchall()
    }
    assert dates == {87101: datetime(2021, 2, 1).date(), 87102: datetime(2021, 2, 2).date()}
    source.moved = True
    second = _run(conn, source, tmp_path, refresh=True)
    assert second["errors"] == []
    assert second["duplicate_player_game_dates"] == 0
    assert all("duplicate key" not in item["error"] for item in second["errors"])
    landed = {
        row["game_id"]: row["game_date_et"]
        for row in conn.execute(
            "SELECT game_id, game_date_et FROM games WHERE game_id IN (87101, 87102)"
        ).fetchall()
    }
    assert landed == {87101: datetime(2021, 2, 4).date(), 87102: datetime(2021, 2, 4).date()}
    owner = conn.execute(
        "SELECT game_id, game_date_et FROM player_game_stats WHERE player_id = 97101"
    ).fetchone()
    assert owner == {"game_id": 87101, "game_date_et": datetime(2021, 2, 4).date()}
    quarantined = conn.execute(
        "SELECT game_id, source FROM stats_quarantine WHERE player_id = 97101"
    ).fetchone()
    assert quarantined == {"game_id": 87102, "source": "bdl_historical"}
    third = _run(conn, source, tmp_path, refresh=True)
    assert third["errors"] == []
    assert third["duplicate_player_game_dates"] == 0
    assert (
        conn.execute(
            "SELECT COUNT(*) AS n FROM player_game_stats WHERE player_id = 97101"
        ).fetchone()["n"]
        == 1
    )


def test_dry_run_refuses_a_database_checkpoint(conn, tmp_path):
    """A dry run must not mark a database checkpoint finished or rewrite it."""
    checkpoint = tmp_path / "checkpoint.json"

    class Stored:
        def season_games(self, season: int, season_type: str) -> list:
            if season == 2021 and season_type == "regular":
                return [_api_game(87201, "2021-02-02T03:30:00Z", "2021-02-01")]
            return []

        def season_stats(self, season: int, season_type: str) -> list:
            return []

        def opening_player_props(self, game_id: int) -> OpeningPropsResult:
            return OpeningPropsResult((), True)

    source = Stored()
    written = _run(conn, source, tmp_path, checkpoint_path=checkpoint)
    assert written["errors"] == []
    before = checkpoint.read_bytes()
    assert json.loads(before)["dry_run"] is False
    with pytest.raises(BackfillPathError, match="database run"):
        _run(None, source, tmp_path, checkpoint_path=checkpoint)
    assert checkpoint.read_bytes() == before
    with pytest.raises(BackfillPathError, match="database run"):
        _run(None, source, tmp_path, checkpoint_path=checkpoint, refresh=True)
    assert checkpoint.read_bytes() == before


def test_auth_and_dry_run_payloads_come_from_fixture_files():
    """The 401 body and the dry-run game and stat shapes are fixture files."""
    auth_test = Path(__file__).resolve().parent / "test_historical_backfill.py"
    auth_text = auth_test.read_text(encoding="utf-8")
    assert '{"message": "nope"}' not in auth_text
    assert "bdl_auth_error.json" in auth_text
    body = _fixture("bdl_auth_error.json")
    assert body == {"message": "nope"}
    module = (
        Path(__file__).resolve().parents[1] / "src" / "ingest" / "historical_backfill.py"
    ).read_text(encoding="utf-8")
    assert "dry_run_game.json" in module
    assert "dry_run_stat.json" in module
    assert "North Squad" not in module
    game_payload = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "src"
            / "ingest"
            / "synthetic"
            / "dry_run_game.json"
        ).read_text(encoding="utf-8")
    )
    stat_payload = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "src"
            / "ingest"
            / "synthetic"
            / "dry_run_stat.json"
        ).read_text(encoding="utf-8")
    )
    assert game_payload["home_team"]["full_name"] == "North Squad"
    assert game_payload["visitor_team"]["city"] == "South"
    assert stat_payload["min"] == "30"
    assert stat_payload["player"]["team_id"] == 501
