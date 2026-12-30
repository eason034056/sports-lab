"""The workflow that runs experiments on prepared data."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

FOLDER = Path(__file__).resolve().parents[2] / ".github" / "workflows"
WORKFLOW = FOLDER / "experiments.yml"


@pytest.fixture(scope="module")
def workflow() -> dict[Any, Any]:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def test_it_runs_only_by_hand_on_dev_with_the_experiment_role(workflow: dict[Any, Any]) -> None:
    # PyYAML 1.1 reads the key ``on`` as True.
    assert list(workflow[True]) == ["workflow_dispatch"]
    assert list(workflow[True]["workflow_dispatch"]["inputs"]) == ["data_id", "mode"]
    assert workflow["permissions"] == {"id-token": "write", "contents": "read"}
    [job] = workflow["jobs"].values()
    assert job["if"] == "github.ref == 'refs/heads/dev'"
    [role] = [step["with"] for step in job["steps"] if "role-to-assume" in step.get("with", {})]
    assert role["role-to-assume"] == "arn:aws:iam::031976263011:role/GitHubExperimentRole"


def test_it_does_a_trial_unless_a_score_is_chosen(workflow: dict[Any, Any]) -> None:
    mode = workflow[True]["workflow_dispatch"]["inputs"]["mode"]
    assert (mode["type"], mode["options"], mode["default"]) == (
        "choice",
        ["trial", "score"],
        "trial",
    )
    [job] = workflow["jobs"].values()
    [step] = [step for step in job["steps"] if "dispatcher." in step.get("run", "")]
    assert "dispatcher.run_experiments" in step["run"]
    assert '"--$MODE"' in step["run"]
    assert step["env"]["MODE"] == "${{ inputs.mode }}"


def test_what_is_typed_in_never_becomes_part_of_a_command(workflow: dict[Any, Any]) -> None:
    [job] = workflow["jobs"].values()
    assert not [step for step in job["steps"] if "${{" in step.get("run", "")]


def test_it_keeps_no_files(workflow: dict[Any, Any]) -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "upload-artifact" not in text
    assert "actions/cache" not in text
    [job] = workflow["jobs"].values()
    [uv] = [step for step in job["steps"] if "setup-uv" in step.get("uses", "")]
    assert uv["with"]["enable-cache"] is False


def test_every_action_is_pinned_like_the_other_workflows() -> None:
    others = "".join(
        path.read_text(encoding="utf-8") for path in FOLDER.glob("*.yml") if path != WORKFLOW
    )
    lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
    pins = [line.split("uses: ")[1] for line in lines if "uses: " in line]
    assert pins
    assert [pin for pin in pins if pin not in others] == []


def test_a_busy_machine_does_not_slow_the_predictions() -> None:
    [job] = yaml.safe_load(WORKFLOW.read_text())["jobs"].values()
    [run] = [step for step in job["steps"] if "run_experiments" in step.get("run", "")]
    assert run["env"]["OMP_NUM_THREADS"] == "1"
