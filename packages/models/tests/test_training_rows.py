"""Training rows start in 2020-21 and do not require a betting line."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from history_seed import HOURS, seed_history_slate
from models import LabeledRow, build_labeled_rows
from models.contract import LabeledRow as ContractRow


def test_labeled_row_line_may_be_missing() -> None:
    tip = datetime(2021, 1, 2, 23, 0, tzinfo=UTC)
    row = LabeledRow(
        game_id=1,
        player_id=101,
        market="pts",
        snapshot_point="12h",
        season="2020-21",
        tip_utc=tip,
        as_of=tip - timedelta(hours=12),
        game_date_et=date(2021, 1, 2),
        line=None,
        actual=10.0,
        minutes=30.0,
        features={"player_target_mean_10": 9.0},
        component_features={},
        components={"pts": 10.0},
    )
    assert row.line is None
    assert ContractRow.__annotations__["line"] in {float | None, "float | None"}


def test_training_seasons_without_lines_still_emit_labeled_rows(conn: object) -> None:
    seed_history_slate(
        conn,
        seasons=(
            ("2020-21", date(2020, 12, 23), False),
            ("2021-22", date(2021, 11, 1), False),
            ("2022-23", date(2022, 11, 1), False),
        ),
        games_per_season=4,
        with_all_snapshots=True,
    )
    rows = build_labeled_rows(conn, markets=("pts",))
    assert rows
    assert {row.season for row in rows} == {"2020-21", "2021-22", "2022-23"}
    assert all(row.line is None for row in rows)
    assert all("line" not in row.features for row in rows)
    sample = rows[0]
    hours = HOURS[sample.snapshot_point]
    assert sample.as_of == sample.tip_utc - timedelta(hours=hours)
    assert {row.snapshot_point for row in rows} == {"12h", "6h", "3h", "1h"}


def test_line_is_attached_only_when_a_visible_median_exists(conn: object) -> None:
    seed_history_slate(
        conn,
        seasons=(
            ("2022-23", date(2022, 11, 1), False),
            ("2023-24", date(2023, 11, 1), True),
        ),
        games_per_season=3,
    )
    rows = build_labeled_rows(conn, markets=("pts",))
    early = [row for row in rows if row.season == "2022-23"]
    later = [row for row in rows if row.season == "2023-24" and row.snapshot_point == "12h"]
    later_other = [row for row in rows if row.season == "2023-24" and row.snapshot_point != "12h"]
    assert early and all(row.line is None for row in early)
    assert later and all(row.line == 19.5 for row in later)
    assert later_other and all(row.line is None for row in later_other)
    assert all("line" not in row.features for row in rows)
