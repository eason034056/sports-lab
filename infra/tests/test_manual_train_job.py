"""SPO-208: no train schedule, stable logical ids, Lambda exclusion.

These checks synthesize SportsLabProd. They do not call AWS.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

from aws_cdk import assertions

STACK_SOURCE = Path(__file__).resolve().parents[1] / "src" / "infra" / "stack.py"
DEV_LAMBDA_ASSET_KEY = "b36ba1c60107875037f49bf78a08074ada9adf7870ab03f19e4f049e3fe07b96.zip"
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
    assert "dispatcher.train_job" not in json.dumps(_of_type(res, "AWS::Events::Rule"))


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
            assert "prepare_data.py" not in names
            assert "run_experiments.py" not in names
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
                assert "prepare_data.py" not in names
                assert "run_experiments.py" not in names
    assert found_dispatcher
    res = _resources(_template())
    function = next(iter(_of_type(res, "AWS::Lambda::Function").values()))
    assert function["Properties"]["Code"]["S3Key"] == DEV_LAMBDA_ASSET_KEY
