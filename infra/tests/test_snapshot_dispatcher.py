"""The snapshot dispatcher Lambda stays outside the VPC and runs every 5 minutes."""

from __future__ import annotations

import json
from typing import Any

from aws_cdk import assertions

GITHUB_HOST = "token.actions.githubusercontent.com"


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


def test_dispatcher_lambda_has_no_vpc_and_runs_every_five_minutes() -> None:
    """One Python 3.12 function, no VpcConfig, on a 5 minute schedule."""
    template = _template()
    res = _resources(template)
    functions = _of_type(res, "AWS::Lambda::Function")
    assert len(functions) == 1
    props = next(iter(functions.values()))["Properties"]
    assert "VpcConfig" not in props
    assert props["Runtime"] == "python3.12"
    assert props["Handler"] == "dispatcher.handler.handler"
    assert props["Timeout"] == 60
    assert props["MemorySize"] == 256
    assert props["Architectures"] == ["arm64"]
    env = props["Environment"]["Variables"]
    assert env["SCHEDULE_KEY"] == "schedule.json"
    assert env["ECS_CONTAINER_NAME"] == "snapshot"
    assert env["ECS_ASSIGN_PUBLIC_IP"] == "ENABLED"
    rules = _of_type(res, "AWS::Events::Rule")
    scheduled = [
        resource["Properties"]
        for resource in rules.values()
        if resource["Properties"].get("ScheduleExpression") == "rate(5 minutes)"
    ]
    assert len(scheduled) == 1
    rule = scheduled[0]
    assert rule["ScheduleExpression"] == "rate(5 minutes)"
    assert rule.get("State", "ENABLED") == "ENABLED"
    template.resource_count_is("AWS::EC2::NatGateway", 0)
    template.resource_count_is("AWS::EC2::VPCEndpoint", 0)
    template.resource_count_is("AWS::Logs::LogGroup", 1)
    template.resource_count_is("AWS::S3::Bucket", 4)


def _snapshot_task(res: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    [(logical_id, task)] = [
        (logical_id, task["Properties"])
        for logical_id, task in _of_type(res, "AWS::ECS::TaskDefinition").items()
        if task["Properties"]["Family"] == "sports-lab-snapshot"
    ]
    return logical_id, task


def test_dispatcher_roles_are_service_roles() -> None:
    """Lambda and Fargate roles do not trust GitHub."""
    res = _resources(_template())
    function = next(iter(_of_type(res, "AWS::Lambda::Function").values()))
    role = res[_ref_id(function["Properties"]["Role"])]
    trust = json.dumps(role["Properties"]["AssumeRolePolicyDocument"])
    assert "lambda.amazonaws.com" in trust
    assert GITHUB_HOST not in trust
    _task_id, task = _snapshot_task(res)
    assert task["RequiresCompatibilities"] == ["FARGATE"]
    assert task["NetworkMode"] == "awsvpc"
    assert task["Cpu"] == "512"
    assert task["Memory"] == "1024"
    assert task["RuntimePlatform"]["CpuArchitecture"] == "ARM64"
    names = [item["Name"] for item in task["ContainerDefinitions"]]
    assert names == ["snapshot"]
    execution = res[_ref_id(task["ExecutionRoleArn"])]
    worker = res[_ref_id(task["TaskRoleArn"])]
    for service_role in (execution, worker):
        document = json.dumps(service_role["Properties"]["AssumeRolePolicyDocument"])
        assert "ecs-tasks.amazonaws.com" in document
        assert GITHUB_HOST not in document
    assert len(_of_type(res, "AWS::ECS::Cluster")) == 1


def test_run_task_resource_is_the_task_definition_and_cluster_is_a_condition() -> None:
    """ecs:RunTask names the task definition. The cluster is an ecs:cluster condition."""
    res = _resources(_template())
    cluster_id = next(iter(_of_type(res, "AWS::ECS::Cluster")))
    task_id, _task = _snapshot_task(res)
    statements: list[dict[str, Any]] = []
    for policy in _of_type(res, "AWS::IAM::Policy").values():
        statements.extend(policy["Properties"]["PolicyDocument"]["Statement"])
    for role in _of_type(res, "AWS::IAM::Role").values():
        for inline in role["Properties"].get("Policies") or []:
            statements.extend(inline["PolicyDocument"]["Statement"])
    run_task = [
        statement for statement in statements if "ecs:RunTask" in _as_list(statement.get("Action"))
    ]
    assert run_task
    dispatcher_role = next(
        logical_id
        for logical_id, resource in _of_type(res, "AWS::IAM::Role").items()
        if logical_id.startswith("SnapshotDispatcherRole")
    )
    dispatcher_statements: list[dict[str, Any]] = []
    for policy in _of_type(res, "AWS::IAM::Policy").values():
        role_ids = [_ref_id(role) for role in policy["Properties"].get("Roles", [])]
        if dispatcher_role in role_ids:
            dispatcher_statements.extend(policy["Properties"]["PolicyDocument"]["Statement"])
    dispatcher_run_task = [
        statement
        for statement in dispatcher_statements
        if "ecs:RunTask" in _as_list(statement.get("Action"))
    ]
    assert len(dispatcher_run_task) == 1
    for statement in run_task:
        resources = _as_list(statement["Resource"])
        assert len(resources) == 1
        assert _ref_id(resources[0]) == task_id
        assert cluster_id not in json.dumps(resources)
        condition = statement["Condition"]["ArnEquals"]["ecs:cluster"]
        assert _ref_id(condition) == cluster_id


def test_snapshot_task_runs_the_line_recorder_and_can_read_the_bdl_secret() -> None:
    """The Fargate command is the recorder. RunTask still only injects the batch."""
    res = _resources(_template())
    _task_id, task = _snapshot_task(res)
    container = task["ContainerDefinitions"][0]
    assert container["Command"] == ["python", "-m", "dispatcher.snapshot_task"]
    env = {item["Name"]: item["Value"] for item in container["Environment"]}
    assert env["BDL_API_KEY_SECRET"] == "sports-lab/bdl-api-key"
    assert env["RDS_SECRET_ID"] == "sports-lab/rds/credentials"
    assert "SCHEDULE_BUCKET" in env
    bdl_id = next(
        key
        for key, value in res.items()
        if value["Type"] == "AWS::SecretsManager::Secret"
        and value["Properties"].get("Name") == "sports-lab/bdl-api-key"
    )
    statements: list[dict[str, Any]] = []
    for policy in _of_type(res, "AWS::IAM::Policy").values():
        statements.extend(policy["Properties"]["PolicyDocument"]["Statement"])
    readable = [
        statement
        for statement in statements
        if "secretsmanager:GetSecretValue" in _as_list(statement.get("Action"))
        and any(_ref_id(item) == bdl_id for item in _as_list(statement.get("Resource")))
    ]
    assert len(readable) == 1


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]
