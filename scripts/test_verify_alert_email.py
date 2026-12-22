"""Alert-email verification stays dry-run unless a live publish is requested."""

from __future__ import annotations

from typing import Any

import pytest


class FakeSns:
    """In-memory SNS stand-in. Records publishes and never talks to AWS."""

    def __init__(
        self,
        subscriptions: list[dict[str, str]] | None = None,
        topic_arn: str = "arn:aws:sns:us-east-1:031976263011:sports-lab-alerts",
    ) -> None:
        self.topic_arn = topic_arn
        self.subscriptions = subscriptions or []
        self.published: list[dict[str, Any]] = []
        self.list_calls = 0

    def list_subscriptions_by_topic(self, TopicArn: str) -> dict[str, Any]:
        self.list_calls += 1
        assert TopicArn == self.topic_arn
        return {"Subscriptions": list(self.subscriptions)}

    def publish(self, **kwargs: Any) -> dict[str, str]:
        self.published.append(kwargs)
        return {"MessageId": "msg-test"}


def test_dry_run_lists_subscriptions_and_does_not_publish() -> None:
    from verify_alert_email import verify_alert_email

    client = FakeSns(
        subscriptions=[
            {
                "Protocol": "email",
                "Endpoint": "alerts@example.com",
                "SubscriptionArn": "arn:aws:sns:us-east-1:031976263011:sports-lab-alerts:sub",
            }
        ]
    )
    result = verify_alert_email(
        client,
        topic_arn=client.topic_arn,
        expected_email="alerts@example.com",
        publish_test=False,
    )
    assert result.ok is True
    assert result.published is False
    assert client.published == []
    assert client.list_calls == 1
    assert "alerts@example.com" in result.confirmed_emails


def test_pending_subscription_is_not_treated_as_confirmed() -> None:
    from verify_alert_email import verify_alert_email

    client = FakeSns(
        subscriptions=[
            {
                "Protocol": "email",
                "Endpoint": "alerts@example.com",
                "SubscriptionArn": "PendingConfirmation",
            }
        ]
    )
    result = verify_alert_email(
        client,
        topic_arn=client.topic_arn,
        expected_email="alerts@example.com",
        publish_test=False,
    )
    assert result.ok is False
    assert result.published is False
    assert client.published == []
    assert result.pending_emails == ["alerts@example.com"]


def test_missing_subscription_fails_without_publishing() -> None:
    from verify_alert_email import verify_alert_email

    client = FakeSns(subscriptions=[])
    result = verify_alert_email(
        client,
        topic_arn=client.topic_arn,
        expected_email="alerts@example.com",
        publish_test=False,
    )
    assert result.ok is False
    assert client.published == []


def test_publish_test_requires_explicit_flag_and_labels_the_message() -> None:
    from verify_alert_email import TEST_SUBJECT, verify_alert_email

    client = FakeSns(
        subscriptions=[
            {
                "Protocol": "email",
                "Endpoint": "alerts@example.com",
                "SubscriptionArn": "arn:aws:sns:us-east-1:031976263011:sports-lab-alerts:sub",
            }
        ]
    )
    refused = verify_alert_email(
        client,
        topic_arn=client.topic_arn,
        expected_email="alerts@example.com",
        publish_test=True,
        confirm_send=False,
    )
    assert refused.ok is False
    assert client.published == []

    sent = verify_alert_email(
        client,
        topic_arn=client.topic_arn,
        expected_email="alerts@example.com",
        publish_test=True,
        confirm_send=True,
    )
    assert sent.ok is True
    assert sent.published is True
    assert len(client.published) == 1
    payload = client.published[0]
    assert payload["TopicArn"] == client.topic_arn
    assert payload["Subject"] == TEST_SUBJECT
    assert "TEST" in payload["Subject"]
    assert "TEST" in payload["Message"]
    assert "not a pipeline failure" in payload["Message"].lower()


def test_cli_defaults_to_dry_run(monkeypatch: pytest.MonkeyPatch) -> None:
    from verify_alert_email import main

    client = FakeSns(
        subscriptions=[
            {
                "Protocol": "email",
                "Endpoint": "alerts@example.com",
                "SubscriptionArn": "arn:aws:sns:us-east-1:031976263011:sports-lab-alerts:sub",
            }
        ]
    )
    monkeypatch.setattr("verify_alert_email.sns_client", lambda region: client)
    code = main(
        [
            "--topic-arn",
            client.topic_arn,
            "--expected-email",
            "alerts@example.com",
        ]
    )
    assert code == 0
    assert client.published == []
