"""Trying and scoring the registered experiments: the numbers and what stays hidden."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import replace
from typing import Any

import pytest
from backtest.edge import KnownOver, fit_price_only, gain_over, prop_key
from backtest.prepared import load_prepared, save_prepared
from db.constants import MARKETS, SNAPSHOT_POINTS
from dispatcher import prepare_data, run_experiments
from models.artifacts import S3ArtifactStore
from priced_slate import GAMES, printed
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


E10, E16 = "history", "history_blend"
# In how many of four games each model knows the tired players.
KNOWS = {E10: 2, E16: 4}


def tired_seasons(
    *, tired_cost: float = 1.0, knows: dict[str, int] = KNOWS
) -> tuple[dict[str, list[Any]], dict[str, dict[Any, float]]]:
    """Two seasons of ten markets in which the books miss tired players.

    The prediction in the props is noise. The other player models know the tired players
    of some games, and have the same noise in the rest.
    """
    found: dict[str, list[Any]] = {}
    others: dict[str, dict[Any, float]] = {model: {} for model in knows}
    for seed, name in enumerate(("2023-24", "2024-25"), start=1):
        found[name] = []
        for prop in made_up_season(seed=seed, props=8_000, markets=("pts",), tired_cost=tired_cost):
            game, player, _, point = prop.key
            market = MARKETS[game % 10]
            key = (game + 100_000 * seed, player, market, point)
            found[name].append(
                replace(
                    prop,
                    key=key,
                    market=market,
                    season=name,
                    clean_injury_clock=game // 40 % 2 == 0,
                )
            )
            tired = prop.line - 6 * prop.features["is_b2b"]
            for model, games in knows.items():
                others[model][key] = tired if game // 10 % 4 < games else prop.prediction
    return found, others


def scored(found: Any, others: Any) -> str:
    return "\n".join(run_experiments.score_lines(found, others))


def the(out: str, kind: str, **chosen: str) -> dict[str, str]:
    [row] = printed(out, kind, **chosen)
    return row


def test_a_model_that_passes_both_levels_stands() -> None:
    out = scored(*tired_seasons())
    score = the(out, "score")
    assert score["experiment"] == "E16"
    for name in ("weight", "clean_lead", "lead", "lead_over_e10"):
        assert float(score[name]) > 0
    assert (the(out, "levels")["level1"], the(out, "levels")["level2"]) == ("pass", "pass")
    assert the(out, "decision") == {"experiment": "E16", "result": "stands"}
    assert [row["market"] for row in printed(out, "market", experiment="E16")] == list(MARKETS)
    references = {row["model"]: float(row["lead"]) for row in printed(out, "reference")}
    assert list(references) == ["old", E10]
    assert references["old"] == 0.0 < references[E10] < float(score["lead"])


def test_every_number_is_about_the_named_models_and_props() -> None:
    found, others = tired_seasons()
    out = scored(found, others)
    first, second = found.values()
    recipes = run_experiments.recipes_for([*first, *second], others, (E10, E16))
    over = {n: KnownOver(second, fit(first).probability_over(second)) for n, fit in recipes.items()}
    over["price"] = KnownOver(second, fit_price_only(first).probability_over(second))
    clean = [prop for prop in second if prop.clean_injury_clock]
    reb = [prop for prop in second if prop.market == "reb"]
    score, market = the(out, "score"), the(out, "market", market="reb")
    for row, name, base, props in (
        (score, "gain", "price", second),
        (score, "clean_gain", "price", clean),
        (score, "lead", "old", second),
        (score, "clean_lead", "old", clean),
        (score, "lead_over_e10", E10, second),
        (market, "gain", "price", reb),
        (market, "lead", "old", reb),
        (market, "lead_over_e10", E10, reb),
    ):
        expected = gain_over(over[E16], over[base], props)
        assert row[name] == f"{expected.value:+.6f}", name
        assert row[f"{name}_error"] == f"{expected.error:.6f}", name
        assert row[f"{name}_n"] == str(expected.n), name


@pytest.mark.parametrize("games", [3, 4])
def test_an_experiment_that_is_not_ahead_of_e10_falls(games: int) -> None:
    # Both know the tired players, and E10 knows those of as many games or more.
    out = scored(*tired_seasons(knows={E10: 4, E16: games}))
    assert float(the(out, "score")["lead_over_e10"]) <= 0.0
    assert the(out, "levels")["level2"] == "pass"
    assert the(out, "decision") == {"experiment": "E16", "result": "falls"}


def test_the_lead_over_e10_counts_every_prop() -> None:
    # E16 knows more than E10 with a clean clock, and much less without one.
    found, others = tired_seasons(knows={E10: 4, E16: 4})
    props = [prop for season in found.values() for prop in season]
    for prop in props:
        game = prop.key[0] // 10 % 4
        if prop.clean_injury_clock and game < 1:
            others[E10][prop.key] = prop.prediction
        if not prop.clean_injury_clock and game < 3:
            others[E16][prop.key] = prop.prediction
    recipes = run_experiments.recipes_for(props, others, (E10, E16))
    first, second = found.values()
    clean = [prop for prop in second if prop.clean_injury_clock]
    e10, e16 = (KnownOver(second, recipes[n](first).probability_over(second)) for n in (E10, E16))
    assert gain_over(e16, e10, clean).value > 0 > gain_over(e16, e10, second).value
    out = scored(found, others)
    assert the(out, "levels")["level2"] == "pass"
    assert the(out, "decision")["result"] == "falls"


def test_nothing_stands_when_the_books_are_right() -> None:
    out = scored(*tired_seasons(tired_cost=0.0))
    assert the(out, "decision") == {"experiment": "E16", "result": "falls"}
    assert the(out, "levels")["level1"] == "fail"


def test_a_weight_below_zero_never_stands() -> None:
    found, others = tired_seasons()
    lines = {prop.key: prop.line for props in found.values() for prop in props}
    others[E16] = {key: 2 * lines[key] - value for key, value in others[E16].items()}
    out = scored(found, others)
    assert float(the(out, "score")["weight"]) < 0
    assert the(out, "levels")["level2"] == "pass"
    assert the(out, "decision") == {"experiment": "E16", "result": "falls"}


def test_level_three_is_not_needed_to_stand(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_experiments, "passes", lambda score: {1, 2})
    assert the(scored(*tired_seasons()), "decision")["result"] == "stands"


def test_level_two_is_needed_to_stand(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_experiments, "passes", lambda score: {1, 3})
    assert the(scored(*tired_seasons()), "decision")["result"] == "falls"


def test_no_result_of_the_second_season_reaches_the_fit(monkeypatch: pytest.MonkeyPatch) -> None:
    found, others = tired_seasons()
    for name in ("fit_price_only", "fit_price_model"):
        real_fit = getattr(run_experiments, name)

        def fit(props: Any, *rest: Any, real_fit: Any = real_fit, **named: Any) -> Any:
            assert {prop.season for prop in props} == {"2023-24"}
            return real_fit(props, *rest, **named)

        monkeypatch.setattr(run_experiments, name, fit)
    flipped = {
        **found,
        "2024-25": [replace(p, actual=2 * p.line - p.actual) for p in found["2024-25"]],
    }
    before, after = (the(scored(props, others), "score") for props in (found, flipped))
    assert before["weight"] == after["weight"]
    assert before["gain"] != after["gain"]


def test_the_trial_draws_the_tired_players_away() -> None:
    out = "\n".join(run_experiments.trial_lines(*tired_seasons()))
    assert all(line.startswith("drawn ") for line in out.splitlines())
    assert "result=falls" in out and "result=stands" not in out and "level1=pass" not in out


def test_an_experiment_that_passes_on_drawn_results_fails_the_trial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run_experiments, "with_drawn_results", lambda props, *, seed: props)
    lines = run_experiments.trial_lines(*tired_seasons())
    with pytest.raises(ValueError, match="passes on drawn results"):
        list(lines)


def test_level_one_alone_fails_the_trial(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_experiments, "passes", lambda score: {1})
    with pytest.raises(ValueError, match="passes on drawn results"):
        list(run_experiments.trial_lines(*tired_seasons()))


def test_the_trial_hands_only_drawn_results_to_the_score(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Any] = []
    monkeypatch.setattr(
        run_experiments,
        "score_lines",
        lambda found, others: seen.append(found) or iter(["score x=1"]),
    )
    monkeypatch.setattr(
        run_experiments,
        "with_drawn_results",
        lambda props, *, seed: [replace(prop, actual=-float(seed)) for prop in props],
    )
    capsys.readouterr()
    assert run_experiments.main(TRIAL, env=ENV, s3=s3) == 0
    out = capsys.readouterr().out
    assert "drawn score x=1" in out
    for season in ("2023-24", "2024-25"):
        (props,) = printed(out, "props", market="pts", season=season)
        assert (props["n"], props["unpriced"]) == (str(N), "0")
        assert [prop.actual for prop in seen[0][season]] == [-1.0] * N
    assert {row["step"] for row in printed(out, "cost")} == {"read", "props", "players"}


def test_a_score_uses_the_real_results(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run_experiments, "MARKETS", ("pts",))
    seen: list[Any] = []
    monkeypatch.setattr(
        run_experiments,
        "score_lines",
        lambda found, others: seen.append((found, others)) or iter(["score x=1"]),
    )
    store = S3ArtifactStore(s3, "models")
    prepared = load_prepared(store, "s3://models/prepared/first/pts/manifest.json")
    real = {prop_key(row): row.actual for row in prepared.rows}
    capsys.readouterr()
    argv = ["--data-id", "first", "--markets", "pts", "--score"]
    assert run_experiments.main(argv, env=ENV, s3=s3) == 0
    out = capsys.readouterr().out
    assert "score x=1" in out and "drawn" not in out
    [(found, others)] = seen
    assert list(others) == [E10, E16]
    assert list(found) == ["2023-24", "2024-25"]
    keys = {prop.key for props in found.values() for prop in props}
    assert all(set(predictions) == keys for predictions in others.values())
    for props in found.values():
        assert len(props) == N
        assert all(prop.actual == real[prop.key] for prop in props)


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


def test_a_score_needs_all_ten_markets(s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]) -> None:
    capsys.readouterr()
    argv = ["--data-id", "first", "--markets", "pts", "--score"]
    assert run_experiments.main(argv, env=ENV, s3=s3) == 1
    captured = capsys.readouterr()
    assert "all ten markets" in captured.err
    assert captured.out == ""


def test_a_score_that_breaks_halfway_shows_nothing(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(found: Any, others: Any) -> Any:
        yield "score experiment=E16 gain=1"
        raise ValueError("it broke")

    monkeypatch.setattr(run_experiments, "MARKETS", ("pts",))
    monkeypatch.setattr(run_experiments, "score_lines", broken)
    capsys.readouterr()
    argv = ["--data-id", "first", "--markets", "pts", "--score"]
    assert run_experiments.main(argv, env=ENV, s3=s3) == 1
    captured = capsys.readouterr()
    assert "gain" not in captured.out and "it broke" in captured.err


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
    monkeypatch.setattr(run_experiments, "score_lines", lambda found, others: iter(()))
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
        run_experiments,
        "diagnosis_lines",
        lambda found, others: seen.append((found, others)) or iter(["bias x=1"]),
    )
    store = S3ArtifactStore(s3, "models")
    prepared = load_prepared(store, "s3://models/prepared/first/pts/manifest.json")
    real = {prop_key(row): row.actual for row in prepared.rows}
    capsys.readouterr()
    assert run_experiments.main(TRIAL, env=ENV, s3=s3) == 0
    out = capsys.readouterr().out
    assert "bias x=1" in out and "2024-25" not in out
    [(found, others)] = seen
    assert set(others) == set(run_experiments.DIAGNOSED)
    keys = {prop.key for prop in found["2023-24"]}
    assert all(set(predictions) == keys for predictions in others.values())
    assert list(found) == ["2023-24"]
    assert all(prop.actual == real[prop.key] for prop in found["2023-24"])


def test_the_matrix_code_is_fixed_before_numpy_is_loaded() -> None:
    code = """
import os, sys
class Watch:
    def find_spec(self, name, path=None, target=None):
        if name == "numpy":
            print(os.environ.get("OPENBLAS_CORETYPE"))
sys.meta_path.insert(0, Watch())
import dispatcher.run_experiments
"""
    env = {name: value for name, value in os.environ.items() if name != "OPENBLAS_CORETYPE"}
    done = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
    )
    assert done.stdout.split() == ["Haswell"]


def diagnosed(props: Any, others: Any) -> tuple[dict[str, Any], str]:
    out = "\n".join(run_experiments.diagnosis_lines({"2023-24": list(props)}, others))
    rows = {
        r["recipe"]: r
        for r in printed(out, "diagnosis")
        if (r["split"], r["group"]) == ("blocks", "all")
    }
    return rows, out


def test_the_diagnosis_leads_over_every_named_model() -> None:
    # The old prediction is noise. Each new model knows the tired players of more games.
    props = made_up_season(seed=1, tired_cost=1.0, markets=("pts",))
    old = {prop.key: prop.prediction for prop in props}
    knows = {prop.key: prop.line - 6 * prop.features["is_b2b"] for prop in props}
    others = {
        name: {key: knows[key] if key[0] % 4 <= place else old[key] for key in knows}
        for place, name in enumerate(run_experiments.DIAGNOSED)
    }
    rows, out = diagnosed(props, others)
    assert list(rows) == ["old", *run_experiments.DIAGNOSED]
    leads = {
        "old": "lead_over_old",
        "history": "lead",
    }
    for base, lead in leads.items():
        assert float(rows[base][lead]) == 0.0
        after = list(rows)[list(rows).index(base) + 1 :]
        assert all(float(rows[name][lead]) > 0 for name in after)
    weights = {row["recipe"]: float(row["weight"]) for row in printed(out, "weight")}
    assert list(weights) == list(rows)
    assert weights["history_blend"] > 0.5
