"""Daily Fargate job: schedule, yesterday boxes, game logs, forward report, site check.

Run ``python -m dispatcher.daily_job``. It runs twice a day: once after the
last game ends, and again later for games that ran long and for stat
corrections. A second run with nothing new changes no box score. The
pre-game task publishes the predictions, so the two never write the same
file. The job reuses the snapshot task database helper and the ingest BallDontLie key
helper. A missing public bucket or a missing live model skips publish and
still exits 0 after the schedule and box-score stages succeed. Database, API,
and ingest failures exit non-zero so the ECS task-failure alert can fire, and
so does a public site whose files disagree. Only a run that finished every
stage prints ``DAILY_OK``. An alarm counts that line.

The forward report grades every live prediction of the season. It is private:
it goes to the raw bucket, not to the public one.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from backtest.forward import build_forward_report
from ingest.bdl_client import BdlClient, BdlError, MissingApiKey, resolve_api_key
from ingest.box_scores import ingest_box_scores
from ingest.checks import publish_schedule, run_checks
from ingest.pipeline import run_schedule
from ingest.schedule import S3SchedulePublisher, ingest_schedule
from publish.invariants import verify_main

from dispatcher.snapshot_task import connect

ET = ZoneInfo("America/New_York")
BDL_API_KEY_SECRET = "sports-lab/bdl-api-key"
DAILY_OK = "daily ok"
CACHE_WAIT_SECONDS = 75
VERIFY_ATTEMPTS = 2
REPORT_PREFIX = "reports/forward-test"

_LIVE_MODELS_SQL = """
SELECT version
FROM model_versions
WHERE status = 'live'
ORDER BY market, version
"""


def yesterday_et(now: datetime) -> date:
    """Return yesterday's America/New_York calendar date."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    return now.astimezone(ET).date() - timedelta(days=1)


def live_model_count(conn: Any) -> int:
    """Return how many ``model_versions`` rows are ``live``."""
    rows = conn.execute(_LIVE_MODELS_SQL).fetchall()
    return len(rows)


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
    publish: Callable[..., Any] | None = None,
    report: Callable[..., Any] | None = None,
    verify: Callable[[str], bool] | None = None,
) -> int:
    """Run the five stages. Return 0 on success and 1 on failure."""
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
        publish_fn = publish or publish_game_logs
        report_fn = report or upload_forward_report
        verify_fn = verify or verify_site

        games = schedule_fn(conn, client, now=clock, s3=s3, bucket=bucket)
        print(f"schedule games={games}")
        diff = boxes_fn(conn, client, now=clock)
        counts = diff if isinstance(diff, Mapping) else getattr(diff, "as_dict", lambda: {})()
        print(
            "box-scores "
            f"inserted={counts.get('inserted', 0)} updated={counts.get('updated', 0)} "
            f"unchanged={counts.get('unchanged', 0)} quarantined={counts.get('quarantined', 0)} "
            f"rejected={counts.get('rejected', 0)} unfinished={counts.get('unfinished', 0)}"
        )
        if int(counts.get("rejected", 0) or 0):
            print("box-scores rejected rows", file=sys.stderr)
            return 1
        public_bucket = env.get("PUBLIC_DATA_BUCKET", "").strip()
        if not public_bucket:
            print("publish skipped: PUBLIC_DATA_BUCKET is unset")
            return 0
        live = live_model_count(conn)
        if live == 0:
            print("publish skipped: no live model version")
            return 0
        uploaded = publish_fn(conn, now=clock, s3=s3, bucket=public_bucket)
        print(f"publish uploaded={uploaded}")
        if not bucket:
            print("report skipped: SCHEDULE_BUCKET is unset")
            return 0
        report_fn(conn, now=clock, s3=s3, bucket=bucket)
        site_url = env.get("SITE_URL", "").strip()
        if not site_url:
            print("verify skipped: SITE_URL is unset")
            return 0
        if not verify_fn(site_url):
            print(f"site check failed {VERIFY_ATTEMPTS} times: {site_url}", file=sys.stderr)
            return 1
        print(DAILY_OK)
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
        description="Sync the schedule, ingest yesterday's box scores, publish, grade, and check.",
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


def publish_game_logs(conn: Any, *, now: datetime, s3: Any, bucket: str) -> int:
    """Upload the thirty team game logs and return how many files were put.

    Box scores load through ``yesterday_et(now)``, as known at ``now``. Team
    files upload under the dateless ``latest/gamelog`` pointer.
    """
    from gamelog.build import build_team_log, parse_through
    from gamelog.publish import (
        LATEST_CACHE_CONTROL,
        build_manifest,
        default_version,
        documents_from,
        dumps,
        public_gamelog_key,
    )
    from gamelog.query import load_log_rows
    from gamelog.schema import validate_publication
    from gamelog.teams import NBA_TEAMS

    through = yesterday_et(now)
    rows = load_log_rows(conn, parse_through(through.isoformat()), as_of=now)
    logs = build_team_log(rows, through)
    documents = documents_from(logs)
    version = default_version(through, now)
    manifest = build_manifest(version, through.isoformat())
    validate_publication(documents, manifest)
    for team in NBA_TEAMS:
        s3.put_object(
            Bucket=bucket,
            Key=public_gamelog_key(team),
            Body=dumps(documents[team]).encode("utf-8"),
            ContentType="application/json",
            CacheControl=LATEST_CACHE_CONTROL,
        )
    print(f"publish gamelog through={through.isoformat()} version={version} teams={len(documents)}")
    return len(NBA_TEAMS)


def upload_forward_report(conn: Any, *, now: datetime, s3: Any, bucket: str) -> None:
    """Replace the season's report in the raw bucket, and log one line per model."""
    report = build_forward_report(conn, through=yesterday_et(now))
    key = f"{REPORT_PREFIX}/{report['season']}.json"
    s3.put_object(
        Bucket=bucket,
        Key=key,
        Body=(json.dumps(report, indent=2) + "\n").encode("utf-8"),
        ContentType="application/json",
    )
    print(f"report uploaded={key} through={report['through']}")
    for model in report["models"]:
        total = model["total"]
        rates = " ".join(
            f"{name}={total[name]}" for name in ("bets", "roi", "roi_ci_low", "favorite_roi")
        )
        print(f"report model={model['model']} days={len(model['days'])} {rates}")


def verify_site(
    site_url: str,
    *,
    check: Callable[[list[str]], int] = verify_main,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """Check the files users download. A mismatch has to show up twice.

    CloudFront keeps a file for 60 seconds, so each attempt waits longer than
    that. The second attempt covers a pre-game task that replaced the home
    page during the first.
    """
    for _attempt in range(VERIFY_ATTEMPTS):
        sleep(CACHE_WAIT_SECONDS)
        if check(["--base-url", site_url]) == 0:
            return True
    return False


def _s3_client() -> Any:
    import boto3

    return boto3.client("s3")


if __name__ == "__main__":
    raise SystemExit(main())
