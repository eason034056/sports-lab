"""CloudWatch alarms and the alert SNS topic for pipeline failures.

These checks synthesize SportsLabProd. They do not call AWS.
"""

from __future__ import annotations

import json
from typing import Any

from aws_cdk import assertions

ALERT_TOPIC_NAME = "sports-lab-alerts"
PIPELINE_NAMESPACE = "SportsLab/Pipelines"
DEFAULT_ALERT_EMAIL = "alerts@example.com"
DISPATCHER_FUNCTION = "sports-lab-snapshot-dispatcher"


def synthesize(context: dict[str, str] | None = None) -> assertions.Template:
    """Synthesize the production stack and return its CloudFormation template."""
    from infra.stack import create_app

    app = create_app(context)
    stack = app.node.find_child("SportsLabProd")
    return assertions.Template.from_stack(stack)


def resources(template: assertions.Template) -> dict[str, Any]:
    """Return the template Resources map."""
    return template.to_json()["Resources"]


def of_type(res: dict[str, Any], type_name: str) -> dict[str, Any]:
    """Return resources of one CloudFormation type, keyed by logical id."""
    return {key: value for key, value in res.items() if value["Type"] == type_name}


def ref_id(value: Any) -> str | None:
    """Return the logical id from a Ref or Fn::GetAtt value."""
    if isinstance(value, dict) and isinstance(value.get("Ref"), str):
        return value["Ref"]
    if isinstance(value, dict) and isinstance(value.get("Fn::GetAtt"), list):
        target = value["Fn::GetAtt"]
        if target and isinstance(target[0], str):
            return target[0]
    return None


def alert_topic_id(res: dict[str, Any]) -> str:
    """Return the logical id of the pipeline alert topic."""
    topics = of_type(res, "AWS::SNS::Topic")
    matches = [
        logical_id
        for logical_id, resource in topics.items()
        if resource["Properties"].get("TopicName") == ALERT_TOPIC_NAME
    ]
    assert len(matches) == 1
    return matches[0]


def alarm_actions_include_topic(alarm: dict[str, Any], topic_id: str) -> bool:
    """Return whether an alarm publishes ALARM state to the alert topic."""
    actions = alarm["Properties"].get("AlarmActions") or []
    return any(ref_id(action) == topic_id for action in actions)


def test_alert_topic_emails_the_alert_address() -> None:
    """One SNS topic receives pipeline alarms and emails the configured address."""
    res = resources(synthesize())
    topic_id = alert_topic_id(res)
    subscriptions = list(of_type(res, "AWS::SNS::Subscription").values())
    email_subs = [
        item
        for item in subscriptions
        if item["Properties"].get("Protocol") == "email"
        and ref_id(item["Properties"].get("TopicArn")) == topic_id
    ]
    assert len(email_subs) == 1
    assert email_subs[0]["Properties"]["Endpoint"] == DEFAULT_ALERT_EMAIL


def test_alert_email_override_reaches_the_sns_subscription() -> None:
    """The alertEmail context value is the SNS email endpoint."""
    res = resources(synthesize({"alertEmail": "ops@example.com"}))
    topic_id = alert_topic_id(res)
    endpoints = [
        item["Properties"]["Endpoint"]
        for item in of_type(res, "AWS::SNS::Subscription").values()
        if item["Properties"].get("Protocol") == "email"
        and ref_id(item["Properties"].get("TopicArn")) == topic_id
    ]
    assert endpoints == ["ops@example.com"]


def test_dispatcher_lambda_alarms_cover_errors_and_throttles() -> None:
    """Snapshot dispatcher failures alarm on Lambda Errors and Throttles."""
    res = resources(synthesize())
    topic_id = alert_topic_id(res)
    alarms = list(of_type(res, "AWS::CloudWatch::Alarm").values())
    by_metric = {
        (alarm["Properties"].get("Namespace"), alarm["Properties"].get("MetricName")): alarm
        for alarm in alarms
    }
    for metric_name in ("Errors", "Throttles"):
        alarm = by_metric[("AWS/Lambda", metric_name)]
        dimensions = {
            item["Name"]: item["Value"] for item in alarm["Properties"].get("Dimensions", [])
        }
        function_name = dimensions.get("FunctionName")
        function_id = ref_id(function_name)
        if function_id:
            assert res[function_id]["Properties"]["FunctionName"] == DISPATCHER_FUNCTION
        else:
            assert function_name == DISPATCHER_FUNCTION
        assert alarm_actions_include_topic(alarm, topic_id)
        assert alarm["Properties"]["ComparisonOperator"] == "GreaterThanOrEqualToThreshold"
        assert float(alarm["Properties"]["Threshold"]) == 1
        assert alarm["Properties"].get("TreatMissingData") == "notBreaching"


def test_dispatcher_schedule_failed_invocations_alarm() -> None:
    """A failed EventBridge invoke of the dispatcher Lambda raises an alarm."""
    res = resources(synthesize())
    topic_id = alert_topic_id(res)
    alarms = [
        alarm
        for alarm in of_type(res, "AWS::CloudWatch::Alarm").values()
        if alarm["Properties"].get("Namespace") == "AWS/Events"
        and alarm["Properties"].get("MetricName") == "FailedInvocations"
    ]
    assert len(alarms) == 2
    for alarm in alarms:
        assert alarm_actions_include_topic(alarm, topic_id)


def _alarm(res: dict[str, Any], metric_name: str) -> dict[str, Any]:
    """Return the properties of the one alarm that reads ``metric_name``."""
    found = [
        alarm["Properties"]
        for alarm in of_type(res, "AWS::CloudWatch::Alarm").values()
        if metric_name in _metric_names(alarm)
    ]
    assert len(found) == 1
    assert alarm_actions_include_topic({"Properties": found[0]}, alert_topic_id(res))
    return found[0]


def _metric_names(alarm: dict[str, Any]) -> set[str]:
    props = alarm["Properties"]
    queries = [query.get("MetricStat", {}).get("Metric", {}) for query in props.get("Metrics", [])]
    return {metric["MetricName"] for metric in [props, *queries] if "MetricName" in metric}


def _daily_filter(res: dict[str, Any]) -> dict[str, Any]:
    filters = list(of_type(res, "AWS::Logs::MetricFilter").values())
    assert len(filters) == 1
    return filters[0]["Properties"]


def test_every_custom_metric_alarm_has_something_that_sends_the_metric() -> None:
    """An alarm on a metric nobody sends stays OK forever and hides the failure."""
    from dispatcher.metrics import MISSED_POINTS, NAMESPACE

    res = resources(synthesize())
    alarmed = set()
    for alarm in of_type(res, "AWS::CloudWatch::Alarm").values():
        if PIPELINE_NAMESPACE in json.dumps(alarm):
            alarmed |= _metric_names(alarm)
    counted = _daily_filter(res)["MetricTransformations"][0]
    assert NAMESPACE == counted["MetricNamespace"] == PIPELINE_NAMESPACE
    assert alarmed == {MISSED_POINTS, counted["MetricName"]}


def test_the_daily_success_line_is_what_the_filter_counts() -> None:
    from dispatcher.daily_job import DAILY_OK

    res = resources(synthesize())
    counted = _daily_filter(res)
    log_group = res[ref_id(counted["LogGroupName"])]["Properties"]
    assert log_group["LogGroupName"] == "/ecs/sports-lab-snapshot"
    assert counted["FilterPattern"] == f'"{DAILY_OK}"'
    assert counted["MetricTransformations"][0]["MetricValue"] == "1"


def test_one_skipped_daily_run_alarms_and_a_normal_day_does_not() -> None:
    """The window is longer than the longest normal gap and shorter than a gap with one run lost."""
    res = resources(synthesize())
    alarm = _alarm(res, "DailyJobSucceeded")
    window = alarm["EvaluationPeriods"]
    periods = {query["MetricStat"]["Period"] for query in alarm["Metrics"] if "MetricStat" in query}
    assert periods == {3600}
    crons = [
        rule["Properties"].get("ScheduleExpression", "")
        for rule in of_type(res, "AWS::Events::Rule").values()
    ]
    first, second = next(
        [int(hour) for hour in cron.split()[1].split(",")] for cron in crons if "6,13" in cron
    )
    longest_normal_gap = max(second - first, 24 - (second - first))
    assert longest_normal_gap + 1 < window < 24
    assert alarm.get("DatapointsToAlarm", window) == window


def test_silence_counts_as_a_failure() -> None:
    """No data means nobody ran, so both silence alarms treat it as breaching."""
    res = resources(synthesize())
    daily = _alarm(res, "DailyJobSucceeded")
    assert any("FILL" in query.get("Expression", "") for query in daily["Metrics"])
    dispatcher = _alarm(res, "Invocations")
    assert dispatcher["Namespace"] == "AWS/Lambda"
    assert dispatcher["Statistic"] == "Sum"
    assert dispatcher["Period"] * dispatcher["EvaluationPeriods"] == 15 * 60
    for alarm in (daily, dispatcher):
        assert alarm["ComparisonOperator"] == "LessThanThreshold"
        assert alarm["Threshold"] == 1
        assert alarm["TreatMissingData"] == "breaching"


def test_a_missed_snapshot_point_alarms() -> None:
    alarm = _alarm(resources(synthesize()), "MissedPoints")
    assert "Dimensions" not in alarm
    assert alarm["Statistic"] == "Sum"
    assert alarm["ComparisonOperator"] == "GreaterThanOrEqualToThreshold"
    assert alarm["Threshold"] == 1
    assert alarm["TreatMissingData"] == "notBreaching"


def test_the_task_knows_the_public_site_it_has_to_check() -> None:
    res = resources(synthesize())
    [task] = [
        task
        for task in of_type(res, "AWS::ECS::TaskDefinition").values()
        if task["Properties"]["Family"] == "sports-lab-snapshot"
    ]
    environment = {
        item["Name"]: item["Value"]
        for item in task["Properties"]["ContainerDefinitions"][0]["Environment"]
    }
    scheme, domain = environment["SITE_URL"]["Fn::Join"][1]
    assert scheme == "https://"
    assert res[ref_id(domain)]["Type"] == "AWS::CloudFront::Distribution"
    assert domain["Fn::GetAtt"][1] == "DomainName"


def test_snapshot_recorder_stop_rule_publishes_to_the_alert_topic() -> None:
    """A stopped snapshot Fargate task with a non-zero exit notifies the alert topic."""
    res = resources(synthesize())
    topic_id = alert_topic_id(res)
    cluster_id = next(iter(of_type(res, "AWS::ECS::Cluster")))
    matches = []
    for rule in of_type(res, "AWS::Events::Rule").values():
        pattern = rule["Properties"].get("EventPattern") or {}
        rendered = json.dumps(pattern)
        if "aws.ecs" not in rendered or "ECS Task State Change" not in rendered:
            continue
        matches.append(rule)
        assert cluster_id in rendered
        targets = rule["Properties"].get("Targets") or []
        assert any(ref_id(target.get("Arn")) == topic_id for target in targets)
    assert len(matches) == 1


def _statement_list(statement: Any) -> list[dict[str, Any]]:
    """Normalize a policy Statement value to a list of statements."""
    if isinstance(statement, list):
        return [item for item in statement if isinstance(item, dict)]
    if isinstance(statement, dict):
        return [statement]
    return []


def _as_list(value: Any) -> list[Any]:
    """Return value as a list."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _service_principals(statement: dict[str, Any]) -> set[str]:
    """Return service principals named on a policy statement."""
    principal = statement.get("Principal") or {}
    if isinstance(principal, str):
        return {principal}
    services = principal.get("Service") if isinstance(principal, dict) else None
    return {str(item) for item in _as_list(services)}


def test_alert_topic_policy_allows_events_and_cloudwatch_publish() -> None:
    """The alert topic policy lets EventBridge and CloudWatch publish."""
    res = resources(synthesize())
    topic_id = alert_topic_id(res)
    policies = [
        resource
        for resource in of_type(res, "AWS::SNS::TopicPolicy").values()
        if any(
            ref_id(topic) == topic_id for topic in _as_list(resource["Properties"].get("Topics"))
        )
    ]
    assert len(policies) == 1
    publishers: set[str] = set()
    for statement in _statement_list(policies[0]["Properties"]["PolicyDocument"]["Statement"]):
        if statement.get("Effect", "Allow") != "Allow":
            continue
        actions = {str(action) for action in _as_list(statement.get("Action"))}
        if "sns:Publish" not in actions and "SNS:Publish" not in actions:
            continue
        publishers.update(_service_principals(statement))
    assert "events.amazonaws.com" in publishers
    assert "cloudwatch.amazonaws.com" in publishers


def test_alert_resources_do_not_replace_stateful_logical_ids() -> None:
    """RDS, buckets, VPC, and the monthly budget keep their existing logical ids."""
    res = resources(synthesize())
    assert res["Postgres9DC8BB04"]["Type"] == "AWS::RDS::DBInstance"
    assert res["RawBucket0C3EE094"]["Type"] == "AWS::S3::Bucket"
    assert res["ModelsBucketA3610ED4"]["Type"] == "AWS::S3::Bucket"
    assert res["PublicDataBucket2EEA6267"]["Type"] == "AWS::S3::Bucket"
    assert res["SiteBucket397A1860"]["Type"] == "AWS::S3::Bucket"
    assert res["Vpc8378EB38"]["Type"] == "AWS::EC2::VPC"
    assert res["MonthlyCostBudget"]["Type"] == "AWS::Budgets::Budget"
    template = synthesize()
    template.resource_count_is("AWS::EC2::NatGateway", 0)
    template.resource_count_is("AWS::EC2::VPCEndpoint", 0)
    template.resource_count_is("AWS::Logs::LogGroup", 1)
    template.resource_count_is("AWS::S3::Bucket", 4)
    template.resource_count_is("AWS::RDS::DBInstance", 1)
    template.resource_count_is("AWS::Budgets::Budget", 1)
