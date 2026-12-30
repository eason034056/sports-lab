"""Training runs as its own task: it adds model files and touches nothing the site serves."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from aws_cdk import assertions

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "train-image.yml"
REPOSITORY = "repo:eason034056@129682160/sports-lab@1492295245"
PUSH_ACTIONS = {"ecr:PutImage", "ecr:InitiateLayerUpload", "ecr:UploadLayerPart"}


@pytest.fixture(scope="module")
def res() -> dict[str, Any]:
    from infra.stack import create_app

    stack = create_app().node.find_child("SportsLabProd")
    return assertions.Template.from_stack(stack).to_json()["Resources"]


def _of_type(res: dict[str, Any], type_name: str) -> dict[str, dict[str, Any]]:
    return {
        logical_id: resource["Properties"]
        for logical_id, resource in res.items()
        if resource["Type"] == type_name
    }


def _task(res: dict[str, Any], family: str) -> dict[str, Any]:
    [task] = [
        task
        for task in _of_type(res, "AWS::ECS::TaskDefinition").values()
        if task["Family"] == family
    ]
    return task


def _target(reference: Any) -> str:
    """Return the logical id that a ``Ref`` or ``Fn::GetAtt`` points at."""
    return reference["Ref"] if "Ref" in reference else reference["Fn::GetAtt"][0]


def _name(res: dict[str, Any], reference: Any) -> str:
    """Name what an IAM resource covers, such as ``models/*`` or ``sports-lab-train``."""
    if isinstance(reference, str):
        return reference
    if "Fn::Join" in reference:
        head, *rest = reference["Fn::Join"][1]
        return "".join([_name(res, head), *(part for part in rest if isinstance(part, str))])
    logical_id = _target(reference)
    properties = res[logical_id]["Properties"]
    if res[logical_id]["Type"] == "AWS::S3::Bucket":
        return next(tag["Value"] for tag in properties["Tags"] if tag["Key"] == "purpose")
    if res[logical_id]["Type"] == "AWS::ECR::Repository":
        return properties.get("RepositoryName", "pipeline")
    return properties.get("Name", logical_id)


def _statements(res: dict[str, Any], role_id: str) -> list[dict[str, Any]]:
    return [
        statement
        for policy in _of_type(res, "AWS::IAM::Policy").values()
        if role_id in [_target(role) for role in policy["Roles"]]
        for statement in policy["PolicyDocument"]["Statement"]
    ]


def _listed(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def _grants(res: dict[str, Any], role_id: str) -> dict[str, set[str]]:
    """Map each action a role has to the resources it has it on."""
    grants: dict[str, set[str]] = {}
    for statement in _statements(res, role_id):
        for action in _listed(statement["Action"]):
            names = {_name(res, resource) for resource in _listed(statement["Resource"])}
            grants.setdefault(action, set()).update(names)
    return grants


def _role(res: dict[str, Any], prefix: str) -> str:
    [role_id] = [key for key in _of_type(res, "AWS::IAM::Role") if key.startswith(prefix)]
    return role_id


def test_the_training_task_reads_the_database_and_adds_models_and_does_nothing_else(
    res: dict[str, Any],
) -> None:
    role_id = _target(_task(res, "sports-lab-train")["TaskRoleArn"])
    assert _grants(res, role_id) == {
        "s3:GetObject": {"models/*"},
        "s3:PutObject": {"models/*"},
        "s3:ListBucket": {"models"},
        "secretsmanager:GetSecretValue": {"sports-lab/rds/credentials"},
    }


def test_the_training_task_cannot_replace_a_model_file(res: dict[str, Any]) -> None:
    """S3 refuses a put that carries ``If-None-Match`` when the key is already taken."""
    role_id = _target(_task(res, "sports-lab-train")["TaskRoleArn"])
    [put] = [
        statement
        for statement in _statements(res, role_id)
        if "s3:PutObject" in _listed(statement["Action"])
    ]
    assert put["Condition"] == {"Null": {"s3:if-none-match": "false"}}


def test_no_other_task_can_write_models(res: dict[str, Any]) -> None:
    role_id = _target(_task(res, "sports-lab-snapshot")["TaskRoleArn"])
    grants = _grants(res, role_id)
    assert "models/*" in grants["s3:GetObject"]
    assert "models/*" not in grants["s3:PutObject"]


def test_training_has_room_for_one_market_and_runs_its_own_image(res: dict[str, Any]) -> None:
    task = _task(res, "sports-lab-train")
    assert (task["Cpu"], task["Memory"]) == ("2048", "16384")
    assert task["RuntimePlatform"]["CpuArchitecture"] == "ARM64"
    [container] = task["ContainerDefinitions"]
    assert container["Name"] == "train"
    repositories = {
        name
        for name in _of_type(res, "AWS::ECR::Repository")
        if name in json.dumps(container["Image"])
    }
    assert [_name(res, {"Ref": name}) for name in repositories] == ["sports-lab-train"]
    environment = {item["Name"]: item["Value"] for item in container["Environment"]}
    assert set(environment) == {"MODELS_BUCKET", "RDS_SECRET_ID"}
    assert _name(res, environment["MODELS_BUCKET"]) == "models"


def test_only_the_production_task_may_promote(res: dict[str, Any]) -> None:
    [container] = _task(res, "sports-lab-snapshot")["ContainerDefinitions"]
    environment = {item["Name"]: item["Value"] for item in container["Environment"]}
    assert environment["SERVES_LIVE_MODELS"] == "true"


def test_starting_the_training_task_without_a_command_trains_nothing(res: dict[str, Any]) -> None:
    [container] = _task(res, "sports-lab-train")["ContainerDefinitions"]
    assert container["Command"] == ["python", "-m", "dispatcher.train_job", "--help"]


def test_each_task_pulls_only_its_own_image(res: dict[str, Any]) -> None:
    for family, repository in (
        ("sports-lab-train", "sports-lab-train"),
        ("sports-lab-snapshot", "pipeline"),
    ):
        role_id = _target(_task(res, family)["ExecutionRoleArn"])
        assert _grants(res, role_id)["ecr:BatchGetImage"] == {repository}


def test_the_dispatcher_cannot_start_training(res: dict[str, Any]) -> None:
    [train_task_id] = [
        logical_id
        for logical_id, task in _of_type(res, "AWS::ECS::TaskDefinition").items()
        if task["Family"] == "sports-lab-train"
    ]
    rendered = json.dumps(_statements(res, _role(res, "SnapshotDispatcherRole")))
    assert train_task_id not in rendered
    for role in ("TaskRoleArn", "ExecutionRoleArn"):
        assert _target(_task(res, "sports-lab-train")[role]) not in rendered


@pytest.mark.parametrize(
    ("role", "branch", "repository"),
    [
        ("GitHubDeployRole", "master", "pipeline"),
        ("GitHubTrainImageRole", "dev", "sports-lab-train"),
    ],
)
def test_each_branch_can_push_only_its_own_image(
    res: dict[str, Any], role: str, branch: str, repository: str
) -> None:
    role_id = _role(res, role)
    [trust] = res[role_id]["Properties"]["AssumeRolePolicyDocument"]["Statement"]
    assert trust["Condition"] == {
        "StringEquals": {
            "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
            "token.actions.githubusercontent.com:sub": f"{REPOSITORY}:ref:refs/heads/{branch}",
        }
    }
    grants = _grants(res, role_id)
    assert {frozenset(grants[action]) for action in PUSH_ACTIONS} == {frozenset({repository})}


def test_the_training_image_role_can_do_nothing_but_push(res: dict[str, Any]) -> None:
    grants = _grants(res, _role(res, "GitHubTrainImageRole"))
    assert {action.split(":")[0] for action in grants} == {"ecr"}
    assert grants.pop("ecr:GetAuthorizationToken") == {"*"}
    assert set().union(*grants.values()) == {"sports-lab-train"}


def test_an_experiment_can_only_read_the_prepared_data(res: dict[str, Any]) -> None:
    role_id = _role(res, "GitHubExperimentRole")
    assert _grants(res, role_id) == {"s3:GetObject": {"models/prepared/*"}}
    assert "ManagedPolicyArns" not in res[role_id]["Properties"]


def test_only_the_dev_branch_can_run_an_experiment(res: dict[str, Any]) -> None:
    role_id = _role(res, "GitHubExperimentRole")
    [trust] = res[role_id]["Properties"]["AssumeRolePolicyDocument"]["Statement"]
    assert trust["Action"] == "sts:AssumeRoleWithWebIdentity"
    assert trust["Condition"] == {
        "StringEquals": {
            "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
            "token.actions.githubusercontent.com:sub": f"{REPOSITORY}:ref:refs/heads/dev",
        }
    }


def test_the_workflow_builds_dev_by_hand_with_the_role_the_stack_creates(
    res: dict[str, Any],
) -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    # PyYAML 1.1 reads the key ``on`` as True.
    assert list(workflow[True]) == ["workflow_dispatch"]
    assert workflow["permissions"] == {"id-token": "write", "contents": "read"}
    [job] = workflow["jobs"].values()
    assert job["if"] == "github.ref == 'refs/heads/dev'"
    steps = {step["uses"].split("@")[0]: step.get("with", {}) for step in job["steps"]}
    role_name = res[_role(res, "GitHubTrainImageRole")]["Properties"]["RoleName"]
    credentials = steps["aws-actions/configure-aws-credentials"]
    assert credentials["role-to-assume"] == f"arn:aws:iam::031976263011:role/{role_name}"
    build = steps["docker/build-push-action"]
    assert build["platforms"] == "linux/arm64"
    assert build["build-args"].strip() == "CODE_SHA=${{ github.sha }}"
    image = "${{ steps.ecr.outputs.registry }}/sports-lab-train"
    assert build["tags"].splitlines() == [f"{image}:latest", image + ":${{ github.sha }}"]


def test_the_image_carries_the_commit_it_was_built_from() -> None:
    """A build argument that no ``ARG`` names is dropped with only a warning."""
    lines = (ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines()
    assert lines.index("ARG CODE_SHA=local") < lines.index("ENV CODE_SHA=${CODE_SHA}")


def test_every_action_in_the_workflow_is_the_one_the_deploy_pins() -> None:
    deploy = WORKFLOW.with_name("deploy.yml").read_text(encoding="utf-8")
    lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
    pins = [line.split("uses: ")[1] for line in lines if "uses: " in line]
    assert pins
    assert [pin for pin in pins if pin not in deploy] == []
