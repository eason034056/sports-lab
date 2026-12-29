"""Publishing to the bucket: what is written, and which copy wins."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

import pytest
from botocore.exceptions import ClientError
from db.constants import MARKETS, SNAPSHOT_POINTS
from publish import build
from publish.upload import publish_to_bucket
from publish_db import admin_url, conn, migrated_database
from publish_s3 import FakeBucket
from publish_seed import (
    DATE_ET,
    GAME_ID,
    NOW,
    TIP,
    insert_snapshot,
    seed_active_slate,
    seed_game,
)

# Imported fixtures stay in this module so pytest registers them here.
_FIXTURES = (admin_url, conn, migrated_database)

BUCKET = "public-bucket"
SLATE = "data/v1/public/latest/slate.json"
CURRENT_GAME = f"data/v1/public/latest/games/{GAME_ID}/6h.json"
FIRST_GAME = f"data/v1/public/games/{GAME_ID}/6h.json"


def _line(s3: FakeBucket, key: str, market: str = "fg3m") -> float | None:
    """Return the 6h line of ``market`` in a stored slate or game file."""
    props = json.loads(s3.objects[key])["props"]
    return next(
        prop["line"]
        for prop in props
        if prop["market"] == market and prop["snapshot_point"] == "6h"
    )


def _fill_line(conn: object, line: str, *, game_id: int = GAME_ID) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        UPDATE prediction_snapshots SET line = %(line)s, edge = prediction - %(line)s
         WHERE game_id = %(game_id)s AND market = 'fg3m' AND snapshot_point = '6h'
           AND status = 'active'
        """,
        {"line": Decimal(line), "game_id": game_id},
    )


def _add_game(conn: object, game_id: int, *, days: int = 0, points: tuple[str, ...]) -> None:
    """Add a game with predictions, ``days`` after the seeded one."""
    tip = TIP + timedelta(days=days, minutes=30)
    seed_game(conn, game_id, tip)
    for market in MARKETS:
        for point in points:
            insert_snapshot(conn, game_id=game_id, market=market, point=point, tip=tip)


def test_a_later_line_updates_current_files_and_keeps_the_first_copy(conn: object) -> None:
    seed_active_slate(conn)
    s3 = FakeBucket()
    publish_to_bucket(conn, s3, BUCKET, now=NOW)
    _fill_line(conn, "3.5")
    publish_to_bucket(conn, s3, BUCKET, now=NOW)
    assert _line(s3, SLATE) == _line(s3, CURRENT_GAME) == 3.5
    assert _line(s3, FIRST_GAME) is None


def test_a_refused_put_fails_the_publish(conn: object) -> None:
    seed_active_slate(conn)
    s3 = FakeBucket()
    s3.fail_on = SLATE
    with pytest.raises(ClientError, match="AccessDenied"):
        publish_to_bucket(conn, s3, BUCKET, now=NOW)


def test_an_older_read_that_uploads_last_keeps_the_newer_files(
    conn: object, capsys: pytest.CaptureFixture[str]
) -> None:
    seed_active_slate(conn)
    s3 = FakeBucket()

    def newer_job() -> None:
        _fill_line(conn, "3.5")
        publish_to_bucket(conn, s3, BUCKET, now=NOW)

    s3.before_put[f"data/v1/public/games/{GAME_ID}/12h.json"] = newer_job
    publish_to_bucket(conn, s3, BUCKET, now=NOW)
    assert _line(s3, SLATE) == _line(s3, CURRENT_GAME) == 3.5
    newer, older = capsys.readouterr().out.splitlines()
    assert newer == "publish uploaded=10 unchanged=0 stale=0"
    assert older == "publish uploaded=0 unchanged=7 stale=3"


@pytest.mark.parametrize(
    "conflict", [("PreconditionFailed", 412), ("ConditionalRequestConflict", 409)]
)
def test_a_newer_file_that_lands_between_the_check_and_the_put_is_kept(
    conn: object, conflict: tuple[str, int]
) -> None:
    seed_active_slate(conn)
    s3 = FakeBucket()
    s3.conflict = conflict
    publish_to_bucket(conn, s3, BUCKET, now=NOW)

    def newer_job() -> None:
        _fill_line(conn, "3.5")
        publish_to_bucket(conn, s3, BUCKET, now=NOW)

    _fill_line(conn, "2.5")
    s3.before_put[SLATE] = newer_job
    publish_to_bucket(conn, s3, BUCKET, now=NOW)
    assert _line(s3, SLATE) == 3.5


def test_a_newer_file_published_during_a_slow_build_is_kept(
    conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The older job has read its rows, but has not finished building."""
    seed_active_slate(conn)
    s3 = FakeBucket()
    load_latest_gate = build.load_latest_gate

    def newer_job_runs_first(conn: object) -> dict:
        monkeypatch.setattr(build, "load_latest_gate", load_latest_gate)
        _fill_line(conn, "3.5")
        publish_to_bucket(conn, s3, BUCKET, now=NOW)
        return load_latest_gate(conn)

    monkeypatch.setattr(build, "load_latest_gate", newer_job_runs_first)
    publish_to_bucket(conn, s3, BUCKET, now=NOW)
    assert _line(s3, SLATE) == _line(s3, CURRENT_GAME) == 3.5


def test_a_file_that_never_settles_fails_the_publish(conn: object) -> None:
    seed_active_slate(conn)
    s3 = FakeBucket()
    writes = iter(range(100))

    def rival() -> None:
        s3.objects[SLATE] = f"{next(writes)}".encode()
        s3.metadata[SLATE] = {}
        s3.before_put[SLATE] = rival

    s3.before_put[SLATE] = rival
    with pytest.raises(RuntimeError, match="latest/slate.json"):
        publish_to_bucket(conn, s3, BUCKET, now=NOW)


def test_a_file_from_before_read_times_is_replaced(conn: object) -> None:
    seed_active_slate(conn)
    s3 = FakeBucket()
    s3.objects[SLATE] = b"{}"
    s3.metadata[SLATE] = {}
    publish_to_bucket(conn, s3, BUCKET, now=NOW)
    assert json.loads(s3.objects[SLATE])["date_et"] == DATE_ET


def test_a_repeat_publish_uploads_nothing(conn: object) -> None:
    seed_active_slate(conn)
    s3 = FakeBucket()
    publish_to_bucket(conn, s3, BUCKET, now=NOW)
    s3.put_keys.clear()
    publish_to_bucket(conn, s3, BUCKET, now=NOW + timedelta(minutes=5))
    assert s3.put_keys == []


def test_one_new_point_uploads_its_two_copies_and_the_two_slates(conn: object) -> None:
    seed_active_slate(conn)
    _add_game(conn, 901, days=-1, points=SNAPSHOT_POINTS)
    s3 = FakeBucket()
    publish_to_bucket(conn, s3, BUCKET, now=NOW)
    s3.put_keys.clear()
    _add_game(conn, 902, points=("12h",))
    publish_to_bucket(conn, s3, BUCKET, now=NOW, game_ids=[902])
    assert sorted(s3.put_keys) == [
        "data/v1/public/games/902/12h.json",
        "data/v1/public/latest/games/902/12h.json",
        SLATE,
        f"data/v1/public/slates/{DATE_ET}.json",
    ]


def test_a_batch_does_not_write_other_dates(conn: object) -> None:
    seed_active_slate(conn)
    _add_game(conn, 901, days=-1, points=("1h",))
    s3 = FakeBucket()
    publish_to_bucket(conn, s3, BUCKET, now=NOW, game_ids=[GAME_ID])
    assert _line(s3, SLATE) is None
    assert not [key for key in s3.objects if "/901/" in key or "2026-02-28" in key]


def test_the_home_page_stays_on_today_when_the_batch_is_for_tomorrow(conn: object) -> None:
    seed_active_slate(conn)
    _add_game(conn, 903, days=1, points=("12h",))
    s3 = FakeBucket()
    publish_to_bucket(conn, s3, BUCKET, now=NOW, game_ids=[903])
    assert json.loads(s3.objects[SLATE])["date_et"] == DATE_ET
    assert "data/v1/public/latest/games/903/12h.json" in s3.objects


def test_the_next_batch_on_the_date_repairs_a_missed_upload(conn: object) -> None:
    seed_active_slate(conn)
    _add_game(conn, 902, points=("12h",))
    s3 = FakeBucket()
    s3.fail_on = CURRENT_GAME
    with pytest.raises(ClientError):
        publish_to_bucket(conn, s3, BUCKET, now=NOW, game_ids=[GAME_ID])
    assert CURRENT_GAME not in s3.objects
    s3.fail_on = None
    publish_to_bucket(conn, s3, BUCKET, now=NOW, game_ids=[902])
    assert CURRENT_GAME in s3.objects
