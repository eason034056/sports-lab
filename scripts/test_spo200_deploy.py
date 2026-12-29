"""SPO-200 checks for the snapshot image, deploy workflow, CI build, and docs."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from aws_cdk import assertions

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / "Dockerfile"
DOCKERIGNORE = ROOT / ".dockerignore"
DEPLOY_WORKFLOW = ROOT / ".github" / "workflows" / "deploy.yml"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
PLACEHOLDER_EMAIL = "alerts@example.com"
ACCOUNT_ID = "031976263011"
REGION = "us-east-1"
DEPLOY_ROLE_ARN = f"arn:aws:iam::{ACCOUNT_ID}:role/GitHubDeployRole"
GITHUB_SUB = "repo:eason034056@129682160/sports-lab@1492295245:ref:refs/heads/master"
EXISTING_GITHUB_OIDC_ARN = (
    f"arn:aws:iam::{ACCOUNT_ID}:oidc-provider/token.actions.githubusercontent.com"
)
GITHUB_OIDC_CONTEXT_FLAG = f'-c githubOidcProviderArn="{EXISTING_GITHUB_OIDC_ARN}"'
STATEFUL_IDS = (
    "Postgres9DC8BB04",
    "RawBucket0C3EE094",
    "ModelsBucketA3610ED4",
    "PublicDataBucket2EEA6267",
    "SiteBucket397A1860",
    "Vpc8378EB38",
    "MonthlyCostBudget",
)
DOCKERIGNORE_NEEDLES = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.parquet",
    "*.csv",
    ".git",
    ".github",
    "node_modules",
    ".venv",
    "web/",
    "infra/",
    "tests/",
    "docs/",
)


def _read(path: Path) -> str:
    assert path.is_file(), f"missing {path.relative_to(ROOT)}"
    return path.read_text(encoding="utf-8")


def _load_yaml(path: Path) -> Any:
    yaml = pytest.importorskip("yaml")
    return yaml.safe_load(_read(path))


def _workflow_on(data: dict[Any, Any]) -> dict[str, Any]:
    # PyYAML 1.1 treats the GitHub key `on` as boolean True.
    trigger = data.get("on", data.get(True))
    assert isinstance(trigger, dict), "workflow triggers must be a mapping"
    return trigger


def _job_steps(data: dict[str, Any]) -> list[dict[str, Any]]:
    jobs = data["jobs"]
    steps: list[dict[str, Any]] = []
    for job in jobs.values():
        steps.extend(job.get("steps") or [])
    return steps


def _step_text(steps: list[dict[str, Any]]) -> str:
    return json.dumps(steps)


def _synthesize(context: dict[str, str] | None = None) -> assertions.Template:
    from infra.stack import create_app

    app = create_app(context)
    stack = app.node.find_child("SportsLabProd")
    return assertions.Template.from_stack(stack)


def _resources(template: assertions.Template) -> dict[str, Any]:
    return template.to_json()["Resources"]


def _of_type(res: dict[str, Any], type_name: str) -> dict[str, Any]:
    return {key: value for key, value in res.items() if value["Type"] == type_name}


def test_dockerfile_builds_the_arm64_snapshot_recorder() -> None:
    text = _read(DOCKERFILE)
    assert "python:3.12-slim" in text
    assert "--frozen" in text
    assert "--no-dev" in text
    assert "uv" in text
    assert "dispatcher.snapshot_task" in text
    assert re.search(r"^USER\s+(?!root\b)\S+", text, re.MULTILINE)
    assert "WORKDIR" in text


def test_dockerignore_keeps_python_packaging_and_drops_secrets_and_data() -> None:
    text = _read(DOCKERIGNORE)
    for needle in DOCKERIGNORE_NEEDLES:
        assert needle in text, f".dockerignore must exclude {needle}"
    assert "pyproject.toml" not in {
        line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")
    }
    assert "uv.lock" not in {
        line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")
    }
    kept = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.startswith("#") and not line.startswith("!")
    ]
    assert "packages/" not in kept
    assert "packages" not in kept


def test_dockerfile_matches_the_fargate_snapshot_task() -> None:
    docker = _read(DOCKERFILE)
    template = _synthesize()
    res = _resources(template)
    [task] = [
        task["Properties"]
        for task in _of_type(res, "AWS::ECS::TaskDefinition").values()
        if task["Properties"]["Family"] == "sports-lab-snapshot"
    ]
    assert task["RuntimePlatform"]["CpuArchitecture"] == "ARM64"
    container = task["ContainerDefinitions"][0]
    assert container["Name"] == "snapshot"
    assert container["Command"] == ["python", "-m", "dispatcher.snapshot_task"]
    env = {item["Name"]: item["Value"] for item in container["Environment"]}
    assert env["BDL_API_KEY_SECRET"] == "sports-lab/bdl-api-key"
    assert env["RDS_SECRET_ID"] == "sports-lab/rds/credentials"
    assert "SCHEDULE_BUCKET" in env
    image = json.dumps(container["Image"])
    assert ":latest" in image
    [repo] = [
        repo
        for logical_id, repo in _of_type(res, "AWS::ECR::Repository").items()
        if logical_id.startswith("PipelineRepository")
    ]
    tags = {item["Key"]: item["Value"] for item in repo["Properties"].get("Tags", [])}
    assert tags.get("platform") == "linux/arm64"
    assert 'CMD ["python", "-m", "dispatcher.snapshot_task"]' in docker
    assert "ENTRYPOINT" not in docker


def test_deploy_workflow_oidc_guard_image_stack_and_frontend() -> None:
    data = _load_yaml(DEPLOY_WORKFLOW)
    text = _read(DEPLOY_WORKFLOW)
    trigger = _workflow_on(data)
    assert "push" in trigger
    branches = trigger["push"]["branches"]
    assert branches == ["master"]
    assert "workflow_dispatch" in trigger
    concurrency = data["concurrency"]
    assert concurrency["cancel-in-progress"] is False
    assert data["permissions"]["id-token"] == "write"
    assert data["permissions"]["contents"] == "read"
    steps = _job_steps(data)
    rendered = _step_text(steps)
    assert "aws-actions/configure-aws-credentials" in rendered
    assert DEPLOY_ROLE_ARN in text
    assert ACCOUNT_ID in text
    assert REGION in text
    assert "ALERT_EMAIL" in text
    assert PLACEHOLDER_EMAIL in text
    assert "linux/arm64" in text
    assert "latest" in text
    assert "github.sha" in text
    assert "amazon-ecr-login" in rendered or "amazon-ecr-login" in text
    assert "setup-qemu" in text
    assert "setup-buildx" in text
    assert "deploy SportsLabProd --require-approval never" in text
    assert "alertEmail=" in text
    assert "2.1150.0" in text
    assert "pnpm -r build" in text
    assert "s3 sync" in text
    assert "--delete" in text
    assert "create-invalidation" in text
    assert "/*" in text
    assert "EcrRepositoryUri" in text
    assert "StaticSiteBucketName" in text
    assert "CloudFrontDistributionId" in text
    creds_at = text.index("configure-aws-credentials")
    guard_at = text.index(PLACEHOLDER_EMAIL)
    assert guard_at < creds_at
    deploy_at = text.index("deploy SportsLabProd --require-approval never")
    assert guard_at < deploy_at


def test_deploy_job_is_gated_to_master() -> None:
    data = _load_yaml(DEPLOY_WORKFLOW)
    assert data["jobs"]["deploy"]["if"] == "github.ref == 'refs/heads/master'"


def test_deploy_passes_the_trimmed_alert_email() -> None:
    data = _load_yaml(DEPLOY_WORKFLOW)
    steps = data["jobs"]["deploy"]["steps"]
    guard = next(step for step in steps if step.get("id") == "alert_email")
    assert "tr -d" in guard["run"]
    assert "GITHUB_OUTPUT" in guard["run"]
    deploy = next(step for step in steps if step.get("name") == "Deploy SportsLabProd")
    assert deploy.get("env", {}).get("ALERT_EMAIL") == "${{ steps.alert_email.outputs.email }}"
    assert '-c alertEmail="$ALERT_EMAIL"' in deploy["run"]
    assert "steps.alert_email.outputs.email" not in deploy["run"]


def test_deploy_step_reuses_the_existing_github_oidc_provider() -> None:
    data = _load_yaml(DEPLOY_WORKFLOW)
    text = _read(DEPLOY_WORKFLOW)
    steps = data["jobs"]["deploy"]["steps"]
    deploy = next(step for step in steps if step.get("name") == "Deploy SportsLabProd")
    assert GITHUB_OIDC_CONTEXT_FLAG in deploy["run"]
    assert "list-open-id-connect-providers" not in text
    assert deploy.get("env", {}).get("ALERT_EMAIL") == "${{ steps.alert_email.outputs.email }}"
    assert '-c alertEmail="$ALERT_EMAIL"' in deploy["run"]
    assert "${{ steps.alert_email.outputs.email }}" not in deploy["run"]


def test_pre_launch_checklist_section_0_documents_existing_oidc_arn() -> None:
    checklist = _read(ROOT / "docs" / "pre-launch-checklist.md")
    section0 = checklist.split("## 0.", 1)[1].split("## 1.", 1)[0]
    assert GITHUB_OIDC_CONTEXT_FLAG in section0


def test_stack_reuses_the_account_github_oidc_provider() -> None:
    template = _synthesize(
        {
            "alertEmail": "test@example.com",
            "githubOidcProviderArn": EXISTING_GITHUB_OIDC_ARN,
        }
    )
    res = _resources(template)
    types = {value["Type"] for value in res.values()}
    assert "Custom::AWSCDKOpenIdConnectProvider" not in types
    assert _of_type(res, "AWS::IAM::OIDCProvider") == {}
    _role_id, role = next(
        (key, value)
        for key, value in _of_type(res, "AWS::IAM::Role").items()
        if "GitHubDeployRole" in key
    )
    trust = role["Properties"]["AssumeRolePolicyDocument"]["Statement"][0]
    assert trust["Principal"]["Federated"] == EXISTING_GITHUB_OIDC_ARN
    assert (
        trust["Condition"]["StringEquals"]["token.actions.githubusercontent.com:sub"] == GITHUB_SUB
    )
    for logical_id in STATEFUL_IDS:
        assert logical_id in res


def test_ci_node_job_builds_the_static_export() -> None:
    data = _load_yaml(CI_WORKFLOW)
    node = data["jobs"]["node"]
    commands = "\n".join(step.get("run", "") for step in node["steps"])
    assert "pnpm -r lint" in commands
    assert "pnpm -r test" in commands
    assert "pnpm -r build" in commands


def test_stack_publishes_deploy_outputs_and_lets_the_role_read_them() -> None:
    template = _synthesize()
    outputs = template.to_json()["Outputs"]
    for name in ("EcrRepositoryUri", "StaticSiteBucketName", "CloudFrontDistributionId"):
        assert name in outputs
        assert outputs[name]["Export"]["Name"] == f"SportsLabProd-{name}"
    res = _resources(template)
    role_id, role = next(
        (key, value)
        for key, value in _of_type(res, "AWS::IAM::Role").items()
        if "GitHubDeployRole" in key
    )
    assert role["Properties"].get("RoleName") == "GitHubDeployRole"
    trust = role["Properties"]["AssumeRolePolicyDocument"]["Statement"][0]
    assert (
        trust["Condition"]["StringEquals"]["token.actions.githubusercontent.com:sub"] == GITHUB_SUB
    )
    statements: list[dict[str, Any]] = []
    for policy in _of_type(res, "AWS::IAM::Policy").values():
        roles = policy["Properties"].get("Roles") or []
        if any(item.get("Ref") == role_id for item in roles if isinstance(item, dict)):
            statements.extend(policy["Properties"]["PolicyDocument"]["Statement"])
    rendered = json.dumps(statements)
    assert "cloudformation:DescribeStacks" in rendered
    for logical_id in STATEFUL_IDS:
        assert logical_id in res


def test_bootstrap_docs_and_task_summary() -> None:
    runbook = _read(ROOT / "docs" / "runbook.md")
    checklist = _read(ROOT / "docs" / "pre-launch-checklist.md")
    summary = _read(ROOT / "docs" / "task-summaries" / "SPO-200-deploy-workflow-dockerfile.md")
    for text in (runbook, checklist):
        assert "cdk bootstrap" in text
        assert "cdk deploy SportsLabProd" in text
        assert "alertEmail=" in text
        assert ACCOUNT_ID in text
        assert REGION in text
        assert "ALERT_EMAIL" in text
        assert "GitHubDeployRole" in text
    assert "SPO-200" in summary
    for needle in (
        "Workflow",
        "Prove-it-works",
        "Blast-radius",
        "uv run pytest",
        "uv run ruff check .",
        "cdk synth",
        GITHUB_SUB,
        "create-only",
        "RoleName",
    ):
        assert needle in summary
    summary_201 = _read(ROOT / "docs" / "task-summaries" / "SPO-201-deploy-oidc-arn.md")
    assert "SPO-201" in summary_201
    assert EXISTING_GITHUB_OIDC_ARN in summary_201
    assert not (ROOT / "docs" / "progress.md").exists()
