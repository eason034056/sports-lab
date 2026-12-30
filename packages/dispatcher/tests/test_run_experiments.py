"""The trial of the locked experiments: what it reports and what it must not reveal."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import numpy as np
import pytest
from backtest.correction import fit_correction, with_price
from backtest.prepared import load_prepared, save_prepared
from db.constants import SNAPSHOT_POINTS
from dispatcher import prepare_data, run_experiments
from dispatcher.run_experiments import Experiment
from models.artifacts import S3ArtifactStore
from priced_slate import GAMES, printed
from write_once_s3 import S3Error, WriteOnceS3

ENV = {"MODELS_BUCKET": "models", "CODE_SHA": "abc123"}
TRIAL = ["--data-id", "first", "--markets", "pts", "--trial"]
N = GAMES * len(SNAPSHOT_POINTS)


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
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def late_only(props: Any, spreads: Any) -> np.ndarray:
        return np.array([[np.nan if p.snapshot_point == "12h" else 1.0] for p in props])

    late = Experiment("E9", ("late", "line", "price", "hours"), with_price(late_only))
    monkeypatch.setattr(run_experiments, "EXPERIMENTS", (*run_experiments.EXPERIMENTS, late))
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
        (other,) = printed(out, "inputs", experiment="E9", season=season)
        assert (other["columns"], other["with_empty"]) == ("4", str(GAMES))
        assert printed(out, "empty", season=season) == [
            {"experiment": "E9", "season": season, "input": "late", "n": str(GAMES)}
        ]
    assert {row["step"] for row in printed(out, "cost")} == {"read", "props", "E1", "E9"}
    assert all({"seconds", "peak_so_far_gb"} <= set(row) for row in printed(out, "cost"))


def test_a_trial_prints_no_result(s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]) -> None:
    capsys.readouterr()
    assert run_experiments.main(TRIAL, env=ENV, s3=s3) == 0
    out = capsys.readouterr().out
    kinds = {line.split()[0] for line in out.splitlines()}
    assert kinds <= {"data", "props", "inputs", "empty", "cost"}
    for word in ("gain", "bets", "return", "trees", "weight", "error", "lead"):
        assert word not in out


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
        lambda props, *, inputs: seen.extend(props) or fit_correction(props, inputs=inputs),
    )
    assert run_experiments.main(TRIAL, env=ENV, s3=s3) == 0
    prepared = load_prepared(
        S3ArtifactStore(s3, "models"), "s3://models/prepared/first/pts/manifest.json"
    )
    real = {row.game_id: row.actual for row in prepared.rows}
    changed = [prop.actual != real[prop.key[0]] for prop in seen]
    assert len(changed) == N
    assert 0.2 < sum(changed) / N < 0.8


def test_a_run_that_would_print_results_is_refused(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert run_experiments.main(TRIAL[:-1], env=ENV, s3=s3) == 1
    captured = capsys.readouterr()
    assert "--trial" in captured.err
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
