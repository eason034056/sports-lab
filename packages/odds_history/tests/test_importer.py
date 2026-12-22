"""Importer behaviour for historical Odds API snapshots. Synthetic payloads only."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from builders import (
    REQUESTED_AT,
    TIMESTAMP,
    bookmaker,
    envelope,
    market,
    ou,
    write_snapshot,
)
from db.constants import MARKETS
from odds_history.books import ODDS_API_MARKETS, classify_bookmaker
from odds_history.importer import (
    OBSERVATIONS_TABLE,
    GameCandidate,
    PlayerCandidate,
    SnapshotParseError,
    SourceNotFoundError,
    import_snapshots,
    match_game_id,
    match_player_id,
    parse_snapshot,
)

TIP = datetime(2024, 11, 13, 0, 0, tzinfo=UTC)
SEEN_AT = datetime(2024, 11, 12, 11, 57, 20, tzinfo=UTC)


def _dk_points() -> dict:
    return envelope(
        [
            bookmaker(
                "draftkings",
                "DraftKings",
                [market("player_points", ou("Jayson Tatum", 25.5, -110, -110))],
            )
        ]
    )


def test_market_codes_match_the_schema_and_threes_are_fg3m() -> None:
    """Odds API keys land on the ten schema codes. Threes are fg3m."""
    assert set(ODDS_API_MARKETS.values()) == set(MARKETS)
    assert ODDS_API_MARKETS["player_threes"] == "fg3m"
    assert ODDS_API_MARKETS["player_points_rebounds_assists"] == "pra"
    assert OBSERVATIONS_TABLE == "odds_raw"


def test_classify_bookmaker_keeps_nine_overlap_books_and_maps_caesars() -> None:
    """Overlap keys and titles become the canonical vendor. Other books stay out."""
    expected = [
        ("ballybet", "Bally Bet", "Bally Bet", True),
        ("betparx", "BetParx", "BetParx", True),
        ("betrivers", "BetRivers", "BetRivers", True),
        ("betway", "Betway", "Betway", True),
        ("williamhill_us", "William Hill", "Caesars", True),
        ("caesars", "Caesars", "Caesars", True),
        (None, "William Hill (US)", "Caesars", True),
        ("draftkings", "DraftKings", "DraftKings", True),
        (None, "draft kings", "DraftKings", True),
        ("fanatics", "Fanatics", "Fanatics", True),
        ("fanduel", "FanDuel", "FanDuel", True),
        ("rebet", "Rebet", "Rebet", True),
        ("betmgm", "BetMGM", "BetMGM", False),
        ("bovada", "Bovada", "Bovada", False),
        ("betonlineag", "BetOnline.ag", "BetOnline.ag", False),
        ("pointsbet", "PointsBet", "PointsBet", False),
        ("wynnbet", "WynnBET", "WynnBET", False),
        ("barstool", "Barstool", "Barstool", False),
        ("mybookieag", "MyBookie.ag", "MyBookie.ag", False),
        ("unibet_us", "Unibet", "Unibet", False),
    ]
    for key, title, vendor, overlap in expected:
        assert classify_bookmaker(key, title) == (vendor, overlap)


def test_parse_pairs_over_under_and_drops_non_ou_labels() -> None:
    """Over and Under on one line become one row. Milestone labels and unknown markets do not."""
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
                            *ou("Jayson Tatum", 26.5, -130, 110),
                            {
                                "name": "3+",
                                "description": "Jayson Tatum",
                                "price": -150,
                                "point": 3,
                            },
                            {"name": "Yes", "description": "Jayson Tatum", "price": -120},
                        ],
                    ),
                    market("h2h", ou("Jayson Tatum", 1.5, -110, -110)),
                    market("player_threes", ou("Jayson Tatum", 3.5, -120, 100)),
                ],
            )
        ],
        point="T-12h",
    )
    parsed = parse_snapshot(payload, source="evt1/T-12h.json")
    rows = {(row.market, row.line, row.over_odds, row.under_odds) for row in parsed.observations}
    assert rows == {
        ("pts", Decimal("25.5"), -110, -110),
        ("pts", Decimal("26.5"), -130, 110),
        ("fg3m", Decimal("3.5"), -120, 100),
    }
    assert parsed.snapshot_point == "12h"
    assert len(parsed.observations) == 3


def test_illegal_american_prices_are_rejected_per_side() -> None:
    """A price inside (-100, 100) is dropped. The legal side of that rung is kept."""
    payload = envelope(
        [
            bookmaker(
                "fanduel",
                "FanDuel",
                [
                    market(
                        "player_rebounds",
                        [
                            *ou("Jayson Tatum", 9.5, -110, 50),
                            *ou("Jayson Tatum", 10.5, 0, -110),
                            *ou("Jayson Tatum", 11.5, 99, -99),
                            *ou("Jayson Tatum", 12.5, 100, -100),
                        ],
                    )
                ],
            )
        ]
    )
    parsed = parse_snapshot(payload)
    by_line = {row.line: (row.over_odds, row.under_odds) for row in parsed.observations}
    assert by_line == {
        Decimal("9.5"): (-110, None),
        Decimal("10.5"): (None, -110),
        Decimal("12.5"): (100, -100),
    }


def test_available_at_is_the_snapshot_timestamp_not_requested_at() -> None:
    """body.timestamp wins over visible_time and requested_at. requested_at alone is rejected."""
    both = parse_snapshot(
        envelope(
            [
                bookmaker(
                    "draftkings",
                    "DraftKings",
                    [market("player_points", ou("Jayson Tatum", 25.5, -110, -110))],
                )
            ],
            timestamp=TIMESTAMP,
            visible_time="2024-11-12T11:00:00Z",
            requested_at=REQUESTED_AT,
        )
    )
    assert both.observations[0].available_at == SEEN_AT
    assert both.observations[0].observed_at == SEEN_AT
    assert both.observations[0].available_at.isoformat() != REQUESTED_AT

    visible = envelope(
        [
            bookmaker(
                "draftkings",
                "DraftKings",
                [market("player_points", ou("Jayson Tatum", 25.5, -110, -110))],
            )
        ],
        visible_time=TIMESTAMP,
        requested_at=REQUESTED_AT,
    )
    visible["body"].pop("timestamp")
    parsed = parse_snapshot(visible)
    assert parsed.observations[0].available_at == SEEN_AT

    only_request = envelope([], requested_at=REQUESTED_AT)
    only_request["body"].pop("timestamp")
    only_request["visible_time"] = None
    with pytest.raises(SnapshotParseError):
        parse_snapshot(only_request)


def test_unwrapped_body_and_null_data_do_not_crash(tmp_path) -> None:
    """A raw API body is read from the path. data: null is an empty snapshot, not an error."""
    raw = envelope(
        [
            bookmaker(
                "draftkings",
                "DraftKings",
                [market("player_assists", ou("Jayson Tatum", 6.5, -115, -105))],
            )
        ],
        wrap=False,
        event_id="evt9",
        point="3h",
    )
    path = write_snapshot(tmp_path, raw, season="2024-25", event_id="evt9", filename="T-3h.json")
    parsed = parse_snapshot(json.loads(path.read_text()), source=str(path))
    assert parsed.event_id == "evt9"
    assert parsed.season == "2024-25"
    assert parsed.snapshot_point == "3h"
    assert parsed.observations[0].market == "ast"
    assert parsed.observations[0].bdl_overlap is True

    empty = envelope([], data=None, markets_requested=["player_points"])
    quiet = parse_snapshot(empty)
    assert quiet.observations == ()
    assert quiet.markets == ("pts",)


def test_directory_import_skips_event_caches_and_bad_files(tmp_path) -> None:
    """One bad file does not drop the rest. Cached event lists are not snapshots."""
    from builders import MapResolver

    good = _dk_points()
    write_snapshot(tmp_path, good, season="2024-25", event_id="evt1", filename="T-12h.json")
    bad = tmp_path / "basketball_nba" / "2024-25" / "evt1" / "T-6h.json"
    bad.write_text("{", encoding="utf-8")
    cache = tmp_path / "basketball_nba" / "2024-25" / "_events" / "2024-11-12_1d.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"schema_version": 1, "body": {"data": []}}), encoding="utf-8")
    future = envelope([], schema_version=99)
    write_snapshot(tmp_path, future, season="2024-25", event_id="evt2", filename="T-1h.json")

    batch = import_snapshots(
        tmp_path,
        MapResolver({"evt1": 100}, {"Jayson Tatum": 10}),
    )
    assert [row.player_id for row in batch.observations] == [10]
    assert batch.observations[0].game_id == 100
    assert batch.resolved is True
    assert len(batch.issues) == 2
    assert all("_events" not in issue.source for issue in batch.issues)
    assert batch.unmapped_events == ()
    assert batch.unmapped_players == ()


def test_unmapped_event_and_player_do_not_abort_the_batch(tmp_path) -> None:
    """A miss is recorded and the next event is still imported."""
    from builders import MapResolver

    write_snapshot(
        tmp_path,
        envelope(
            [
                bookmaker(
                    "draftkings",
                    "DraftKings",
                    [market("player_points", ou("Jayson Tatum", 25.5, -110, -110))],
                )
            ],
            event_id="known",
        ),
        season="2024-25",
        event_id="known",
        filename="T-12h.json",
    )
    write_snapshot(
        tmp_path,
        envelope(
            [
                bookmaker(
                    "fanduel",
                    "FanDuel",
                    [
                        market("player_points", ou("Jayson Tatum", 24.5, -110, -110)),
                        market("player_points", ou("Rookie X", 11.5, -110, -110)),
                    ],
                )
            ],
            event_id="missing",
            timestamp="2024-11-12T10:00:00Z",
        ),
        season="2024-25",
        event_id="missing",
        filename="T-6h.json",
    )
    write_snapshot(
        tmp_path,
        envelope(
            [
                bookmaker(
                    "betmgm",
                    "BetMGM",
                    [market("player_blocks", ou("Someone Else", 1.5, -110, -110))],
                )
            ],
            event_id="known",
            point="1h",
            timestamp="2024-11-12T18:00:00Z",
        ),
        season="2024-25",
        event_id="known",
        filename="T-1h.json",
    )
    batch = import_snapshots(tmp_path, MapResolver({"known": 7}, {"Jayson Tatum": 10}))
    mapped = [row for row in batch.observations if row.game_id == 7 and row.player_id == 10]
    assert len(mapped) == 1
    assert {row.event_id for row in batch.unmapped_events} == {"missing"}
    assert [row.player_name for row in batch.unmapped_players] == ["Someone Else"]
    assert all(row.game_id == 7 for row in batch.unmapped_players)


def test_s3_prefix_uses_the_injected_client() -> None:
    """Listing and reading go through the given client. No boto3 client is constructed."""
    payload = _dk_points()
    key = "odds/basketball_nba/2024-25/evt1/T-12h.json"

    class _Body:
        def read(self) -> bytes:
            return json.dumps(payload).encode()

    class _Pages:
        def paginate(self, Bucket: str, Prefix: str):
            assert Bucket == "bucket"
            assert Prefix == "odds/"
            yield {
                "Contents": [{"Key": key}, {"Key": "odds/basketball_nba/2024-25/_events/x.json"}]
            }

    class _Client:
        def __init__(self) -> None:
            self.reads: list[str] = []

        def get_paginator(self, name: str) -> _Pages:
            assert name == "list_objects_v2"
            return _Pages()

        def get_object(self, *, Bucket: str, Key: str) -> dict:
            self.reads.append(Key)
            return {"Body": _Body()}

    client = _Client()
    batch = import_snapshots("s3://bucket/odds/", s3_client=client)
    assert client.reads == [key]
    assert len(batch.observations) == 1
    assert batch.observations[0].vendor == "DraftKings"
    assert batch.resolved is False


def test_missing_source_is_an_error(tmp_path) -> None:
    with pytest.raises(SourceNotFoundError):
        import_snapshots(tmp_path / "missing")


def test_game_match_uses_tip_and_teams_and_player_match_is_normalized() -> None:
    """Home and away are not interchangeable. Punctuation in a name still matches."""
    tip = datetime(2024, 11, 13, 0, 0, tzinfo=UTC)
    game = GameCandidate(5, tip, "2024-25", "Boston Celtics", "BOS", "New York Knicks", "NYK")
    other = GameCandidate(6, tip, "2024-25", "Boston Celtics", "BOS", "New York Knicks", "NYK")
    assert (
        match_game_id(
            [game], commence_time=tip, home_team="Boston Celtics", away_team="NYK", season="2024-25"
        )
        == 5
    )
    assert (
        match_game_id(
            [game],
            commence_time=tip,
            home_team="New York Knicks",
            away_team="Boston Celtics",
            season="2024-25",
        )
        is None
    )
    assert (
        match_game_id(
            [game, other], commence_time=tip, home_team="BOS", away_team="NYK", season="2024-25"
        )
        is None
    )
    assert (
        match_player_id(
            [PlayerCandidate(11, "PJ Washington", "PJ", "Washington")],
            "P.J. Washington",
        )
        == 11
    )
    assert (
        match_player_id(
            [
                PlayerCandidate(1, "Jayson Tatum", "Jayson", "Tatum"),
                PlayerCandidate(2, "Jayson Tatum", "Jayson", "Tatum"),
            ],
            "Jayson Tatum",
        )
        is None
    )
    assert (
        match_player_id([PlayerCandidate(11, "PJ Washington", "PJ", "Washington")], "Jayson Tatum")
        is None
    )
