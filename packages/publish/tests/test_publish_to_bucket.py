"""Publishing to the bucket: what is written, and which copy wins."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from botocore.exceptions import ClientError
from publish.upload import publish_to_bucket
from publish_db import admin_url, conn, migrated_database
from publish_s3 import FakeBucket
from publish_seed import GAME_ID, NOW, seed_active_slate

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
