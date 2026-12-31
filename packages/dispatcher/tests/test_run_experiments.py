"""Trying and scoring the registered experiments: the numbers and what stays hidden."""

from __future__ import annotations

import random
from dataclasses import replace
from typing import Any

import pytest
from backtest.edge import prop_key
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


def tired_seasons(
    *, tired_cost: float = 1.0, noise: float = 0.0
) -> tuple[dict[str, list[Any]], dict[str, dict[Any, float]]]:
    """Two seasons of ten markets in which the books miss tired players.

    The prediction in the props is noise. The other player models know the tired
    players. ``noise`` makes the one by minute worse.
    """
    rng = random.Random(0)
    found: dict[str, list[Any]] = {}
    history: dict[Any, float] = {}
    by_minute: dict[Any, float] = {}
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
                    clean_injury_clock=point in ("3h", "1h"),
                )
            )
            history[key] = prop.line - 6 * prop.features["is_b2b"]
            by_minute[key] = history[key] + noise * rng.gauss(0.0, 1.0)
    return found, {"more_trees": history, "history": history, "history_by_minute": by_minute}


def test_better_predictions_are_found_and_kept() -> None:
    out = "\n".join(run_experiments.score_lines(*tired_seasons(noise=20.0)))
    for name in ("E10", "E11"):
        (score,) = printed(out, "score", experiment=name)
        assert float(score["weight"]) > 0
        (levels,) = printed(out, "levels", experiment=name)
        assert (levels["level1"], levels["level2"]) == ("pass", "pass")
        assert printed(out, "decision", experiment=name)[0]["result"] == "keep"
        assert [row["market"] for row in printed(out, "market", experiment=name)] == list(MARKETS)
    # The average holds a noisy half, so it is worse.
    e10, e11 = (float(row["gain"]) for row in printed(out, "score"))
    assert e10 > e11
    (winner,) = printed(out, "winner")
    assert (winner["experiment"], winner["second"], winner["tie"]) == ("E10", "E11", "no")
    (reference,) = printed(out, "reference")
    assert float(reference["lead"]) == 0.0


@pytest.mark.parametrize(
    ("help_of_the_result", "winner", "tie"), [(0.005, "E10", "yes"), (0.02, "E11", "no")]
)
def test_the_simpler_one_wins_a_tie(help_of_the_result: float, winner: str, tie: str) -> None:
    found, others = tired_seasons(noise=1.0)
    for props in found.values():
        for prop in props:
            others["history_by_minute"][prop.key] += help_of_the_result * (prop.actual - prop.line)
    out = "\n".join(run_experiments.score_lines(found, others))
    e10, e11 = (float(row["gain"]) for row in printed(out, "score"))
    assert e11 > e10  # The more complex one looks better in both cases.
    (row,) = printed(out, "winner")
    assert (row["experiment"], row["tie"]) == (winner, tie)


def test_nothing_is_kept_when_the_books_are_right() -> None:
    out = "\n".join(run_experiments.score_lines(*tired_seasons(tired_cost=0.0)))
    assert {row["result"] for row in printed(out, "decision")} == {"drop"}
    assert {row["level1"] for row in printed(out, "levels")} == {"fail"}
    assert printed(out, "winner") == [{"experiment": "none"}]


def test_a_weight_below_zero_is_never_kept() -> None:
    found, others = tired_seasons()
    lines = {prop.key: prop.line for props in found.values() for prop in props}
    turned = {
        name: {key: 2 * lines[key] - value for key, value in values.items()}
        for name, values in others.items()
    }
    out = "\n".join(run_experiments.score_lines(found, turned))
    assert all(float(row["weight"]) < 0 for row in printed(out, "score"))
    assert {row["level2"] for row in printed(out, "levels")} == {"pass"}
    assert {row["result"] for row in printed(out, "decision")} == {"drop"}
    assert printed(out, "winner") == [{"experiment": "none"}]


def test_level_one_alone_is_not_enough_to_keep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_experiments, "passes", lambda score: {1, 3})
    out = "\n".join(run_experiments.score_lines(*tired_seasons()))
    assert {row["result"] for row in printed(out, "decision")} == {"drop"}


def test_no_result_of_the_second_season_reaches_the_fit() -> None:
    found, others = tired_seasons()
    flipped = {
        **found,
        "2024-25": [replace(p, actual=2 * p.line - p.actual) for p in found["2024-25"]],
    }
    real, other = (
        "\n".join(run_experiments.score_lines(props, others)) for props in (found, flipped)
    )
    for name in ("E10", "E11"):
        (before,), (after,) = (printed(out, "score", experiment=name) for out in (real, other))
        assert before["weight"] == after["weight"]
        assert before["gain"] != after["gain"]


def test_the_misses_of_both_predictions_are_compared() -> None:
    found, others = tired_seasons()
    for prop in found["2024-25"]:
        others["history"][prop.key] = prop.actual - 1.0
        others["history_by_minute"][prop.key] = prop.actual - 3.0
    out = "\n".join(run_experiments.score_lines(found, others))
    assert {row["squared_miss"] for row in printed(out, "market", experiment="E10")} == {"1.0000"}
    assert {row["squared_miss"] for row in printed(out, "market", experiment="E11")} == {"4.0000"}
    props = [prop for prop in found["2024-25"] if prop.market == "pts"]
    current = sum((prop.actual - prop.prediction) ** 2 for prop in props) / len(props)
    (row,) = printed(out, "market", experiment="E10", market="pts")
    assert float(row["current_squared_miss"]) == pytest.approx(current, abs=1e-4)


def test_the_trial_draws_the_tired_players_away() -> None:
    out = "\n".join(run_experiments.trial_lines(*tired_seasons()))
    assert all(line.startswith("drawn ") for line in out.splitlines())
    assert "result=drop" in out and "result=keep" not in out and "level1=pass" not in out
    # A drawn result keeps its distance to the line, so a squared miss would show a real one.
    assert "squared_miss" not in out


def test_an_experiment_that_passes_on_drawn_results_fails_the_trial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run_experiments, "with_drawn_results", lambda props, *, seed: props)
    lines = run_experiments.trial_lines(*tired_seasons())
    with pytest.raises(ValueError, match="passes on drawn results"):
        list(lines)


def test_the_trial_hands_only_drawn_results_to_the_score(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Any] = []
    monkeypatch.setattr(
        run_experiments,
        "score_lines",
        lambda found, others, **_: seen.append(found) or iter(["score x=1"]),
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
        lambda found, others: seen.append(found) or iter(["score x=1"]),
    )
    store = S3ArtifactStore(s3, "models")
    prepared = load_prepared(store, "s3://models/prepared/first/pts/manifest.json")
    real = {prop_key(row): row.actual for row in prepared.rows}
    capsys.readouterr()
    argv = ["--data-id", "first", "--markets", "pts", "--score"]
    assert run_experiments.main(argv, env=ENV, s3=s3) == 0
    out = capsys.readouterr().out
    assert "score x=1" in out and "drawn" not in out
    assert list(seen[0]) == ["2023-24", "2024-25"]
    for props in seen[0].values():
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
        yield "score experiment=E10 gain=1"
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
    assert set(others) == {"history", "history_no_reports", "expected_miss"}
    keys = {prop.key for prop in found["2023-24"]}
    assert all(set(predictions) == keys for predictions in others.values())
    assert list(found) == ["2023-24"]
    assert all(prop.actual == real[prop.key] for prop in found["2023-24"])


def diagnosed(props: Any, others: Any) -> tuple[dict[str, Any], str]:
    out = "\n".join(run_experiments.diagnosis_lines({"2023-24": list(props)}, others))
    rows = {
        r["recipe"]: r
        for r in printed(out, "diagnosis")
        if (r["split"], r["group"]) == ("blocks", "all")
    }
    return rows, out


def test_the_diagnosis_leads_over_e10_and_over_the_old_model() -> None:
    # The old prediction is noise. E10 knows the tired players, with and without the reports.
    props = made_up_season(seed=1, tired_cost=1.0, markets=("pts",))
    knows = {prop.key: prop.line - 6 * prop.features["is_b2b"] for prop in props}
    same = dict.fromkeys(knows, 5.0)
    rows, out = diagnosed(
        props, {"history": knows, "history_no_reports": knows, "expected_miss": same}
    )
    assert list(rows) == ["old", "history", "no_reports", "own_spread", "points"]
    assert float(rows["history"]["lead"]) == float(rows["no_reports"]["lead"]) == 0.0
    assert float(rows["old"]["lead_over_old"]) == 0.0
    for name in ("history", "no_reports"):
        assert float(rows[name]["lead_over_old"]) > 3 * float(rows[name]["lead_over_old_error"])
    # In one market, the same expected miss for everyone changes nothing.
    assert abs(float(rows["own_spread"]["lead"])) < 2e-5
    weights = {(row["recipe"], row["term"]): float(row["weight"]) for row in printed(out, "weight")}
    assert list(weights) == [
        ("old", "gap"),
        ("history", "gap"),
        ("no_reports", "gap"),
        ("own_spread", "own_gap"),
        ("points", "gap"),
        ("points", "points_gap"),
    ]
    assert weights["history", "gap"] > 0.5


def test_a_gap_counts_less_for_a_player_with_large_misses() -> None:
    # Half of the games are wild. Their gaps are 3 times as large and mean the same.
    props = made_up_season(seed=2, tired_cost=1.0, markets=("pts",))
    wild = {prop.key: prop.key[0] % 2 == 1 for prop in props}
    knows = {
        prop.key: prop.line - (6 if wild[prop.key] else 2) * prop.features["is_b2b"]
        for prop in props
    }
    misses = {key: 9.0 if is_wild else 3.0 for key, is_wild in wild.items()}
    noise = {prop.key: prop.prediction for prop in props}
    rows, _ = diagnosed(
        props, {"history": knows, "history_no_reports": noise, "expected_miss": misses}
    )
    assert float(rows["own_spread"]["lead"]) > 2.5 * float(rows["own_spread"]["lead_error"])
    # Without the reports this model knows nothing, as the old one.
    assert float(rows["no_reports"]["lead_over_old"]) == 0.0
    assert float(rows["no_reports"]["lead"]) < 0


def test_a_gap_can_count_less_in_markets_with_points() -> None:
    # The books miss the tired players only in the market without points.
    slow = made_up_season(seed=3, tired_cost=1.5, markets=("stl",))
    sharp = made_up_season(seed=4, tired_cost=0.0, markets=("pts",))
    props = [*slow, *(replace(p, key=(p.key[0] + 500_000, *p.key[1:])) for p in sharp)]
    knows = {prop.key: prop.line - 6 * prop.features["is_b2b"] for prop in props}
    same = dict.fromkeys(knows, 5.0)
    rows, out = diagnosed(
        props, {"history": knows, "history_no_reports": knows, "expected_miss": same}
    )
    assert float(rows["points"]["lead"]) > 2.5 * float(rows["points"]["lead_error"])
    (row,) = printed(out, "weight", term="points_gap")
    assert float(row["weight"]) < 0
