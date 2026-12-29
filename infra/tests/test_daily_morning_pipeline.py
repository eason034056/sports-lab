"""SPO-206: Fargate logs, public-data grants, and the daily morning schedule.

These checks synthesize SportsLabProd. They do not call AWS.
"""

from __future__ import annotations

import json
import zipfile
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from aws_cdk import assertions

LOG_GROUP_NAME = "/ecs/sports-lab-snapshot"
ET = ZoneInfo("America/New_York")
DAILY_CRON = "cron(45 6,13 * * ? *)"
DAILY_COMMAND = ["python", "-m", "dispatcher.daily_job"]
STACK_SOURCE = Path(__file__).resolve().parents[1] / "src" / "infra" / "stack.py"
STATEFUL_LOGICAL_IDS = (
    "Postgres9DC8BB04",
    "RawBucket0C3EE094",
    "ModelsBucketA3610ED4",
    "PublicDataBucket2EEA6267",
    "SiteBucket397A1860",
    "PipelineRepository5A24CBB1",
    "BdlApiKey",
    "Cdn9963B1AD",
    "Vpc8378EB38",
    "MonthlyCostBudget",
    "SnapshotDispatcherRole41D3A8EF",
    "SnapshotExecutionRole07E6B4EC",
    "SnapshotTaskRole7FFF734A",
    "SnapshotTaskRoleDefaultPolicyE6D82F66",
    "GitHubDeployRoleED73FD64",
)


def _template() -> assertions.Template:
    from infra.stack import create_app

    app = create_app()
    stack = app.node.find_child("SportsLabProd")
    return assertions.Template.from_stack(stack)


def _resources(template: assertions.Template) -> dict[str, Any]:
    return template.to_json()["Resources"]


def _of_type(res: dict[str, Any], type_name: str) -> dict[str, Any]:
    return {key: value for key, value in res.items() if value["Type"] == type_name}


def _ref_id(value: Any) -> str | None:
    if isinstance(value, dict) and isinstance(value.get("Ref"), str):
        return value["Ref"]
    if isinstance(value, dict) and isinstance(value.get("Fn::GetAtt"), list):
        target = value["Fn::GetAtt"]
        if target and isinstance(target[0], str):
            return target[0]
    return None


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _bucket_id_by_purpose(res: dict[str, Any], purpose: str) -> str:
    matches = [
        logical_id
        for logical_id, resource in _of_type(res, "AWS::S3::Bucket").items()
        if any(
            tag.get("Key") == "purpose" and tag.get("Value") == purpose
            for tag in resource["Properties"].get("Tags", [])
        )
    ]
    assert len(matches) == 1
    return matches[0]


def _snapshot_task_id(res: dict[str, Any]) -> str:
    [logical_id] = [
        logical_id
        for logical_id, task in _of_type(res, "AWS::ECS::TaskDefinition").items()
        if task["Properties"]["Family"] == "sports-lab-snapshot"
    ]
    return logical_id


def _snapshot_task(res: dict[str, Any]) -> dict[str, Any]:
    return res[_snapshot_task_id(res)]["Properties"]


def _snapshot_container(res: dict[str, Any]) -> dict[str, Any]:
    containers = _snapshot_task(res)["ContainerDefinitions"]
    named = [item for item in containers if item.get("Name") == "snapshot"]
    assert len(named) == 1
    return named[0]


def _role_id(res: dict[str, Any], prefix: str) -> str:
    matches = [
        logical_id
        for logical_id, resource in _of_type(res, "AWS::IAM::Role").items()
        if logical_id.startswith(prefix)
    ]
    assert len(matches) == 1
    return matches[0]


def _statements_for_role(res: dict[str, Any], role_id: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for resource in _of_type(res, "AWS::IAM::Policy").values():
        role_ids = [_ref_id(role) for role in resource["Properties"].get("Roles", [])]
        if role_id not in role_ids:
            continue
        found.extend(_as_list(resource["Properties"]["PolicyDocument"]["Statement"]))
    role = res[role_id]
    for policy in role["Properties"].get("Policies") or []:
        found.extend(_as_list(policy["PolicyDocument"]["Statement"]))
    return found


def _actions(statement: dict[str, Any]) -> list[str]:
    return [str(action) for action in _as_list(statement.get("Action"))]


def _object_suffix(resource: Any, bucket_id: str) -> str | None:
    if not isinstance(resource, dict):
        return None
    joined = resource.get("Fn::Join")
    if not (isinstance(joined, list) and len(joined) == 2 and joined[0] == ""):
        return None
    parts = joined[1]
    if not isinstance(parts, list) or len(parts) != 2:
        return None
    if _ref_id(parts[0]) != bucket_id:
        return None
    suffix = parts[1]
    if not isinstance(suffix, str) or not suffix.startswith("/"):
        return None
    return suffix[1:]


def _is_bucket_arn(resource: Any, bucket_id: str) -> bool:
    return isinstance(resource, dict) and resource.get("Fn::GetAtt") == [bucket_id, "Arn"]


def _log_group(res: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    groups = [
        (logical_id, resource)
        for logical_id, resource in _of_type(res, "AWS::Logs::LogGroup").items()
        if resource["Properties"].get("LogGroupName") == LOG_GROUP_NAME
    ]
    assert len(groups) == 1
    return groups[0]


def _resource_mentions_log_group(resource: Any, log_group_id: str) -> bool:
    rendered = json.dumps(resource)
    return log_group_id in rendered or LOG_GROUP_NAME in rendered


def test_stateful_logical_ids_stay_unchanged() -> None:
    """RDS, buckets, VPC, budget, and snapshot roles keep their logical ids."""
    res = _resources(_template())
    for logical_id in STATEFUL_LOGICAL_IDS:
        assert logical_id in res


def test_snapshot_log_group_keeps_fourteen_days_and_destroys() -> None:
    """Fargate snapshot logs go to /ecs/sports-lab-snapshot for 14 days."""
    template = _template()
    res = _resources(template)
    logical_id, group = _log_group(res)
    assert group["Properties"]["RetentionInDays"] == 14
    assert group.get("DeletionPolicy") == "Delete"
    assert group.get("UpdateReplacePolicy") == "Delete"
    assert logical_id


def test_snapshot_container_uses_awslogs_driver() -> None:
    """The snapshot container writes to the snapshot log group with prefix snapshot."""
    res = _resources(_template())
    log_group_id, _group = _log_group(res)
    container = _snapshot_container(res)
    logging = container["LogConfiguration"]
    assert logging["LogDriver"] == "awslogs"
    options = logging["Options"]
    assert options["awslogs-stream-prefix"] == "snapshot"
    assert options["awslogs-region"]
    group_option = options["awslogs-group"]
    assert _ref_id(group_option) == log_group_id or group_option == LOG_GROUP_NAME


def test_snapshot_execution_role_logs_are_least_privilege() -> None:
    """The execution role can create streams and put events on the snapshot group only."""
    res = _resources(_template())
    log_group_id, _group = _log_group(res)
    role_id = _role_id(res, "SnapshotExecutionRole")
    statements = _statements_for_role(res, role_id)
    rendered = json.dumps(statements)
    assert "logs:*" not in rendered
    log_statements = [
        statement
        for statement in statements
        if any(action.startswith("logs:") for action in _actions(statement))
    ]
    assert log_statements
    granted: set[str] = set()
    for statement in log_statements:
        actions = _actions(statement)
        assert "*" not in actions
        granted.update(actions)
        resources = _as_list(statement.get("Resource"))
        assert resources
        assert "*" not in resources
        assert all(_resource_mentions_log_group(resource, log_group_id) for resource in resources)
    assert "logs:CreateLogStream" in granted
    assert "logs:PutLogEvents" in granted
    extra = granted - {"logs:CreateLogStream", "logs:PutLogEvents", "logs:CreateLogGroup"}
    assert extra == set()


def test_snapshot_task_role_reads_models_bucket() -> None:
    """The task role can list the models bucket and get or put model objects."""
    res = _resources(_template())
    bucket_id = _bucket_id_by_purpose(res, "models")
    statements = _statements_for_role(res, _role_id(res, "SnapshotTaskRole"))
    get_ok = False
    list_ok = False
    for statement in statements:
        actions = _actions(statement)
        resources = _as_list(statement.get("Resource"))
        if "s3:GetObject" in actions and any(
            _object_suffix(resource, bucket_id) == "*" for resource in resources
        ):
            get_ok = True
        if "s3:ListBucket" in actions and any(
            _is_bucket_arn(resource, bucket_id) for resource in resources
        ):
            list_ok = True
        if any(_object_suffix(resource, bucket_id) is not None for resource in resources):
            assert "s3:DeleteObject" not in actions
    assert get_ok
    assert list_ok


def test_snapshot_task_role_reads_and_writes_public_data_bucket() -> None:
    """The task role can list public-data and get or put its objects."""
    res = _resources(_template())
    bucket_id = _bucket_id_by_purpose(res, "public-data")
    statements = _statements_for_role(res, _role_id(res, "SnapshotTaskRole"))
    get_ok = False
    put_ok = False
    list_ok = False
    for statement in statements:
        actions = _actions(statement)
        resources = _as_list(statement.get("Resource"))
        suffixes = {_object_suffix(resource, bucket_id) for resource in resources}
        if "s3:GetObject" in actions and "*" in suffixes:
            get_ok = True
        if "s3:PutObject" in actions and "*" in suffixes:
            put_ok = True
        if "s3:ListBucket" in actions and any(
            _is_bucket_arn(resource, bucket_id) for resource in resources
        ):
            list_ok = True
        if "*" in suffixes:
            assert "s3:DeleteObject" not in actions
    assert get_ok
    assert put_ok
    assert list_ok
    rendered = json.dumps(statements)
    assert "s3:*" not in rendered


def test_snapshot_container_receives_models_and_public_data_buckets() -> None:
    """The snapshot container environment names the models and public-data buckets."""
    res = _resources(_template())
    env = {item["Name"]: item["Value"] for item in _snapshot_container(res)["Environment"]}
    models_id = _bucket_id_by_purpose(res, "models")
    public_id = _bucket_id_by_purpose(res, "public-data")
    assert models_id in json.dumps(env["MODELS_BUCKET"])
    assert public_id in json.dumps(env["PUBLIC_DATA_BUCKET"])
    assert env["BDL_API_KEY_SECRET"] == "sports-lab/bdl-api-key"
    assert env["RDS_SECRET_ID"] == "sports-lab/rds/credentials"
    assert "SCHEDULE_BUCKET" in env
    assert _snapshot_container(res)["Command"] == ["python", "-m", "dispatcher.snapshot_task"]


def test_daily_morning_schedule_runs_fargate_twice_a_day() -> None:
    """One cron rule starts the snapshot task on a public subnet with the daily command."""
    res = _resources(_template())
    rules = [
        (logical_id, resource)
        for logical_id, resource in _of_type(res, "AWS::Events::Rule").items()
        if resource["Properties"].get("ScheduleExpression") == DAILY_CRON
    ]
    assert len(rules) == 1
    logical_id, rule = rules[0]
    assert logical_id.startswith("DailyMorningPipelineSchedule")
    assert rule["Properties"].get("State", "ENABLED") == "ENABLED"
    targets = rule["Properties"]["Targets"]
    assert len(targets) == 1
    target = targets[0]
    cluster_id = next(iter(_of_type(res, "AWS::ECS::Cluster")))
    task_id = _snapshot_task_id(res)
    assert cluster_id in json.dumps(target["Arn"]) or _ref_id(target["Arn"]) == cluster_id
    ecs = target["EcsParameters"]
    assert ecs["LaunchType"] == "FARGATE"
    assert _ref_id(ecs["TaskDefinitionArn"]) == task_id
    network = ecs["NetworkConfiguration"]["AwsVpcConfiguration"]
    assert network["AssignPublicIp"] == "ENABLED"
    public_subnets = _public_subnet_ids(res)
    target_subnets = {_ref_id(item) for item in network["Subnets"]}
    assert target_subnets
    assert target_subnets <= public_subnets
    fargate_sg = _fargate_security_group_id(res)
    assert fargate_sg in {_ref_id(item) for item in network["SecurityGroups"]}
    payload = json.loads(target["Input"])
    overrides = payload["containerOverrides"]
    assert overrides == [{"name": "snapshot", "command": DAILY_COMMAND}]


@pytest.mark.parametrize("game_day", [date(2026, 1, 15), date(2026, 4, 5)], ids=["EST", "EDT"])
def test_first_daily_run_falls_between_the_last_game_and_the_next_12h_point(game_day: date) -> None:
    """A 22:30 ET tip has ended, and a 15:00 ET tip the next day still gets its numbers."""
    [rule] = [
        resource["Properties"]
        for logical_id, resource in _of_type(_resources(_template()), "AWS::Events::Rule").items()
        if logical_id.startswith("DailyMorningPipelineSchedule")
    ]
    minute, hours = rule["ScheduleExpression"].removeprefix("cron(").split()[:2]
    next_day = game_day + timedelta(days=1)
    first_run = datetime.combine(next_day, time(int(hours.split(",")[0]), int(minute)), tzinfo=UTC)
    last_tip = datetime.combine(game_day, time(22, 30), tzinfo=ET)
    next_tip = datetime.combine(next_day, time(15, 0), tzinfo=ET)
    assert last_tip + timedelta(hours=3) <= first_run < next_tip - timedelta(hours=12)


def test_daily_job_is_excluded_from_the_lambda_asset() -> None:
    """The dispatcher Lambda asset does not ship the Fargate daily job module."""
    source = STACK_SOURCE.read_text(encoding="utf-8")
    assert '"**/daily_job.py"' in source
    from infra.stack import create_app

    app = create_app()
    assembly = app.synth()
    asset_dirs = [
        Path(assembly.directory) / name
        for name in Path(assembly.directory).iterdir()
        if name.name.startswith("asset.") and name.is_dir()
    ]
    assert asset_dirs
    found_dispatcher = False
    for asset in asset_dirs:
        names = {path.name for path in asset.rglob("*") if path.is_file()}
        if "handler.py" in names:
            found_dispatcher = True
            assert "daily_job.py" not in names
            assert "snapshot_task.py" not in names
            assert "rds_sync.py" not in names
            assert "live_lines.py" not in names
    if not found_dispatcher:
        zips = list(Path(assembly.directory).glob("asset.*.zip"))
        for archive in zips:
            with zipfile.ZipFile(archive) as handle:
                names = {Path(name).name for name in handle.namelist()}
            if "handler.py" in names:
                found_dispatcher = True
                assert "daily_job.py" not in names
    assert found_dispatcher


def test_daily_morning_schedule_failed_invocations_alarm() -> None:
    """A failed EventBridge invoke of the daily morning rule raises an alarm."""
    res = _resources(_template())
    daily_rules = [
        (logical_id, resource)
        for logical_id, resource in _of_type(res, "AWS::Events::Rule").items()
        if resource["Properties"].get("ScheduleExpression") == DAILY_CRON
    ]
    assert len(daily_rules) == 1
    daily_id, _rule = daily_rules[0]
    assert daily_id.startswith("DailyMorningPipelineSchedule")
    alarms = [
        alarm
        for alarm in _of_type(res, "AWS::CloudWatch::Alarm").values()
        if alarm["Properties"].get("Namespace") == "AWS/Events"
        and alarm["Properties"].get("MetricName") == "FailedInvocations"
        and daily_id in json.dumps(alarm["Properties"].get("Dimensions"))
    ]
    assert len(alarms) == 1
    alarm = alarms[0]
    topic_ids = [
        logical_id
        for logical_id, resource in _of_type(res, "AWS::SNS::Topic").items()
        if resource["Properties"].get("TopicName") == "sports-lab-alerts"
    ]
    assert len(topic_ids) == 1
    actions = alarm["Properties"].get("AlarmActions") or []
    assert any(_ref_id(action) == topic_ids[0] for action in actions)
    assert alarm["Properties"]["ComparisonOperator"] == "GreaterThanOrEqualToThreshold"
    assert float(alarm["Properties"]["Threshold"]) == 1
    assert alarm["Properties"].get("TreatMissingData") == "notBreaching"
    assert alarm["Properties"].get("Period") == 300
    assert alarm["Properties"].get("Statistic") == "Sum"


def test_snapshot_task_failure_rule_still_covers_the_cluster() -> None:
    """A stopped non-zero task on the snapshot cluster still notifies SNS."""
    res = _resources(_template())
    cluster_id = next(iter(_of_type(res, "AWS::ECS::Cluster")))
    matches = []
    for rule in _of_type(res, "AWS::Events::Rule").values():
        pattern = rule["Properties"].get("EventPattern") or {}
        rendered = json.dumps(pattern)
        if "aws.ecs" not in rendered or "ECS Task State Change" not in rendered:
            continue
        matches.append(rule)
        assert cluster_id in rendered
    assert len(matches) == 1


def _public_subnet_ids(res: dict[str, Any]) -> set[str]:
    igw_ids = set(_of_type(res, "AWS::EC2::InternetGateway"))
    public_tables: set[str] = set()
    for resource in _of_type(res, "AWS::EC2::Route").values():
        props = resource["Properties"]
        if props.get("DestinationCidrBlock") != "0.0.0.0/0":
            continue
        if _ref_id(props.get("GatewayId")) in igw_ids:
            table_id = _ref_id(props.get("RouteTableId"))
            if table_id:
                public_tables.add(table_id)
    public: set[str] = set()
    for resource in _of_type(res, "AWS::EC2::SubnetRouteTableAssociation").values():
        props = resource["Properties"]
        if _ref_id(props.get("RouteTableId")) in public_tables:
            subnet_id = _ref_id(props.get("SubnetId"))
            if subnet_id:
                public.add(subnet_id)
    return public


def _fargate_security_group_id(res: dict[str, Any]) -> str:
    matches = [
        logical_id
        for logical_id, resource in _of_type(res, "AWS::EC2::SecurityGroup").items()
        if str(resource["Properties"].get("GroupDescription", "")).startswith("Fargate pipeline")
    ]
    assert len(matches) == 1
    return matches[0]
