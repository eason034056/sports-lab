"""The job that stores prepared data, and a measurement that needs only that data."""

from __future__ import annotations

from typing import Any

import psycopg
import pytest
from backtest.prepared import load_prepared
from db.constants import SNAPSHOT_POINTS
from dispatcher import measure_edge, prepare_data
from models.artifacts import S3ArtifactStore
from priced_slate import GAMES, printed
from write_once_s3 import WriteOnceS3

BUCKET = "models"
ENV = {"MODELS_BUCKET": BUCKET, "CODE_SHA": "abc123"}
PTS = ["--data-id", "first", "--markets", "pts"]


@pytest.fixture
def s3() -> WriteOnceS3:
    return WriteOnceS3()


def test_a_measurement_needs_only_the_stored_data(
    slate: Any,
    s3: WriteOnceS3,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("backtest.edge.MIN_PROPS", GAMES * len(SNAPSHOT_POINTS))
    # A model that is right every time has no finite weight, so the last game is an upset.
    slate.execute(
        """
        UPDATE player_game_stats SET pts = 39 - pts
        WHERE game_id = (SELECT max(game_id) FROM games WHERE season = '2024-25')
        """
    )
    assert measure_edge.main(["--markets", "pts"], conn=slate) == 0
    from_database = capsys.readouterr().out.splitlines()
    assert any(line.startswith("correction ") for line in from_database)

    assert prepare_data.main(PTS, env=ENV, conn=slate, s3=s3) == 0
    capsys.readouterr()
    assert measure_edge.main(PTS, env=ENV, s3=s3) == 0
    out = capsys.readouterr().out
    (source,) = printed(out, "data", market="pts")
    assert source["code_sha"] == "abc123"
    assert "read_on" in source
    assert [line for line in out.splitlines() if not line.startswith("data ")] == from_database


def test_the_exam_season_stays_out_of_the_stored_data(
    slate: Any, s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    assert prepare_data.main(PTS, env=ENV, conn=slate, s3=s3) == 0
    (stored,) = printed(capsys.readouterr().out, "prepared", market="pts")
    prepared = load_prepared(S3ArtifactStore(s3, BUCKET), stored["uri"])
    assert {row.season for row in prepared.rows} == {"2022-23", "2023-24", "2024-25"}
    assert stored["rows"] == str(len(prepared.rows))
    games = {row.game_id for row in prepared.rows}
    assert {key[0] for key in prepared.lines} <= games
    assert {key[0] for key in prepared.quotes} <= games


def test_the_job_cannot_write_to_the_database(slate: Any, s3: WriteOnceS3) -> None:
    assert prepare_data.main(PTS, env=ENV, conn=slate, s3=s3) == 0
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        slate.execute("DELETE FROM odds_median")


def test_stored_data_is_never_replaced(
    slate: Any, s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    assert prepare_data.main(PTS, env=ENV, conn=slate, s3=s3) == 0
    before = dict(s3.objects)
    assert prepare_data.main(PTS, env=ENV | {"CODE_SHA": "def456"}, conn=slate, s3=s3) == 1
    assert "first" in capsys.readouterr().err
    assert s3.objects == before


def test_a_used_id_is_refused_before_any_read(
    slate: Any, s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    assert prepare_data.main(PTS, env=ENV, conn=slate, s3=s3) == 0
    capsys.readouterr()
    assert prepare_data.main(PTS, env=ENV, conn=object(), s3=s3) == 1
    assert "first/pts" in capsys.readouterr().err


def test_an_id_left_half_stored_is_refused_before_any_read(
    slate: Any, s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    assert prepare_data.main(PTS, env=ENV, conn=slate, s3=s3) == 0
    del s3.objects[(BUCKET, "prepared/first/pts/manifest.json")]
    assert prepare_data.main(PTS, env=ENV, conn=object(), s3=s3) == 1
    assert "first/pts" in capsys.readouterr().err


@pytest.mark.parametrize("data_id", ["", "run#1", "run?1", "a/b", ".."])
def test_an_id_that_cannot_be_read_back_is_refused(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str], data_id: str
) -> None:
    argv = ["--data-id", data_id, "--markets", "pts"]
    assert prepare_data.main(argv, env=ENV, conn=object(), s3=s3) == 1
    assert "data-id" in capsys.readouterr().err


def test_a_market_copied_to_another_name_is_refused(
    slate: Any, s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    assert prepare_data.main(PTS, env=ENV, conn=slate, s3=s3) == 0
    for (bucket, key), payload in list(s3.objects.items()):
        s3.objects[(bucket, key.replace("/pts/", "/reb/"))] = payload
    capsys.readouterr()
    assert measure_edge.main(["--data-id", "first", "--markets", "reb"], env=ENV, s3=s3) == 1
    assert "first/reb" in capsys.readouterr().err


def test_a_run_without_a_bucket_is_refused_before_any_read(
    slate: Any, s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    assert prepare_data.main(PTS, env={}, conn=slate, s3=s3) == 1
    assert "MODELS_BUCKET" in capsys.readouterr().err


def test_an_empty_database_stores_nothing(
    conn: Any, s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    assert prepare_data.main(PTS, env=ENV, conn=conn, s3=s3) == 1
    assert "no labeled rows" in capsys.readouterr().err
    assert s3.objects == {}


def test_measuring_data_that_was_never_stored_names_what_is_missing(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    assert measure_edge.main(PTS, env=ENV, s3=s3) == 1
    assert "first/pts" in capsys.readouterr().err


def test_measuring_stored_data_without_a_bucket_is_refused(
    s3: WriteOnceS3, capsys: pytest.CaptureFixture[str]
) -> None:
    assert measure_edge.main(PTS, env={}, s3=s3) == 1
    assert "MODELS_BUCKET" in capsys.readouterr().err
