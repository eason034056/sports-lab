"""SPO-208: manual Fargate training, candidate registration, and promotion."""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from typing import Any
from urllib.parse import quote_plus, urlsplit, urlunsplit

import pytest
from backtest.lines import load_lines_from_db
from db.constants import MARKETS, SNAPSHOT_POINTS
from db.migrate import upgrade
from models.artifacts import S3ArtifactStore
from models.contract import VariantSpec
from models.model import fit_model, save_model
from models.registry import (
    add_metrics,
    get_model_version,
    list_model_versions,
    promote_model_version,
    register_model,
)
from models.retrain import rollback_live_model
from odds_history.median_builder import persist_medians, rebuild_medians

MODELS_BUCKET = "models-bucket"
EXPERIMENT_ID = "manual-train"
SMALL = {
    "n_estimators": 4,
    "max_depth": 2,
    "learning_rate": 0.5,
    "min_child_samples": 1,
    "random_state": 0,
}
VARIANT = VariantSpec("pooled", "mean", "direct", False)


class FakeS3:
    """In-memory S3 client matching ``S3ArtifactStore`` put/get."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}
        self.puts: list[dict[str, Any]] = []
        self.gets: list[dict[str, Any]] = []

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, **kwargs: Any) -> None:
        payload = Body if isinstance(Body, bytes) else bytes(Body)
        self.objects[(Bucket, Key)] = payload
        self.puts.append({"Bucket": Bucket, "Key": Key, "Body": payload, **kwargs})

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, BytesIO]:
        self.gets.append({"Bucket": Bucket, "Key": Key})
        if (Bucket, Key) not in self.objects:
            raise KeyError(f"missing s3://{Bucket}/{Key}")
        return {"Body": BytesIO(self.objects[(Bucket, Key)])}


def _database_url() -> str:
    explicit = os.environ.get("DATABASE_URL")
    if explicit:
        return explicit
    user = os.environ["PGUSER"]
    password = os.environ["PGPASSWORD"]
    host = os.environ.get("PGHOST", "127.0.0.1")
    port = os.environ.get("PGPORT", "5432")
    name = os.environ.get("PGDATABASE", "sports_lab")
    scheme = "postgresql://"
    auth = quote_plus(user) + ":" + quote_plus(password) + "@"
    return scheme + auth + host + ":" + port + "/" + quote_plus(name)


def _url_for_database(url: str, dbname: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{dbname}", "", ""))


@pytest.fixture
def conn() -> Iterator[object]:
    """Apply migrations to a throwaway database and roll the test back."""
    import psycopg
    from psycopg.rows import dict_row

    admin = _url_for_database(_database_url(), "postgres")
    name = f"spo208_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(f'CREATE DATABASE "{name}"')
    url = _url_for_database(admin, name)
    upgrade(url)
    with psycopg.connect(url, row_factory=dict_row) as connection:
        connection.execute("SELECT 1")
        yield connection
        connection.rollback()
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _env(**overrides: str) -> dict[str, str]:
    env = {
        "DATABASE_URL": "postgresql://sports@localhost/sports_lab",
        "MODELS_BUCKET": MODELS_BUCKET,
        "SERVES_LIVE_MODELS": "true",
    }
    env.update(overrides)
    return env


def _zero_features(mean_10: float) -> dict[str, float]:
    from features.contract import FEATURE_NAMES

    features = dict.fromkeys(FEATURE_NAMES, 0.0)
    features["player_target_mean_10"] = mean_10
    return features


def _signal_rows(n: int = 8, *, market: str = "pts") -> list[object]:
    from models.contract import LabeledRow

    rows: list[object] = []
    for index in range(n):
        actual = float(index + 1)
        day = date(2023, 11, 1) + timedelta(days=index)
        tip = datetime(day.year, day.month, day.day, 23, 0, tzinfo=UTC)
        rows.append(
            LabeledRow(
                game_id=index + 1,
                player_id=101,
                market=market,
                snapshot_point="12h",
                season="2023-24",
                tip_utc=tip,
                as_of=tip - timedelta(hours=12),
                game_date_et=day,
                line=10.5,
                actual=actual,
                minutes=30.0,
                features=_zero_features(actual),
                component_features={},
                components={market: actual},
            )
        )
    return rows


def _save_bundle(store: S3ArtifactStore, version: str, market: str = "pts") -> str:
    model = fit_model(
        _signal_rows(market=market),
        market=market,
        family="lightgbm",
        variant=VARIANT,
        hyperparams=SMALL,
        trained_through=date(2024, 4, 15),
        code_sha="spo208",
        version=version,
    )
    return save_model(model, store, f"{version}/bundle")


def _prediction_rows(*, passing: bool) -> tuple[dict[str, object], ...]:
    """Holdout-shaped rows. ``passing`` builds 500 decided hits on pts/12h."""
    rows: list[dict[str, object]] = []
    count = 500 if passing else 4
    start = date(2025, 11, 1)
    for market in MARKETS:
        for point in SNAPSHOT_POINTS:
            n = count if passing and market == "pts" and point == "12h" else 4
            for index in range(n):
                day = start + timedelta(days=index)
                tip = datetime(day.year, day.month, day.day, 23, 0, tzinfo=UTC)
                actual = 20.0
                prediction = 20.0 if passing and market == "pts" and point == "12h" else 11.0
                naive = 5.0
                rows.append(
                    {
                        "game_id": 10_000 + index,
                        "player_id": 101,
                        "market": market,
                        "snapshot_point": point,
                        "season": "2025-26",
                        "tip_utc": tip.isoformat(),
                        "as_of": (tip - timedelta(hours=12)).isoformat(),
                        "game_date_et": day.isoformat(),
                        "actual": actual,
                        "prediction": prediction,
                        "naive": naive,
                        "model_version": f"{EXPERIMENT_ID}:{market}:holdout",
                    }
                )
    return tuple(rows)


def _line_map(predictions: tuple[dict[str, object], ...]) -> dict[tuple[int, int, str, str], float]:
    return {
        (
            int(row["game_id"]),
            int(row["player_id"]),
            str(row["market"]),
            str(row["snapshot_point"]),
        ): 10.5
        for row in predictions
    }


def _install_train_stubs(
    monkeypatch: pytest.MonkeyPatch,
    *,
    passing: bool,
    register: bool = True,
) -> tuple[dict[str, object], ...]:
    predictions = _prediction_rows(passing=passing)
    lines = _line_map(predictions)

    def generate(
        conn: object,
        *,
        candidates: object,
        experiment_id: str,
        code_sha: str,
        store: object,
        markets: object = None,
    ) -> tuple[dict[str, object], ...]:
        chosen = tuple(MARKETS if markets is None else markets)
        for market in chosen:
            version = f"{experiment_id}:{market}:holdout"
            uri = _save_bundle(store, version, market=market)  # type: ignore[arg-type]
            if register and get_model_version(conn, version) is None:
                register_model(
                    conn,
                    version=version,
                    market=market,
                    family="lightgbm",
                    trained_through=date(2025, 4, 13),
                    code_sha=code_sha,
                    feature_hash="a" * 64,
                    metrics={"mae": 1.0, "n": 4},
                    s3_uri=uri,
                    status="candidate",
                )
        return predictions

    def load_lines(conn: object) -> list[dict[str, object]]:
        return [
            {
                "game_id": key[0],
                "player_id": key[1],
                "market": key[2],
                "snapshot_point": key[3],
                "line": line,
            }
            for key, line in lines.items()
        ]

    monkeypatch.setattr("dispatcher.train_job.generate_historical_predictions", generate)
    monkeypatch.setattr("dispatcher.train_job.load_lines_from_db", load_lines)
    return predictions


def _run(
    conn: object,
    s3: FakeS3,
    argv: list[str] | None = None,
    env: dict[str, str] | None = None,
) -> int:
    from dispatcher.train_job import main

    return main(argv or [], env=env or _env(), conn=conn, s3=s3)


def test_default_run_registers_candidates_and_logs_gates(
    conn: object, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Candidate-only training uploads artifacts, stays off live, and exits 0."""
    _install_train_stubs(monkeypatch, passing=False)
    s3 = FakeS3()
    code = _run(conn, s3, ["--experiment-id", EXPERIMENT_ID, "--code-sha", "abc123"])
    captured = capsys.readouterr()
    assert code == 0
    rows = list_model_versions(conn)
    assert rows
    assert {row["status"] for row in rows} == {"candidate"}
    assert all(row["status"] != "live" for row in rows)
    assert any(key[0] == MODELS_BUCKET for key in s3.objects)
    assert "passed" in captured.out
    assert "/40" in captured.out or "40" in captured.out
    for market in MARKETS:
        version = f"{EXPERIMENT_ID}:{market}:holdout"
        stored = get_model_version(conn, version)
        assert stored is not None
        assert stored["status"] == "candidate"
        assert stored["s3_uri"].startswith(f"s3://{MODELS_BUCKET}/")


def _seed_pts_quotes(conn: object, *, point: str, line: float, over: int, under: int) -> None:
    """Price ``pts`` at one snapshot for the four games ``_prediction_rows`` scores."""
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (1, 'BOS', 'Boston Celtics'), (2, 'NYK', 'New York Knicks')
        ON CONFLICT DO NOTHING
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES (101, 'Casey', 'North', 'Casey North', 1)
        ON CONFLICT DO NOTHING
        """
    )
    game_ids = [10_000 + index for index in range(4)]
    for index, game_id in enumerate(game_ids):
        tip = datetime(2025, 11, 1, 23, 0, tzinfo=UTC) + timedelta(days=index)
        clock = tip - timedelta(hours=int(point.removesuffix("h")))
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO games (
                game_id, season, season_type, tip_utc, status,
                home_team_id, away_team_id, available_at
            ) VALUES (%s, '2025-26', 'regular', %s, 'Final', 1, 2, %s)
            ON CONFLICT DO NOTHING
            """,
            (game_id, tip, tip),
        )
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO odds_raw (
                game_id, player_id, market, vendor, line, observed_at,
                over_odds, under_odds, snapshot_point, market_type, available_at
            ) VALUES (%s, 101, 'pts', 'DraftKings', %s, %s, %s, %s, %s, 'over_under', %s)
            """,
            (game_id, line, clock, over, under, point, clock),
        )
    persist_medians(conn, rebuild_medians(conn, game_ids=game_ids))


def _returns_line(out: str, market: str, point: str) -> dict[str, str]:
    prefix = f"returns market={market} snapshot={point} "
    [line] = [item for item in out.splitlines() if item.startswith(prefix)]
    return dict(field.split("=") for field in line.removeprefix(prefix).split())


def test_training_reports_return_and_clv_at_posted_prices(
    conn: object, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every game ends at 20 and the model says 11: over 10.5 wins, under 11.5 loses."""
    _install_train_stubs(monkeypatch, passing=False)
    monkeypatch.setattr("dispatcher.train_job.load_lines_from_db", load_lines_from_db)
    _seed_pts_quotes(conn, point="12h", line=10.5, over=-200, under=170)
    _seed_pts_quotes(conn, point="1h", line=11.5, over=-200, under=170)

    code = _run(conn, FakeS3(), ["--experiment-id", EXPERIMENT_ID, "--code-sha", "abc123"])

    out = capsys.readouterr().out
    assert code == 0
    assert _returns_line(out, "pts", "12h") == {
        "bets": "4",
        "unpriced": "0",
        "roi": "+0.5000",
        "roi_ci_low": "none",
        "favorite_roi": "+0.5000",
        "clv": "+1.0000",
        "clv_positive": "1.0000",
    }
    last = _returns_line(out, "pts", "1h")
    assert (last["roi"], last["favorite_roi"]) == ("-1.0000", "+0.5000")
    assert (last["clv"], last["clv_positive"]) == ("none", "none")
    assert _returns_line(out, "reb", "12h")["roi"] == "none"


def test_training_stores_the_return_a_promotion_is_judged_by(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both snapshots win their four priced bets, at 0.5 and at 1.0 a unit."""
    _install_train_stubs(monkeypatch, passing=True)
    _seed_pts_quotes(conn, point="12h", line=10.5, over=-200, under=170)
    _seed_pts_quotes(conn, point="1h", line=10.5, over=100, under=-120)

    assert _run(conn, FakeS3(), ["--experiment-id", EXPERIMENT_ID, "--code-sha", "abc123"]) == 0

    metrics = {row["market"]: row["metrics"] for row in list_model_versions(conn)}
    assert metrics["pts"] == {
        "mae": 1.0,
        "n": 4,
        "holdout_return": {"season": "2025-26", "bets": 8, "roi": 0.75, "gates_passed": 1},
    }
    assert metrics["reb"] == {"mae": 1.0, "n": 4}


def test_scoring_an_experiment_again_fills_in_a_live_model(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The models that went live before returns were stored need one."""
    _install_train_stubs(monkeypatch, passing=False)
    s3 = FakeS3()
    version = f"{EXPERIMENT_ID}:pts:holdout"
    _seed_registered_bundle(conn, s3, version)
    promote_model_version(conn, version, approved=True)
    _seed_pts_quotes(conn, point="12h", line=10.5, over=-200, under=170)

    assert _run(conn, s3, ["--experiment-id", EXPERIMENT_ID, "--code-sha", "abc123"]) == 0

    row = get_model_version(conn, version)
    assert row is not None
    assert (row["status"], row["metrics"]["mae"]) == ("live", 1.0)
    assert row["metrics"]["holdout_return"]["roi"] == 0.5


def test_a_failed_price_read_exits_nonzero_and_keeps_the_trained_candidates(
    conn: object, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _install_train_stubs(monkeypatch, passing=False)

    def broken(conn: object, **_kwargs: object) -> object:
        return conn.execute("SELECT * FROM missing_table")  # type: ignore[attr-defined]

    monkeypatch.setattr("dispatcher.train_job.load_quotes_from_db", broken)
    code = _run(conn, FakeS3(), ["--experiment-id", EXPERIMENT_ID, "--code-sha", "abc123"])

    assert code == 1
    assert "missing_table" in capsys.readouterr().err
    assert {row["market"] for row in list_model_versions(conn)} == set(MARKETS)


@pytest.mark.parametrize("flag", ["--promote", "--publish"])
def test_training_cannot_change_what_the_site_serves(
    conn: object, monkeypatch: pytest.MonkeyPatch, flag: str
) -> None:
    _install_train_stubs(monkeypatch, passing=True)
    s3 = FakeS3()

    with pytest.raises(SystemExit) as raised:
        _run(conn, s3, [flag, "--experiment-id", EXPERIMENT_ID, "--code-sha", "abc123"])

    assert raised.value.code == 2
    assert s3.puts == []
    assert list_model_versions(conn) == []


def test_a_passing_gate_still_leaves_the_model_a_candidate(
    conn: object, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _install_train_stubs(monkeypatch, passing=True)

    assert _run(conn, FakeS3(), ["--experiment-id", EXPERIMENT_ID, "--code-sha", "abc123"]) == 0

    assert "gates passed=1/40" in capsys.readouterr().out
    assert {row["status"] for row in list_model_versions(conn)} == {"candidate"}


def test_a_model_records_the_commit_its_image_was_built_from(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_train_stubs(monkeypatch, passing=False)

    assert _run(conn, FakeS3(), ["--experiment-id", "new"], env=_env(CODE_SHA="f00d")) == 0

    assert {row["code_sha"] for row in list_model_versions(conn)} == {"f00d"}


def _seed_registered_bundle(
    conn: object, s3: FakeS3, version: str, *, market: str = "pts", corrupt: bool = False
) -> str:
    store = S3ArtifactStore(s3, MODELS_BUCKET)
    uri = _save_bundle(store, version, market=market)
    if corrupt:
        key = uri.split(f"s3://{MODELS_BUCKET}/", 1)[1].replace("manifest.json", "model.lgb.txt")
        s3.objects[(MODELS_BUCKET, key)] = b"not-a-model"
    register_model(
        conn,
        version=version,
        market=market,
        family="lightgbm",
        trained_through=date(2025, 4, 13),
        code_sha="spo208",
        feature_hash=_feature_hash(),
        metrics={"mae": 1.0, "n": 4},
        s3_uri=uri,
        status="candidate",
    )
    return uri


def _feature_hash() -> str:
    model = fit_model(
        _signal_rows(),
        market="pts",
        family="lightgbm",
        variant=VARIANT,
        hyperparams=SMALL,
        trained_through=date(2024, 4, 15),
        code_sha="spo208",
        version="hash-probe",
    )
    return model.feature_hash


def test_promote_version_promotes_without_retraining(
    conn: object, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """--promote-version verifies the S3 bundle, then marks that version live."""
    called = {"generate": 0}

    def boom(*args: object, **kwargs: object) -> tuple[()]:
        called["generate"] += 1
        raise AssertionError("promote-version must not retrain")

    monkeypatch.setattr("dispatcher.train_job.generate_historical_predictions", boom)
    s3 = FakeS3()
    version = "pts-manual-ready"
    _seed_registered_bundle(conn, s3, version)
    code = _run(conn, s3, ["--promote-version", version])
    captured = capsys.readouterr()
    assert code == 0
    assert called["generate"] == 0
    stored = get_model_version(conn, version)
    assert stored is not None
    assert stored["status"] == "live"
    assert stored["market"] == "pts"
    assert version in captured.out


def _return(**overrides: object) -> dict[str, object]:
    return {"season": "2025-26", "bets": 800, "roi": -0.0437, "gates_passed": 1} | overrides


def _seed_scored(
    conn: object, s3: FakeS3, version: str, scored: dict[str, object] | None, *, live: bool = False
) -> None:
    _seed_registered_bundle(conn, s3, version)
    if scored is not None:
        add_metrics(conn, version, {"holdout_return": scored})
    if live:
        promote_model_version(conn, version, approved=True)


def _live_versions(conn: object) -> list[str]:
    return [row["version"] for row in list_model_versions(conn, status="live")]


def test_a_model_that_earns_no_less_replaces_the_live_one(
    conn: object, capsys: pytest.CaptureFixture[str]
) -> None:
    s3 = FakeS3()
    _seed_scored(conn, s3, "pts-old", _return(), live=True)
    _seed_scored(conn, s3, "pts-new", _return(gates_passed=0))

    code = _run(conn, s3, ["--promote-version", "pts-new"])

    out = capsys.readouterr().out.splitlines()
    assert code == 0
    assert _live_versions(conn) == ["pts-new"]
    assert out[:2] == [
        "candidate version=pts-new season=2025-26 bets=800 roi=-0.0437 gates_passed=0",
        "live version=pts-old season=2025-26 bets=800 roi=-0.0437 gates_passed=1",
    ]


def test_a_model_that_earns_less_is_refused_after_both_returns_are_shown(
    conn: object, capsys: pytest.CaptureFixture[str]
) -> None:
    s3 = FakeS3()
    _seed_scored(conn, s3, "pts-old", _return(), live=True)
    _seed_scored(conn, s3, "pts-new", _return(roi=-0.0438, gates_passed=4))

    code = _run(conn, s3, ["--promote-version", "pts-new"])

    captured = capsys.readouterr()
    assert code == 1
    assert _live_versions(conn) == ["pts-old"]
    assert "candidate version=pts-new season=2025-26 bets=800 roi=-0.0438" in captured.out
    assert "live version=pts-old season=2025-26 bets=800 roi=-0.0437" in captured.out
    assert "promotion refused: pts-new: its return -0.0438 is below" in captured.err
    assert "--reason" in captured.err
    assert "promotion" not in get_model_version(conn, "pts-new")["metrics"]


@pytest.mark.parametrize(("old", "new"), [(None, _return()), (_return(), None)])
def test_a_model_is_refused_when_either_return_is_unknown(
    conn: object,
    capsys: pytest.CaptureFixture[str],
    old: dict[str, object] | None,
    new: dict[str, object] | None,
) -> None:
    s3 = FakeS3()
    _seed_scored(conn, s3, "pts-old", old, live=True)
    _seed_scored(conn, s3, "pts-new", new)

    code = _run(conn, s3, ["--promote-version", "pts-new"])

    captured = capsys.readouterr()
    assert code == 1
    assert _live_versions(conn) == ["pts-old"]
    assert "return=none" in captured.out
    assert "has no return" in captured.err


def test_the_live_model_of_another_market_is_not_the_one_to_beat(conn: object) -> None:
    s3 = FakeS3()
    _seed_registered_bundle(conn, s3, "reb-old", market="reb")
    add_metrics(conn, "reb-old", {"holdout_return": _return(roi=0.5)})
    promote_model_version(conn, "reb-old", approved=True)
    _seed_scored(conn, s3, "pts-new", _return())

    assert _run(conn, s3, ["--promote-version", "pts-new"]) == 0

    assert _live_versions(conn) == ["pts-new", "reb-old"]


def test_a_reason_promotes_a_lower_return_and_is_kept_with_both_returns(conn: object) -> None:
    s3 = FakeS3()
    _seed_scored(conn, s3, "pts-old", _return(), live=True)
    _seed_scored(conn, s3, "pts-new", _return(roi=-0.05))
    before = datetime.now(UTC)

    code = _run(
        conn, s3, ["--promote-version", "pts-new", "--reason", " feature version 3 needs it "]
    )

    assert code == 0
    assert _live_versions(conn) == ["pts-new"]
    metrics = get_model_version(conn, "pts-new")["metrics"]
    assert before <= datetime.fromisoformat(metrics["promotion"].pop("at")) <= datetime.now(UTC)
    assert metrics == {
        "mae": 1.0,
        "n": 4,
        "holdout_return": _return(roi=-0.05),
        "previous_live_version": "pts-old",
        "promotion": {
            "reason": "feature version 3 needs it",
            "holdout_return": _return(roi=-0.05),
            "live_version": "pts-old",
            "live_holdout_return": _return(),
        },
    }


def test_a_promotion_can_be_rolled_back(conn: object) -> None:
    s3 = FakeS3()
    _seed_scored(conn, s3, "pts-old", _return(), live=True)
    _seed_scored(conn, s3, "pts-new", _return(roi=0.0))
    assert _run(conn, s3, ["--promote-version", "pts-new"]) == 0

    rollback_live_model(conn, "pts", approved=True)

    assert _live_versions(conn) == ["pts-old"]


def test_promoting_the_live_model_again_keeps_its_record(
    conn: object, capsys: pytest.CaptureFixture[str]
) -> None:
    s3 = FakeS3()
    _seed_scored(conn, s3, "pts-old", _return(), live=True)
    _seed_scored(conn, s3, "pts-new", _return(roi=-0.05))
    assert _run(conn, s3, ["--promote-version", "pts-new", "--reason", "because"]) == 0
    first = get_model_version(conn, "pts-new")
    capsys.readouterr()

    assert _run(conn, s3, ["--promote-version", "pts-new"]) == 0

    assert "pts-new is already live" in capsys.readouterr().out
    assert get_model_version(conn, "pts-new") == first


def test_a_reason_does_not_promote_a_model_that_cannot_load(conn: object) -> None:
    s3 = FakeS3()
    _seed_registered_bundle(conn, s3, "pts-broken", corrupt=True)

    assert _run(conn, s3, ["--promote-version", "pts-broken", "--reason", "because"]) == 1

    assert _live_versions(conn) == []


@pytest.mark.parametrize(
    "argv", [["--reason", "because"], ["--promote-version", "pts-new", "--reason", "  "]]
)
def test_a_reason_needs_words_and_a_version(conn: object, argv: list[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        _run(conn, FakeS3(), argv)

    assert raised.value.code == 2


def test_only_the_code_that_serves_a_model_can_promote_it(
    conn: object, capsys: pytest.CaptureFixture[str]
) -> None:
    """The training image comes from ``dev``, which can build other features than the site."""
    s3 = FakeS3()
    _seed_registered_bundle(conn, s3, "pts-manual-ready")
    env = _env()
    del env["SERVES_LIVE_MODELS"]

    code = _run(conn, s3, ["--promote-version", "pts-manual-ready"], env=env)

    assert code == 1
    assert "sports-lab-snapshot" in capsys.readouterr().err
    assert list_model_versions(conn, status="live") == []


def test_promote_version_unknown_version_exits_nonzero(
    conn: object, capsys: pytest.CaptureFixture[str]
) -> None:
    """A version missing from model_versions is refused."""
    s3 = FakeS3()
    code = _run(conn, s3, ["--promote-version", "does-not-exist"])
    captured = capsys.readouterr()
    assert code != 0
    assert list_model_versions(conn, status="live") == []
    combined = captured.out + captured.err
    assert "does-not-exist" in combined or "unknown" in combined.lower()


def test_promote_version_missing_artifact_refuses(
    conn: object, capsys: pytest.CaptureFixture[str]
) -> None:
    """A registered version whose S3 bundle is gone stays candidate."""
    s3 = FakeS3()
    version = "pts-missing-bundle"
    register_model(
        conn,
        version=version,
        market="pts",
        family="lightgbm",
        trained_through=date(2025, 4, 13),
        code_sha="spo208",
        feature_hash="b" * 64,
        metrics={"mae": 1.0, "n": 4},
        s3_uri=f"s3://{MODELS_BUCKET}/{version}/bundle/manifest.json",
        status="candidate",
    )
    code = _run(conn, s3, ["--promote-version", version])
    stored = get_model_version(conn, version)
    assert code != 0
    assert stored is not None
    assert stored["status"] == "candidate"


def test_promote_version_corrupt_artifact_refuses(
    conn: object, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checksum mismatch refuses promotion and leaves the candidate."""
    s3 = FakeS3()
    version = "pts-corrupt-bundle"
    _seed_registered_bundle(conn, s3, version, corrupt=True)
    code = _run(conn, s3, ["--promote-version", version])
    stored = get_model_version(conn, version)
    assert code != 0
    assert stored is not None
    assert stored["status"] == "candidate"


def test_promote_version_refuses_a_model_from_another_feature_version(
    conn: object, capsys: pytest.CaptureFixture[str]
) -> None:
    """The live model stays live, and the message names the version, not a damaged file."""
    s3 = FakeS3()
    _seed_registered_bundle(conn, s3, "pts-current")
    assert _run(conn, s3, ["--promote-version", "pts-current"]) == 0
    _seed_registered_bundle(conn, s3, "pts-older")
    key = (MODELS_BUCKET, "pts-older/bundle/manifest.json")
    s3.objects[key] = json.dumps({**json.loads(s3.objects[key]), "feature_version": 1}).encode()
    capsys.readouterr()

    code = _run(conn, s3, ["--promote-version", "pts-older"])

    assert code == 1
    assert [row["version"] for row in list_model_versions(conn, status="live")] == ["pts-current"]
    message = capsys.readouterr().err
    assert "pts-older was trained on feature version 1" in message
    assert "corrupt" not in message


def test_missing_models_bucket_exits_nonzero(
    conn: object, capsys: pytest.CaptureFixture[str]
) -> None:
    """MODELS_BUCKET is required before any training or promotion."""
    s3 = FakeS3()
    env = _env()
    env.pop("MODELS_BUCKET")
    code = _run(conn, s3, [], env=env)
    captured = capsys.readouterr()
    assert code != 0
    combined = captured.out + captured.err
    assert "MODELS_BUCKET" in combined


def test_empty_historical_predictions_exit_before_s3_load(
    conn: object, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Empty labeled history exits 1 and never loads a candidate bundle from S3."""
    import dispatcher.train_job as train_job

    loads = {"n": 0}
    real_load = train_job.load_model

    def generate(*_args: object, **_kwargs: object) -> tuple[()]:
        return ()

    def counting_load(*args: object, **kwargs: object) -> object:
        loads["n"] += 1
        return real_load(*args, **kwargs)

    monkeypatch.setattr("dispatcher.train_job.generate_historical_predictions", generate)
    monkeypatch.setattr("dispatcher.train_job.load_model", counting_load)
    s3 = FakeS3()
    code = _run(conn, s3, ["--experiment-id", EXPERIMENT_ID, "--code-sha", "abc123"])
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert code == 1
    assert (
        "no labeled rows: check games.available_at vs tip-12h and odds_median coverage" in combined
    )
    assert loads["n"] == 0
    assert s3.gets == []
