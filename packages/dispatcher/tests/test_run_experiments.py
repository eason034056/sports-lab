"""Trying and scoring the registered experiment: the numbers and what stays hidden."""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import date, timedelta
from typing import Any

import pytest
from backtest.edge import prop_key
from backtest.prepared import load_prepared, save_prepared
from backtest.signals import past_misses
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


def slow_lines(name: str, *, seed: int, follow: float, player_change: float = 0.8) -> list[Any]:
    """A season of ten markets whose lines miss half of a lasting change in each player.

    ``follow`` is the log-odds of the over for a player who changed by one. The
    prediction is noise. Every player has two games a week for 16 weeks.
    """
    rng = random.Random(f"{name}:{seed}")
    [template] = made_up_season(seed=1, props=1)[:1]
    props = []
    for player in range(150):
        market = MARKETS[player % 10]
        change = rng.gauss(0.0, player_change)
        for number in range(32):
            fair = rng.uniform(0.4, 0.6)
            logit = 4 * (fair - 0.5) + follow * change
            over = rng.random() < 1 / (1 + 2.718281828**-logit)
            line, miss = 10.5, abs(rng.gauss(0.0, 3.0)) + 0.5
            day = date(int(name[:4]), 11, 1) + timedelta(days=number * 7 // 2)
            game = int(name[:4]) * 100_000 + player * 100 + number
            guess = line + rng.gauss(0.0, 1.0)
            for point in ("12h", "1h"):
                props.append(
                    replace(
                        template,
                        key=(game, player, market, point),
                        market=market,
                        snapshot_point=point,
                        season=name,
                        game_date_et=day,
                        line=line,
                        actual=line + miss if over else line - miss,
                        prediction=guess,
                        fair_over=fair,
                        clean_injury_clock=point == "1h",
                    )
                )
    return props


def two_seasons(*, follow: float) -> dict[str, list[Any]]:
    return {
        name: slow_lines(name, seed=seed, follow=follow)
        for seed, name in enumerate(("2023-24", "2024-25"))
    }


def test_slow_lines_are_found_and_kept() -> None:
    out = "\n".join(run_experiments.score_lines(two_seasons(follow=1.0)))
    (score,) = printed(out, "score", experiment="E9")
    assert float(score["weight"]) > 0
    assert float(score["lead"]) > 2.5 * float(score["lead_error"])
    (levels,) = printed(out, "levels")
    assert (levels["level1"], levels["level2"]) == ("pass", "pass")
    assert printed(out, "decision") == [{"experiment": "E9", "result": "keep"}]
    assert [row["market"] for row in printed(out, "market")] == list(MARKETS)
    many, few = (float(row["lead"]) for row in printed(out, "known_games"))
    assert many > few
    (reference,) = printed(out, "reference")
    assert float(reference["lead"]) == 0.0


def test_lines_that_follow_well_are_dropped() -> None:
    out = "\n".join(run_experiments.score_lines(two_seasons(follow=0.0)))
    assert printed(out, "decision") == [{"experiment": "E9", "result": "drop"}]
    assert printed(out, "levels")[0]["level1"] == "fail"


def test_a_weight_below_zero_is_never_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    # A player ends on the other side of the line than before, so the lines follow too fast.
    found = two_seasons(follow=1.0)
    monkeypatch.setattr(
        run_experiments,
        "past_misses",
        lambda props: {key: -miss for key, miss in past_misses(props).items()},
    )
    out = "\n".join(run_experiments.score_lines(found))
    assert float(printed(out, "score")[0]["weight"]) < 0
    assert printed(out, "levels")[0]["level2"] == "pass"
    assert printed(out, "decision")[0]["result"] == "drop"


def test_level_one_alone_is_not_enough_to_keep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_experiments, "passes", lambda score: {1, 3})
    out = "\n".join(run_experiments.score_lines(two_seasons(follow=1.0)))
    assert printed(out, "decision")[0]["result"] == "drop"


def test_no_result_of_the_second_season_reaches_the_fit(monkeypatch: pytest.MonkeyPatch) -> None:
    found = two_seasons(follow=1.0)
    for name in ("fit_price_only", "fit_price_model", "fit_terms"):
        real_fit = getattr(run_experiments, name)

        def fit(props: Any, *rest: Any, real_fit: Any = real_fit) -> Any:
            assert {prop.season for prop in props} == {"2023-24"}
            return real_fit(props, *rest)

        monkeypatch.setattr(run_experiments, name, fit)
    flipped = {
        name: [replace(p, actual=2 * p.line - p.actual) for p in props]
        if name == "2024-25"
        else props
        for name, props in found.items()
    }
    real, other = (
        printed("\n".join(run_experiments.score_lines(props)), "score")[0]
        for props in (found, flipped)
    )
    assert real["weight"] == other["weight"]
    assert real["gain"] != other["gain"]


def test_known_games_are_split_at_ten() -> None:
    found = two_seasons(follow=0.0)
    out = "\n".join(run_experiments.score_lines(found))
    counts = {row["group"]: int(row["lead_n"]) for row in printed(out, "known_games")}
    # Games are 3 or 4 days apart, so the first 10 of 32 have fewer than 10 before them.
    assert counts == {"at_least_10": 150 * 22 * 2, "under_10": 150 * 10 * 2}


def test_the_trial_draws_the_slow_lines_away() -> None:
    out = "\n".join(run_experiments.trial_lines(two_seasons(follow=1.0)))
    assert all(line.startswith("drawn ") for line in out.splitlines())
    assert "result=drop" in out and "level1=fail" in out


def test_an_experiment_that_passes_on_drawn_results_fails_the_trial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run_experiments, "with_drawn_results", lambda props, *, seed: props)
    lines = run_experiments.trial_lines(two_seasons(follow=1.0))
    with pytest.raises(ValueError, match="passes on drawn results"):
        list(lines)


def test_the_trial_hands_only_drawn_results_to_the_score(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Any] = []
    monkeypatch.setattr(
        run_experiments, "score_lines", lambda found: seen.append(found) or iter(["score x=1"])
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
    assert {row["step"] for row in printed(out, "cost")} == {"read", "props"}


def test_a_score_uses_the_real_results(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run_experiments, "MARKETS", ("pts",))
    seen: list[Any] = []
    monkeypatch.setattr(
        run_experiments, "score_lines", lambda found: seen.append(found) or iter(["score x=1"])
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
    def broken(found: Any) -> Any:
        yield "score experiment=E9 gain=1"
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
    assert set(others) == {"more_trees", "history", "history_by_minute"}
    keys = {prop.key for prop in found["2023-24"]}
    assert all(set(predictions) == keys for predictions in others.values())
    assert list(found) == ["2023-24"]
    assert all(prop.actual == real[prop.key] for prop in found["2023-24"])


def test_the_diagnosis_compares_stronger_player_models() -> None:
    # The prediction in the props is noise. The other two know the tired players.
    props = made_up_season(seed=1, tired_cost=1.0)
    knows = {prop.key: prop.line - 6 * prop.features["is_b2b"] for prop in props}
    noise = {prop.key: prop.prediction for prop in props}
    others = {"more_trees": noise, "history": knows, "history_by_minute": knows}
    out = "\n".join(run_experiments.diagnosis_lines({"2023-24": list(props)}, others))
    rows = {
        r["recipe"]: r
        for r in printed(out, "diagnosis")
        if (r["split"], r["group"]) == ("blocks", "all")
    }
    assert list(rows) == ["current", "more_trees", "history", "history_by_minute", "both"]
    assert float(rows["current"]["lead"]) == float(rows["more_trees"]["lead"]) == 0.0
    for name in ("history", "history_by_minute", "both"):
        assert float(rows[name]["lead"]) > 3 * float(rows[name]["lead_error"])
    weights = {row["recipe"]: float(row["weight"]) for row in printed(out, "weight")}
    assert list(weights) == list(rows)
    assert weights["history"] > 0.5
