import json
import os

import pytest

from odds_history import storage


def test_snapshot_path_layout(tmp_path):
    p = storage.snapshot_path(tmp_path, "basketball_nba", "2024-25", "evt1", "T-6h")
    assert p == tmp_path / "basketball_nba" / "2024-25" / "evt1" / "T-6h.json"


def test_atomic_write_leaves_no_temp_and_roundtrips(tmp_path):
    target = tmp_path / "a" / "b.json"
    storage.write_json_atomic(target, {"x": 1})
    assert json.loads(target.read_text()) == {"x": 1}
    assert [p.name for p in target.parent.iterdir()] == ["b.json"]


def test_atomic_write_failure_keeps_old_file_and_cleans_up(tmp_path, monkeypatch):
    target = tmp_path / "b.json"
    storage.write_json_atomic(target, {"v": "old"})

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        storage.write_json_atomic(target, {"v": "new"})
    assert json.loads(target.read_text()) == {"v": "old"}
    assert [p.name for p in tmp_path.iterdir()] == ["b.json"]


def _valid(event_id="evt1"):
    return {
        "schema_version": 1,
        "event_id": event_id,
        "visible_time": "2024-11-12T23:57:20Z",
        "body": {"timestamp": "2024-11-12T23:57:20Z", "data": {"id": event_id}},
    }


def test_valid_snapshot_is_recognised(tmp_path):
    p = tmp_path / "evt1" / "T-1h.json"
    storage.write_json_atomic(p, _valid())
    assert storage.read_valid_snapshot(p, "evt1")["visible_time"] == "2024-11-12T23:57:20Z"


@pytest.mark.parametrize("content", ["", "{not json", '{"schema_version": 1}', "[]"])
def test_corrupt_or_partial_files_are_not_valid(tmp_path, content):
    p = tmp_path / "evt1" / "T-1h.json"
    p.parent.mkdir(parents=True)
    p.write_text(content)
    assert storage.read_valid_snapshot(p, "evt1") is None


def test_snapshot_for_other_event_is_not_valid(tmp_path):
    p = tmp_path / "evt1" / "T-1h.json"
    storage.write_json_atomic(p, _valid("other"))
    assert storage.read_valid_snapshot(p, "evt1") is None


def test_missing_file_is_not_valid(tmp_path):
    assert storage.read_valid_snapshot(tmp_path / "nope.json", "evt1") is None
