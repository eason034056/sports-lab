"""Daily morning Fargate job: schedule, yesterday boxes, settle, publish.

Run ``python -m dispatcher.daily_job``. The job reuses the snapshot task
database helper and the ingest BallDontLie key helper. A missing public
bucket or a missing live model skips publish and still exits 0 after the
schedule and box-score stages succeed. Database, API, and ingest failures
exit non-zero so the ECS task-failure alert can fire.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from ingest.bdl_client import BdlClient, BdlError, MissingApiKey, resolve_api_key
from ingest.box_scores import ingest_box_scores
from ingest.checks import publish_schedule, run_checks
from ingest.pipeline import run_schedule
from ingest.schedule import S3SchedulePublisher, ingest_schedule

from dispatcher.snapshot_task import connect

ET = ZoneInfo("America/New_York")
BDL_API_KEY_SECRET = "sports-lab/bdl-api-key"
MARKET_COMPONENTS: dict[str, tuple[str, ...]] = {
    "pts": ("pts",),
    "reb": ("reb",),
    "ast": ("ast",),
    "fg3m": ("fg3m",),
    "stl": ("stl",),
    "blk": ("blk",),
    "pr": ("pts", "reb"),
    "pa": ("pts", "ast"),
    "ra": ("reb", "ast"),
    "pra": ("pts", "reb", "ast"),
}

_LIVE_MODELS_SQL = """
SELECT version
FROM model_versions
WHERE status = 'live'
ORDER BY market, version
"""

_YESTERDAY_PREDICTIONS_SQL = """
SELECT ps.game_id,
       ps.player_id,
       ps.market,
       ps.snapshot_point,
       ps.prediction,
       ps.line,
       pgs.pts,
       pgs.reb,
       pgs.ast,
       pgs.fg3m,
       pgs.stl,
       pgs.blk
FROM prediction_snapshots ps
JOIN games g ON g.game_id = ps.game_id
LEFT JOIN player_game_stats pgs
  ON pgs.game_id = ps.game_id
 AND pgs.player_id = ps.player_id
WHERE g.game_date_et = %(yesterday)s
  AND ps.status = 'active'
  AND ps.tip_utc = g.tip_utc
ORDER BY ps.game_id, ps.player_id, ps.market, ps.snapshot_point
"""


def yesterday_et(now: datetime) -> date:
    """Return yesterday's America/New_York calendar date."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    return now.astimezone(ET).date() - timedelta(days=1)


def today_et(now: datetime) -> date:
    """Return today's America/New_York calendar date."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    return now.astimezone(ET).date()


def live_model_count(conn: Any) -> int:
    """Return how many ``model_versions`` rows are ``live``."""
    rows = conn.execute(_LIVE_MODELS_SQL).fetchall()
    return len(rows)


def settle_yesterday_predictions(conn: Any, *, now: datetime) -> int:
    """Score yesterday's active predictions against stored box scores.

    ``prediction_snapshots`` has no grade column. This stage joins yesterday's
    active rows to ``player_game_stats``, labels over/under with the same
    comparison the gate uses, and logs the counts. Zero matching rows is a
    successful no-op.
    """
    yesterday = yesterday_et(now)
    rows = conn.execute(_YESTERDAY_PREDICTIONS_SQL, {"yesterday": yesterday}).fetchall()
    if not rows:
        print(f"settle yesterday={yesterday.isoformat()} predictions=0 graded=0")
        return 0
    graded = 0
    hits = 0
    pushes = 0
    skipped = 0
    for row in rows:
        actual = _actual_for_market(row, str(row["market"]))
        line = row.get("line")
        if actual is None or line is None:
            skipped += 1
            continue
        graded += 1
        prediction = float(row["prediction"])
        line_value = float(line)
        if prediction == line_value or float(actual) == line_value:
            pushes += 1
            continue
        picked_over = prediction > line_value
        won_over = float(actual) > line_value
        if picked_over == won_over:
            hits += 1
    print(
        f"settle yesterday={yesterday.isoformat()} predictions={len(rows)} "
        f"graded={graded} hits={hits} pushes={pushes} skipped={skipped}"
    )
    return graded


def run_from_environment(
    env: Mapping[str, str],
    *,
    client: Any = None,
    conn: Any = None,
    s3: Any = None,
    secrets_client: Any = None,
    now: datetime | None = None,
    sync_schedule: Callable[..., Any] | None = None,
    ingest_boxes: Callable[..., Any] | None = None,
    settle: Callable[..., Any] | None = None,
    publish: Callable[..., Any] | None = None,
) -> int:
    """Run the four morning stages. Return 0 on success and 1 on failure."""
    clock = now if now is not None else datetime.now(UTC)
    opened_conn = None
    opened_client = None
    try:
        if conn is None:
            opened_conn = connect(env, secrets_client=secrets_client)
            conn = opened_conn
        if client is None:
            key_env = dict(env)
            if (
                not key_env.get("BDL_API_KEY", "").strip()
                and not key_env.get("BDL_API_KEY_SECRET", "").strip()
            ):
                key_env["BDL_API_KEY_SECRET"] = BDL_API_KEY_SECRET
            opened_client = BdlClient(resolve_api_key(key_env, secrets_client=secrets_client))
            client = opened_client
        bucket = env.get("SCHEDULE_BUCKET", "").strip()
        if s3 is None and (bucket or env.get("PUBLIC_DATA_BUCKET", "").strip()):
            s3 = _s3_client()
        schedule_fn = sync_schedule or _sync_schedule
        boxes_fn = ingest_boxes or _ingest_yesterday_boxes
        settle_fn = settle or settle_yesterday_predictions
        publish_fn = publish or _publish_public

        games = schedule_fn(conn, client, now=clock, s3=s3, bucket=bucket)
        print(f"schedule games={games}")
        diff = boxes_fn(conn, client, now=clock)
        counts = diff if isinstance(diff, Mapping) else getattr(diff, "as_dict", lambda: {})()
        print(
            "box-scores "
            f"inserted={counts.get('inserted', 0)} updated={counts.get('updated', 0)} "
            f"unchanged={counts.get('unchanged', 0)} quarantined={counts.get('quarantined', 0)} "
            f"rejected={counts.get('rejected', 0)}"
        )
        if int(counts.get("rejected", 0) or 0):
            print("box-scores rejected rows", file=sys.stderr)
            return 1
        graded = settle_fn(conn, now=clock)
        print(f"settle graded={graded}")
        public_bucket = env.get("PUBLIC_DATA_BUCKET", "").strip()
        if not public_bucket:
            print("publish skipped: PUBLIC_DATA_BUCKET is unset")
            return 0
        live = live_model_count(conn)
        if live == 0:
            print("publish skipped: no live model version")
            return 0
        uploaded = publish_fn(
            conn,
            now=clock,
            s3=s3,
            bucket=public_bucket,
            models_bucket=env.get("MODELS_BUCKET", "").strip(),
        )
        print(f"publish uploaded={uploaded}")
        return 0
    except (BdlError, MissingApiKey, RuntimeError, OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        if opened_client is not None:
            opened_client.close()
        if opened_conn is not None:
            opened_conn.close()


def main(argv: list[str] | None = None) -> int:
    """Process entry. The daily EventBridge override is ``python -m dispatcher.daily_job``."""
    import os

    parser = argparse.ArgumentParser(
        prog="dispatcher.daily_job",
        description="Sync the NBA schedule, ingest yesterday's box scores, settle, and publish.",
    )
    parser.parse_args(argv)
    return run_from_environment(os.environ)


def _sync_schedule(
    conn: Any,
    client: Any,
    *,
    now: datetime,
    s3: Any,
    bucket: str,
) -> int:
    """Upsert yesterday through tomorrow, then refresh ``schedule.json``."""
    yesterday = yesterday_et(now)
    ingest_schedule(conn, client, [yesterday], available_at=now)
    payload, report = run_schedule(conn, client, now=now)
    if not report.ok:
        raise RuntimeError(report.summary())
    if hasattr(conn, "commit"):
        conn.commit()
    if bucket:
        if s3 is None:
            s3 = _s3_client()
        publish_schedule(S3SchedulePublisher(s3, bucket, "schedule.json"), payload, report)
    else:
        run_checks(conn, payload)
        print("schedule.json skipped: SCHEDULE_BUCKET is unset")
    return len(payload.get("games", []))


def _ingest_yesterday_boxes(conn: Any, client: Any, *, now: datetime) -> Any:
    """Fetch yesterday's Eastern box scores into ``player_game_stats``."""
    diff = ingest_box_scores(
        conn,
        client,
        [yesterday_et(now)],
        available_at=now,
    )
    if hasattr(conn, "commit"):
        conn.commit()
    return diff


def _publish_public(
    conn: Any,
    *,
    now: datetime,
    s3: Any,
    bucket: str,
    models_bucket: str,
) -> int:
    """Build prediction JSON and team game logs, then upload them.

    Box scores load through ``yesterday_et(now)``. Team files upload under
    the published ``slate.date_et``, or ``today_et(now)`` when predictions
    are skipped.
    """
    from gamelog.build import build_team_log, parse_through
    from gamelog.publish import (
        TEAM_CACHE_CONTROL,
        build_manifest,
        default_version,
        documents_from,
        dumps,
        public_gamelog_key,
    )
    from gamelog.query import load_log_rows
    from gamelog.schema import validate_publication
    from gamelog.teams import NBA_TEAMS
    from publish.publish import publish_predictions

    if models_bucket:
        print(f"publish models_bucket={models_bucket}")
    uploaded = 0
    through = yesterday_et(now)
    publish_date = today_et(now).isoformat()
    with tempfile.TemporaryDirectory(prefix="sports-lab-publish-") as raw:
        output_dir = Path(raw)
        try:
            publication = publish_predictions(conn, output_dir, now=now)
        except ValueError as exc:
            if "no active prediction" not in str(exc):
                raise
            print(f"publish predictions skipped: {exc}")
        else:
            uploaded += _upload_tree(s3, bucket, output_dir)
            publish_date = _slate_publish_date(publication, output_dir, now)
    rows = load_log_rows(conn, parse_through(through.isoformat()))
    logs = build_team_log(rows, through)
    documents = documents_from(logs)
    version = default_version(through, now)
    manifest = build_manifest(version, through.isoformat())
    validate_publication(documents, manifest)
    for team in NBA_TEAMS:
        s3.put_object(
            Bucket=bucket,
            Key=public_gamelog_key(publish_date, team),
            Body=dumps(documents[team]).encode("utf-8"),
            ContentType="application/json",
            CacheControl=TEAM_CACHE_CONTROL,
        )
        uploaded += 1
    print(
        f"publish gamelog through={through.isoformat()} "
        f"date_et={publish_date} version={version} teams={len(documents)}"
    )
    return uploaded


def _slate_publish_date(publication: Any, output_dir: Path, now: datetime) -> str:
    """Return the slate date the Event page will request after this publish.

    Prefer ``date_et`` on the written ``latest/slate.json``. That is the
    document the site loads. ``publish.build._latest_date`` can pick today,
    the next upcoming slate, or the last remaining slate. Fall back to the
    publication field, then to ``today_et(now)``.
    """
    from_slate = _read_slate_date_et(output_dir)
    if from_slate is not None:
        return from_slate
    date_et = getattr(publication, "date_et", None)
    if isinstance(date_et, str) and date_et:
        return date_et
    return today_et(now).isoformat()


def _read_slate_date_et(output_dir: Path) -> str | None:
    """Read ``date_et`` from the published latest slate, if it is present."""
    path = output_dir / "data" / "v1" / "public" / "latest" / "slate.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    date_et = payload.get("date_et")
    if isinstance(date_et, str) and date_et:
        return date_et
    return None


_IMMUTABLE_GAMES_PREFIX = "data/v1/public/games/"


def _upload_tree(s3: Any, bucket: str, root: Path) -> int:
    """Put every published file at the same relative key, including ``data/v1``.

    Objects under ``data/v1/public/games/`` are write-once. CloudFront caches
    that prefix as immutable, so a later run must not replace bytes already
    stored at those keys. ``IfNoneMatch='*'`` makes S3 reject the overwrite;
    ``PreconditionFailed`` is a safe skip. Mutable keys still update in place.
    """
    uploaded = 0
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        key = path.relative_to(root).as_posix()
        put_kwargs: dict[str, Any] = {
            "Bucket": bucket,
            "Key": key,
            "Body": path.read_bytes(),
            "ContentType": "application/json",
        }
        immutable = key.startswith(_IMMUTABLE_GAMES_PREFIX)
        if immutable:
            put_kwargs["IfNoneMatch"] = "*"
        try:
            s3.put_object(**put_kwargs)
        except Exception as exc:
            if immutable and _is_precondition_failed(exc):
                continue
            raise
        uploaded += 1
    return uploaded


def _is_precondition_failed(exc: BaseException) -> bool:
    """True when S3 refused a write-once put because the key already exists."""
    response = getattr(exc, "response", None)
    if not isinstance(response, Mapping):
        return False
    error = response.get("Error")
    if isinstance(error, Mapping) and error.get("Code") == "PreconditionFailed":
        return True
    metadata = response.get("ResponseMetadata")
    return isinstance(metadata, Mapping) and metadata.get("HTTPStatusCode") == 412


def _actual_for_market(row: Mapping[str, Any], market: str) -> float | None:
    """Sum the box-score columns for ``market``. A missing component is unknown."""
    columns = MARKET_COMPONENTS.get(market)
    if columns is None:
        return None
    total = 0.0
    for column in columns:
        value = row.get(column)
        if value is None:
            return None
        total += float(value)
    return total


def _s3_client() -> Any:
    import boto3

    return boto3.client("s3")


if __name__ == "__main__":
    raise SystemExit(main())
