"""Fargate-only pre-game steps after claimed live odds are committed.

The snapshot task records odds first. This module then refreshes today's
NBA injury PDF, scores completed points with the live model artifacts, and
publishes the predictions for those games' dates. Injury fetch or parse
errors are logged and do not undo committed odds or skip inference. A
missing live model, models bucket, or public-data bucket is a clean skip so
odds recording stays independent of the first model promotion.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from publish.upload import publish_to_bucket

from dispatcher.daily_job import live_model_count
from dispatcher.snapshot_task import SnapshotOutcome


def run_pregame_steps(
    conn: Any,
    env: Mapping[str, str],
    outcomes: Sequence[SnapshotOutcome],
    *,
    now: datetime,
    s3: Any,
) -> None:
    """Refresh injuries, then infer and publish when a live model is ready."""
    refresh_injury_report(conn, env, now=now, s3=s3)
    completed = tuple(item for item in outcomes if item.status == "completed")
    models_bucket = env.get("MODELS_BUCKET", "").strip()
    public_bucket = env.get("PUBLIC_DATA_BUCKET", "").strip()
    live = live_model_count(conn)
    if live == 0:
        print("inference skipped: no live model version")
        return
    if not models_bucket:
        print("inference skipped: MODELS_BUCKET is unset")
        return
    written = write_completed_predictions(
        conn,
        completed,
        now=now,
        s3=s3,
        models_bucket=models_bucket,
    )
    if not public_bucket:
        print("publish skipped: PUBLIC_DATA_BUCKET is unset")
        return
    if not written:
        print("publish skipped: no predictions written")
        return
    publish_to_bucket(
        conn,
        s3,
        public_bucket,
        now=now,
        game_ids={item.game_id for item in completed},
    )


def refresh_injury_report(
    conn: Any,
    env: Mapping[str, str],
    *,
    now: datetime,
    s3: Any,
) -> None:
    """Fetch, archive, and parse the latest NBA injury PDF.

    Any HTTP, timeout, missing-report, or parse failure is logged. The
    caller continues with whatever injury rows are already in RDS.
    """
    bucket = env.get("SCHEDULE_BUCKET", "").strip()
    if not bucket:
        print("injury skipped: SCHEDULE_BUCKET is unset")
        return
    from ingest import injury_reports
    from ingest.injury_parse import parse_archived_injury_report
    from ingest.injury_reports import InjuryReportError

    client = injury_reports.InjuryReportClient()
    try:
        try:
            fetched = injury_reports.fetch_injury_report(
                now,
                client=client,
                s3_client=s3,
                bucket=bucket,
                conn=conn,
            )
        except InjuryReportError as exc:
            _rollback(conn)
            print(f"injury fetch failed: {exc}", file=sys.stderr)
            return
        except Exception as exc:
            _rollback(conn)
            print(f"injury fetch failed: {exc}", file=sys.stderr)
            return
        if fetched.status != "ok" or fetched.report_id is None:
            print("injury missing: no published NBA report in the lookback window")
            _commit(conn)
            return
        print(f"injury archived key={fetched.s3_key} report_id={fetched.report_id}")
        try:
            outcome = parse_archived_injury_report(
                conn,
                fetched.report_id,
                s3_client=s3,
                bucket=bucket,
            )
        except Exception as exc:
            print(f"injury parse failed: {exc}", file=sys.stderr)
            _commit(conn)
            return
        if outcome.parse_status == "failed":
            print(
                f"injury parse failed: report_id={outcome.report_id} parse_status=failed",
                file=sys.stderr,
            )
        else:
            print(
                f"injury parsed report_id={outcome.report_id} "
                f"parse_status={outcome.parse_status} rows={outcome.stored}"
            )
        _commit(conn)
    finally:
        client.close()


def write_completed_predictions(
    conn: Any,
    completed: Sequence[SnapshotOutcome],
    *,
    now: datetime,
    s3: Any,
    models_bucket: str,
) -> int:
    """Score each completed snapshot point with the pinned S3 model artifact."""
    from models.artifacts import S3ArtifactStore
    from predictions.writer import NoLiveModelError, write_snapshot_predictions

    store = S3ArtifactStore(s3, models_bucket)
    written = 0
    seen: set[tuple[int, str]] = set()
    for item in completed:
        key = (item.game_id, item.point)
        if key in seen:
            continue
        seen.add(key)
        try:
            rows = write_snapshot_predictions(
                conn,
                item.game_id,
                item.point,
                now=now,
                store=store,
            )
        except NoLiveModelError as exc:
            print(f"inference skipped: {exc}", file=sys.stderr)
            continue
        written += len(rows)
        print(f"inference game_id={item.game_id} point={item.point} predictions={len(rows)}")
    _commit(conn)
    print(f"inference wrote={written}")
    return written


def _commit(conn: Any) -> None:
    if hasattr(conn, "commit"):
        conn.commit()


def _rollback(conn: Any) -> None:
    if hasattr(conn, "rollback"):
        conn.rollback()
