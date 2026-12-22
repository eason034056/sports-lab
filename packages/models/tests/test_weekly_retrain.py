"""Weekly retrain, out-of-sample comparison, approval, and rollback."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from db.constants import MARKETS, SNAPSHOT_POINTS
from features.contract import MARKET_COMPONENTS, assert_line_free
from models import (
    count_holdout_runs,
    fit_model,
    get_model_version,
    list_model_versions,
    load_registered_model,
    promote_model_version,
    record_experiment_run,
    register_model,
    save_model,
)
from models.artifacts import LocalArtifactStore
from rows import labeled_row, zero_features

SMALL = {
    "n_estimators": 8,
    "max_depth": 2,
    "learning_rate": 0.3,
    "min_child_samples": 1,
    "num_leaves": 4,
    "random_state": 0,
}
HISTORY_START = date(2026, 10, 1)
WEEK1 = date(2026, 12, 1)
APPROVAL = date(2026, 12, 5)
WEEK2 = date(2026, 12, 8)
LIVE_THROUGH = date(2026, 11, 20)
REPORT_KEYS = {
    "market",
    "live_version",
    "candidate_version",
    "window_start",
    "window_end",
    "candidate_holdout_mae",
    "live_holdout_mae",
    "candidate_wins",
}
IN_SAMPLE_MARKERS = (
    "in_sample",
    "insample",
    "train_mae",
    "training_mae",
    "fit_mae",
    "in-sample",
)


def _variant_for(market: str):
    from models.contract import VariantSpec

    if market == "stl":
        return VariantSpec("per_snapshot", "median", "direct", False)
    if market in {"pr", "pa", "ra", "pra"}:
        return VariantSpec("pooled", "median", "sum_components", False)
    return VariantSpec("pooled", "median", "direct", False)


def _rows_between(
    start: date,
    end: date,
    *,
    market: str = "pts",
    invert: bool = False,
    game_id_base: int = 1,
) -> list:
    rows = []
    game_id = game_id_base
    day = start
    components = MARKET_COMPONENTS[market]
    while day <= end:
        signal = float((game_id % 17) + 8)
        actual = 40.0 - signal if invert else signal
        parts = {name: actual / len(components) for name in components}
        if len(components) == 1:
            parts = {components[0]: actual}
        features = zero_features(signal)
        component_features = {name: zero_features(parts[name]) for name in components}
        for snapshot in SNAPSHOT_POINTS:
            rows.append(
                labeled_row(
                    game_id=game_id,
                    market=market,
                    snapshot_point=snapshot,
                    season="2026-27",
                    game_date_et=day,
                    actual=actual,
                    line=signal + 0.5,
                    features=features,
                    component_features=component_features if len(components) > 1 else {},
                    components=parts,
                )
            )
        game_id += 1
        day += timedelta(days=1)
    return rows


def _seed_live(conn, store, rows, *, market: str, version: str, trained_through: date) -> None:
    train = [row for row in rows if row.game_date_et <= trained_through]
    model = fit_model(
        train,
        market=market,
        family="lightgbm",
        variant=_variant_for(market),
        hyperparams=SMALL,
        trained_through=trained_through,
        code_sha="live-seed",
        version=version,
    )
    uri = save_model(model, store, f"{version}/bundle")
    register_model(
        conn,
        version=version,
        market=market,
        family=model.family,
        trained_through=model.trained_through,
        code_sha=model.code_sha,
        feature_hash=model.feature_hash,
        metrics={"holdout_mae": 1.0},
        s3_uri=uri,
        status="candidate",
    )
    promote_model_version(conn, version, approved=True)


def _live_version(conn, market: str) -> str | None:
    rows = list_model_versions(conn, market=market, status="live")
    if not rows:
        return None
    assert len(rows) == 1
    return rows[0]["version"]


def _report_payload(report) -> dict:
    if hasattr(report, "as_dict"):
        payload = report.as_dict()
    elif isinstance(report, dict):
        payload = dict(report)
    else:
        payload = {
            "market": report.market,
            "live_version": report.live_version,
            "candidate_version": report.candidate_version,
            "window_start": str(report.window_start),
            "window_end": str(report.window_end),
            "candidate_holdout_mae": report.candidate_holdout_mae,
            "live_holdout_mae": report.live_holdout_mae,
            "candidate_wins": report.candidate_wins,
        }
    return payload


def test_locked_variants_match_the_completed_exam() -> None:
    from models import locked_variant

    for market in MARKETS:
        variant = locked_variant(market)
        assert variant.objective == "median"
        assert variant.include_game_context is False
        if market == "stl":
            assert variant.variant_id == "per_snapshot.median.direct.box_only"
        elif market in {"pr", "pa", "ra", "pra"}:
            assert variant.variant_id == "pooled.median.sum_components.box_only"
        else:
            assert variant.variant_id == "pooled.median.direct.box_only"
        assert_line_free(
            (
                variant.time_point_mode,
                variant.objective,
                variant.combo_mode,
            )
        )


def test_two_consecutive_weekly_retrains_succeed(conn: object, tmp_path: Path) -> None:
    from models import run_weekly_retrain

    store = LocalArtifactStore(tmp_path)
    rows = _rows_between(HISTORY_START, WEEK2 - timedelta(days=1))
    _seed_live(conn, store, rows, market="pts", version="pts-live", trained_through=LIVE_THROUGH)
    first = run_weekly_retrain(
        conn,
        rows,
        market="pts",
        as_of=WEEK1,
        store=store,
        code_sha="week-1",
        hyperparams=SMALL,
    )
    second = run_weekly_retrain(
        conn,
        rows,
        market="pts",
        as_of=WEEK2,
        store=store,
        code_sha="week-2",
        hyperparams=SMALL,
    )
    assert first.candidate_version != second.candidate_version
    assert get_model_version(conn, first.candidate_version)["status"] == "candidate"
    assert get_model_version(conn, second.candidate_version)["status"] == "candidate"
    assert _live_version(conn, "pts") == "pts-live"
    assert first.switched is False
    assert second.switched is False
    loaded = load_registered_model(conn, second.candidate_version, store)
    assert loaded.family == "lightgbm"
    assert loaded.variant.variant_id == "pooled.median.direct.box_only"
    assert_line_free(loaded.feature_names)


def test_comparison_is_out_of_sample_only(conn: object, tmp_path: Path) -> None:
    from models import run_weekly_retrain

    store = LocalArtifactStore(tmp_path)
    rows = _rows_between(HISTORY_START, WEEK1 - timedelta(days=1))
    _seed_live(conn, store, rows, market="pts", version="pts-live", trained_through=LIVE_THROUGH)
    result = run_weekly_retrain(
        conn,
        rows,
        market="pts",
        as_of=WEEK1,
        store=store,
        code_sha="oos",
        hyperparams=SMALL,
    )
    payload = _report_payload(result.report)
    assert set(payload) == REPORT_KEYS
    blob = json.dumps(payload, default=str).lower()
    for marker in IN_SAMPLE_MARKERS:
        assert marker not in blob
    assert payload["window_start"]
    assert payload["window_end"]
    window_start = date.fromisoformat(str(payload["window_start"]))
    window_end = date.fromisoformat(str(payload["window_end"]))
    assert window_start <= window_end
    assert window_end == WEEK1 - timedelta(days=1)
    candidate = get_model_version(conn, result.candidate_version)
    assert candidate is not None
    assert candidate["trained_through"] < window_start
    holdout = [row for row in rows if window_start <= row.game_date_et <= window_end]
    train = [row for row in rows if row.game_date_et < window_start]
    assert holdout
    assert train
    assert max(row.game_date_et for row in train) < window_start
    live = load_registered_model(conn, "pts-live", store)
    challenger = load_registered_model(conn, result.candidate_version, store)
    live_mae = sum(
        abs(pred - row.actual) for pred, row in zip(live.predict(holdout), holdout, strict=True)
    ) / len(holdout)
    candidate_mae = sum(
        abs(pred - row.actual)
        for pred, row in zip(challenger.predict(holdout), holdout, strict=True)
    ) / len(holdout)
    assert payload["live_holdout_mae"] == pytest.approx(live_mae)
    assert payload["candidate_holdout_mae"] == pytest.approx(candidate_mae)
    wins = payload["candidate_holdout_mae"] <= payload["live_holdout_mae"]
    assert payload["candidate_wins"] is wins


def test_candidate_does_not_go_live_without_approval(conn: object, tmp_path: Path) -> None:
    from models import ApprovalRequiredError, run_weekly_retrain

    store = LocalArtifactStore(tmp_path)
    rows = _rows_between(HISTORY_START, WEEK1 - timedelta(days=1))
    _seed_live(conn, store, rows, market="pts", version="pts-live", trained_through=LIVE_THROUGH)
    result = run_weekly_retrain(
        conn,
        rows,
        market="pts",
        as_of=WEEK1,
        store=store,
        code_sha="gate",
        hyperparams=SMALL,
    )
    with pytest.raises(ApprovalRequiredError):
        promote_model_version(conn, result.candidate_version)
    with pytest.raises(ApprovalRequiredError):
        promote_model_version(conn, result.candidate_version, approved=False)
    assert get_model_version(conn, result.candidate_version)["status"] == "candidate"
    assert _live_version(conn, "pts") == "pts-live"
    with pytest.raises(ApprovalRequiredError):
        register_model(
            conn,
            version="pts-forced-live",
            market="pts",
            family="lightgbm",
            trained_through=LIVE_THROUGH,
            code_sha="gate",
            feature_hash="f" * 64,
            metrics={"holdout_mae": 1.0},
            s3_uri="file:///tmp/pts-forced-live",
            status="live",
        )
    assert get_model_version(conn, "pts-forced-live") is None
    assert _live_version(conn, "pts") == "pts-live"


def test_winning_candidate_writes_report_and_email_without_switching(
    conn: object, tmp_path: Path
) -> None:
    from models import run_weekly_retrain

    store = LocalArtifactStore(tmp_path)
    stale = _rows_between(HISTORY_START, LIVE_THROUGH, invert=True)
    rows = _rows_between(HISTORY_START, WEEK1 - timedelta(days=1), invert=False)
    _seed_live(conn, store, stale, market="pts", version="pts-live", trained_through=LIVE_THROUGH)
    result = run_weekly_retrain(
        conn,
        rows,
        market="pts",
        as_of=WEEK1,
        store=store,
        code_sha="email",
        hyperparams=SMALL,
    )
    payload = _report_payload(result.report)
    assert result.switched is False
    assert _live_version(conn, "pts") == "pts-live"
    assert get_model_version(conn, result.candidate_version)["status"] == "candidate"
    if payload["candidate_wins"]:
        assert result.email_text
        text = result.email_text.lower()
        assert str(payload["window_start"]) in result.email_text
        assert str(payload["window_end"]) in result.email_text
        assert "holdout" in text
        assert "approval" in text
        for marker in IN_SAMPLE_MARKERS:
            assert marker not in text
    else:
        pytest.fail("fixture should let the candidate match or beat live holdout MAE")


def test_worse_candidate_keeps_the_live_model(conn: object, tmp_path: Path) -> None:
    from models import run_weekly_retrain

    store = LocalArtifactStore(tmp_path)
    normal = _rows_between(HISTORY_START, WEEK1 - timedelta(days=1), invert=False)
    inverted_train = _rows_between(
        HISTORY_START,
        WEEK1 - timedelta(days=8),
        invert=True,
        game_id_base=800,
    )
    holdout = [row for row in normal if row.game_date_et >= WEEK1 - timedelta(days=7)]
    rows = inverted_train + holdout
    _seed_live(conn, store, normal, market="pts", version="pts-live", trained_through=LIVE_THROUGH)
    result = run_weekly_retrain(
        conn,
        rows,
        market="pts",
        as_of=WEEK1,
        store=store,
        code_sha="keep-live",
        hyperparams=SMALL,
    )
    payload = _report_payload(result.report)
    assert payload["candidate_holdout_mae"] > payload["live_holdout_mae"]
    assert payload["candidate_wins"] is False
    assert result.email_text is None
    assert result.switched is False
    assert _live_version(conn, "pts") == "pts-live"
    assert get_model_version(conn, result.candidate_version)["status"] == "candidate"


def test_approved_switch_and_rollback_restore_the_previous_version(
    conn: object, tmp_path: Path
) -> None:
    from models import (
        ApprovalRequiredError,
        rollback_live_model,
        run_weekly_retrain,
        switch_live_model,
    )

    store = LocalArtifactStore(tmp_path)
    rows = _rows_between(HISTORY_START, WEEK1 - timedelta(days=1))
    _seed_live(conn, store, rows, market="pts", version="pts-live", trained_through=LIVE_THROUGH)
    result = run_weekly_retrain(
        conn,
        rows,
        market="pts",
        as_of=WEEK1,
        store=store,
        code_sha="switch",
        hyperparams=SMALL,
    )
    with pytest.raises(ApprovalRequiredError):
        switch_live_model(conn, result.candidate_version, approved=False, store=store)
    switched = switch_live_model(
        conn,
        result.candidate_version,
        approved=True,
        store=store,
        rows=rows,
        as_of=WEEK1,
        hyperparams=SMALL,
        code_sha="serve",
    )
    live_after = _live_version(conn, "pts")
    assert live_after is not None
    assert live_after != "pts-live"
    serving = get_model_version(conn, live_after)
    assert serving is not None
    assert serving["trained_through"] == WEEK1 - timedelta(days=1)
    assert switched.previous_version == "pts-live"
    with pytest.raises(ApprovalRequiredError):
        rollback_live_model(conn, "pts", approved=False)
    restored = rollback_live_model(conn, "pts", approved=True)
    assert restored["version"] == "pts-live"
    assert _live_version(conn, "pts") == "pts-live"
    assert get_model_version(conn, live_after)["status"] == "retired"


def test_weekly_retrain_does_not_rerun_the_2025_26_exam(conn: object, tmp_path: Path) -> None:
    from models import run_weekly_retrain

    store = LocalArtifactStore(tmp_path)
    rows = _rows_between(HISTORY_START, WEEK1 - timedelta(days=1))
    _seed_live(conn, store, rows, market="pts", version="pts-live", trained_through=LIVE_THROUGH)
    record_experiment_run(
        conn,
        run_id="holdout:final-exam:pts",
        family="lightgbm",
        ladder_step="pooled.median.direct.box_only",
        ewma={"experiment_id": "final-exam", "market": "pts", "eval_season": "2025-26"},
        half_life_years=None,
        split="holdout_test",
        metrics={"mae": 1.0},
    )
    before = count_holdout_runs(conn, experiment_id="final-exam", market="pts")
    run_weekly_retrain(
        conn,
        rows,
        market="pts",
        as_of=WEEK1,
        store=store,
        code_sha="exam-guard",
        hyperparams=SMALL,
    )
    after = count_holdout_runs(conn, experiment_id="final-exam", market="pts")
    assert before == 1
    assert after == 1


def test_stl_and_combo_retrains_keep_locked_variants(conn: object, tmp_path: Path) -> None:
    from models import run_weekly_retrain

    store = LocalArtifactStore(tmp_path)
    for market, version in (("stl", "stl-live"), ("pra", "pra-live")):
        rows = _rows_between(HISTORY_START, WEEK1 - timedelta(days=1), market=market)
        _seed_live(
            conn,
            store,
            rows,
            market=market,
            version=version,
            trained_through=LIVE_THROUGH,
        )
        result = run_weekly_retrain(
            conn,
            rows,
            market=market,
            as_of=WEEK1,
            store=store,
            code_sha=f"{market}-week",
            hyperparams=SMALL,
        )
        loaded = load_registered_model(conn, result.candidate_version, store)
        assert loaded.variant.variant_id == _variant_for(market).variant_id
        assert _live_version(conn, market) == version
        assert result.switched is False


def _mae(model, rows) -> float:
    predicted = model.predict(rows)
    return sum(abs(pred - row.actual) for pred, row in zip(predicted, rows, strict=True)) / len(
        rows
    )


def test_delayed_approval_scores_only_days_after_live_trained_through(
    conn: object, tmp_path: Path
) -> None:
    from models import run_weekly_retrain, switch_live_model

    store = LocalArtifactStore(tmp_path)
    rows = _rows_between(HISTORY_START, WEEK2 - timedelta(days=1))
    _seed_live(conn, store, rows, market="pts", version="pts-live", trained_through=LIVE_THROUGH)
    first = run_weekly_retrain(
        conn,
        rows,
        market="pts",
        as_of=WEEK1,
        store=store,
        code_sha="week-1",
        hyperparams=SMALL,
    )
    switch_live_model(
        conn,
        first.candidate_version,
        approved=True,
        store=store,
        rows=rows,
        as_of=APPROVAL,
        hyperparams=SMALL,
        code_sha="serve-late",
    )
    live_after = _live_version(conn, "pts")
    assert live_after is not None
    serving = get_model_version(conn, live_after)
    assert serving is not None
    live_through = serving["trained_through"]
    assert live_through == APPROVAL - timedelta(days=1)
    second = run_weekly_retrain(
        conn,
        rows,
        market="pts",
        as_of=WEEK2,
        store=store,
        code_sha="week-2",
        hyperparams=SMALL,
    )
    payload = _report_payload(second.report)
    window_start = date.fromisoformat(str(payload["window_start"]))
    window_end = date.fromisoformat(str(payload["window_end"]))
    candidate = get_model_version(conn, second.candidate_version)
    assert candidate is not None
    assert window_start > live_through
    assert window_start > candidate["trained_through"]
    assert window_end == WEEK2 - timedelta(days=1)
    scored = [row for row in rows if window_start <= row.game_date_et <= window_end]
    leaked = [row for row in rows if WEEK2 - timedelta(days=7) <= row.game_date_et <= live_through]
    assert scored
    assert leaked
    assert all(row.game_date_et > live_through for row in scored)
    live = load_registered_model(conn, live_after, store)
    challenger = load_registered_model(conn, second.candidate_version, store)
    scored_live_mae = _mae(live, scored)
    scored_candidate_mae = _mae(challenger, scored)
    full_holdout = [
        row
        for row in rows
        if WEEK2 - timedelta(days=7) <= row.game_date_et <= WEEK2 - timedelta(days=1)
    ]
    leaked_live_mae = _mae(live, full_holdout)
    assert payload["live_holdout_mae"] == pytest.approx(scored_live_mae)
    assert payload["candidate_holdout_mae"] == pytest.approx(scored_candidate_mae)
    if leaked_live_mae != pytest.approx(scored_live_mae):
        assert payload["live_holdout_mae"] != pytest.approx(leaked_live_mae)


def test_no_out_of_sample_days_keeps_live_without_a_win(conn: object, tmp_path: Path) -> None:
    from models import run_weekly_retrain

    store = LocalArtifactStore(tmp_path)
    rows = _rows_between(HISTORY_START, WEEK2 - timedelta(days=1))
    live_through = WEEK2 - timedelta(days=1)
    _seed_live(conn, store, rows, market="pts", version="pts-live", trained_through=live_through)
    result = run_weekly_retrain(
        conn,
        rows,
        market="pts",
        as_of=WEEK2,
        store=store,
        code_sha="no-oos",
        hyperparams=SMALL,
    )
    payload = _report_payload(result.report)
    assert payload["candidate_wins"] is False
    assert result.email_text is None
    assert result.switched is False
    assert _live_version(conn, "pts") == "pts-live"
    assert get_model_version(conn, result.candidate_version)["status"] == "candidate"
    assert payload["window_start"] in {None, ""}
    assert payload["window_end"] in {None, ""}
    blob = json.dumps(payload, default=str).lower()
    for marker in IN_SAMPLE_MARKERS:
        assert marker not in blob
