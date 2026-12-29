"""Live results by model and day: what is a bet, and what each number means."""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

import pytest
from backtest.forward import build_forward_report
from backtest.lines import load_quotes_from_db
from backtest.roi import score_roi
from forward_seed import FIRST_DAY, play, predict, seed_identity
from helpers import scored_row

WIN = 100 / 110
NEXT_DAY = FIRST_DAY + timedelta(days=1)


@pytest.fixture
def db(conn: Any) -> Any:
    seed_identity(conn)
    return conn


def report(conn: Any, through: date = NEXT_DAY) -> dict[str, Any]:
    return build_forward_report(conn, through=through)


def total(conn: Any) -> dict[str, Any]:
    [model] = report(conn)["models"]
    return model["total"]


def test_a_win_pays_the_posted_price(db: Any) -> None:
    predict(db, play(db, pts=30), prediction=28, line=27.5, odds=(-110, -130))
    score = total(db)
    assert (score["bets"], score["hit_rate"]) == (1, 1.0)
    assert score["roi"] == pytest.approx(WIN, abs=1e-4)
    assert score["favorite_roi"] == -1.0


def test_a_loss_costs_the_stake_and_a_push_returns_it(db: Any) -> None:
    game = play(db, pts=27)
    predict(db, game, point="12h", prediction=28, line=26.5)
    predict(db, game, point="6h", prediction=28, line=27.5)
    predict(db, game, point="3h", prediction=28, line=27)
    score = total(db)
    assert (score["bets"], score["hit_rate"]) == (3, 0.5)
    assert score["roi"] == pytest.approx((WIN - 1 + 0) / 3, abs=1e-4)


def test_every_prediction_is_a_bet_or_has_one_reason_why_not(db: Any) -> None:
    game = play(db)
    predict(db, game, point="12h", line=None)
    predict(db, game, point="6h", prediction=27, line=27)
    predict(db, game, point="3h", odds=None)
    predict(db, game, point="1h")
    predict(db, play(db, NEXT_DAY, minutes=None))
    score = total(db)
    reasons = {name: score[name] for name in ("no_line", "no_side", "unpriced", "no_result")}
    assert reasons == {"no_line": 1, "no_side": 1, "unpriced": 1, "no_result": 1}
    assert score["bets"] == 1
    assert score["predictions"] == 5


def test_a_player_who_did_not_play_is_not_a_bet(db: Any) -> None:
    """Books return the stake. A zero in the box score would count as a won under."""
    predict(db, play(db, minutes=0, pts=0), prediction=20, line=27.5)
    score = total(db)
    assert (score["bets"], score["no_result"], score["roi"]) == (0, 1, None)


def test_each_day_through_the_last_one_has_its_own_result(db: Any) -> None:
    predict(db, play(db, pts=30))
    predict(db, play(db, NEXT_DAY, pts=20))
    predict(db, play(db, NEXT_DAY + timedelta(days=1), pts=20))
    [model] = report(db, NEXT_DAY)["models"]
    assert [(day["date"], day["bets"], day["roi"]) for day in model["days"]] == [
        ("2026-12-26", 1, pytest.approx(WIN, abs=1e-4)),
        ("2026-12-27", 1, -1.0),
    ]
    assert model["total"]["bets"] == 2


def test_models_are_reported_apart_and_their_markets_together(db: Any) -> None:
    game = play(db, pts=30, reb=8)
    predict(db, game, model="new", market="pts")
    predict(db, game, model="new", market="reb", prediction=5, line=6.5)
    predict(db, play(db, NEXT_DAY, pts=20), model="old", market="pts")
    models = {model["model"]: model for model in report(db)["models"]}
    assert {name: model["total"]["bets"] for name, model in models.items()} == {"new": 2, "old": 1}
    assert models["old"]["total"]["roi"] == -1.0
    assert [
        (cell["market"], cell["snapshot_point"], cell["hit_rate"])
        for cell in models["new"]["cells"]
    ] == [("pts", "12h", 1.0), ("reb", "12h", 0.0)]


def test_a_combined_market_is_graded_on_the_sum(db: Any) -> None:
    predict(
        db, play(db, pts=20, reb=8, ast=4), market="pra", prediction=33, line=31.5, odds=(100, 100)
    )
    assert total(db)["roi"] == 1.0


def test_replaced_predictions_and_other_seasons_are_left_out(db: Any) -> None:
    game = play(db)
    predict(db, game, point="12h")
    predict(db, game, point="6h", status="superseded")
    predict(db, game, point="3h", tip=game.tip - timedelta(hours=1))
    predict(db, play(db, date(2026, 4, 1), season="2025-26"))
    play(db, date(2027, 10, 20), season="2027-28", minutes=None)
    result = report(db)
    assert result["season"] == "2026-27"
    assert result["models"][0]["total"]["predictions"] == 1


def test_errors_and_closing_value_are_measured_on_the_same_bets(db: Any) -> None:
    game = play(db, pts=30)
    predict(db, game, point="12h", prediction=28, line=26.5)
    predict(db, game, point="3h", prediction=20, line=28.5)
    predict(db, game, point="6h", prediction=99, line=27.5, odds=None)
    predict(db, game, point="1h", market="reb", line=9.5, odds=None)
    [early, close] = [cell for cell in report(db)["models"][0]["cells"] if cell["bets"]]
    assert (early["mae"], early["line_mae"], early["clv"]) == (2.0, 3.5, 2.0)
    assert (close["mae"], close["line_mae"], close["clv"]) == (10.0, 1.5, 0.0)


def test_returns_match_the_backtest_on_the_same_bets(db: Any) -> None:
    rows = []
    for number in range(12):
        actual = 20 + (number * 7) % 15
        game = play(db, FIRST_DAY + timedelta(days=number), pts=actual)
        prediction = 24 + (number * 5) % 9
        predict(db, game, prediction, 27.5, odds=(-105 - 7 * number, -101 - 5 * number))
        rows.append(
            scored_row(
                game_id=game.game_id,
                game_date_et=game.day,
                line=27.5,
                actual=actual,
                prediction=prediction,
            )
        )
    quotes = load_quotes_from_db(
        db, market="pts", snapshot_point="12h", game_ids=[row.game_id for row in rows]
    )
    expected = score_roi(rows, quotes)
    [model] = report(db, FIRST_DAY + timedelta(days=30))["models"]
    assert expected.ci_low is not None
    for score in (model["total"], model["cells"][0]):
        assert score["bets"] == expected.n_bets
        assert score["roi"] == pytest.approx(expected.roi, abs=1e-4)
        assert score["roi_ci_low"] == pytest.approx(expected.ci_low, abs=1e-4)
        assert score["favorite_roi"] == pytest.approx(expected.favorite_roi, abs=1e-4)


def test_a_rebuild_changes_only_the_day_whose_box_score_was_corrected(db: Any) -> None:
    predict(db, play(db, pts=30))
    second = play(db, NEXT_DAY, pts=30)
    predict(db, second)
    before = report(db)
    assert json.dumps(report(db)) == json.dumps(before)
    db.execute("UPDATE player_game_stats SET pts = 20 WHERE game_id = %s", (second.game_id,))
    after = report(db)
    assert after["models"][0]["days"][0] == before["models"][0]["days"][0]
    assert after["models"][0]["days"][1]["roi"] == -1.0
