#!/usr/bin/env python3
"""QA gate script - ensures PR is approved before merge."""

import json
import os
import re
import sys

_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_CODE_FENCE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE = re.compile(r"`[^`\n]*`")
_BLOCKQUOTE = re.compile(r"^\s*>.*$", re.MULTILINE)
_APPROVAL = re.compile(r"(?m)^\s*- \[[xX]\] QA approved at ([0-9a-fA-F]{40})\s*$")


def visible_body(body: str) -> str:
    """Drop hidden or quoted markdown so only a real task line can approve."""
    body = _HTML_COMMENT.sub("", body)
    body = _CODE_FENCE.sub("", body)
    body = _INLINE_CODE.sub("", body)
    return _BLOCKQUOTE.sub("", body)


def check_qa_approval(event_path: str) -> bool:
    """Check if PR has QA approval with the full head sha.

    Returns True if approved, False otherwise.
    """
    try:
        with open(event_path) as handle:
            event = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Error reading event file: {exc}", file=sys.stderr)
        return False

    pull_request = event.get("pull_request", {})
    body = pull_request.get("body") or ""
    head_sha = pull_request.get("head", {}).get("sha", "")

    if not head_sha:
        print("Error: No head SHA found in event", file=sys.stderr)
        return False

    head = head_sha.lower()
    approved = [match.lower() for match in _APPROVAL.findall(visible_body(body))]
    if head in approved:
        print("QA approved at the current head sha")
        return True

    print("QA approval missing, hidden, or not the current head sha", file=sys.stderr)
    return False


def main() -> None:
    """Run QA gate check."""
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if not event_path:
        print("Error: GITHUB_EVENT_PATH not set", file=sys.stderr)
        sys.exit(1)
    sys.exit(0 if check_qa_approval(event_path) else 1)


if __name__ == "__main__":
    main()
