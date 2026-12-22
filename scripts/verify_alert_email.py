#!/usr/bin/env python3
"""Check the sports-lab alert SNS email subscription.

The default run is a dry run: it lists subscriptions and never publishes.
A labeled test message is sent only when both ``--publish-test`` and
``--confirm-send`` are passed. Tests inject a fake SNS client.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

TEST_SUBJECT = "TEST sports-lab alert email"
TEST_MESSAGE = (
    "TEST sports-lab alert email. This is a delivery check, not a pipeline failure. "
    "If you received this message, SNS email delivery for sports-lab-alerts works."
)
DEFAULT_REGION = "us-east-1"


@dataclass
class VerifyResult:
    """Outcome of one subscription check."""

    ok: bool
    published: bool
    confirmed_emails: list[str] = field(default_factory=list)
    pending_emails: list[str] = field(default_factory=list)
    detail: str = ""


def sns_client(region: str) -> Any:
    """Build a live SNS client. Tests replace this function."""
    import boto3

    return boto3.client("sns", region_name=region)


def verify_alert_email(
    client: Any,
    *,
    topic_arn: str,
    expected_email: str,
    publish_test: bool = False,
    confirm_send: bool = False,
) -> VerifyResult:
    """List topic subscriptions and optionally publish one labeled test alert."""
    response = client.list_subscriptions_by_topic(TopicArn=topic_arn)
    confirmed: list[str] = []
    pending: list[str] = []
    for item in response.get("Subscriptions", []):
        if item.get("Protocol") != "email":
            continue
        endpoint = str(item.get("Endpoint", "")).strip()
        subscription_arn = str(item.get("SubscriptionArn", "")).strip()
        if not endpoint:
            continue
        if subscription_arn in {"", "PendingConfirmation", "Deleted"}:
            pending.append(endpoint)
        else:
            confirmed.append(endpoint)

    expected = expected_email.strip()
    if expected in pending:
        return VerifyResult(
            ok=False,
            published=False,
            confirmed_emails=confirmed,
            pending_emails=pending,
            detail=f"{expected} is pending confirmation",
        )
    if expected not in confirmed:
        return VerifyResult(
            ok=False,
            published=False,
            confirmed_emails=confirmed,
            pending_emails=pending,
            detail=f"{expected} is not a confirmed email subscription",
        )
    if not publish_test:
        return VerifyResult(
            ok=True,
            published=False,
            confirmed_emails=confirmed,
            pending_emails=pending,
            detail="dry run: subscription confirmed, no message published",
        )
    if not confirm_send:
        return VerifyResult(
            ok=False,
            published=False,
            confirmed_emails=confirmed,
            pending_emails=pending,
            detail="refusing to publish without --confirm-send",
        )
    client.publish(TopicArn=topic_arn, Subject=TEST_SUBJECT, Message=TEST_MESSAGE)
    return VerifyResult(
        ok=True,
        published=True,
        confirmed_emails=confirmed,
        pending_emails=pending,
        detail="published labeled TEST alert",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the verification CLI."""
    parser = argparse.ArgumentParser(prog="verify_alert_email")
    parser.add_argument("--topic-arn", required=True, help="SNS topic ARN for sports-lab-alerts")
    parser.add_argument(
        "--expected-email",
        required=True,
        help="email address that must be subscribed",
    )
    parser.add_argument("--region", default=DEFAULT_REGION)
    parser.add_argument(
        "--publish-test",
        action="store_true",
        help="publish one labeled TEST alert after the subscription check",
    )
    parser.add_argument(
        "--confirm-send",
        action="store_true",
        help="required together with --publish-test before any email is sent",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the dry-run check, or publish when both send flags are set."""
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    result = verify_alert_email(
        sns_client(args.region),
        topic_arn=args.topic_arn,
        expected_email=args.expected_email,
        publish_test=args.publish_test,
        confirm_send=args.confirm_send,
    )
    stream = sys.stdout if result.ok else sys.stderr
    print(result.detail, file=stream)
    if result.confirmed_emails:
        print("confirmed: " + ", ".join(result.confirmed_emails), file=stream)
    if result.pending_emails:
        print("pending: " + ", ".join(result.pending_emails), file=stream)
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
