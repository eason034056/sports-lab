"""One Fargate RunTask per tick, and no call when nothing was claimed."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from dispatcher.claims import claim_key
from dispatcher.dispatch import dispatch
from dispatcher.fargate import run_snapshot_batch
from dispatcher.plan import DuePoint
from schedule_fixture import FakeEcs, FakeS3, dispatch_kwargs, schedule_document, tip_of


def test_two_due_games_share_one_run_task() -> None:
    """Every point claimed in this tick is one batch on a single RunTask call."""
    now = tip_of(7001) - timedelta(hours=1)
    s3 = FakeS3()
    ecs = FakeEcs()
    result = dispatch(**dispatch_kwargs(now, s3, ecs))
    assert result.ran_task is True
    assert [(item.game_id, item.point) for item in result.claimed] == [
        (7001, "1h"),
        (7002, "12h"),
    ]
    assert ecs.calls and len(ecs.calls) == 1
    call = ecs.calls[0]
    assert call["cluster"] == "sports-lab"
    assert call["taskDefinition"] == "snapshot"
    assert call["launchType"] == "FARGATE"
    network = call["networkConfiguration"]["awsvpcConfiguration"]
    assert network["assignPublicIp"] == "ENABLED"
    assert network["subnets"] == ["subnet-a"]
    assert network["securityGroups"] == ["sg-a"]
    overrides = call["overrides"]["containerOverrides"]
    assert len(overrides) == 1
    assert overrides[0]["name"] == "snapshot"
    env = {item["name"]: item["value"] for item in overrides[0]["environment"]}
    batch = json.loads(env["SNAPSHOT_BATCH"])
    assert [(item["game_id"], item["point"]) for item in batch["items"]] == [
        (7001, "1h"),
        (7002, "12h"),
    ]
    assert batch["items"][0]["claim_key"] == claim_key(7001, tip_of(7001), "1h")


def test_no_run_task_when_nothing_is_due() -> None:
    """Before the first 12h opening the tick does not call RunTask."""
    now = datetime.fromisoformat(schedule_document()["generated_at"])
    ecs = FakeEcs()
    result = dispatch(**dispatch_kwargs(now, FakeS3(), ecs))
    assert result.ran_task is False
    assert result.claimed == ()
    assert result.missed == ()
    assert ecs.calls == []


def test_missed_points_are_not_backfilled_on_the_next_tick() -> None:
    """A later opening runs alone. Earlier due points stay missed and are not started."""
    tip = tip_of(7001)
    s3 = FakeS3()
    first = FakeEcs()
    dispatch(**dispatch_kwargs(tip - timedelta(hours=2), s3, first, schedule=_only(7001)))
    assert len(first.calls) == 1
    second = FakeEcs()
    later = tip - timedelta(minutes=30)
    result = dispatch(**dispatch_kwargs(later, s3, second, schedule=_only(7001)))
    assert [(item.game_id, item.point) for item in result.claimed] == [(7001, "1h")]
    assert len(second.calls) == 1
    batch = json.loads(
        second.calls[0]["overrides"]["containerOverrides"][0]["environment"][0]["value"]
    )
    assert [item["point"] for item in batch["items"]] == ["1h"]
    for point in ("12h", "6h", "3h"):
        assert s3.stored(claim_key(7001, tip, point))["status"] == "missed"


def test_run_task_failure_marks_the_new_claims_failed() -> None:
    """A RunTask error releases the claims so the next tick can reclaim them."""
    tip = tip_of(7001)
    now = tip - timedelta(hours=12)
    s3 = FakeS3()
    ecs = FakeEcs(error=RuntimeError("RunTask failed"))
    with pytest.raises(RuntimeError, match="RunTask failed"):
        dispatch(**dispatch_kwargs(now, s3, ecs, schedule=_only(7001)))
    key = claim_key(7001, tip, "12h")
    assert s3.stored(key)["status"] == "failed"
    retry = FakeEcs()
    result = dispatch(
        **dispatch_kwargs(now + timedelta(minutes=1), s3, retry, schedule=_only(7001))
    )
    assert [item.point for item in result.claimed] == ["12h"]
    assert len(retry.calls) == 1


def test_run_task_capacity_failure_is_not_success() -> None:
    """An HTTP 200 with failures and no tasks is a failed placement."""
    item = DuePoint(
        game_id=7001,
        tip_utc=tip_of(7001),
        point="1h",
        target_at=tip_of(7001) - timedelta(hours=1),
    )
    ecs = FakeEcs(response={"tasks": [], "failures": [{"reason": "RESOURCE:CPU"}]})
    with pytest.raises(RuntimeError, match="RESOURCE:CPU"):
        run_snapshot_batch(
            ecs,
            cluster="sports-lab",
            task_definition="snapshot",
            container_name="snapshot",
            subnets=("subnet-a",),
            security_groups=("sg-a",),
            assign_public_ip="ENABLED",
            items=(item,),
        )
    empty = FakeEcs(response={"tasks": [], "failures": []})
    with pytest.raises(RuntimeError, match="no task"):
        run_snapshot_batch(
            empty,
            cluster="sports-lab",
            task_definition="snapshot",
            container_name="snapshot",
            subnets=("subnet-a",),
            security_groups=("sg-a",),
            assign_public_ip="ENABLED",
            items=(item,),
        )


def test_run_task_capacity_failure_marks_the_new_claims_failed() -> None:
    """A placement failure releases the claims so the next tick can reclaim them."""
    tip = tip_of(7001)
    now = tip - timedelta(hours=12)
    s3 = FakeS3()
    ecs = FakeEcs(response={"tasks": [], "failures": [{"reason": "RESOURCE:CPU"}]})
    with pytest.raises(RuntimeError, match="RESOURCE:CPU"):
        dispatch(**dispatch_kwargs(now, s3, ecs, schedule=_only(7001)))
    assert s3.stored(claim_key(7001, tip, "12h"))["status"] == "failed"


def test_mark_failed_continues_after_one_claim_and_keeps_the_run_task_error() -> None:
    """One rollback error does not skip the remaining claims or hide RunTask's error."""
    now = tip_of(7001) - timedelta(hours=1)
    first = claim_key(7001, tip_of(7001), "1h")
    second = claim_key(7002, tip_of(7002), "12h")
    s3 = FakeS3(fail_failed_keys=frozenset({first}))
    ecs = FakeEcs(error=RuntimeError("RunTask failed"))
    with pytest.raises(RuntimeError, match="RunTask failed"):
        dispatch(**dispatch_kwargs(now, s3, ecs))
    assert s3.stored(first)["status"] == "claimed"
    assert s3.stored(second)["status"] == "failed"


def _only(game_id: int) -> dict[str, object]:
    document = schedule_document()
    games = [game for game in document["games"] if game["game_id"] == game_id]
    return {"generated_at": document["generated_at"], "games": games}


def _metric_lines(output: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in output.splitlines() if line.startswith("{")]


def test_a_missed_point_sends_one_metric_and_later_ticks_send_none(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CloudWatch counts each lost point once, not on every tick until tip."""
    now = tip_of(7001) - timedelta(hours=1)
    s3 = FakeS3()
    first = dispatch(**dispatch_kwargs(now, s3, FakeEcs()))
    missed = [(item.game_id, item.point) for item in first.missed]
    assert missed == [(7001, "12h"), (7001, "6h"), (7001, "3h")]
    assert _metric_lines(capsys.readouterr().out) == [
        {
            "_aws": {
                "Timestamp": int(now.timestamp() * 1000),
                "CloudWatchMetrics": [
                    {
                        "Namespace": "SportsLab/Pipelines",
                        "Dimensions": [[]],
                        "Metrics": [{"Name": "MissedPoints", "Unit": "Count"}],
                    }
                ],
            },
            "MissedPoints": 3,
            "points": ["7001/12h", "7001/6h", "7001/3h"],
        }
    ]
    second = dispatch(**dispatch_kwargs(now + timedelta(minutes=5), s3, FakeEcs()))
    assert second.missed == ()
    assert _metric_lines(capsys.readouterr().out) == []


def test_missed_points_are_reported_even_when_the_task_does_not_start(
    capsys: pytest.CaptureFixture[str],
) -> None:
    now = tip_of(7001) - timedelta(hours=1)
    kwargs = dispatch_kwargs(now, FakeS3(), FakeEcs())
    kwargs["ecs"] = _BrokenEcs()
    with pytest.raises(RuntimeError, match="no capacity"):
        dispatch(**kwargs)
    assert [line["MissedPoints"] for line in _metric_lines(capsys.readouterr().out)] == [3]


def test_a_tick_on_time_sends_no_missed_metric(capsys: pytest.CaptureFixture[str]) -> None:
    now = tip_of(7001) - timedelta(hours=12)
    dispatch(**dispatch_kwargs(now, FakeS3(), FakeEcs()))
    assert _metric_lines(capsys.readouterr().out) == []


class _BrokenEcs:
    def run_task(self, **kwargs: object) -> dict[str, object]:
        raise RuntimeError("no capacity")
