"""Historical lines from odds_median and from raw snapshot JSON."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from backtest.lines import load_lines_from_db, medians_from_raw_payloads
from odds_history.median_builder import median_for_observations

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "synthetic" / "snapshot.json"


def test_raw_snapshot_median_uses_existing_builder() -> None:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert "bookmakers" in payload["body"]["data"]
    medians = medians_from_raw_payloads(
        [payload],
        game_ids={"evt1": 11},
        player_ids={"Jayson Tatum": 101},
    )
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
        (tip, tip.replace(hour=12)),
    )
    loaded = load_lines_from_db(conn)
    assert len(loaded) == 1
    assert loaded[0]["game_id"] == 11
    assert float(loaded[0]["line"]) == 27.5
    assert loaded[0]["snapshot_point"] == "12h"
