"""SPO-207: Fargate size, stateful ids, and Lambda exclusion for pre-game work."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

from aws_cdk import assertions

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


def test_snapshot_task_cpu_and_memory_fit_inference() -> None:
    """LightGBM, numpy, and PDF parsing need 0.5 vCPU and 1024 MiB."""
    res = _resources(_template())
    [task] = [
        task["Properties"]
        for task in _of_type(res, "AWS::ECS::TaskDefinition").values()
        if task["Properties"]["Family"] == "sports-lab-snapshot"
    ]
    assert task["Cpu"] == "512"
    assert task["Memory"] == "1024"


def test_stateful_logical_ids_stay_unchanged() -> None:
    """RDS, buckets, VPC, budget, and snapshot roles keep their logical ids."""
    res = _resources(_template())
    for logical_id in STATEFUL_LOGICAL_IDS:
        assert logical_id in res


def test_stack_has_no_nat_gateway_or_vpc_endpoints() -> None:
    """Fargate still uses public subnets. Inference does not add NAT or endpoints."""
    template = _template()
    template.resource_count_is("AWS::EC2::NatGateway", 0)
    template.resource_count_is("AWS::EC2::VPCEndpoint", 0)


def test_pregame_module_is_excluded_from_the_lambda_asset() -> None:
    """The 5-minute dispatcher Lambda does not ship Fargate inference modules."""
    source = STACK_SOURCE.read_text(encoding="utf-8")
    assert '"**/pregame.py"' in source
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
            assert "pregame.py" not in names
            assert "snapshot_task.py" not in names
            assert "daily_job.py" not in names
    if not found_dispatcher:
        zips = list(Path(assembly.directory).glob("asset.*.zip"))
        for archive in zips:
            with zipfile.ZipFile(archive) as handle:
                names = {Path(name).name for name in handle.namelist()}
            if "handler.py" in names:
                found_dispatcher = True
                assert "pregame.py" not in names
    assert found_dispatcher
