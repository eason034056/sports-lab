"""Historical lines from odds_median and from raw snapshot JSON."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from backtest.lines import load_lines_from_db, medians_from_raw_payloads
from odds_history.median_builder import median_for_observations

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "synthetic" / "snapshot.json"


def test_raw_snapshot_median_uses_existing_builder() -> None:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert "bookmakers" in payload["body"]["data"]
    loaded = medians_from_raw_payloads(
        [payload],
        game_ids={"evt1": 11},
        player_ids={"Jayson Tatum": 101},
    )
    medians = loaded.medians
    assert len(medians) == 1
    row = medians[0]
    assert row.game_id == 11
    assert row.player_id == 101
    assert row.market == "pts"
    assert row.snapshot_point == "12h"
    assert row.line == Decimal("27.5")
    rebuilt = median_for_observations(row.observations)
    assert rebuilt.line == row.line


def test_load_lines_from_db_reads_odds_median(conn: object) -> None:
    from datetime import UTC, datetime

    tip = datetime(2025, 11, 12, 0, 0, tzinfo=UTC)
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (1, 'BOS', 'Boston Celtics'), (2, 'NYK', 'New York Knicks')
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES (101, 'Jayson', 'Tatum', 'Jayson Tatum', 1)
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (11, '2025-26', 'regular', %s, 'Final', 1, 2, %s)
        """,
        (tip, tip),
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO odds_median (
            game_id, player_id, market, snapshot_point, tip_utc,
            line, book_count, bdl_overlap_book_count, vendors, available_at
        ) VALUES (
            11, 101, 'pts', '12h', %s,
            27.5, 1, 1, ARRAY['DraftKings'], %s
        )
        """,
        (tip, tip - timedelta(hours=12)),
    )
    loaded = load_lines_from_db(conn)
    assert len(loaded) == 1
    assert loaded[0]["game_id"] == 11
    assert float(loaded[0]["line"]) == 27.5
    assert loaded[0]["snapshot_point"] == "12h"


def _snapshot_with_book(*, event_id: str, book_key: str, book_title: str, point: float) -> dict:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload["event_id"] = event_id
    payload["body"]["data"]["id"] = event_id
    book = payload["body"]["data"]["bookmakers"][0]
    book["key"] = book_key
    book["title"] = book_title
    for outcome in book["markets"][0]["outcomes"]:
        outcome["point"] = point
    return payload


def test_non_overlap_group_is_skipped_and_counted() -> None:
    good = _snapshot_with_book(
        event_id="evt1", book_key="draftkings", book_title="DraftKings", point=27.5
    )
    skipped = _snapshot_with_book(
        event_id="evt2", book_key="betmgm", book_title="BetMGM", point=26.5
    )
    loaded = medians_from_raw_payloads(
        [good, skipped],
        game_ids={"evt1": 11, "evt2": 12},
        player_ids={"Jayson Tatum": 101},
    )
    assert loaded.n_skipped_no_overlap == 1
    assert len(loaded.medians) == 1
    assert loaded.medians[0].game_id == 11
    assert loaded.medians[0].line == Decimal("27.5")


def test_malformed_snapshot_is_skipped_and_counted() -> None:
    good = json.loads(FIXTURE.read_text(encoding="utf-8"))
    loaded = medians_from_raw_payloads(
        [good, {"schema_version": 1, "event_id": "bad"}],
        game_ids={"evt1": 11, "bad": 99},
        player_ids={"Jayson Tatum": 101},
    )
    assert loaded.n_skipped_malformed == 1
    assert len(loaded.medians) == 1
    assert loaded.medians[0].game_id == 11


def _probe_snapshot(
    *, timestamp: str, point: float, commence: str = "2024-11-13T00:10:00Z"
) -> dict:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload["commence_time"] = commence
    payload["body"]["timestamp"] = timestamp
    payload["visible_time"] = timestamp
    payload["body"]["data"]["commence_time"] = commence
    for outcome in payload["body"]["data"]["bookmakers"][0]["markets"][0]["outcomes"]:
        outcome["point"] = point
    return payload


def test_raw_median_drops_snapshot_after_stored_tip_when_tips_are_known() -> None:
    """A 00:05Z snapshot is after tip 00:00Z and must not enter the raw median.

    A pre-tip snapshot of the same event still builds the line. A clock equal
    to the stored tip stays. Without a tip map, the caller-supplied path keeps
    every parsed snapshot.
    """
    tip = datetime(2024, 11, 13, 0, 0, tzinfo=UTC)
    pre = _probe_snapshot(timestamp="2024-11-12T23:50:00Z", point=40.5)
    post = _probe_snapshot(timestamp="2024-11-13T00:05:00Z", point=25.5)
    at_tip = _probe_snapshot(timestamp="2024-11-13T00:00:00Z", point=40.5)
    tips = {11: tip}

    mixed = medians_from_raw_payloads(
        [pre, post],
        game_ids={"evt1": 11},
        player_ids={"Jayson Tatum": 101},
        tip_utc_by_game=tips,
    )
    assert len(mixed.medians) == 1
    clocks = {row.available_at for row in mixed.medians[0].observations}
    assert clocks == {datetime(2024, 11, 12, 23, 50, tzinfo=UTC)}
    assert mixed.medians[0].line == Decimal("40.5")

    only_post = medians_from_raw_payloads(
        [post],
        game_ids={"evt1": 11},
        player_ids={"Jayson Tatum": 101},
        tip_utc_by_game=tips,
    )
    assert only_post.medians == ()

    equal = medians_from_raw_payloads(
        [at_tip],
        game_ids={"evt1": 11},
        player_ids={"Jayson Tatum": 101},
        tip_utc_by_game=tips,
    )
    assert len(equal.medians) == 1
    assert equal.medians[0].observations[0].available_at == tip

    unknown_tip = medians_from_raw_payloads(
        [post],
        game_ids={"evt1": 11},
        player_ids={"Jayson Tatum": 101},
    )
    assert len(unknown_tip.medians) == 1
    assert unknown_tip.medians[0].observations[0].available_at == datetime(
        2024, 11, 13, 0, 5, tzinfo=UTC
    )


def test_load_lines_from_db_drops_lines_at_or_after_tip(conn: object) -> None:
    from datetime import UTC, datetime, timedelta

    tip = datetime(2025, 11, 12, 0, 0, tzinfo=UTC)
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (1, 'BOS', 'Boston Celtics'), (2, 'NYK', 'New York Knicks')
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES (101, 'Jayson', 'Tatum', 'Jayson Tatum', 1)
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (11, '2025-26', 'regular', %s, 'Final', 1, 2, %s)
        """,
        (tip, tip),
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO odds_median (
            game_id, player_id, market, snapshot_point, tip_utc,
            line, book_count, bdl_overlap_book_count, vendors, available_at
        ) VALUES
            (11, 101, 'pts', '12h', %s, 27.5, 1, 1, ARRAY['DraftKings'], %s),
            (11, 101, 'pts', '1h', %s, 28.0, 1, 1, ARRAY['DraftKings'], %s)
        """,
        (tip, tip - timedelta(hours=12), tip, tip),
    )
    loaded = load_lines_from_db(conn)
    assert len(loaded) == 1
    assert loaded[0]["snapshot_point"] == "12h"
    assert loaded[0]["available_at"] < loaded[0]["tip_utc"]
