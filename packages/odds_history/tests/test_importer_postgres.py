"""Import against Postgres 16: append-only odds_raw, idempotent re-runs, stored medians."""

from __future__ import annotations

import importlib.util
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from builders import bookmaker, envelope, market, ou, write_snapshot
from support import insert_game, insert_player, insert_teams

SEEN = datetime(2024, 11, 12, 11, 57, 20, tzinfo=UTC)
TIP = datetime(2024, 11, 13, 0, 0, tzinfo=UTC)


def _db_helpers():
    path = Path(__file__).resolve().parents[2] / "db" / "tests" / "conftest.py"
    spec = importlib.util.spec_from_file_location("sports_lab_db_conftest", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("db test helpers are missing")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def odds_conn() -> Iterator[object]:
    helpers = _db_helpers()
    admin = helpers._admin_url()
    name = f"spo180_{uuid.uuid4().hex[:8]}"
    url = helpers._create_database(admin, name)
    helpers.upgrade(url)
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(url, row_factory=dict_row) as connection:
        connection.execute("SELECT 1")
        yield connection
        connection.rollback()
    helpers._drop_database(admin, name)


def _seed(conn: object) -> None:
    insert_teams(conn)
    insert_player(conn, 10)
    insert_player(conn, 11, first_name="PJ", last_name="Washington")
    insert_game(conn, 100, TIP, season="2024-25")


def _snapshot(root: Path) -> None:
    payload = envelope(
        [
            bookmaker(
                "draftkings",
                "DraftKings",
                [
                    market(
                        "player_points",
                        [
                            *ou("Jayson Tatum", 25.5, -110, -110),
                            *ou("Jayson Tatum", 26.5, -110, -110),
                            *ou("PJ Washington", 18.5, -110, -110),
                        ],
                    ),
                    market("player_threes", ou("Jayson Tatum", 3.5, -120, 100)),
                ],
            ),
            bookmaker(
                "betmgm",
                "BetMGM",
                [market("player_points", ou("Jayson Tatum", 10.5, -110, -110))],
            ),
            bookmaker(
                "fanduel",
                "FanDuel",
                [market("player_rebounds", ou("Jayson Tatum", 9.5, -110, 40))],
            ),
            bookmaker(
                "williamhill_us",
                "William Hill",
                [
                    market(
                        "player_points",
                        [
                            *ou("Jayson Tatum", 25.5, -110, -110),
                            {
                                "name": "3+",
                                "description": "Jayson Tatum",
                                "price": -150,
                                "point": 25,
                            },
                        ],
                    )
                ],
            ),
        ]
    )
    # Description in the file uses the punctuated form. The stored player is "PJ Washington".
    text = Path(
        write_snapshot(root, payload, season="2024-25", event_id="evt1", filename="T-12h.json")
    )
    raw = text.read_text(encoding="utf-8").replace("PJ Washington", "P.J. Washington")
    text.write_text(raw, encoding="utf-8")


def test_import_is_idempotent_and_median_excludes_betmgm(odds_conn: object, tmp_path: Path) -> None:
    """Re-running does not update odds_raw. BetMGM is stored and left out of the median line."""
    from odds_history.importer import run_import
    from odds_history.median_builder import load_historical_medians

    _seed(odds_conn)
    _snapshot(tmp_path)
    first = run_import(tmp_path, odds_conn)
    assert first.insert.inserted == 7
    assert first.insert.skipped_unmapped == 0
    rows = odds_conn.execute("SELECT * FROM odds_raw ORDER BY market, vendor, line").fetchall()  # type: ignore[attr-defined]
    assert len(rows) == 7
    assert {row["market_type"] for row in rows} == {"over_under"}
    assert {row["snapshot_point"] for row in rows} == {"12h"}
    assert {row["available_at"] for row in rows} == {SEEN}
    assert all(row["observed_at"] == SEEN for row in rows)
    reb = next(row for row in rows if row["market"] == "reb")
    assert reb["over_odds"] == -110
    assert reb["under_odds"] is None
    assert reb["vendor"] == "FanDuel"
    caesars = [row for row in rows if row["vendor"] == "Caesars"]
    assert len(caesars) == 1
    assert "3+" not in {row["vendor"] for row in rows}
    pj = next(row for row in rows if row["player_id"] == 11)
    assert pj["line"] == Decimal("18.5")

    medians = load_historical_medians(odds_conn)
    pts = next(row for row in medians if row.market == "pts" and row.player_id == 10)
    assert pts.line == Decimal("25.5")
    assert pts.book_count == 3
    assert pts.bdl_overlap_book_count == 2
    assert pts.vendors == ("Caesars", "DraftKings")
    assert pts.tip_utc == TIP
    assert pts.available_at == SEEN
    assert pts.bdl_overlap_book_count < pts.book_count

    snapshot_path = tmp_path / "basketball_nba" / "2024-25" / "evt1" / "T-12h.json"
    snapshot_path.write_text(snapshot_path.read_text().replace("-110", "-130", 1))
    second = run_import(tmp_path, odds_conn)
    assert second.insert.inserted == 0
    assert second.insert.already_stored == 7
    again = odds_conn.execute(  # type: ignore[attr-defined]
        """
        SELECT over_odds FROM odds_raw
        WHERE vendor = 'DraftKings' AND market = 'pts' AND line = 25.5
        """
    ).fetchone()
    assert again["over_odds"] == -110

    extra = envelope(
        [
            bookmaker(
                "fanatics",
                "Fanatics",
                [market("player_points", ou("Jayson Tatum", 27.5, -110, -110))],
            )
        ],
        timestamp="2024-11-12T11:57:21Z",
    )
    write_snapshot(
        tmp_path, extra, season="2024-25", event_id="evt1", filename="T-12h-fanatics.json"
    )
    # The filename is not a snapshot label. The envelope point is 12h, same as the first file.
    third = run_import(tmp_path, odds_conn)
    assert third.insert.inserted == 1
    medians = load_historical_medians(odds_conn)
    pts = next(row for row in medians if row.market == "pts" and row.player_id == 10)
    # Caesars 25.5, DraftKings 25.5, Fanatics 27.5. The middle line stays 25.5.
    assert pts.line == Decimal("25.5")
    assert pts.book_count == 4
    assert pts.bdl_overlap_book_count == 3
    assert pts.vendors == ("Caesars", "DraftKings", "Fanatics")
    assert "BetMGM" not in pts.vendors


def test_postgres_resolver_matches_tip_and_team_names(odds_conn: object) -> None:
    """The SQL lookup uses commence_time plus home and away, including abbreviations."""
    from odds_history.importer import PostgresResolver

    _seed(odds_conn)
    resolver = PostgresResolver(odds_conn)
    assert (
        resolver.resolve_game(
            event_id="does-not-matter",
            commence_time=TIP,
            home_team="Boston Celtics",
            away_team="New York Knicks",
            season="2024-25",
        )
        == 100
    )
    assert (
        resolver.resolve_game(
            event_id="evt1",
            commence_time=TIP,
            home_team="BOS",
            away_team="NYK",
            season="2024-25",
        )
        == 100
    )
    assert (
        resolver.resolve_game(
            event_id="evt1",
            commence_time=TIP,
            home_team="New York Knicks",
            away_team="Boston Celtics",
            season="2024-25",
        )
        is None
    )
    assert resolver.resolve_player(name="P.J. Washington", game_id=100) == 11
    assert resolver.resolve_player(name="Nobody", game_id=100) is None
