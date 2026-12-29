"""The read-only job that measures what the model adds to the price."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from typing import Any

import psycopg
import pytest
from db.constants import SNAPSHOT_POINTS
from dispatcher.measure_edge import main, train_before
from history_seed import HOURS, seed_history_slate
from rows import signal_rows

SEASONS = (
    ("2022-23", date(2022, 11, 1), False),
    ("2023-24", date(2023, 11, 1), True),
    ("2024-25", date(2024, 11, 1), True),
    ("2025-26", date(2025, 11, 1), True),
)
GAMES = 6
WRITTEN_BY_TRAINING = ("experiment_ledger", "model_versions", "market_gate", "prediction_snapshots")


@pytest.fixture
def slate(conn: Any) -> Any:
    """Three seasons of lines, each stamped ten minutes after the decision time."""
    seed_history_slate(conn, seasons=SEASONS, games_per_season=GAMES, with_all_snapshots=True)
    conn.execute("DELETE FROM odds_median")
    for point in SNAPSHOT_POINTS:
        stamp = f"tip_utc - interval '{HOURS[point]} hours' + interval '10 minutes'"
        for vendor, over, under in (("DraftKings", -110, -110), ("FanDuel", 105, -130)):
            conn.execute(
                f"""
                INSERT INTO odds_raw (
                    game_id, player_id, market, vendor, line, observed_at,
                    over_odds, under_odds, snapshot_point, market_type, available_at
                )
                SELECT game_id, 101, 'pts', %s, 19.5, {stamp}, %s, %s, %s, 'over_under', {stamp}
                FROM games WHERE season >= '2023-24'
                """,
                (vendor, over, under, point),
            )
        conn.execute(
            f"""
            INSERT INTO odds_median (
                game_id, player_id, market, snapshot_point, tip_utc,
                line, book_count, bdl_overlap_book_count, vendors, available_at
            )
            SELECT game_id, 101, 'pts', %s, tip_utc, 19.5, 2, 2,
                   ARRAY['DraftKings', 'FanDuel'], {stamp}
            FROM games WHERE season >= '2023-24'
            """,
            (point,),
        )
    return conn


def fields(line: str) -> dict[str, str]:
    return dict(item.split("=", 1) for item in line.split()[1:])


def printed(out: str, kind: str, **wanted: str) -> list[dict[str, str]]:
    found = [fields(line) for line in out.splitlines() if line.startswith(f"{kind} ")]
    return [item for item in found if wanted.items() <= item.items()]


def test_the_job_prices_both_development_seasons_and_leaves_the_exam_alone(
    slate: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--markets", "pts"], conn=slate) == 0
    out = capsys.readouterr().out
    assert "2025-26" not in out
    for season in ("2023-24", "2024-25"):
        (coverage,) = printed(out, "coverage", season=season)
        assert coverage["market"] == "pts"
        assert coverage["stored"] == str(GAMES * len(SNAPSHOT_POINTS))
        assert coverage["seen_at_cutoff"] == "0"
        for recipe in ("mean", "median"):
            rows = printed(out, "returns", recipe=recipe, season=season, scope="all")
            assert {row["price"] for row in rows} == {"mean", "best"}
            assert all(row["n"] == str(GAMES * len(SNAPSHOT_POINTS)) for row in rows)
    by_price = {
        row["price"]: row
        for row in printed(out, "returns", recipe="mean", season="2024-25", scope="all")
    }
    unders = [18.0 + (index % 5) < 19.5 for index in range(GAMES)]
    share = sum(unders) / GAMES
    assert float(by_price["mean"]["under"]) == pytest.approx(
        share * (100 / 110 + 100 / 130) / 2 - (1 - share), abs=1e-4
    )
    assert float(by_price["best"]["under"]) == pytest.approx(
        share * 100 / 110 - (1 - share), abs=1e-4
    )


def test_the_job_reports_what_a_learned_correction_adds(
    slate: Any, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    n_props = GAMES * len(SNAPSHOT_POINTS)
    monkeypatch.setattr("backtest.edge.MIN_PROPS", n_props)
    # A model that is right every time has no finite weight, so the last game is an upset.
    slate.execute(
        """
        UPDATE player_game_stats SET pts = 39 - pts
        WHERE game_id = (SELECT max(game_id) FROM games WHERE season = '2024-25')
        """
    )
    assert main(["--markets", "pts"], conn=slate) == 0
    out = capsys.readouterr().out
    for recipe in ("mean", "median"):
        (whole,) = printed(out, "correction", recipe=recipe, region="all")
        assert whole["n"] == str(n_props)
        assert whole["trees"] == "0"
        assert {"gain_error", "lead_over_weight_error", "bets", "price_only_bets"} <= set(whole)
        for point in SNAPSHOT_POINTS:
            (part,) = printed(out, "correction", recipe=recipe, region=point)
            assert part["n"] == str(GAMES)


def test_the_job_cannot_write_to_the_database(slate: Any) -> None:
    assert main(["--markets", "pts"], conn=slate) == 0
    for table in WRITTEN_BY_TRAINING:
        assert slate.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"] == 0
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        slate.execute("DELETE FROM odds_median")


def test_an_empty_database_exits_nonzero(conn: Any, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--markets", "pts"], conn=conn) == 1
    assert "no labeled rows" in capsys.readouterr().err


def test_an_unknown_market_is_refused_before_any_read(
    conn: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--markets", "pts,dunks"], conn=conn) == 1
    assert "dunks" in capsys.readouterr().err


def test_a_season_is_predicted_only_from_earlier_seasons() -> None:
    def season(name: str, year: int, bump: float = 0.0) -> list[Any]:
        shift = timedelta(days=365 * (year - 2023))
        return [
            replace(
                row,
                season=name,
                tip_utc=row.tip_utc + shift,
                as_of=row.as_of + shift,
                game_date_et=row.game_date_et + shift,
                actual=row.actual + bump,
            )
            for row in signal_rows(30)
        ]

    past, own, later = season("2022-23", 2022), season("2023-24", 2023), season("2024-25", 2024)
    later_changed = [*season("2023-24", 2023, 9.0), *season("2024-25", 2024, 9.0)]
    past_changed = season("2022-23", 2022, 9.0)

    def predicted(rows: list[Any]) -> tuple[float, ...]:
        return train_before("2023-24", rows, market="pts", recipe="mean").predict(own)

    assert predicted([*past, *later_changed]) == predicted([*past, *own, *later])
    assert predicted([*past_changed, *own, *later]) != predicted([*past, *own, *later])
