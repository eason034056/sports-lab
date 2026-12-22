"""Weekly retrain with a locked variant and an out-of-sample comparison.

The candidate trains on labeled rows before the holdout window. Both models
are scored only on holdout days strictly after the live model's
``trained_through`` and strictly after the candidate training cutoff.
In-sample scores are not computed and are not written to the comparison
report. A winning candidate stays ``candidate`` until ``switch_live_model``
is called with explicit approval.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from features.contract import assert_line_free
from psycopg.types.json import Jsonb

from models.contract import VariantSpec, require_market
from models.metrics import score_predictions
from models.model import fit_model, save_model
from models.registry import (
    ApprovalRequiredError,
    get_model_version,
    json_ready,
    list_model_versions,
    load_registered_model,
    promote_model_version,
    register_model,
)

LOCKED_FAMILY = "lightgbm"
COMBO_MARKETS = frozenset({"pr", "pa", "ra", "pra"})
DEFAULT_HOLDOUT_DAYS = 7
DEFAULT_HYPERPARAMS = {
    "n_estimators": 40,
    "max_depth": 4,
    "learning_rate": 0.1,
    "min_child_samples": 5,
    "num_leaves": 16,
    "random_state": 0,
}


@dataclass(frozen=True, slots=True)
class ComparisonReport:
    """Holdout comparison of one candidate against the live model."""

    market: str
    live_version: str
    candidate_version: str
    window_start: date | None
    window_end: date | None
    candidate_holdout_mae: float | None
    live_holdout_mae: float | None
    candidate_wins: bool

    def as_dict(self) -> dict[str, object]:
        """Return the report fields. Every score is from the scored window."""
        return {
            "market": self.market,
            "live_version": self.live_version,
            "candidate_version": self.candidate_version,
            "window_start": None if self.window_start is None else self.window_start.isoformat(),
            "window_end": None if self.window_end is None else self.window_end.isoformat(),
            "candidate_holdout_mae": self.candidate_holdout_mae,
            "live_holdout_mae": self.live_holdout_mae,
            "candidate_wins": self.candidate_wins,
        }


@dataclass(frozen=True, slots=True)
class WeeklyRetrainResult:
    """One weekly retrain. ``switched`` stays false."""

    market: str
    as_of: date
    candidate_version: str
    live_version: str
    report: ComparisonReport
    email_text: str | None
    switched: bool


@dataclass(frozen=True, slots=True)
class SwitchResult:
    """The live version after an approved switch, and the version it replaced."""

    live_version: str
    previous_version: str | None
    market: str


def locked_variant(market: str) -> VariantSpec:
    """Return the variant kept from the completed 2025-26 exam."""
    market = require_market(market)
    if market == "stl":
        return VariantSpec("per_snapshot", "median", "direct", False)
    if market in COMBO_MARKETS:
        return VariantSpec("pooled", "median", "sum_components", False)
    return VariantSpec("pooled", "median", "direct", False)


def holdout_window(as_of: date, *, holdout_days: int = DEFAULT_HOLDOUT_DAYS) -> tuple[date, date]:
    """Return the inclusive out-of-sample window ending yesterday."""
    if holdout_days < 1:
        raise ValueError("holdout_days must be at least 1")
    window_end = as_of - timedelta(days=1)
    window_start = window_end - timedelta(days=holdout_days - 1)
    return window_start, window_end


def _stamp(value: date | None) -> str:
    if value is None:
        return ""
    return value.isoformat()


def comparison_email_text(report: ComparisonReport) -> str:
    """Return the approval email body. This function does not send mail."""
    return (
        f"Weekly retrain comparison for {report.market}\n"
        f"Out-of-sample window: {_stamp(report.window_start)} through "
        f"{_stamp(report.window_end)}\n"
        f"Candidate {report.candidate_version} holdout MAE: {report.candidate_holdout_mae}\n"
        f"Live {report.live_version} holdout MAE: {report.live_holdout_mae}\n"
        "The candidate is not live. A switch needs explicit approval.\n"
    )


def run_weekly_retrain(
    conn,
    rows: Sequence[object],
    *,
    market: str,
    as_of: date,
    store,
    code_sha: str,
    hyperparams: Mapping[str, object] | None = None,
    holdout_days: int = DEFAULT_HOLDOUT_DAYS,
) -> WeeklyRetrainResult:
    """Train one locked-variant candidate and compare it on the holdout window."""
    market = require_market(market)
    if type(as_of) is not date:
        raise ValueError("as_of must be a date")
    if not code_sha:
        raise ValueError("code_sha is required")
    window_start, window_end = holdout_window(as_of, holdout_days=holdout_days)
    market_rows = [row for row in rows if row.market == market and row.game_date_et <= window_end]
    train = [row for row in market_rows if row.game_date_et < window_start]
    holdout = [row for row in market_rows if window_start <= row.game_date_et <= window_end]
    if not train:
        raise ValueError("weekly retrain needs labeled rows before the holdout window")
    if not holdout:
        raise ValueError("weekly retrain needs labeled rows inside the holdout window")
    live_version = _current_live_version(conn, market)
    if live_version is None:
        raise ValueError(f"market {market} has no live model to compare")
    variant = locked_variant(market)
    settings = dict(DEFAULT_HYPERPARAMS if hyperparams is None else hyperparams)
    candidate_version = f"{market}-weekly-{as_of.isoformat()}"
    model = fit_model(
        train,
        market=market,
        family=LOCKED_FAMILY,
        variant=variant,
        hyperparams=settings,
        trained_through=max(row.game_date_et for row in train),
        code_sha=code_sha,
        version=candidate_version,
    )
    assert_line_free(model.feature_names)
    uri = save_model(model, store, f"{candidate_version}/bundle")
    live_row = get_model_version(conn, live_version)
    if live_row is None:
        raise ValueError(f"unknown model version {live_version}")
    live_through = live_row["trained_through"]
    scored = [
        row
        for row in holdout
        if row.game_date_et > live_through and row.game_date_et > model.trained_through
    ]
    metrics: dict[str, object]
    if not scored:
        report = ComparisonReport(
            market=market,
            live_version=live_version,
            candidate_version=candidate_version,
            window_start=None,
            window_end=None,
            candidate_holdout_mae=None,
            live_holdout_mae=None,
            candidate_wins=False,
        )
        metrics = {"n": 0}
    else:
        live_model = load_registered_model(conn, live_version, store)
        candidate_mae = float(score_predictions(scored, model.predict(scored))["mae"])
        live_mae = float(score_predictions(scored, live_model.predict(scored))["mae"])
        scored_start = min(row.game_date_et for row in scored)
        scored_end = max(row.game_date_et for row in scored)
        report = ComparisonReport(
            market=market,
            live_version=live_version,
            candidate_version=candidate_version,
            window_start=scored_start,
            window_end=scored_end,
            candidate_holdout_mae=candidate_mae,
            live_holdout_mae=live_mae,
            candidate_wins=candidate_mae <= live_mae,
        )
        metrics = {
            "candidate_holdout_mae": candidate_mae,
            "live_holdout_mae": live_mae,
        }
    register_model(
        conn,
        version=candidate_version,
        market=market,
        family=model.family,
        trained_through=model.trained_through,
        code_sha=model.code_sha,
        feature_hash=model.feature_hash,
        metrics=metrics,
        s3_uri=uri,
        status="candidate",
    )
    email_text = comparison_email_text(report) if report.candidate_wins else None
    return WeeklyRetrainResult(
        market=market,
        as_of=as_of,
        candidate_version=candidate_version,
        live_version=live_version,
        report=report,
        email_text=email_text,
        switched=False,
    )


def switch_live_model(
    conn,
    version: str,
    *,
    approved: bool = False,
    store=None,
    rows: Sequence[object] | None = None,
    as_of: date | None = None,
    hyperparams: Mapping[str, object] | None = None,
    code_sha: str | None = None,
) -> SwitchResult:
    """Make ``version`` live after explicit approval.

    When ``rows`` and ``as_of`` are set, the serving model is retrained on
    every labeled row through yesterday and that serving version becomes live.
    """
    if approved is not True:
        raise ApprovalRequiredError(version)
    current = get_model_version(conn, version)
    if current is None:
        raise ValueError(f"unknown model version {version}")
    market = current["market"]
    previous = _current_live_version(conn, market)
    target = version
    if rows is not None:
        if store is None or as_of is None or not code_sha:
            raise ValueError("serving retrain needs store, as_of, and code_sha")
        target = _retrain_serving(
            conn,
            rows,
            market=market,
            as_of=as_of,
            store=store,
            code_sha=code_sha,
            hyperparams=hyperparams,
            previous_version=previous,
        )
    promote_model_version(conn, target, approved=True)
    _store_previous_live(conn, target, previous)
    return SwitchResult(live_version=target, previous_version=previous, market=market)


def rollback_live_model(conn, market: str, *, approved: bool = False) -> dict:
    """Restore the previous live version of ``market`` after explicit approval."""
    market = require_market(market)
    if approved is not True:
        raise ApprovalRequiredError()
    live_version = _current_live_version(conn, market)
    if live_version is None:
        raise ValueError(f"market {market} has no live model to roll back")
    live = get_model_version(conn, live_version)
    if live is None:
        raise ValueError(f"unknown model version {live_version}")
    previous = live["metrics"].get("previous_live_version")
    if not previous:
        raise ValueError(f"market {market} has no previous live version")
    promote_model_version(conn, str(previous), approved=True)
    restored = get_model_version(conn, str(previous))
    if restored is None:
        raise RuntimeError(f"unknown model version {previous}")
    return restored


def _retrain_serving(
    conn,
    rows: Sequence[object],
    *,
    market: str,
    as_of: date,
    store,
    code_sha: str,
    hyperparams: Mapping[str, object] | None,
    previous_version: str | None,
) -> str:
    yesterday = as_of - timedelta(days=1)
    train = [row for row in rows if row.market == market and row.game_date_et <= yesterday]
    if not train:
        raise ValueError("serving retrain needs labeled rows through yesterday")
    version = f"{market}-serve-{as_of.isoformat()}"
    variant = locked_variant(market)
    settings = dict(DEFAULT_HYPERPARAMS if hyperparams is None else hyperparams)
    model = fit_model(
        train,
        market=market,
        family=LOCKED_FAMILY,
        variant=variant,
        hyperparams=settings,
        trained_through=max(row.game_date_et for row in train),
        code_sha=code_sha,
        version=version,
    )
    assert_line_free(model.feature_names)
    uri = save_model(model, store, f"{version}/bundle")
    metrics: dict[str, object] = {"n": len(train)}
    if previous_version:
        metrics["previous_live_version"] = previous_version
    register_model(
        conn,
        version=version,
        market=market,
        family=model.family,
        trained_through=model.trained_through,
        code_sha=model.code_sha,
        feature_hash=model.feature_hash,
        metrics=metrics,
        s3_uri=uri,
        status="candidate",
    )
    return version


def _store_previous_live(conn, version: str, previous: str | None) -> None:
    if not previous or previous == version:
        return
    row = get_model_version(conn, version)
    if row is None:
        raise RuntimeError(f"unknown model version {version}")
    metrics = dict(row["metrics"])
    metrics["previous_live_version"] = previous
    conn.execute(
        """
        UPDATE model_versions
        SET metrics = %(metrics)s
        WHERE version = %(version)s
        """,
        {"metrics": Jsonb(json_ready(metrics)), "version": version},
    )


def _current_live_version(conn, market: str) -> str | None:
    rows = list_model_versions(conn, market=market, status="live")
    if not rows:
        return None
    if len(rows) != 1:
        raise RuntimeError(f"market {market} has {len(rows)} live versions")
    return str(rows[0]["version"])
