"""Historical BDL backfill: Eastern dates, dedup, props, pacing, and the report."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx
import pytest
from db.migrate import upgrade
from ingest.bdl_client import BdlAuthError, BdlClient
from ingest.box_scores import ParsedStat
from ingest.cli import build_parser, main
from ingest.historical_backfill import (
    BACKFILL_SEASON_TYPES,
    GAME_DURATION_BUFFER,
    BackfillPathError,
    BackfillRetryExhausted,
    BdlHistoricalSource,
    DryRunSource,
    OpeningPropsResult,
    Pace,
    PacedSource,
    RetryableRequest,
    StoredTip,
    collapse_stats,
    count_duplicate_player_dates,
    estimated_stat_available_at,
    prepare_games,
    prepare_opening_props,
    prepare_stats,
    run_backfill,
    season_starts,
    write_backfill_report,
)
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from synthetic import game, stat_line

NOW = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)
REPO = Path(__file__).resolve().parents[3]
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "synthetic"


def _fixture(name: str) -> object:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _pace(**kwargs) -> Pace:
    return Pace(min_interval=0, sleep=lambda _seconds: None, clock=lambda: 0.0, **kwargs)


def _run(conn, source, tmp_path: Path, **kwargs):
    report = tmp_path / "report.json"
    checkpoint = tmp_path / "checkpoint.json"
    payload = run_backfill(
        conn,
        source,
        seasons=kwargs.pop("seasons", [2020]),
        report_path=kwargs.pop("report_path", report),
        checkpoint_path=kwargs.pop("checkpoint_path", checkpoint),
        now=kwargs.pop("now", NOW),
        pace=kwargs.pop("pace", _pace()),
        commit=kwargs.pop("commit", False),
        **kwargs,
    )
    return payload, report, checkpoint


def _stat(player_id: int, game_id: int, on: date, minutes: str = "10") -> ParsedStat:
    return ParsedStat(
        game_id=game_id,
        player_id=player_id,
        game_date_et=on,
        starter=None,
        minutes=Decimal(minutes),
        pts=Decimal("1"),
        reb=Decimal("1"),
        ast=Decimal("1"),
        fg3m=Decimal("1"),
        stl=Decimal("1"),
        blk=Decimal("1"),
        first_name="Casey",
        last_name="Sample",
        position="F",
        team_id=501,
    )


def _counting(game_id: int, tip: str, api_date: str, season: int, kind: str) -> dict:
    raw = game(game_id, tip=tip, season=season, api_date=api_date)
    raw["season_type"] = kind
    return raw


def test_season_window_starts_in_2020_and_follows_new_york():
    assert season_starts(datetime(2026, 12, 12, 15, tzinfo=UTC)) == list(range(2020, 2027))
    assert season_starts(datetime(2026, 6, 1, 12, tzinfo=UTC)) == list(range(2020, 2026))
    assert season_starts(datetime(2026, 10, 1, 3, tzinfo=UTC)) == list(range(2020, 2026))
    assert season_starts(datetime(2026, 10, 1, 4, tzinfo=UTC)) == list(range(2020, 2027))
    assert 2019 not in season_starts(NOW)
    assert BACKFILL_SEASON_TYPES == ("regular", "ist", "playin", "playoffs")
    assert "preseason" not in BACKFILL_SEASON_TYPES


def test_game_date_follows_new_york_across_midnight_and_dst():
    winter = _counting(1, "2021-01-16T03:30:00Z", "2021-01-16", 2020, "regular")
    after = _counting(2, "2021-01-16T05:30:00Z", "2021-01-16", 2020, "regular")
    before_spring = _counting(3, "2021-03-14T06:30:00Z", "2021-03-14", 2020, "regular")
    after_spring = _counting(4, "2021-03-14T07:30:00Z", "2021-03-14", 2020, "regular")
    spring_rollover = _counting(5, "2021-03-15T03:30:00Z", "2021-03-15", 2020, "regular")
    batch = prepare_games(
        [winter, after, before_spring, after_spring, spring_rollover],
        "regular",
        2020,
    )
    dates = {item.game_id: item.game_date_et for item in batch.games}
    assert dates[1] == date(2021, 1, 15)
    assert dates[2] == date(2021, 1, 16)
    assert dates[3] == date(2021, 3, 14)
    assert dates[4] == date(2021, 3, 14)
    assert dates[5] == date(2021, 3, 14)
    fall = prepare_games(
        [
            _counting(6, "2021-11-07T05:30:00Z", "2021-11-07", 2021, "regular"),
            _counting(7, "2021-11-07T06:30:00Z", "2021-11-07", 2021, "regular"),
            _counting(8, "2021-11-08T04:30:00Z", "2021-11-08", 2021, "regular"),
        ],
        "regular",
        2021,
    )
    fall_dates = {item.game_id: item.game_date_et for item in fall.games}
    assert fall_dates[6] == date(2021, 11, 7)
    assert fall_dates[7] == date(2021, 11, 7)
    assert fall_dates[8] == date(2021, 11, 7)


def test_preseason_is_dropped_and_playin_and_playoffs_are_kept():
    preseason = _counting(9, "2020-12-15T00:00:00Z", "2020-12-15", 2020, "preseason")
    regular = _counting(10, "2021-01-16T00:00:00Z", "2021-01-15", 2020, "regular")
    playin = _counting(11, "2021-05-19T02:00:00Z", "2021-05-18", 2020, "playin")
    playoffs = _counting(12, "2021-06-01T00:00:00Z", "2021-05-31", 2020, "playoffs")
    regular_batch = prepare_games([regular, preseason], "regular", 2020)
    assert regular_batch.excluded_preseason == 1
    assert [item.game_id for item in regular_batch.games] == [10]
    assert prepare_games([playin], "playin", 2020).games[0].season_type == "playin"
    assert prepare_games([playoffs], "playoffs", 2020).games[0].season_type == "playoffs"


def test_postponed_game_uses_the_actual_tip_date():
    raw = _counting(13, "2021-01-22T00:30:00Z", "2021-01-20", 2020, "regular")
    batch = prepare_games([raw], "regular", 2020)
    assert batch.games[0].game_date_et == date(2021, 1, 21)
    assert batch.games[0].game_date_et.isoformat() != "2021-01-20"
    assert batch.realignments[0].api_date == "2021-01-20"
    assert batch.realignments[0].game_date_et == date(2021, 1, 21)


def test_duplicate_payloads_and_doubleheaders_collapse_to_one_date():
    day = date(2021, 1, 15)
    rows = [
        _stat(91001, 81001, day, "10"),
        _stat(91001, 81001, day, "30"),
        _stat(91001, 81006, day, "8"),
        _stat(91002, 81005, date(2021, 1, 21), "12"),
    ]
    assert count_duplicate_player_dates([(row.player_id, row.game_date_et) for row in rows]) == 1
    keepers, collisions = collapse_stats(rows)
    assert [(row.player_id, row.game_id) for row in keepers] == [(91001, 81001), (91002, 81005)]
    assert keepers[0].minutes == Decimal("30")
    assert [row.game_id for row in collisions] == [81006]
    assert count_duplicate_player_dates([(row.player_id, row.game_date_et) for row in keepers]) == 0


def test_historical_available_at_is_tip_plus_three_hours():
    tip = datetime(2021, 1, 16, 3, 30, tzinfo=UTC)
    available = estimated_stat_available_at(tip)
    assert GAME_DURATION_BUFFER == timedelta(hours=3)
    assert available == tip + timedelta(hours=3)
    assert available > tip
    assert tip < available
    with pytest.raises(ValueError):
        estimated_stat_available_at(datetime(2021, 1, 16, 3, 30))
    with pytest.raises(ValueError):
        estimated_stat_available_at(tip, timedelta(0))


def test_opening_props_keep_the_earliest_line_and_skip_milestones():
    rows = _fixture("dry_run_opening_props.json")
    props = prepare_opening_props(rows, 81001)
    assert len(props) == 1
    assert props[0].line == Decimal("21.5")
    assert props[0].available_at == props[0].opened_at
    assert props[0].opened_at == datetime(2021, 1, 15, 18, 0, tzinfo=UTC)


def test_stats_use_the_stored_tip_date_not_the_payload_date():
    raw_game = _counting(14, "2021-01-16T03:30:00Z", "2021-01-16", 2020, "regular")
    batch = prepare_games([raw_game], "regular", 2020)
    tip = batch.games[0]
    stored = {
        tip.game_id: StoredTip(
            game_id=tip.game_id,
            season=tip.season,
            season_type=tip.season_type,
            tip_utc=tip.tip_utc,
            game_date_et=tip.game_date_et,
            home_team_id=tip.home.team_id,
            away_team_id=tip.away.team_id,
        )
    }
    line = stat_line(91001, minutes="18", pts=9)
    stat = {
        "min": line["min"],
        "pts": line["pts"],
        "reb": line["reb"],
        "ast": line["ast"],
        "fg3m": line["fg3m"],
        "stl": line["stl"],
        "blk": line["blk"],
        "player": line["player"],
        "game": raw_game,
    }
    prepared = prepare_stats([stat, stat], stored)
    assert len(prepared.keepers) == 1
    assert prepared.keepers[0].game_date_et == date(2021, 1, 15)
    assert prepared.keepers[0].game_date_et.isoformat() != raw_game["date"]


def test_pacer_spaces_calls_and_backs_off_retryable_status():
    now = {"t": 50.0}
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now["t"] += seconds

    class Source:
        def season_games(self, season: int, season_type: str) -> list:
            return []

    pace = Pace(min_interval=1.0, sleep=sleep, clock=lambda: now["t"])
    paced = PacedSource(Source(), pace)
    paced.season_games(2020, "regular")
    paced.season_games(2020, "playin")
    assert sleeps == [pytest.approx(1.0)]

    attempts = {"n": 0}

    class Flaky:
        def season_games(self, season: int, season_type: str) -> list:
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise RetryableRequest("429")
            return [{"id": 1}]

    retry_sleeps: list[float] = []
    retry = PacedSource(
        Flaky(),
        Pace(
            min_interval=0,
            backoff_base=2,
            backoff_cap=60,
            max_retries=4,
            sleep=retry_sleeps.append,
            clock=lambda: 0.0,
        ),
    )
    assert retry.season_games(2020, "regular") == [{"id": 1}]
    assert retry_sleeps == [2.0, 4.0]

    class Always:
        def season_games(self, season: int, season_type: str) -> list:
            raise RetryableRequest("503")

    capped: list[float] = []
    with pytest.raises(BackfillRetryExhausted):
        PacedSource(
            Always(),
            Pace(
                min_interval=0,
                max_retries=1,
                backoff_base=100,
                backoff_cap=60,
                sleep=capped.append,
                clock=lambda: 0.0,
            ),
        ).season_games(2020, "regular")
    assert capped == [60.0]


def test_resume_skips_finished_units_and_retries_the_failed_one(tmp_path):
    class Boom:
        def __init__(self) -> None:
            self.fail = True
            self.calls: list[tuple] = []

        def season_games(self, season: int, season_type: str) -> list:
            self.calls.append(("games", season, season_type))
            if self.fail and season_type == "playoffs":
                raise RuntimeError("playoffs down")
            return []

        def season_stats(self, season: int, season_type: str) -> list:
            self.calls.append(("stats", season, season_type))
            return []

        def opening_player_props(self, game_id: int) -> OpeningPropsResult:
            self.calls.append(("props", game_id))
            return OpeningPropsResult((), True)

    source = Boom()
    first, _report, _checkpoint = _run(None, source, tmp_path)
    assert any(item["unit"] == "games:2020:playoffs" for item in first["errors"])
    assert "preseason" not in {call[2] for call in source.calls if call[0] == "games"}
    source.fail = False
    marker = len(source.calls)
    second, _report, _checkpoint = _run(None, source, tmp_path)
    replayed = source.calls[marker:]
    assert ("games", 2020, "regular") not in replayed
    assert ("games", 2020, "ist") not in replayed
    assert ("games", 2020, "playin") not in replayed
    assert ("games", 2020, "playoffs") in replayed
    assert second["duplicate_player_game_dates"] == 0
    assert second["errors"] == []


def test_report_path_inside_the_repo_is_refused(tmp_path):
    inside = REPO / "spo-185-backfill-report.json"
    source = DryRunSource()
    with pytest.raises(BackfillPathError):
        _run(None, source, tmp_path, report_path=inside)
    assert source.calls == []
    assert not inside.exists()
    link = tmp_path / "repo-link"
    link.symlink_to(REPO)
    linked = link / "spo-185-backfill-report.json"
    with pytest.raises(BackfillPathError):
        write_backfill_report({"task": "SPO-185"}, linked)
    assert not (REPO / "spo-185-backfill-report.json").exists()


def test_backfill_help_and_dry_run_write_a_report_outside_git(tmp_path, capsys):
    code = main(["backfill", "--help"])
    assert code == 0
    assert "dry-run" in capsys.readouterr().out
    report = tmp_path / "spo-185-backfill-report.json"
    checkpoint = tmp_path / "spo-185-backfill-checkpoint.json"
    exit_code = main(
        [
            "backfill",
            "--dry-run",
            "--report",
            str(report),
            "--checkpoint",
            str(checkpoint),
            "--now",
            "2026-12-12T15:00:00Z",
            "--min-interval",
            "0",
        ]
    )
    assert exit_code == 0
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["task"] == "SPO-185"
    assert payload["dry_run"] is True
    assert payload["preseason_requested"] is False
    assert payload["duplicate_player_game_dates"] == 0
    assert payload["available_at"]["ok"] is True
    assert payload["available_at"]["visible_at_or_before_tip"] == 0
    assert payload["available_at"]["mismatch_tip_plus_buffer"] == 0
    assert payload["excluded_preseason"] == 1
    assert payload["totals"]["games"] == 5
    assert payload["totals"]["box_scores"] == 4
    assert payload["totals"]["opening_prop_rows"] == 1
    assert payload["totals"]["postponed_realignments"] == 2
    assert payload["player_date_collisions"] == 1
    assert len(payload["per_season"]) == 7
    assert {item["kind"] for item in payload["gaps"]} == {"opening_props_unavailable"}
    assert checkpoint.is_file()
    assert not str(report.resolve()).startswith(str(REPO.resolve()))
    built = build_parser().parse_args(["backfill", "--dry-run"])
    assert built.command == "backfill"


def test_opening_props_client_treats_404_and_null_as_unavailable():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/opening") and request.url.params["game_id"] == "1":
            return httpx.Response(404, json=_fixture("bdl_opening_missing.json"))
        if request.url.params.get("game_id") == "2":
            return httpx.Response(200, json=_fixture("bdl_opening_null.json"))
        if request.url.path == "/v1/games":
            return httpx.Response(200, json=_fixture("bdl_games_empty.json"))
        if request.url.path == "/v1/stats":
            return httpx.Response(200, json=_fixture("bdl_stats_page.json"))
        return httpx.Response(200, json=_fixture("bdl_opening_page.json"))

    client = BdlClient("test-key", transport=httpx.MockTransport(handler), sleep=lambda _s: None)
    source = BdlHistoricalSource(client)
    missing = source.opening_player_props(1)
    empty = source.opening_player_props(2)
    present = source.opening_player_props(3)
    assert missing.unavailable is True and missing.rows == ()
    assert empty.unavailable is True and empty.rows == ()
    assert present.unavailable is False and present.rows[0]["player_id"] == 4
    assert seen[0].url.path == "/nba/v2/odds/player_props/opening"
    games = client.season_games(2020, "regular")
    stats = client.season_stats(2020, "playoffs")
    assert games == []
    assert stats == [{"id": 1}]
    game_request = next(item for item in seen if item.url.path == "/v1/games")
    assert game_request.url.params.get_list("seasons[]") == ["2020"]
    assert game_request.url.params["season_type"] == "regular"
    assert "preseason" not in str(game_request.url)
    client.close()


def test_opening_props_auth_error_is_not_treated_as_missing_history():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json=_fixture("bdl_auth_error.json"))

    client = BdlClient("test-key", transport=httpx.MockTransport(handler), sleep=lambda _s: None)
    with pytest.raises(BdlAuthError):
        BdlHistoricalSource(client).opening_player_props(1)
    client.close()


def test_postgres_backfill_is_idempotent_and_has_no_duplicate_dates(conn, tmp_path):
    source = DryRunSource()
    first, _report, _checkpoint = _run(conn, source, tmp_path)
    assert first["duplicate_player_game_dates"] == 0
    assert first["available_at"]["ok"] is True
    assert first["excluded_preseason"] == 1
    assert first["errors"] == []
    calls = {call[2] for call in source.calls if call[0] == "games"}
    assert calls == set(BACKFILL_SEASON_TYPES)
    assert "preseason" not in calls

    late = conn.execute(
        "SELECT game_date_et, tip_utc, available_at FROM games WHERE game_id = 81001"
    ).fetchone()
    assert late["game_date_et"] == date(2021, 1, 15)
    assert late["available_at"] == late["tip_utc"] - timedelta(hours=12)
    stat = conn.execute(
        """
        SELECT game_date_et, available_at
        FROM player_game_stats
        WHERE game_id = 81001 AND player_id = 91001
        """
    ).fetchone()
    assert stat["game_date_et"] == date(2021, 1, 15)
    assert stat["available_at"] == late["tip_utc"] + timedelta(hours=3)
    hidden = conn.execute(
        "SELECT COUNT(*) AS n FROM player_game_stats WHERE game_id = 81001 AND available_at <= %s",
        (late["tip_utc"],),
    ).fetchone()
    visible = conn.execute(
        "SELECT COUNT(*) AS n FROM player_game_stats WHERE game_id = 81001 AND available_at <= %s",
        (late["tip_utc"] + timedelta(hours=3),),
    ).fetchone()
    assert hidden["n"] == 0
    assert visible["n"] == 1

    postponed = conn.execute("SELECT game_date_et FROM games WHERE game_id = 81005").fetchone()
    assert postponed["game_date_et"] == date(2021, 1, 21)
    moved = conn.execute(
        "SELECT game_date_et FROM player_game_stats WHERE game_id = 81005 AND player_id = 91002"
    ).fetchone()
    assert moved["game_date_et"] == date(2021, 1, 21)
    assert conn.execute("SELECT 1 FROM games WHERE game_id = 81002").fetchone() is None
    kinds = {
        row["season_type"]
        for row in conn.execute("SELECT DISTINCT season_type FROM games").fetchall()
    }
    assert kinds <= set(BACKFILL_SEASON_TYPES)

    same_day = conn.execute(
        """
        SELECT COUNT(*) AS n
        FROM player_game_stats
        WHERE player_id = 91001 AND game_date_et = %s
        """,
        (date(2021, 1, 15),),
    ).fetchone()
    assert same_day["n"] == 1
    owner = conn.execute(
        "SELECT game_id FROM player_game_stats WHERE player_id = 91001 AND game_date_et = %s",
        (date(2021, 1, 15),),
    ).fetchone()
    assert owner["game_id"] == 81001
    quarantined = conn.execute(
        "SELECT game_id FROM stats_quarantine WHERE player_id = 91001 AND game_id = 81006"
    ).fetchone()
    assert quarantined is not None
    duplicates = conn.execute(
        """
        SELECT COUNT(*) AS n FROM (
            SELECT player_id, game_date_et
            FROM player_game_stats
            GROUP BY player_id, game_date_et
            HAVING COUNT(*) > 1
        ) AS duplicate_dates
        """
    ).fetchone()
    assert duplicates["n"] == 0

    prop = conn.execute(
        "SELECT line, over_odds, under_odds, opened_at, available_at FROM bdl_opening_props"
    ).fetchone()
    assert prop["line"] == Decimal("21.5")
    assert prop["over_odds"] == -115
    assert prop["under_odds"] == -105
    assert prop["available_at"] == prop["opened_at"]
    before_open = conn.execute(
        "SELECT COUNT(*) AS n FROM bdl_opening_props WHERE available_at <= %s",
        (datetime(2021, 1, 15, 17, 0, tzinfo=UTC),),
    ).fetchone()
    at_open = conn.execute(
        "SELECT COUNT(*) AS n FROM bdl_opening_props WHERE available_at <= %s",
        (prop["opened_at"],),
    ).fetchone()
    assert before_open["n"] == 0
    assert at_open["n"] == 1
    assert conn.execute("SELECT COUNT(*) AS n FROM bdl_opening_props").fetchone()["n"] == 1

    before = _snapshot(conn)
    marker = len(source.calls)
    second, _report, _checkpoint = _run(conn, source, tmp_path)
    assert source.calls[marker:] == []
    assert second["duplicate_player_game_dates"] == 0
    assert _snapshot(conn) == before

    conn.execute("SAVEPOINT duplicate_probe")
    with pytest.raises(UniqueViolation):
        conn.execute(
            """
            INSERT INTO player_game_stats (
                game_id, player_id, game_date_et, starter, "min", available_at
            ) VALUES (81006, 91001, %s, NULL, 0, %s)
            """,
            (date(2021, 1, 15), datetime(2021, 1, 16, 6, 30, tzinfo=UTC)),
        )
    conn.execute("ROLLBACK TO SAVEPOINT duplicate_probe")
    assert _snapshot(conn) == before


def test_postponed_tip_realigns_the_stat_on_refresh(conn, tmp_path):
    class Mutable:
        def __init__(self) -> None:
            self.tip = "2021-02-01T00:30:00Z"
            self.api_date = "2021-01-31"

        def season_games(self, season: int, season_type: str) -> list:
            if season != 2021 or season_type != "regular":
                return []
            rows = [
                _counting(82001, self.tip, self.api_date, 2021, "regular"),
                _counting(82002, "2021-03-15T03:30:00Z", "2021-03-15", 2021, "regular"),
            ]
            return rows

        def season_stats(self, season: int, season_type: str) -> list:
            if season != 2021 or season_type != "regular":
                return []
            return [
                _stat_row(82001, 92001, self.tip, self.api_date),
                _stat_row(82002, 92002, "2021-03-15T03:30:00Z", "2021-03-15"),
            ]

        def opening_player_props(self, game_id: int) -> OpeningPropsResult:
            return OpeningPropsResult((), True)

    source = Mutable()
    _run(conn, source, tmp_path, seasons=[2021])
    assert conn.execute("SELECT game_date_et FROM games WHERE game_id = 82001").fetchone()[
        "game_date_et"
    ] == date(2021, 1, 31)
    assert conn.execute(
        "SELECT game_date_et FROM player_game_stats WHERE game_id = 82001"
    ).fetchone()["game_date_et"] == date(2021, 1, 31)
    spring = conn.execute("SELECT game_date_et FROM games WHERE game_id = 82002").fetchone()
    assert spring["game_date_et"] == date(2021, 3, 14)

    source.tip = "2021-02-03T00:30:00Z"
    source.api_date = "2021-02-01"
    _run(conn, source, tmp_path, seasons=[2021], refresh=True)
    assert conn.execute("SELECT game_date_et FROM games WHERE game_id = 82001").fetchone()[
        "game_date_et"
    ] == date(2021, 2, 2)
    assert conn.execute(
        "SELECT game_date_et FROM player_game_stats WHERE game_id = 82001"
    ).fetchone()["game_date_et"] == date(2021, 2, 2)
    assert (
        conn.execute(
            "SELECT COUNT(*) AS n FROM player_game_stats WHERE player_id = 92001"
        ).fetchone()["n"]
        == 1
    )
    assert (
        conn.execute(
            """
        SELECT COUNT(*) AS n FROM (
            SELECT player_id, game_date_et
            FROM player_game_stats
            GROUP BY player_id, game_date_et
            HAVING COUNT(*) > 1
        ) AS duplicate_dates
        """
        ).fetchone()["n"]
        == 0
    )


def test_committed_rerun_survives_a_new_connection(admin_url, tmp_path):
    name = f"spo185_{uuid.uuid4().hex[:8]}"
    parts = urlsplit(admin_url)
    url = urlunsplit((parts.scheme, parts.netloc, f"/{name}", "", ""))
    import psycopg

    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    upgrade(url)
    source = DryRunSource()
    try:
        with psycopg.connect(url, row_factory=dict_row) as conn:
            _run(conn, source, tmp_path, commit=True)
            _run(conn, source, tmp_path, commit=True)
            committed = _snapshot(conn)
        with psycopg.connect(url, row_factory=dict_row) as again:
            assert _snapshot(again) == committed
            assert (
                again.execute(
                    """
                    SELECT COUNT(*) AS n FROM (
                        SELECT player_id, game_date_et
                        FROM player_game_stats
                        GROUP BY player_id, game_date_et
                        HAVING COUNT(*) > 1
                    ) AS duplicate_dates
                    """
                ).fetchone()["n"]
                == 0
            )
            _run(again, source, tmp_path, commit=True, refresh=True)
            assert _snapshot(again) == committed
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _stat_row(game_id: int, player_id: int, tip: str, api_date: str) -> dict:
    raw = _counting(game_id, tip, api_date, 2021, "regular")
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


def _snapshot(conn) -> tuple:
    games = conn.execute(
        """
        SELECT game_id, season, season_type, tip_utc, game_date_et, status,
               home_team_id, away_team_id, available_at
        FROM games
        ORDER BY game_id
        """
    ).fetchall()
    stats = conn.execute(
        """
        SELECT game_id, player_id, game_date_et, starter, "min", pts, reb, ast,
               fg3m, stl, blk, available_at
        FROM player_game_stats
        ORDER BY player_id, game_id
        """
    ).fetchall()
    props = conn.execute(
        """
        SELECT game_id, player_id, market, vendor, line, opened_at, over_odds,
               under_odds, market_type, available_at
        FROM bdl_opening_props
        ORDER BY game_id, player_id, market, vendor
        """
    ).fetchall()
    quarantine = conn.execute(
        """
        SELECT player_id, game_date_et, game_id, conflict_reason, source
        FROM stats_quarantine
        ORDER BY player_id, game_date_et, game_id
        """
    ).fetchall()
    return (
        [dict(row) for row in games],
        [dict(row) for row in stats],
        [dict(row) for row in props],
        [dict(row) for row in quarantine],
    )


def test_backfilled_game_available_at_is_twelve_hours_before_tip(conn, tmp_path):
    """A new historical game is visible at the 12h pre-tip snapshot, not at tip."""
    source = DryRunSource()
    _run(conn, source, tmp_path)
    row = conn.execute("SELECT tip_utc, available_at FROM games WHERE game_id = 81001").fetchone()
    expected = row["tip_utc"] - timedelta(hours=12)
    assert row["available_at"] == expected
    hidden = conn.execute(
        "SELECT COUNT(*) AS n FROM games WHERE game_id = 81001 AND available_at <= %s",
        (expected - timedelta(seconds=1),),
    ).fetchone()
    visible = conn.execute(
        "SELECT COUNT(*) AS n FROM games WHERE game_id = 81001 AND available_at <= %s",
        (expected,),
    ).fetchone()
    assert hidden["n"] == 0
    assert visible["n"] == 1
