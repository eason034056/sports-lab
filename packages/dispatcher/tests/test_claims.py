"""S3 conditional claims: create, contention, and reclaim."""

from __future__ import annotations

import json
from datetime import timedelta

from dispatcher.claims import claim_is_reclaimable, claim_key
from dispatcher.dispatch import dispatch
from schedule_fixture import FakeEcs, FakeS3, dispatch_kwargs, schedule_document, tip_of


def test_claim_key_uses_game_tip_and_point() -> None:
    """The object key is claims/{game_id}/{tip_utc}/{point}."""
    tip = tip_of(7001)
    assert claim_key(7001, tip, "1h") == "claims/7001/2026-01-15T17:00:00+00:00/1h"


def test_reclaim_rules() -> None:
    """Failed, or a claimed object older than 8 minutes, can be reclaimed before tip."""
    tip = tip_of(7001)
    now = tip - timedelta(hours=1)
    assert claim_is_reclaimable("failed", now - timedelta(minutes=1), now, tip) is True
    assert claim_is_reclaimable("claimed", now - timedelta(minutes=8, seconds=1), now, tip) is True
    assert claim_is_reclaimable("claimed", now - timedelta(minutes=8), now, tip) is False
    assert claim_is_reclaimable("claimed", now - timedelta(minutes=1), now, tip) is False
    assert claim_is_reclaimable("failed", now, tip, tip) is False
    assert claim_is_reclaimable("failed", now, tip + timedelta(seconds=1), tip) is False
    for status in ("running", "completed", "missed", "superseded"):
        old = now - timedelta(hours=1)
        assert claim_is_reclaimable(status, old, now, tip) is False


def test_create_uses_if_none_match_star_and_records_missed_points() -> None:
    """A free point is created with If-None-Match *, and earlier points are missed."""
    tip = tip_of(7001)
    now = tip - timedelta(hours=2)
    s3 = FakeS3()
    ecs = FakeEcs()
    result = dispatch(**dispatch_kwargs(now, s3, ecs, schedule=_only(7001)))
    assert [(item.point) for item in result.claimed] == ["3h"]
    assert [item.point for item in result.missed] == ["12h", "6h"]
    creates = [call for call in s3.puts if call.get("IfNoneMatch") == "*"]
    assert len(creates) == 3
    claimed = s3.stored(claim_key(7001, tip, "3h"))
    assert claimed["status"] == "claimed"
    assert claimed["claimed_at"] == now.isoformat()
    assert s3.stored(claim_key(7001, tip, "12h"))["status"] == "missed"
    assert s3.stored(claim_key(7001, tip, "6h"))["status"] == "missed"
    assert len(ecs.calls) == 1


def test_existing_object_returns_412_and_is_not_run_again() -> None:
    """A fresh claimed object wins the race. The loser does not start a task."""
    tip = tip_of(7001)
    now = tip - timedelta(hours=12)
    key = claim_key(7001, tip, "12h")
    s3 = FakeS3()
    _seed(s3, key, "claimed", now - timedelta(minutes=1), 7001, tip, "12h")
    ecs = FakeEcs()
    result = dispatch(**dispatch_kwargs(now, s3, ecs, schedule=_only(7001)))
    assert result.ran_task is False
    assert result.claimed == ()
    assert ecs.calls == []
    assert s3.puts[0]["IfNoneMatch"] == "*"
    assert s3.stored(key)["status"] == "claimed"


def test_failed_claim_is_reclaimed_with_if_match_before_tip() -> None:
    """A failed point is replaced only when the etag still matches."""
    tip = tip_of(7001)
    now = tip - timedelta(hours=1)
    key = claim_key(7001, tip, "1h")
    s3 = FakeS3()
    _seed(s3, key, "failed", now - timedelta(minutes=30), 7001, tip, "1h")
    ecs = FakeEcs()
    result = dispatch(**dispatch_kwargs(now, s3, ecs, schedule=_only(7001)))
    assert [item.point for item in result.claimed] == ["1h"]
    matched = [call for call in s3.puts if "IfMatch" in call]
    assert len(matched) == 1
    assert matched[0]["IfMatch"] == '"seed"'
    assert s3.stored(key)["status"] == "claimed"
    assert s3.stored(key)["claimed_at"] == now.isoformat()
    assert len(ecs.calls) == 1


def test_reclaim_loses_when_if_match_returns_412() -> None:
    """A second writer that changed the object keeps it. This tick does not run."""
    tip = tip_of(7001)
    now = tip - timedelta(hours=1)
    key = claim_key(7001, tip, "1h")
    s3 = FakeS3(reject_if_match=True)
    _seed(s3, key, "failed", now - timedelta(minutes=30), 7001, tip, "1h")
    ecs = FakeEcs()
    result = dispatch(**dispatch_kwargs(now, s3, ecs, schedule=_only(7001)))
    assert result.ran_task is False
    assert ecs.calls == []
    assert s3.stored(key)["status"] == "failed"


def test_stale_claimed_is_reclaimed_and_fresh_claimed_is_not() -> None:
    """Eight minutes is not stale. One second past eight minutes is."""
    tip = tip_of(7001)
    now = tip - timedelta(hours=1)
    key = claim_key(7001, tip, "1h")
    fresh = FakeS3()
    _seed(fresh, key, "claimed", now - timedelta(minutes=8), 7001, tip, "1h")
    held = dispatch(**dispatch_kwargs(now, fresh, FakeEcs(), schedule=_only(7001)))
    assert held.ran_task is False
    assert fresh.stored(key)["status"] == "claimed"

    stale = FakeS3()
    _seed(stale, key, "claimed", now - timedelta(minutes=8, seconds=1), 7001, tip, "1h")
    taken = dispatch(**dispatch_kwargs(now, stale, FakeEcs(), schedule=_only(7001)))
    assert [item.point for item in taken.claimed] == ["1h"]
    assert stale.stored(key)["claimed_at"] == now.isoformat()


def test_terminal_and_running_claims_are_not_reclaimed() -> None:
    """completed, running, missed, and superseded stay as they are before tip."""
    tip = tip_of(7001)
    now = tip - timedelta(hours=1)
    key = claim_key(7001, tip, "1h")
    for status in ("completed", "running", "missed", "superseded"):
        s3 = FakeS3()
        _seed(s3, key, status, now - timedelta(hours=2), 7001, tip, "1h")
        result = dispatch(**dispatch_kwargs(now, s3, FakeEcs(), schedule=_only(7001)))
        assert result.ran_task is False
        assert s3.stored(key)["status"] == status


def test_nothing_is_claimed_at_or_after_tip() -> None:
    """A failed object is not reclaimed once the tip has arrived."""
    tip = tip_of(7001)
    key = claim_key(7001, tip, "1h")
    for now in (tip, tip + timedelta(minutes=5)):
        s3 = FakeS3()
        _seed(s3, key, "failed", now - timedelta(hours=1), 7001, tip, "1h")
        result = dispatch(**dispatch_kwargs(now, s3, FakeEcs(), schedule=_only(7001)))
        assert result.ran_task is False
        assert s3.puts == []
        assert s3.stored(key)["status"] == "failed"


def _only(game_id: int) -> dict[str, object]:
    """The fixture document limited to one game."""
    document = schedule_document()
    games = [game for game in document["games"] if game["game_id"] == game_id]
    return {"generated_at": document["generated_at"], "games": games}


def _seed(
    s3: FakeS3,
    key: str,
    status: str,
    claimed_at: object,
    game_id: int,
    tip: object,
    point: str,
) -> None:
    body = json.dumps(
        {
            "status": status,
            "claimed_at": claimed_at.isoformat(),  # type: ignore[attr-defined]
            "game_id": game_id,
            "tip_utc": tip.isoformat(),  # type: ignore[attr-defined]
            "point": point,
        }
    ).encode("utf-8")
    s3.objects[key] = (body, '"seed"')
