"""Live prop rows and consensus against Postgres, including a second run of the same point."""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterator
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote_plus, urlsplit, urlunsplit

import psycopg
import pytest
from backtest.lines import load_quotes_from_db
from db.migrate import upgrade
from dispatcher.claims import claim_key
from dispatcher.live_lines import SnapshotJob, record_snapshot
from dispatcher.snapshot_task import run_claimed_snapshots
from ingest.bdl_client import BdlApiError
from psycopg.rows import dict_row
from schedule_fixture import FakeS3

FIXTURES = Path(__file__).resolve().parents[2] / "ingest" / "tests" / "fixtures" / "synthetic"
TIP = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)
NOW = datetime(2026, 1, 15, 5, 0, tzinfo=UTC)
POINT = "12h"

_MARKETS = (
    ("rebounds", "reb", "7.5"),
    ("assists", "ast", "6.5"),
    ("threes", "fg3m", "2.5"),
    ("points_rebounds", "pr", "32.5"),
    ("points_assists", "pa", "31.5"),
    ("rebounds_assists", "ra", "13.5"),
    ("points_rebounds_assists", "pra", "36.5"),
)


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _prop(**overrides: object) -> dict:
    payload = deepcopy(_load("player_prop.json"))
    market = payload["market"]
    for key in ("over_odds", "under_odds"):
        if key in overrides:
            market[key] = overrides.pop(key)
    payload.update(overrides)
    return payload


def _board() -> list[dict]:
    """Ten full-game markets, plus the rows the recorder must ignore."""
    rows = [_prop(prop_type=prop_type, line_value=line) for prop_type, _market, line in _MARKETS]
    rows.extend(
        [
            _prop(
                vendor="draftkings",
                prop_type="points",
                line_value="24.5",
                over_odds=-140,
                under_odds=110,
            ),
            _prop(vendor="draftkings", prop_type="points", line_value="25.5"),
            _prop(vendor="fanduel", prop_type="points", line_value="25.5"),
            _prop(vendor="betmgm", prop_type="points", line_value="40.5"),
            _prop(vendor="draftkings", prop_type="blocks", line_value="0.5"),
            _prop(vendor="fanduel", prop_type="blocks", line_value="1.0"),
            _prop(vendor="betmgm", prop_type="steals", line_value="3.5"),
            _load("player_prop_milestone.json"),
            _prop(prop_type="points_1q", line_value="8.5"),
            _prop(player_id=9999, prop_type="points", line_value="12.5"),
        ]
    )
    return rows


def _job(point: str = POINT, tip: datetime = TIP, game_id: int = 7001) -> SnapshotJob:
    return SnapshotJob(
        game_id=game_id,
        tip_utc=tip,
        point=point,
        claim_key=claim_key(game_id, tip, point),
        target_at=tip - timedelta(hours=int(point[:-1])),
    )


class _Props:
    """Stand-in client. A stored exception is raised for that game."""

    def __init__(self, pages: dict[int, list[dict] | Exception]) -> None:
        self.pages = pages

    def player_props(self, game_id: int) -> list[dict]:
        value = self.pages[game_id]
        if isinstance(value, Exception):
            raise value
        return value


def test_recorded_quotes_can_be_loaded_for_the_backtest_after_a_rerun(conn: object) -> None:
    """The recorder stamps quotes and medians alike, which is how the backtest joins them."""
    _seed(conn)
    record_snapshot(conn, _job(), _board(), now=NOW)
    moved = _prop(
        vendor="draftkings",
        prop_type="points",
        line_value="26.5",
        over_odds=-125,
        under_odds=105,
    )
    record_snapshot(conn, _job(), [moved], now=NOW + timedelta(minutes=2))

    loaded = load_quotes_from_db(conn, market="pts", snapshot_point="12h", game_ids=[7001])

    [quotes] = loaded.values()
    assert [(row.vendor, row.line, row.over_odds, row.under_odds) for row in quotes] == [
        ("DraftKings", Decimal("26.5"), -125, 105)
    ]


def test_record_stores_over_under_and_the_push_median(conn: object) -> None:
    """All ten markets are stored. The blocks median is the half-up push line."""
    _seed(conn)
    result = record_snapshot(conn, _job(), _board(), now=NOW)
    assert result.observations == 14
    assert result.medians == 9

    observations = _rows(
        conn,
        """
        SELECT market, vendor, line, over_odds, under_odds, market_type, tip_utc, snapshot_point
        FROM prop_line_observations
        WHERE game_id = 7001
        ORDER BY market, vendor, line
        """,
    )
    assert len(observations) == 14
    assert {row["market_type"] for row in observations} == {"over_under"}
    assert {row["tip_utc"] for row in observations} == {TIP}
    assert {row["snapshot_point"] for row in observations} == {"12h"}
    markets = {row["market"] for row in observations}
    assert markets == {"pts", "reb", "ast", "fg3m", "stl", "blk", "pr", "pa", "ra", "pra"}
    points = [
        row for row in observations if row["market"] == "pts" and row["vendor"] == "DraftKings"
    ]
    assert {row["line"] for row in points} == {Decimal("24.5"), Decimal("25.5")}
    assert not any(
        row["player_id"] == 9999
        for row in _rows(conn, "SELECT player_id FROM prop_line_observations")
    )

    medians = {
        row["market"]: row
        for row in _rows(
            conn,
            """
            SELECT market, line, book_count, bdl_overlap_book_count, vendors
            FROM odds_median
            WHERE game_id = 7001 AND snapshot_point = '12h' AND tip_utc = %s
            """,
            (TIP,),
        )
    }
    assert set(medians) == markets - {"stl"}
    assert medians["pts"]["line"] == Decimal("25.5")
    assert medians["pts"]["book_count"] == 3
    assert medians["pts"]["bdl_overlap_book_count"] == 2
    assert list(medians["pts"]["vendors"]) == ["DraftKings", "FanDuel"]
    assert medians["blk"]["line"] == Decimal("1.0")
    assert medians["blk"]["line"].as_tuple().exponent == -1


def test_rerun_updates_the_same_primary_key(conn: object) -> None:
    """A second run of the same point changes the price and does not add a row."""
    _seed(conn)
    record_snapshot(conn, _job(), _board(), now=NOW)
    moved = _board()
    for row in moved:
        if row.get("vendor") == "fanduel" and row.get("prop_type") == "points":
            row["market"]["over_odds"] = -120
    again = record_snapshot(conn, _job(), moved, now=NOW + timedelta(minutes=1))
    assert again.observations == 14
    assert again.medians == 9
    stored = _rows(
        conn,
        """
        SELECT over_odds, observed_at
        FROM prop_line_observations
        WHERE game_id = 7001 AND player_id = 9001 AND market = 'pts'
          AND vendor = 'FanDuel' AND line = 25.5 AND tip_utc = %s AND snapshot_point = '12h'
        """,
        (TIP,),
    )
    assert len(stored) == 1
    assert stored[0]["over_odds"] == -120
    assert stored[0]["observed_at"] == datetime(2026, 1, 15, 5, 0, tzinfo=UTC)


def test_unpublished_market_and_empty_board_leave_the_run_completed(conn: object) -> None:
    """Dropping rebounds, then an empty board, does not raise and does not keep stale rows."""
    _seed(conn)
    job = _job()
    record_snapshot(conn, job, _board(), now=NOW)
    without_rebounds = [row for row in _board() if row.get("prop_type") != "rebounds"]
    second = record_snapshot(conn, job, without_rebounds, now=NOW)
    assert second.observations == 13
    assert (
        _rows(
            conn,
            """
        SELECT 1 FROM prop_line_observations
        WHERE game_id = 7001 AND market = 'reb' AND snapshot_point = '12h'
        """,
        )
        == []
    )
    assert (
        _rows(
            conn,
            """
        SELECT 1 FROM odds_median
        WHERE game_id = 7001 AND market = 'reb' AND snapshot_point = '12h' AND tip_utc = %s
        """,
            (TIP,),
        )
        == []
    )

    empty = record_snapshot(conn, job, {"data": [], "meta": {"per_page": 0}}, now=NOW)
    assert empty.observations == 0
    assert empty.medians == 0
    assert _rows(conn, "SELECT 1 FROM prop_line_observations WHERE game_id = 7001") == []


def test_another_tip_and_point_do_not_collide(conn: object) -> None:
    """The primary key includes line and tip_utc, and the four points stay distinct."""
    _seed(conn)
    later = TIP + timedelta(days=1)
    record_snapshot(conn, _job(), _board(), now=NOW)
    record_snapshot(conn, _job(tip=later), _board(), now=NOW)
    record_snapshot(conn, _job(point="6h"), _board(), now=NOW)
    counts = _rows(
        conn,
        """
        SELECT tip_utc, snapshot_point, count(*) AS n
        FROM prop_line_observations
        WHERE game_id = 7001
        GROUP BY tip_utc, snapshot_point
        ORDER BY tip_utc, snapshot_point
        """,
    )
    assert [(row["tip_utc"], row["snapshot_point"], row["n"]) for row in counts] == [
        (TIP, "12h", 14),
        (TIP, "6h", 14),
        (later, "12h", 14),
    ]


def test_one_game_error_does_not_abort_the_batch(conn: object) -> None:
    """A failed fetch marks that game failed and still records the other game."""
    _seed(conn)
    _insert_game(conn, 7002, TIP)
    s3 = FakeS3()
    key = claim_key(7001, TIP, "12h")
    _seed_claim(s3, key)
    outcomes = run_claimed_snapshots(
        conn,
        _Props({7001: _board(), 7002: BdlApiError(500, "upstream")}),
        (_job(), _job(game_id=7002)),
        now=NOW,
        s3=s3,
        bucket="synthetic-raw",
    )
    by_game = {item.game_id: item for item in outcomes}
    assert by_game[7001].status == "completed"
    assert by_game[7001].observations == 14
    assert by_game[7002].status == "failed"
    assert by_game[7002].observations == 0
    runs = {
        row["game_id"]: row["status"]
        for row in _rows(conn, "SELECT game_id, status FROM snapshot_runs ORDER BY game_id")
    }
    assert runs == {7001: "completed", 7002: "failed"}
    assert s3.stored(key)["status"] == "completed"
    failed_key = claim_key(7002, TIP, "12h")
    assert s3.stored(failed_key)["status"] == "failed"


def test_over_under_constraint_rejects_a_milestone_label(conn: object) -> None:
    """The live table accepts only market_type over_under."""
    _seed(conn)
    conn.execute("SAVEPOINT milestone")  # type: ignore[attr-defined]
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO prop_line_observations (
                game_id, player_id, market, vendor, line, tip_utc, snapshot_point,
                observed_at, over_odds, under_odds, market_type, available_at
            ) VALUES (
                7001, 9001, 'pts', 'DraftKings', 25.5, %s, '12h',
                %s, -110, -110, 'milestone', %s
            )
            """,
            (TIP, NOW, NOW),
        )
    conn.execute("ROLLBACK TO SAVEPOINT milestone")  # type: ignore[attr-defined]


def _rows(conn: object, sql: str, params: object = None) -> list[dict]:
    return conn.execute(sql, params).fetchall()  # type: ignore[attr-defined]


def _seed(conn: object) -> None:
    _insert_game(conn, 7001, TIP)
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, position, team_id)
        VALUES (9001, 'Alex', 'Zero', 'Alex Zero', 'F', 501)
        """
    )


def _insert_game(conn: object, game_id: int, tip: datetime) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (501, 'NSQ', 'North Squad'), (502, 'SSQ', 'South Squad')
        ON CONFLICT (team_id) DO NOTHING
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (%s, '2025-26', 'regular', %s, 'Scheduled', 501, 502, %s)
        """,
        (game_id, tip, tip),
    )


def _seed_claim(s3: FakeS3, key: str) -> None:
    body = json.dumps(
        {
            "claimed_at": NOW.isoformat(),
            "game_id": 7001,
            "point": "12h",
            "status": "claimed",
            "tip_utc": TIP.isoformat(),
        },
        sort_keys=True,
    ).encode("utf-8")
    s3.objects[key] = (body, '"seed"')


def _database_url() -> str:
    explicit = os.environ.get("DATABASE_URL")
    if explicit:
        return explicit
    user = os.environ["PGUSER"]
    password = os.environ["PGPASSWORD"]
    host = os.environ.get("PGHOST", "127.0.0.1")
    port = os.environ.get("PGPORT", "5432")
    name = os.environ.get("PGDATABASE", "sports_lab")
    scheme = "postgresql://"
    auth = quote_plus(user) + ":" + quote_plus(password) + "@"
    return scheme + auth + host + ":" + port + "/" + quote_plus(name)


def _url_for_database(url: str, dbname: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{dbname}", "", ""))


@pytest.fixture
def conn() -> Iterator[object]:
    """Apply migrations to a throwaway database and roll the test back."""
    admin = _url_for_database(_database_url(), "postgres")
    name = f"spo183_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(f'CREATE DATABASE "{name}"')
    url = _url_for_database(admin, name)
    upgrade(url)
    with psycopg.connect(url, row_factory=dict_row) as connection:
        connection.execute("SELECT 1")
        yield connection
        connection.rollback()
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
