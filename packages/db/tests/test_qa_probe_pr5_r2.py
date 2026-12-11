"""Round-2 probes for exact de-vig ties, finite gate values, and model-version races."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime
from decimal import Decimal

import psycopg
import pytest
from db.median import VendorQuote, even_vig_distance, main_ou_median, select_main_quote
from db.migrate import upgrade
from psycopg.rows import dict_row
from support import insert_game, insert_model, insert_player, insert_teams

TIP = datetime(2026, 1, 15, 0, 0, tzinfo=UTC)
AVAILABLE = datetime(2026, 1, 14, 12, 0, tzinfo=UTC)


def _quote(
    vendor: str,
    line: str,
    over: int,
    under: int,
    *,
    overlap: bool = True,
) -> VendorQuote:
    """One two-sided rung. ``line`` is the points total."""
    return VendorQuote(vendor, Decimal(line), over, under, overlap)


def test_balanced_prices_tie_after_devig_and_the_lower_overlap_line_wins() -> None:
    """Equal two-sided prices score 0, so the lower overlap line wins the tie."""
    for over, under in ((-110, -110), (100, -100), (-10000, -10000), (-101, -101)):
        distance = even_vig_distance(_quote("x", "25.5", over, under))
        assert distance == Decimal("0")

    for high_over, high_under in ((100, -100), (-10000, -10000)):
        chosen = select_main_quote(
            [
                _quote("dk", "30.5", high_over, high_under),
                _quote("dk", "25.5", -110, -110),
            ]
        )
        assert chosen.line == Decimal("25.5")

    result = main_ou_median(
        [
            _quote("book", "25.5", -110, -110, overlap=True),
            _quote("book", "25.5", 100, -100, overlap=False),
            _quote("other", "22.5", -110, -110, overlap=True),
        ]
    )
    assert result.vendors == ("book", "other")
    assert result.book_count == 2
    assert result.bdl_overlap_book_count == 2
    assert result.line == Decimal("24.0")


def _seed_game(url: str) -> None:
    """Commit the teams, two players, one game, and both points models."""
    with psycopg.connect(url, row_factory=dict_row) as conn:
        insert_teams(conn)
        insert_player(conn, 10)
        insert_player(conn, 11, first_name="B", last_name="Two")
        insert_game(conn, 100, TIP)
        insert_model(conn, "pts-v1", "pts")
        insert_model(conn, "pts-v2", "pts")


def _insert_prediction(conn: psycopg.Connection, player_id: int, model_version: str) -> None:
    conn.execute(
        """
        INSERT INTO prediction_snapshots (
            game_id, player_id, market, snapshot_point, tip_utc, as_of,
            model_version, prediction, line, edge, gate_open, status
        ) VALUES (
            100, %s, 'pts', '12h', %s, %s,
            %s, 26, 25.5, 0.5, TRUE, 'active'
        )
        """,
        (player_id, TIP, TIP, model_version),
    )


def _open_reader(url: str) -> psycopg.Connection:
    """Open one READ COMMITTED connection that gives up on a lock after 2 seconds."""
    conn = psycopg.connect(url)
    conn.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
    conn.execute("SET lock_timeout = '2s'")
    return conn


def _stored_versions(url: str) -> set[str]:
    with psycopg.connect(url, row_factory=dict_row) as conn:
        rows = conn.execute("SELECT model_version FROM prediction_snapshots").fetchall()
    return {row["model_version"] for row in rows}


def test_concurrent_inserts_cannot_store_two_model_versions(empty_database: str) -> None:
    """A second uncommitted insert cannot commit a different model version."""
    upgrade(empty_database)
    _seed_game(empty_database)
    started = threading.Event()
    errors: dict[str, BaseException] = {}

    def hold_first_version() -> None:
        try:
            with _open_reader(empty_database) as conn:
                with conn.transaction():
                    _insert_prediction(conn, 10, "pts-v1")
                    started.set()
                    time.sleep(0.4)
        except Exception as exc:
            errors["left"] = exc

    def insert_other_version() -> None:
        try:
            if not started.wait(10):
                raise TimeoutError("first insert did not start")
            with _open_reader(empty_database) as conn:
                with conn.transaction():
                    _insert_prediction(conn, 11, "pts-v2")
        except psycopg.Error as exc:
            errors["right"] = exc

    threads = [
        threading.Thread(target=hold_first_version),
        threading.Thread(target=insert_other_version),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert "left" not in errors
    assert isinstance(errors.get("right"), psycopg.Error)
    assert _stored_versions(empty_database) in ({"pts-v1"}, {"pts-v2"})


def test_concurrent_update_and_insert_cannot_store_two_model_versions(
    empty_database: str,
) -> None:
    """An insert cannot commit the old version while an update of that key is open."""
    upgrade(empty_database)
    _seed_game(empty_database)
    with psycopg.connect(empty_database) as conn:
        _insert_prediction(conn, 10, "pts-v1")
    started = threading.Event()
    errors: dict[str, BaseException] = {}

    def hold_update() -> None:
        try:
            with _open_reader(empty_database) as conn:
                with conn.transaction():
                    conn.execute(
                        """
                        UPDATE prediction_snapshots
                        SET model_version = 'pts-v2'
                        WHERE game_id = 100 AND player_id = 10 AND market = 'pts'
                        """
                    )
                    started.set()
                    time.sleep(0.4)
        except Exception as exc:
            errors["left"] = exc

    def insert_old_version() -> None:
        try:
            if not started.wait(10):
                raise TimeoutError("update did not start")
            with _open_reader(empty_database) as conn:
                with conn.transaction():
                    _insert_prediction(conn, 11, "pts-v1")
        except psycopg.Error as exc:
            errors["right"] = exc

    threads = [
        threading.Thread(target=hold_update),
        threading.Thread(target=insert_old_version),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert "left" not in errors
    assert isinstance(errors.get("right"), psycopg.Error)
    assert _stored_versions(empty_database) in ({"pts-v1"}, {"pts-v2"})


def test_gate_and_ledger_measurements_reject_non_finite_values(conn: object) -> None:
    """Gate rates and a ledger half-life must be finite. NULL half-life is allowed."""
    decided_at = datetime(2026, 2, 1, 15, 0, tzinfo=UTC)
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO market_gate (
            market, snapshot_point, decided_at, passed, n, hit_rate
        ) VALUES ('pts', '12h', %s, TRUE, 10, 0.5)
        """,
        (decided_at,),
    )
    stored = conn.execute(  # type: ignore[attr-defined]
        "SELECT hit_rate FROM market_gate WHERE snapshot_point = '12h'"
    ).fetchone()
    assert stored["hit_rate"] == 0.5
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO experiment_ledger (run_id, family, split, metrics, half_life_years)
        VALUES ('finite-null', 'baseline', 'time', '{}'::jsonb, NULL)
        """
    )
    columns = ("hit_rate", "ci_low", "mae", "naive_mae")
    bad_values = ("'NaN'::float8", "'Infinity'::float8", "'-Infinity'::float8")
    for column in columns:
        for bad in bad_values:
            with pytest.raises(psycopg.errors.CheckViolation):
                with conn.transaction():  # type: ignore[attr-defined]
                    conn.execute(  # type: ignore[attr-defined]
                        f"""
                        INSERT INTO market_gate (
                            market, snapshot_point, decided_at, passed, n, {column}
                        ) VALUES ('reb', '6h', %s, TRUE, 10, {bad})
                        """,
                        (decided_at,),
                    )
    for bad in bad_values:
        with pytest.raises(psycopg.errors.CheckViolation):
            with conn.transaction():  # type: ignore[attr-defined]
                conn.execute(  # type: ignore[attr-defined]
                    f"""
                    INSERT INTO experiment_ledger (
                        run_id, family, split, metrics, half_life_years
                    ) VALUES ('bad-life', 'baseline', 'time', '{{}}'::jsonb, {bad})
                    """
                )
