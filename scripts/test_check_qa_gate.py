"""Tests for check_qa_gate.py script - written test-first."""

import json
import tempfile
from pathlib import Path

import pytest


def test_passes_when_qa_approved_exact_match(tmp_path):
    """QA gate passes when body has checked box with exact sha match."""
    from check_qa_gate import check_qa_approval

    event_file = tmp_path / "event.json"
    event_data = {
        "pull_request": {
            "body": "## Changes\nSome changes\n\n- [x] QA approved at abc1234\n",
            "head": {"sha": "abc1234567890abcdef1234567890abcdef1234"},
        }
    }
    event_file.write_text(json.dumps(event_data))

    result = check_qa_approval(str(event_file))
    assert result is True


def test_passes_when_qa_approved_prefix_match(tmp_path):
    """QA gate passes when body sha is a prefix of head sha."""
    from check_qa_gate import check_qa_approval

    event_file = tmp_path / "event.json"
    event_data = {
        "pull_request": {
            "body": "- [x] QA approved at abc1234567\n",
            "head": {"sha": "abc1234567890abcdef1234567890abcdef1234"},
        }
    }
    event_file.write_text(json.dumps(event_data))

    result = check_qa_approval(str(event_file))
    assert result is True


def test_passes_case_insensitive_uppercase_x(tmp_path):
    """QA gate passes with uppercase [X] checkbox."""
    from check_qa_gate import check_qa_approval

    event_file = tmp_path / "event.json"
    event_data = {
        "pull_request": {
            "body": "- [X] QA approved at abc1234\n",
            "head": {"sha": "abc1234567890abcdef1234567890abcdef1234"},
        }
    }
    event_file.write_text(json.dumps(event_data))

    result = check_qa_approval(str(event_file))
    assert result is True


def test_passes_case_insensitive_sha(tmp_path):
    """QA gate passes with case-insensitive sha match."""
    from check_qa_gate import check_qa_approval

    event_file = tmp_path / "event.json"
    event_data = {
        "pull_request": {
            "body": "- [x] QA approved at ABC1234\n",
            "head": {"sha": "abc1234567890abcdef1234567890abcdef1234"},
        }
    }
    event_file.write_text(json.dumps(event_data))

    result = check_qa_approval(str(event_file))
    assert result is True


def test_passes_with_full_sha(tmp_path):
    """QA gate passes when body has full 40-char sha."""
    from check_qa_gate import check_qa_approval

    event_file = tmp_path / "event.json"
    full_sha = "abc1234567890abcdef1234567890abcdef1234"
    event_data = {
        "pull_request": {
            "body": f"- [x] QA approved at {full_sha}\n",
            "head": {"sha": full_sha},
        }
    }
    event_file.write_text(json.dumps(event_data))

    result = check_qa_approval(str(event_file))
    assert result is True


def test_fails_when_box_unchecked(tmp_path):
    """QA gate fails when checkbox is unchecked."""
    from check_qa_gate import check_qa_approval

    event_file = tmp_path / "event.json"
    event_data = {
        "pull_request": {
            "body": "- [ ] QA approved at abc1234\n",
            "head": {"sha": "abc1234567890abcdef1234567890abcdef1234"},
        }
    }
    event_file.write_text(json.dumps(event_data))

    result = check_qa_approval(str(event_file))
    assert result is False


def test_fails_when_box_missing(tmp_path):
    """QA gate fails when QA approval line is missing."""
    from check_qa_gate import check_qa_approval

    event_file = tmp_path / "event.json"
    event_data = {
        "pull_request": {
            "body": "## Changes\nSome changes\n\n- [x] Tests written\n",
            "head": {"sha": "abc1234567890abcdef1234567890abcdef1234"},
        }
    }
    event_file.write_text(json.dumps(event_data))

    result = check_qa_approval(str(event_file))
    assert result is False


def test_fails_when_sha_is_placeholder(tmp_path):
    """QA gate fails when sha is a placeholder like <sha>."""
    from check_qa_gate import check_qa_approval

    event_file = tmp_path / "event.json"
    event_data = {
        "pull_request": {
            "body": "- [x] QA approved at <sha>\n",
            "head": {"sha": "abc1234567890abcdef1234567890abcdef1234"},
        }
    }
    event_file.write_text(json.dumps(event_data))

    result = check_qa_approval(str(event_file))
    assert result is False


def test_fails_when_sha_doesnt_match(tmp_path):
    """QA gate fails when sha doesn't match head."""
    from check_qa_gate import check_qa_approval

    event_file = tmp_path / "event.json"
    event_data = {
        "pull_request": {
            "body": "- [x] QA approved at xyz9876\n",
            "head": {"sha": "abc1234567890abcdef1234567890abcdef1234"},
        }
    }
    event_file.write_text(json.dumps(event_data))

    result = check_qa_approval(str(event_file))
    assert result is False


def test_fails_when_sha_too_short(tmp_path):
    """QA gate fails when sha is too short (less than 7 chars)."""
    from check_qa_gate import check_qa_approval

    event_file = tmp_path / "event.json"
    event_data = {
        "pull_request": {
            "body": "- [x] QA approved at abc123\n",
            "head": {"sha": "abc1234567890abcdef1234567890abcdef1234"},
        }
    }
    event_file.write_text(json.dumps(event_data))

    result = check_qa_approval(str(event_file))
    assert result is False


def test_fails_when_sha_not_hex(tmp_path):
    """QA gate fails when sha contains non-hex characters."""
    from check_qa_gate import check_qa_approval

    event_file = tmp_path / "event.json"
    event_data = {
        "pull_request": {
            "body": "- [x] QA approved at abcdefg1234\n",
            "head": {"sha": "abc1234567890abcdef1234567890abcdef1234"},
        }
    }
    event_file.write_text(json.dumps(event_data))

    result = check_qa_approval(str(event_file))
    assert result is False


def test_fails_on_empty_body(tmp_path):
    """QA gate fails when PR body is empty."""
    from check_qa_gate import check_qa_approval

    event_file = tmp_path / "event.json"
    event_data = {
        "pull_request": {
            "body": "",
            "head": {"sha": "abc1234567890abcdef1234567890abcdef1234"},
        }
    }
    event_file.write_text(json.dumps(event_data))

    result = check_qa_approval(str(event_file))
    assert result is False


def test_fails_on_null_body(tmp_path):
    """QA gate fails when PR body is null."""
    from check_qa_gate import check_qa_approval

    event_file = tmp_path / "event.json"
    event_data = {
        "pull_request": {
            "body": None,
            "head": {"sha": "abc1234567890abcdef1234567890abcdef1234"},
        }
    }
    event_file.write_text(json.dumps(event_data))

    result = check_qa_approval(str(event_file))
    assert result is False
