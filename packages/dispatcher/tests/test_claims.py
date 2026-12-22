"""S3 conditional claims: create, contention, and reclaim."""

from __future__ import annotations

import json
from datetime import timedelta

from dispatcher.claims import (
    AcquiredClaim,
    claim_for_run,
    claim_is_reclaimable,
    claim_key,
    mark_failed,
    record_missed,
)
from dispatcher.dispatch import dispatch
from dispatcher.plan import DuePoint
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
    assert claim_is_reclaimable("running", now - timedelta(minutes=8, seconds=1), now, tip) is True
    assert claim_is_reclaimable("running", now - timedelta(minutes=8), now, tip) is False
    assert claim_is_reclaimable("failed", now, tip, tip) is False
    assert claim_is_reclaimable("failed", now, tip + timedelta(seconds=1), tip) is False
    for status in ("completed", "missed", "superseded"):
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


def test_terminal_claims_stay_and_stale_running_can_be_reclaimed() -> None:
    """completed, missed, and superseded stay. Running older than 8 minutes can be taken."""
    tip = tip_of(7001)
    now = tip - timedelta(hours=1)
    key = claim_key(7001, tip, "1h")
    for status in ("completed", "missed", "superseded"):
        s3 = FakeS3()
        _seed(s3, key, status, now - timedelta(hours=2), 7001, tip, "1h")
        result = dispatch(**dispatch_kwargs(now, s3, FakeEcs(), schedule=_only(7001)))
        assert result.ran_task is False
        assert s3.stored(key)["status"] == status

    fresh = FakeS3()
    _seed(fresh, key, "running", now - timedelta(minutes=1), 7001, tip, "1h")
    held = dispatch(**dispatch_kwargs(now, fresh, FakeEcs(), schedule=_only(7001)))
    assert held.ran_task is False
    assert fresh.stored(key)["status"] == "running"

    stale = FakeS3()
    _seed(stale, key, "running", now - timedelta(minutes=30), 7001, tip, "1h")
    taken = dispatch(**dispatch_kwargs(now, stale, FakeEcs(), schedule=_only(7001)))
    assert [item.point for item in taken.claimed] == ["1h"]
    assert stale.stored(key)["status"] == "claimed"

    missed_key = claim_key(7001, tip, "12h")
    stranded = FakeS3()
    _seed(stranded, missed_key, "running", now - timedelta(minutes=30), 7001, tip, "12h")
    dispatch(**dispatch_kwargs(now, stranded, FakeEcs(), schedule=_only(7001)))
    assert stranded.stored(missed_key)["status"] == "missed"


def test_create_treats_409_conditional_request_conflict_as_a_lost_race() -> None:
    """HTTP 409 on If-None-Match leaves a fresh claim in place and still runs the rest."""
    now = tip_of(7001) - timedelta(hours=1)
    held = claim_key(7002, tip_of(7002), "12h")
    s3 = FakeS3(conflict_code="ConditionalRequestConflict")
    _seed(s3, held, "claimed", now - timedelta(minutes=1), 7002, tip_of(7002), "12h")
    ecs = FakeEcs()
    result = dispatch(**dispatch_kwargs(now, s3, ecs))
    assert [(item.game_id, item.point) for item in result.claimed] == [(7001, "1h")]
    assert len(ecs.calls) == 1
    assert s3.stored(held)["status"] == "claimed"
    assert s3.stored(claim_key(7001, tip_of(7001), "1h"))["status"] == "claimed"


def test_reclaim_treats_409_conditional_request_conflict_as_a_lost_race() -> None:
    """HTTP 409 on If-Match means another writer won. This tick does not run."""
    tip = tip_of(7001)
    now = tip - timedelta(hours=1)
    key = claim_key(7001, tip, "1h")
    s3 = FakeS3(conflict_code="ConditionalRequestConflict", reject_if_match=True)
    _seed(s3, key, "failed", now - timedelta(minutes=30), 7001, tip, "1h")
    point = DuePoint(game_id=7001, tip_utc=tip, point="1h", target_at=now)
    assert claim_for_run(s3, "synthetic-raw", point, now) is None
    assert s3.stored(key)["status"] == "failed"


def test_record_missed_and_mark_failed_treat_409_as_a_lost_race() -> None:
    """A 409 while recording missed or releasing a claim does not raise."""
    tip = tip_of(7001)
    now = tip - timedelta(hours=2)
    missed_key = claim_key(7001, tip, "12h")
    s3 = FakeS3(conflict_code="ConditionalRequestConflict")
    _seed(s3, missed_key, "completed", now - timedelta(hours=1), 7001, tip, "12h")
    point = DuePoint(game_id=7001, tip_utc=tip, point="12h", target_at=tip - timedelta(hours=12))
    assert record_missed(s3, "synthetic-raw", point, now) is False
    assert s3.stored(missed_key)["status"] == "completed"

    release = FakeS3(conflict_code="ConditionalRequestConflict", reject_if_match=True)
    run_key = claim_key(7001, tip, "3h")
    _seed(release, run_key, "claimed", now, 7001, tip, "3h")
    acquired = AcquiredClaim(
        point=DuePoint(game_id=7001, tip_utc=tip, point="3h", target_at=now),
        key=run_key,
        etag='"seed"',
    )
    mark_failed(release, "synthetic-raw", acquired, now)
    assert release.stored(run_key)["status"] == "claimed"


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
