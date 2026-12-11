#!/usr/bin/env python3
"""QA gate script - ensures PR is approved before merge."""

import json
import os
import re
import sys


def check_qa_approval(event_path: str) -> bool:
    """Check if PR has QA approval with matching sha.

    Returns True if approved, False otherwise.
    """
    try:
        with open(event_path) as f:
            event = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError) as e:
        print(f"Error reading event file: {e}", file=sys.stderr)
        return False

    pr = event.get("pull_request", {})
    body = pr.get("body") or ""
    head_sha = pr.get("head", {}).get("sha", "")

    if not head_sha:
        print("Error: No head SHA found in event", file=sys.stderr)
        return False

    pattern = r"- \[([xX])\] QA approved at ([0-9a-fA-F]{7,40})"
    match = re.search(pattern, body)

    if not match:
        print("QA approval not found or checkbox not checked", file=sys.stderr)
        return False

    checkbox = match.group(1)
    pr_sha = match.group(2).lower()
    head_sha_lower = head_sha.lower()

    if checkbox not in ["x", "X"]:
        print("QA approval checkbox not checked", file=sys.stderr)
        return False

    if pr_sha == "<sha>" or pr_sha == "sha":
        print("QA approval has placeholder SHA", file=sys.stderr)
        return False

    if not head_sha_lower.startswith(pr_sha):
        print(
            f"QA approval SHA mismatch: {pr_sha} is not a prefix of {head_sha[:12]}...",
            file=sys.stderr,
        )
        return False

    print(f"QA approved at {pr_sha} (matches {head_sha[:12]}...)")
    return True


def main():
    """Run QA gate check."""
    event_path = os.environ.get("GITHUB_EVENT_PATH")

    if not event_path:
        print("Error: GITHUB_EVENT_PATH not set", file=sys.stderr)
        sys.exit(1)

    if check_qa_approval(event_path):
        sys.exit(0)
    else:
        sys.exit(1)


if __name__ == "__main__":
    main()
