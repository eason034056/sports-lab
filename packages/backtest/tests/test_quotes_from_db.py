"""Batch quote loading: the prices behind each stored line, from either table."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

import pytest
from backtest.assemble import lines_from_medians
from backtest.lines import load_lines_from_db, load_quotes_from_db
from backtest.roi import score_roi
from forward_seed import GAME_ID, PLAYER_ID, TIP, seed_game, seed_identity
from helpers import scored_row
from odds_history.median_builder import persist_medians, rebuild_medians

KEY = (GAME_ID, PLAYER_ID, "pts", "12h")
AT_12H = TIP - timedelta(hours=12)

Rung = tuple[str, float, int | None, int | None]


@pytest.fixture
def db(conn: Any) -> Any:
    seed_identity(conn)
    seed_game(conn, GAME_ID, TIP)
    return conn


def seed_raw(
    conn: Any,
    rungs: Sequence[Rung],
    *,
    game_id: int = GAME_ID,
    market: str = "pts",
    point: str = "12h",
    clock: datetime = AT_12H,
) -> None:
    for vendor, line, over, under in rungs:
        conn.execute(
            """
            INSERT INTO odds_raw (
                game_id, player_id, market, vendor, line, observed_at,
                over_odds, under_odds, snapshot_point, market_type, available_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'over_under', %s)
            """,
            (game_id, PLAYER_ID, market, vendor, line, clock, over, under, point, clock),
        )


def store_medians(conn: Any, *game_ids: int) -> None:
    persist_medians(conn, rebuild_medians(conn, game_ids=game_ids or (GAME_ID,)))


def seed_live(
    conn: Any, rungs: Sequence[Rung], *, clock: datetime = AT_12H, tip: datetime = TIP
) -> None:
    for vendor, line, over, under in rungs:
        conn.execute(
            """
            INSERT INTO prop_line_observations (
                game_id, player_id, market, vendor, line, tip_utc, snapshot_point,
                observed_at, over_odds, under_odds, market_type, available_at
            ) VALUES (%s, %s, 'pts', %s, %s, %s, '12h', %s, %s, %s, 'over_under', %s)
            """,
            (GAME_ID, PLAYER_ID, vendor, line, tip, clock, over, under, clock),
        )


def seed_median(conn: Any, line: float, *, clock: datetime, tip: datetime = TIP) -> None:
    conn.execute(
        """
        INSERT INTO odds_median (
            game_id, player_id, market, snapshot_point, tip_utc,
            line, book_count, bdl_overlap_book_count, vendors, available_at
        ) VALUES (%s, %s, 'pts', '12h', %s, %s, 1, 1, ARRAY['DraftKings'], %s)
        """,
        (GAME_ID, PLAYER_ID, tip, line, clock),
    )


def load(
    conn: Any,
    *,
    market: str = "pts",
    point: str = "12h",
    game_ids: Sequence[int] = (GAME_ID,),
) -> dict[tuple[int, int, str, str], set[Rung]]:
    quotes = load_quotes_from_db(conn, market=market, snapshot_point=point, game_ids=game_ids)
    return {
        key: {(item.vendor, float(item.line), item.over_odds, item.under_odds) for item in group}
        for key, group in quotes.items()
    }


def test_historical_quotes_price_the_stored_line(db: Any) -> None:
    rungs = [
        ("DraftKings", 27.5, -120, 100),
        ("FanDuel", 27.5, -140, 120),
        ("BetMGM", 28.5, 110, -130),
    ]
    seed_raw(db, rungs)
    store_medians(db)

    assert load(db) == {KEY: set(rungs)}

    line = lines_from_medians(load_lines_from_db(db))[KEY]
    row = scored_row(
        game_id=GAME_ID, player_id=PLAYER_ID, line=line, prediction=line + 1, actual=line + 1
    )
    quotes = load_quotes_from_db(db, market="pts", snapshot_point="12h", game_ids=[GAME_ID])
    score = score_roi([row], quotes)
    assert score.n_unpriced == 0
    assert score.roi == pytest.approx((100 / 120 + 100 / 140) / 2)


def test_live_quotes_come_from_the_live_table(db: Any) -> None:
    late = AT_12H + timedelta(minutes=4)
    seed_live(db, [("DraftKings", 27.5, -115, -105)], clock=late)
    seed_median(db, 27.5, clock=late)
    assert load(db) == {KEY: {("DraftKings", 27.5, -115, -105)}}


def test_a_later_historical_import_replaces_the_live_quotes_with_the_line(db: Any) -> None:
    late = AT_12H + timedelta(minutes=4)
    seed_live(db, [("DraftKings", 27.5, -115, -105)], clock=late)
    seed_median(db, 27.5, clock=late)
    seed_raw(db, [("FanDuel", 26.5, -110, -110)])
    store_medians(db)
    assert load(db) == {KEY: {("FanDuel", 26.5, -110, -110)}}


def test_a_quote_from_another_capture_is_left_out(db: Any) -> None:
    seed_live(db, [("DraftKings", 27.5, -115, -105)])
    seed_live(db, [("FanDuel", 27.5, 105, -125)], clock=AT_12H - timedelta(minutes=30))
    seed_live(db, [("Caesars", 27.5, 130, -150)], clock=AT_12H + timedelta(minutes=30))
    seed_median(db, 27.5, clock=AT_12H)
    assert load(db) == {KEY: {("DraftKings", 27.5, -115, -105)}}


def test_a_moved_tip_uses_the_same_line_as_the_gate(db: Any) -> None:
    old_tip = TIP - timedelta(days=1)
    old_clock = old_tip - timedelta(hours=12)
    seed_live(db, [("DraftKings", 27.5, -115, -105)])
    seed_median(db, 27.5, clock=AT_12H)
    seed_live(db, [("DraftKings", 24.5, 100, -120)], clock=old_clock, tip=old_tip)
    seed_median(db, 24.5, clock=old_clock, tip=old_tip)

    assert lines_from_medians(load_lines_from_db(db)) == {KEY: 27.5}
    assert load(db) == {KEY: {("DraftKings", 27.5, -115, -105)}}


def test_each_combo_loads_only_its_own_quotes(db: Any) -> None:
    pts, reb, late = (
        ("DraftKings", 27.5, -115, -105),
        ("DraftKings", 8.5, -110, -110),
        ("DraftKings", 28.5, 105, -125),
    )
    seed_raw(db, [pts])
    seed_raw(db, [reb], market="reb")
    seed_raw(db, [late], point="1h", clock=TIP - timedelta(hours=1))
    store_medians(db)

    assert load(db) == {KEY: {pts}}
    assert load(db, market="reb") == {(GAME_ID, PLAYER_ID, "reb", "12h"): {reb}}
    assert load(db, point="1h") == {(GAME_ID, PLAYER_ID, "pts", "1h"): {late}}


def test_only_the_requested_games_are_loaded(db: Any) -> None:
    other_game = 12
    ours, theirs = ("DraftKings", 27.5, -115, -105), ("DraftKings", 30.5, -110, -110)
    seed_game(db, other_game, TIP)
    seed_raw(db, [ours])
    seed_raw(db, [theirs], game_id=other_game)
    store_medians(db, GAME_ID, other_game)

    assert load(db) == {KEY: {ours}}
    assert load(db, game_ids=[GAME_ID, other_game]) == {
        KEY: {ours},
        (other_game, PLAYER_ID, "pts", "12h"): {theirs},
    }
    assert load(db, game_ids=[]) == {}


def test_a_line_stamped_at_tip_has_no_quotes(db: Any) -> None:
    seed_live(db, [("DraftKings", 27.5, -115, -105)], clock=TIP)
    seed_median(db, 27.5, clock=TIP)
    assert load_lines_from_db(db) == []
    assert load(db) == {}
