"""The trial of the locked experiments: what it reports and what it must not reveal."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date
from decimal import Decimal
from functools import cache
from typing import Any

import pytest
from backtest.correction import fit_correction
from backtest.edge import fit_price_model, prop_key
from backtest.prepared import load_prepared, save_prepared
from backtest.price_comparison import fit_price_comparison, result_spread
from db.constants import MARKETS, SNAPSHOT_POINTS
from db.median import VendorQuote
from dispatcher import measure_edge, prepare_data, run_experiments
from features.contract import MARKET_COMPONENTS
from models.artifacts import S3ArtifactStore
from models.model import fit_model
from priced_slate import GAMES, printed
from rows import labeled_row, signal_rows
from test_correction import season as made_up_season
from write_once_s3 import S3Error, WriteOnceS3

ENV = {"MODELS_BUCKET": "models", "CODE_SHA": "abc123"}
TRIAL = ["--data-id", "first", "--markets", "pts", "--trial"]
N = GAMES * len(SNAPSHOT_POINTS)


@pytest.fixture(autouse=True)
def registered(monkeypatch: pytest.MonkeyPatch) -> None:
    """Most tests are about a round whose experiments are registered."""
    monkeypatch.setattr(run_experiments, "REGISTERED", True)


@pytest.fixture
def s3(slate: Any, monkeypatch: pytest.MonkeyPatch) -> WriteOnceS3:
    monkeypatch.setattr("backtest.edge.MIN_PROPS", N)
    stored = WriteOnceS3()
    argv = ["--data-id", "first", "--markets", "pts"]
    assert prepare_data.main(argv, env=ENV, conn=slate, s3=stored) == 0
    return stored


def flip_results(s3: WriteOnceS3) -> WriteOnceS3:
    """Store the same data with every 2024-25 result on the other side of 19.5."""
    prepared = load_prepared(
        S3ArtifactStore(s3, "models"), "s3://models/prepared/first/pts/manifest.json"
    )
    rows = tuple(
        replace(row, actual=39.0 - row.actual) if row.season == "2024-25" else row
        for row in prepared.rows
    )
    flipped = WriteOnceS3()
    save_prepared(
        S3ArtifactStore(flipped, "models"), "prepared/first/pts", replace(prepared, rows=rows)
    )
    return flipped


def without_costs(out: str) -> list[str]:
    return [line for line in out.splitlines() if not line.startswith("cost ")]


def test_a_trial_counts_the_props_and_the_empty_inputs(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert run_experiments.main(TRIAL, env=ENV, s3=s3) == 0
    out = capsys.readouterr().out
    (data,) = printed(out, "data", market="pts")
    assert data["code_sha"] == "abc123"
    for season in ("2023-24", "2024-25"):
        (props,) = printed(out, "props", market="pts", season=season)
        assert (props["n"], props["unpriced"]) == (str(N), "0")
        (first,) = printed(out, "inputs", experiment="E1", season=season)
        assert (first["n"], first["with_empty"]) == (str(N), "0")
        (moves,) = printed(out, "inputs", experiment="E4", season=season)
        assert (moves["columns"], moves["with_empty"]) == ("7", str(GAMES))
        empty = {row["input"]: row["n"] for row in printed(out, "empty", season=season)}
        assert empty["line_since_first"] == str(GAMES)
        assert "line" not in empty and "price" not in empty
        # Two books are too few for E5, and one market has no other line for E6.
        assert empty["book_sd"] == empty["other_lines_minus_line"] == str(N)
        (offers,) = printed(out, "offers", experiment="E7", season=season)
        assert (offers["props"], offers["n"]) == ("0", "0")
    steps = {row["step"] for row in printed(out, "cost")}
    assert steps == {"read", "props", "E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8"}
    assert all({"seconds", "peak_so_far_gb"} <= set(row) for row in printed(out, "cost"))


def test_a_trial_prints_no_result(s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]) -> None:
    capsys.readouterr()
    assert run_experiments.main(TRIAL, env=ENV, s3=s3) == 0
    out = capsys.readouterr().out
    kinds = {line.split()[0] for line in out.splitlines()}
    assert kinds <= {
        "run",
        "data",
        "props",
        "inputs",
        "empty",
        "offers",
        "empty_share",
        "cost",
    }
    for word in ("gain", "bets", "return", "trees", "weight", "error", "lead"):
        assert not re.search(rf"(?<![a-z]){word}(?![a-z])", out)


def test_other_results_give_the_same_trial(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert run_experiments.main(TRIAL, env=ENV, s3=s3) == 0
    real = without_costs(capsys.readouterr().out)
    assert run_experiments.main(TRIAL, env=ENV, s3=flip_results(s3)) == 0
    assert without_costs(capsys.readouterr().out) == real


def test_a_trial_never_fits_on_the_real_results(
    s3: WriteOnceS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Any] = []
    monkeypatch.setattr(
        run_experiments,
        "fit_correction",
        lambda props, **how: seen.append(props) or fit_correction(props, **how),
    )
    monkeypatch.setattr(
        run_experiments,
        "fit_price_model",
        lambda props: seen.append(props) or fit_price_model(props),
    )
    assert run_experiments.main(TRIAL, env=ENV, s3=s3) == 0
    prepared = load_prepared(
        S3ArtifactStore(s3, "models"), "s3://models/prepared/first/pts/manifest.json"
    )
    real = {row.game_id: row.actual for row in prepared.rows}
    assert len(seen) == 7
    for props in seen:
        changed = [prop.actual != real[prop.key[0]] for prop in props]
        assert len(changed) == N
        assert 0 < sum(changed) < N


def test_the_trial_shows_how_often_new_absences_are_empty_at_each_time(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every team has a list, except 12 hours before tip. A game without a line is used too."""
    store = S3ArtifactStore(s3, "models")
    prepared = load_prepared(store, "s3://models/prepared/first/pts/manifest.json")
    rows = tuple(
        replace(
            row,
            features=dict(row.features)
            | {
                "injury_report_available": 1.0,
                "team_teammates_out": float(row.snapshot_point != "12h"),
            },
        )
        for row in prepared.rows
    )
    opener = min((r for r in rows if r.season == "2024-25"), key=lambda r: r.tip_utc).game_id
    lines = {key: line for key, line in prepared.lines.items() if key[0] != opener}
    save_prepared(store, "prepared/listed/pts", replace(prepared, rows=rows, lines=lines))
    capsys.readouterr()
    argv = ["--data-id", "listed", "--markets", "pts", "--trial"]
    assert run_experiments.main(argv, env=ENV, s3=s3) == 0
    out = capsys.readouterr().out
    shares = {
        (row["season"], row["point"]): (row["n"], row["empty"], row["share"])
        for row in printed(out, "empty_share", experiment="E2")
    }
    # The first game of 2023-24 has no previous game. That of 2024-25 has no line, but it counts.
    late = {("2023-24", p): (str(GAMES), "1", "0.167") for p in ("6h", "3h", "1h")}
    late |= {("2024-25", p): (str(GAMES - 1), "0", "0.000") for p in ("6h", "3h", "1h")}
    assert shares == late | {
        ("2023-24", "12h"): (str(GAMES), str(GAMES), "1.000"),
        ("2024-25", "12h"): (str(GAMES - 1), str(GAMES - 1), "1.000"),
    }


def test_made_up_results_are_a_fair_coin_per_player_and_game() -> None:
    rows = [
        labeled_row(game_id=game, snapshot_point=point, actual=25.0)
        for game in range(1_000)
        for point in SNAPSHOT_POINTS
    ]
    lines = {prop_key(row): 20.5 for row in rows}
    changed = run_experiments._with_made_up_results(rows, lines)
    assert {row.actual for row in changed} == {25.0, 16.0}
    flipped = {row.game_id for row in changed if row.actual == 16.0}
    assert len(flipped) == pytest.approx(500, abs=60)
    assert sum(row.actual == 16.0 for row in changed) == 4 * len(flipped)
    losing = [replace(row, actual=16.0) for row in rows]
    again = run_experiments._with_made_up_results(losing, lines)
    assert {row.game_id for row in again if row.actual == 25.0} == flipped


def with_more_books(s3: WriteOnceS3) -> S3ArtifactStore:
    """Store the slate again as ``third``, with three more books and one lower line."""
    store = S3ArtifactStore(s3, "models")
    prepared = load_prepared(store, "s3://models/prepared/first/pts/manifest.json")
    more = [
        VendorQuote(name, Decimal(line), -110, -110, True)
        for name, line in (("A", "19.5"), ("B", "19.5"), ("C", "19.0"))
    ]
    quotes = {key: [*group, *more] for key, group in prepared.quotes.items()}
    save_prepared(store, "prepared/third/pts", replace(prepared, quotes=quotes))
    return store


THIRD = ["--data-id", "third", "--markets", "pts", "--trial"]


def test_the_price_comparison_sees_every_book_and_no_real_result(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    store = with_more_books(s3)
    monkeypatch.setattr("backtest.price_comparison.MIN_PROPS", N)
    seen: list[Any] = []
    monkeypatch.setattr(
        run_experiments,
        "fit_price_comparison",
        lambda offers: seen.append(offers) or fit_price_comparison(offers),
    )
    capsys.readouterr()
    assert run_experiments.main(THIRD, env=ENV, s3=s3) == 0
    out = capsys.readouterr().out
    for season in ("2023-24", "2024-25"):
        (offers,) = printed(out, "offers", experiment="E7", market="pts", season=season)
        assert (offers["props"], offers["n"]) == (str(N), str(5 * N))
        empty = {row["input"] for row in printed(out, "empty", season=season)}
        assert "book_sd" not in empty and "leaders_minus_others" in empty
    prepared = load_prepared(store, "s3://models/prepared/third/pts/manifest.json")
    real = [
        row.actual
        for row in prepared.rows
        if row.season == "2023-24" and prop_key(row) in prepared.lines
    ]
    [offers] = seen
    assert offers.actual.tolist() != [actual for actual in real for _ in range(5)]


def test_minutes_times_rate_replaces_only_the_prediction(
    s3: WriteOnceS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}
    monkeypatch.setattr(
        run_experiments,
        "fit_correction",
        lambda props, **how: seen.setdefault("E1", props) and fit_correction(props, **how),
    )
    monkeypatch.setattr(
        run_experiments,
        "fit_price_model",
        lambda props: seen.setdefault("E3", props) and fit_price_model(props),
    )
    assert run_experiments.main(TRIAL, env=ENV, s3=s3) == 0
    assert [prop.key for prop in seen["E3"]] == [prop.key for prop in seen["E1"]]
    assert [prop.prediction for prop in seen["E3"]] != [prop.prediction for prop in seen["E1"]]
    assert [replace(prop, prediction=0.0) for prop in seen["E3"]] == [
        replace(prop, prediction=0.0) for prop in seen["E1"]
    ]


def test_minutes_times_rate_works_with_the_real_model_of_a_combo_market() -> None:
    rows = signal_rows(60, market="pra", season="2022-23")
    # The rate is close to one half, so the product is close to half the minutes.
    rows = [replace(row, minutes=30.0, actual=15.0) for row in rows]
    predicted = run_experiments.minutes_rate_predictions("2023-24", rows, rows[:3], market="pra")
    assert predicted == pytest.approx([15.0] * 3, rel=0.01)


def test_the_markets_without_a_sum_are_left_out_of_that_experiment() -> None:
    found = run_experiments.Found()
    by_name = {
        experiment.name: experiment for experiment in run_experiments.tree_experiments(found)
    }
    assert set(by_name) == {"E1", "E2", "E4", "E5", "E6"}
    assert set(by_name["E6"].markets) == {"pts", "reb", "ast", "pr", "pa", "ra", "pra"}
    assert set(by_name["E4"].markets) == set(MARKETS)


def test_a_run_that_would_print_results_is_refused(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert run_experiments.main(TRIAL[:-1], env=ENV, s3=s3) == 1
    captured = capsys.readouterr()
    assert "--trial" in captured.err and "--score" in captured.err
    assert captured.out == ""


def test_a_missing_market_is_named_before_anything_is_trained(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    class NoListing(WriteOnceS3):
        """The experiment role cannot list, so S3 answers 403 for a missing file."""

        def get_object(self, *, Bucket: str, Key: str) -> Any:
            if (Bucket, Key) not in self.objects:
                raise S3Error(403)
            return super().get_object(Bucket=Bucket, Key=Key)

    store = NoListing()
    store.objects = s3.objects
    capsys.readouterr()
    argv = ["--data-id", "first", "--markets", "pts,reb", "--trial"]
    assert run_experiments.main(argv, env=ENV, s3=store) == 1
    captured = capsys.readouterr()
    assert "first/reb" in captured.err
    assert "props " not in captured.out


def test_a_market_under_another_name_is_refused(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    for (bucket, key), payload in list(s3.objects.items()):
        s3.objects[(bucket, key.replace("/pts/", "/reb/"))] = payload
    argv = ["--data-id", "first", "--markets", "reb", "--trial"]
    assert run_experiments.main(argv, env=ENV, s3=s3) == 1
    assert "first/reb" in capsys.readouterr().err


def test_a_market_without_props_in_a_season_stops_the_trial(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    store = S3ArtifactStore(s3, "models")
    prepared = load_prepared(store, "s3://models/prepared/first/pts/manifest.json")
    earlier = {row.game_id for row in prepared.rows if row.season == "2023-24"}
    lines = {key: line for key, line in prepared.lines.items() if key[0] not in earlier}
    save_prepared(store, "prepared/second/pts", replace(prepared, lines=lines))
    argv = ["--data-id", "second", "--markets", "pts", "--trial"]
    assert run_experiments.main(argv, env=ENV, s3=s3) == 1
    assert "no props for pts in 2023-24" in capsys.readouterr().err


def test_a_fit_with_too_few_props_stops_the_trial(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("backtest.edge.MIN_PROPS", N + 1)
    assert run_experiments.main(TRIAL, env=ENV, s3=s3) == 1
    assert "too few props" in capsys.readouterr().err


def test_a_run_without_a_bucket_is_refused(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_experiments.main(TRIAL, env={}, s3=s3) == 1
    assert "MODELS_BUCKET" in capsys.readouterr().err


def test_the_lines_of_every_market_meet_in_the_agreement_experiment(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    store = S3ArtifactStore(s3, "models")
    points = load_prepared(store, "s3://models/prepared/first/pts/manifest.json")
    for market, line in (("reb", 5.5), ("pr", 25.5)):
        parts = dict.fromkeys(MARKET_COMPONENTS[market], 1.0)
        save_prepared(
            store,
            f"prepared/first/{market}",
            replace(
                points,
                market=market,
                rows=tuple(
                    replace(row, market=market, components=parts, component_features={})
                    for row in points.rows
                ),
                lines={(g, p, market, point): line for g, p, _, point in points.lines},
                quotes={
                    (g, p, market, point): [replace(q, line=Decimal(str(line))) for q in group]
                    for (g, p, _, point), group in points.quotes.items()
                },
            ),
        )
    capsys.readouterr()
    argv = ["--data-id", "first", "--markets", "pts,reb,pr", "--trial"]
    assert run_experiments.main(argv, env=ENV, s3=s3) == 0
    out = capsys.readouterr().out
    for season in ("2023-24", "2024-25"):
        (agreement,) = printed(out, "inputs", experiment="E6", season=season)
        assert (agreement["n"], agreement["with_empty"]) == (str(3 * N), "0")


def test_every_experiment_is_fitted_with_its_own_inputs_and_markets(
    s3: WriteOnceS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = run_experiments.tree_experiments
    built: list[Any] = []
    monkeypatch.setattr(
        run_experiments, "tree_experiments", lambda found: built.extend(real(found)) or built
    )
    fitted: list[Any] = []
    monkeypatch.setattr(
        run_experiments,
        "fit_correction",
        lambda props, **how: fitted.append(how) or fit_correction(props, **how),
    )
    assert run_experiments.main(TRIAL, env=ENV, s3=s3) == 0
    *single, combined = fitted
    assert single == [{"inputs": item.inputs, "markets": item.markets} for item in built]
    assert combined["markets"] == MARKETS


def test_the_spread_of_the_price_comparison_uses_made_up_results(
    s3: WriteOnceS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Any] = []
    monkeypatch.setattr(
        run_experiments,
        "result_spread",
        lambda rows, lines: seen.append(rows) or result_spread(rows, lines),
    )
    assert run_experiments.main(TRIAL, env=ENV, s3=s3) == 0
    prepared = load_prepared(
        S3ArtifactStore(s3, "models"), "s3://models/prepared/first/pts/manifest.json"
    )
    results = {prop_key(row): row.actual for row in prepared.rows}
    [rows] = seen
    assert {row.season for row in rows} == {"2023-24"}
    assert any(row.actual != results[prop_key(row)] for row in rows)


def test_only_the_rate_is_weighted_by_minutes(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []

    def fit(rows: Any, **how: Any) -> Any:
        seen.append(how["sample_weight"])
        return fit_model(rows, **how)

    monkeypatch.setattr(measure_edge, "fit_model", fit)
    rows = [
        replace(row, minutes=20.0 + index)
        for index, row in enumerate(signal_rows(60, season="2022-23"))
    ]
    later = [replace(row, season="2023-24") for row in rows]
    run_experiments.minutes_rate_predictions("2023-24", rows + later, later[:2], market="pts")
    assert seen == [None, [row.minutes for row in rows]]


def ten_market_season(seed: int, *, tired_cost: float) -> list[Any]:
    """The seasons of the correction tests, spread over all ten markets on a clean clock."""
    changed = []
    for prop in made_up_season(seed=seed, props=8_000, markets=("pts",), tired_cost=tired_cost):
        game, player, _, point = prop.key
        market = MARKETS[game % 10]
        changed.append(
            replace(
                prop,
                market=market,
                key=(game, player, market, point),
                clean_injury_clock=point in ("3h", "1h"),
            )
        )
    return changed


@cache
def scored(tired_cost: float, *, known_to: tuple[str, ...] = ()) -> str:
    """Score two seasons in which the books miss back-to-backs and ``known_to`` sees them."""
    found = run_experiments.Found()
    for seed, name in ((1, "2023-24"), (2, "2024-25")):
        found.props[name] = ten_market_season(seed, tired_cost=tired_cost)
        # The keys of the two seasons must differ.
        found.props[name] = [
            replace(prop, key=(prop.key[0] + 100_000 * seed, *prop.key[1:]))
            for prop in found.props[name]
        ]
    for prop in (*found.props["2023-24"], *found.props["2024-25"]):
        tired = prop.features["is_b2b"]
        found.minutes_rate[prop.key] = prop.line - 6 * tired if "E3" in known_to else prop.line + 1
        if "E2" in known_to:
            found.absences[prop.key] = tired
        if "E4" in known_to:
            found.moves[prop.key] = (0.0, tired, 0.0, 0.0)
    found.bets = {market: [] for market in MARKETS}
    return "\n".join(run_experiments.score_lines(found))


def test_the_experiments_that_know_something_pass_and_are_combined() -> None:
    out = scored(1.0, known_to=("E2", "E4"))
    levels = {row["experiment"]: row for row in printed(out, "levels")}
    assert set(levels) == {f"E{number}" for number in range(1, 9)}
    for name in ("E1", "E2", "E4", "E8"):
        assert levels[name]["level1"] == "pass"
    for name in ("E3", "E5", "E6"):
        assert levels[name] == {
            "experiment": name,
            "level1": "fail",
            "level2": "fail",
            "level3": "fail",
        }
    assert levels["E7"] == {"experiment": "E7", "level3": "fail"}
    scores = {row["experiment"]: row for row in printed(out, "score")}
    assert (scores["E2"]["region"], scores["E3"]["region"]) == ("clean_injury_clock",) * 2
    assert scores["E8"]["region"] == "clean_injury_clock"
    assert {scores[name]["region"] for name in ("E1", "E4", "E5", "E6")} == {"all"}
    assert scores["E8"]["combines"] == "E1,E2,E4"
    assert scores["E8"]["inputs"] == str(43 + 1 + 4)
    assert scores["E5"]["trees"] == "0"
    assert len(printed(out, "market", experiment="E6")) == 7
    assert len(printed(out, "market", experiment="E1")) == 10
    (winner,) = printed(out, "winner")
    assert winner["experiment"] in {"E1", "E2", "E4", "E8"}
    assert winner["region"] == "clean_injury_clock"
    assert winner["level"] in {"2", "3"}


def test_minutes_times_rate_is_scored_with_its_own_prediction() -> None:
    out = scored(1.0, known_to=("E3",))
    (level,) = printed(out, "levels", experiment="E3")
    assert level["level1"] == "pass"


def test_nothing_wins_when_the_books_are_right() -> None:
    out = scored(0.0)
    assert {row["level1"] for row in printed(out, "levels") if "level1" in row} == {"fail"}
    assert printed(out, "not_run") == [{"experiment": "E8", "passed": "none"}]
    assert printed(out, "winner") == [{"experiment": "none"}]


def test_one_passing_experiment_is_not_combined() -> None:
    found = run_experiments.Found()
    every = {item.name: item for item in run_experiments.tree_experiments(found)}
    assert run_experiments.combination([every["E1"]]) is None
    assert run_experiments.combination([every["E1"], every["E4"]]).region == "all"
    assert run_experiments.combination([every["E4"], every["E2"]]).region == "clean_injury_clock"


def test_a_score_needs_all_ten_markets(s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]) -> None:
    capsys.readouterr()
    argv = ["--data-id", "first", "--markets", "pts", "--score"]
    assert run_experiments.main(argv, env=ENV, s3=s3) == 1
    captured = capsys.readouterr()
    assert "all ten markets" in captured.err
    assert captured.out == ""


def test_a_score_uses_the_real_results_and_the_bets_of_the_price_comparison(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    store = with_more_books(s3)
    monkeypatch.setattr("backtest.price_comparison.MIN_PROPS", N)
    monkeypatch.setattr(run_experiments, "MARKETS", ("pts",))
    bets = [(date(2024, 11, 1), 0.9)]
    monkeypatch.setattr(run_experiments, "best_bets", lambda model, offers: bets)
    seen: list[Any] = []
    monkeypatch.setattr(
        run_experiments, "score_lines", lambda found: seen.append(found) or iter(["score x=1"])
    )
    capsys.readouterr()
    argv = ["--data-id", "third", "--markets", "pts", "--score"]
    assert run_experiments.main(argv, env=ENV, s3=s3) == 0
    assert "score x=1" in capsys.readouterr().out
    prepared = load_prepared(store, "s3://models/prepared/third/pts/manifest.json")
    real = {prop_key(row): row.actual for row in prepared.rows}
    [found] = seen
    for props in found.props.values():
        assert len(props) == N
        assert all(prop.actual == real[prop.key] for prop in props)
    assert found.bets == {"pts": bets}


def test_a_failed_experiment_shows_no_score_of_another(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(found: Any) -> Any:
        yield "score experiment=E1 gain=1"
        raise ValueError("E4 broke")

    monkeypatch.setattr(run_experiments, "MARKETS", ("pts",))
    monkeypatch.setattr(run_experiments, "score_lines", broken)
    capsys.readouterr()
    argv = ["--data-id", "first", "--markets", "pts", "--score"]
    assert run_experiments.main(argv, env=ENV, s3=s3) == 1
    captured = capsys.readouterr()
    assert "gain" not in captured.out and "E4 broke" in captured.err


def test_only_the_first_season_teaches_the_usual_difference_between_markets() -> None:
    found = run_experiments.Found()
    found.fit_games = {1}
    for game, points in ((1, 20.5), (2, 24.5)):
        for market, line in (("pts", points), ("reb", 5.5), ("pr", 25.5)):
            found.lines[(game, 101, market, "6h")] = line
    (experiment,) = [e for e in run_experiments.tree_experiments(found) if e.name == "E6"]
    [prop] = made_up_season(seed=1, props=1)[:1]
    later = replace(prop, key=(2, 101, "pts", "6h"), market="pts")
    # pr minus reb is 20. It was 0.5 below the line in the first season and is 4.5 below it now.
    assert experiment.new([later], {"pts": 4.0}).tolist() == [[-1.0]]


def test_the_market_step_names_only_games_of_the_first_season(
    s3: WriteOnceS3, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Any] = []
    real = run_experiments.tree_experiments
    monkeypatch.setattr(
        run_experiments, "tree_experiments", lambda found: seen.append(found) or real(found)
    )
    assert run_experiments.main(TRIAL, env=ENV, s3=s3) == 0
    [found] = seen
    assert found.fit_games == {prop.key[0] for prop in found.props["2023-24"]}


def test_minutes_times_rate_is_judged_on_its_own_predictions() -> None:
    found = run_experiments.Found()
    for seed, name in ((1, "2023-24"), (2, "2024-25")):
        found.props[name] = [
            replace(prop, key=(prop.key[0] + 100_000 * seed, *prop.key[1:]))
            for prop in made_up_season(seed=seed, tired_cost=1.0)
        ]
        for prop in found.props[name]:
            found.minutes_rate[prop.key] = prop.line - 6 * prop.features["is_b2b"]
    before = run_experiments._fit_minutes_rate(found)
    for prop in found.props["2024-25"]:
        found.minutes_rate[prop.key] += 3
    assert (run_experiments._fit_minutes_rate(found) != before).all()


def test_level_one_is_enough_to_be_combined(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        run_experiments, "passes", lambda score: {1} if score.name in ("E4", "E5") else set()
    )
    (combined,) = printed(scored.__wrapped__(0.0), "score", experiment="E8")
    assert combined["combines"] == "E4,E5"


def test_a_market_named_twice_is_refused(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    argv = ["--data-id", "first", "--markets", ",".join((*MARKETS, "pts")), "--score"]
    assert run_experiments.main(argv, env=ENV, s3=s3) == 1
    captured = capsys.readouterr()
    assert "twice" in captured.err and captured.out == ""


def test_a_run_names_its_data_and_reads_the_markets_in_a_fixed_order(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    orders: list[tuple[str, ...]] = []

    def gather(store: Any, data_id: str, markets: Any, *rest: Any, **options: Any) -> Any:
        orders.append(tuple(markets))
        return iter(())

    monkeypatch.setattr(run_experiments, "_gather", gather)
    monkeypatch.setattr(run_experiments, "score_lines", lambda found: iter(()))
    capsys.readouterr()
    argv = ["--data-id", "first", "--markets", ",".join(reversed(MARKETS)), "--score"]
    assert run_experiments.main(argv, env=ENV, s3=s3) == 0
    assert orders == [MARKETS]
    assert printed(capsys.readouterr().out, "run") == [{"mode": "score", "data_id": "first"}]


def test_a_bad_data_id_is_never_printed(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    argv = ["--data-id", "first\nwinner experiment=E1", "--score"]
    assert run_experiments.main(argv, env=ENV, s3=s3) == 1
    assert capsys.readouterr().out == ""


def test_a_combination_with_the_other_markets_still_covers_all_ten() -> None:
    every = {item.name: item for item in run_experiments.tree_experiments(run_experiments.Found())}
    assert len(every["E6"].markets) == 7
    assert run_experiments.combination([every["E4"], every["E6"]]).markets == MARKETS


@pytest.mark.parametrize(
    ("combined", "region"), [(("E2", "E4"), "clean_injury_clock"), (("E4", "E5"), "all")]
)
def test_a_combination_is_ranked_on_a_clean_clock_only_when_it_holds_e2(
    combined: tuple[str, ...], region: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only E8 is in the ranked level. Its parts stay at level 1.
    levels = {**dict.fromkeys(combined, {1}), "E8": {1, 2}}
    monkeypatch.setattr(run_experiments, "passes", lambda score: levels.get(score.name, set()))
    (winner,) = printed(scored.__wrapped__(0.0), "winner")
    assert (winner["experiment"], winner["region"]) == ("E8", region)


def test_nothing_is_scored_before_the_experiments_are_registered(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run_experiments, "REGISTERED", False)
    capsys.readouterr()
    assert run_experiments.main(["--data-id", "first", "--score"], env=ENV, s3=s3) == 1
    captured = capsys.readouterr()
    assert "registered" in captured.err and captured.out == ""


def test_before_that_a_trial_reads_only_the_first_season(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run_experiments, "REGISTERED", False)
    seen: list[Any] = []
    monkeypatch.setattr(
        run_experiments, "diagnosis_lines", lambda found: seen.append(found) or iter(["bias x=1"])
    )
    trained: list[Any] = []
    real_train = run_experiments.train_before

    def train(season: str, rows: Any, **options: Any) -> Any:
        trained.append(rows)
        return real_train(season, rows, **options)

    monkeypatch.setattr(run_experiments, "train_before", train)
    store = S3ArtifactStore(s3, "models")
    prepared = load_prepared(store, "s3://models/prepared/first/pts/manifest.json")
    real = {prop_key(row): row.actual for row in prepared.rows}
    capsys.readouterr()
    assert run_experiments.main(TRIAL, env=ENV, s3=s3) == 0
    out = capsys.readouterr().out
    assert "bias x=1" in out and "2024-25" not in out
    [found] = seen
    assert list(found.props) == ["2023-24"]
    keys = {prop.key for prop in found.props["2023-24"]}
    assert {name: set(values) >= keys for name, values in found.no_counters.items()} == {
        "current": True,
        "minutes_rate": True,
    }
    assert len(trained) == 6
    blank = [all(row.features["team_games_played"] == 0 for row in rows) for rows in trained]
    assert blank == [False, False, False, True, True, True]
    assert all(prop.actual == real[prop.key] for prop in found.props["2023-24"])


def test_the_diagnosis_compares_the_recipes_of_round_one() -> None:
    found = run_experiments.Found()
    del found.props["2024-25"]
    found.props["2023-24"] = list(made_up_season(seed=1, tired_cost=1.0))
    for prop in found.props["2023-24"]:
        found.minutes_rate[prop.key] = prop.line - 6 * prop.features["is_b2b"]
    found.no_counters = {
        "current": {prop.key: prop.prediction for prop in found.props["2023-24"]},
        "minutes_rate": found.minutes_rate,
    }
    rows = printed("\n".join(run_experiments.diagnosis_lines(found)), "diagnosis")
    names = {row["recipe"] for row in rows}
    assert names == {
        "posted_price",
        "current",
        "minutes_rate",
        "average",
        "trees",
        "trees_later",
        "trees_no_counters",
        "current_no_counters",
        "minutes_rate_no_counters",
    }
    gain = {
        row["recipe"]: float(row["gain"])
        for row in rows
        if (row["split"], row["group"]) == ("forward", "all")
    }
    assert gain["minutes_rate"] > gain["average"] > gain["current"]
    assert gain["minutes_rate_no_counters"] == gain["minutes_rate"]
    assert gain["current_no_counters"] == gain["current"]
    assert gain["trees_later"] != gain["trees"]
