"""SPO-208: models-bucket write grant, no train schedule, Lambda exclusion.

These checks synthesize SportsLabProd. They do not call AWS.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

from aws_cdk import assertions

STACK_SOURCE = Path(__file__).resolve().parents[1] / "src" / "infra" / "stack.py"
DEV_LAMBDA_ASSET_KEY = "e7ae5ff72ad8c52bcc7d3bedf0fdb486c0b73a499f9b60358beff606e8fed442.zip"
DEV_EVENTBRIDGE_RULE_COUNT = 3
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


def test_snapshot_task_role_can_put_and_get_model_objects() -> None:
    """Manual training uploads versioned bundles. Get remains for inference."""
    res = _resources(_template())
    bucket_id = _bucket_id_by_purpose(res, "models")
    statements = _statements_for_role(res, _role_id(res, "SnapshotTaskRole"))
    get_ok = False
    put_ok = False
    for statement in statements:
        actions = _actions(statement)
        resources = _as_list(statement.get("Resource"))
        suffixes = {_object_suffix(resource, bucket_id) for resource in resources}
        if "s3:GetObject" in actions and "*" in suffixes:
            get_ok = True
        if "s3:PutObject" in actions and "*" in suffixes:
            put_ok = True
        if "*" in suffixes:
            assert "s3:DeleteObject" not in actions
    assert get_ok
    assert put_ok
    rendered = json.dumps(statements)
    assert "s3:*" not in rendered
    sids = {statement.get("Sid") for statement in statements}
    assert "ReadModelObjects" in sids
    assert "WriteModelObjects" in sids


def test_no_new_eventbridge_schedule_for_training() -> None:
    """Training and promotion stay manual. Rule count matches the current stack."""
    template = _template()
    template.resource_count_is("AWS::Events::Rule", DEV_EVENTBRIDGE_RULE_COUNT)
    res = _resources(template)
    scheduled = [
        resource["Properties"].get("ScheduleExpression")
        for resource in _of_type(res, "AWS::Events::Rule").values()
        if resource["Properties"].get("ScheduleExpression")
    ]
    assert sorted(scheduled) == ["cron(45 6,13 * * ? *)", "rate(5 minutes)"]
    rendered = json.dumps(res)
    assert "dispatcher.train_job" not in rendered


def test_stateful_logical_ids_stay_unchanged() -> None:
    """RDS, buckets, VPC, budget, and snapshot roles keep their logical ids."""
    res = _resources(_template())
    for logical_id in STATEFUL_LOGICAL_IDS:
        assert logical_id in res


def test_train_job_is_excluded_from_the_lambda_asset() -> None:
    """The 5-minute dispatcher Lambda does not ship the Fargate train module."""
    source = STACK_SOURCE.read_text(encoding="utf-8")
    assert '"**/train_job.py"' in source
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
            assert "train_job.py" not in names
            assert "measure_edge.py" not in names
            assert "daily_job.py" not in names
            assert "snapshot_task.py" not in names
            assert "pregame.py" not in names
    if not found_dispatcher:
        zips = list(Path(assembly.directory).glob("asset.*.zip"))
        for archive in zips:
            with zipfile.ZipFile(archive) as handle:
                names = {Path(name).name for name in handle.namelist()}
            if "handler.py" in names:
                found_dispatcher = True
                assert "train_job.py" not in names
                assert "measure_edge.py" not in names
    assert found_dispatcher
    res = _resources(_template())
    function = next(iter(_of_type(res, "AWS::Lambda::Function").values()))
    assert function["Properties"]["Code"]["S3Key"] == DEV_LAMBDA_ASSET_KEY
