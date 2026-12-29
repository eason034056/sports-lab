"""Least-privilege RawBucket access for one-off sports-lab-snapshot Fargate runs.

Daily ingest puts ``schedule.json`` and the forward report. Injury fetch puts PDFs under
``nba/injury-reports/``. Injury parse and backfill get those same keys.
Odds import lists and gets ``odds-history-raw/`` and ``odds-history-delta/``.
These checks synthesize SportsLabProd and read SnapshotTaskRole. They do not
call AWS.
"""

from __future__ import annotations

import json
from typing import Any

from aws_cdk import assertions

INJURY_OBJECT_PREFIX = "nba/injury-reports/*"
ODDS_RAW_OBJECT_PREFIX = "odds-history-raw/*"
ODDS_DELTA_OBJECT_PREFIX = "odds-history-delta/*"
CLAIMS_OBJECT_PREFIX = "claims/*"
REPORT_OBJECT_PREFIX = "reports/forward-test/*"
SCHEDULE_KEY = "schedule.json"
# ListObjectsV2 Prefix is the s3:// URI path. Checklist URIs keep the trailing
# slash; split_s3_uri also accepts the same path with the slash omitted.
LIST_PREFIXES = (
    "odds-history-raw/*",
    "odds-history-raw/",
    "odds-history-raw",
    "odds-history-delta/*",
    "odds-history-delta/",
    "odds-history-delta",
    "nba/injury-reports/*",
    "nba/injury-reports/",
    "nba/injury-reports",
    "claims/*",
    "claims/",
    "claims",
)
SCOPED_LIST_PREFIXES = frozenset(LIST_PREFIXES)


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


def _raw_bucket_id(res: dict[str, Any]) -> str:
    matches = [
        logical_id
        for logical_id, resource in _of_type(res, "AWS::S3::Bucket").items()
        if any(
            tag.get("Key") == "purpose" and tag.get("Value") == "raw"
            for tag in resource["Properties"].get("Tags", [])
        )
    ]
    assert len(matches) == 1
    return matches[0]


def _snapshot_task_role_id(res: dict[str, Any]) -> str:
    [task] = [
        task["Properties"]
        for task in _of_type(res, "AWS::ECS::TaskDefinition").values()
        if task["Properties"]["Family"] == "sports-lab-snapshot"
    ]
    role_id = _ref_id(task["TaskRoleArn"])
    assert role_id is not None
    assert role_id.startswith("SnapshotTaskRole")
    return role_id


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
    """Return the key suffix of an S3 object ARN, or None when this is not that form."""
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


def _suffixes_for_action(statements: list[dict[str, Any]], action: str, bucket_id: str) -> set[str]:
    suffixes: set[str] = set()
    for statement in statements:
        if action not in _actions(statement):
            continue
        for resource in _as_list(statement.get("Resource")):
            suffix = _object_suffix(resource, bucket_id)
            if suffix is not None:
                suffixes.add(suffix)
    return suffixes


def _list_bucket_statements(statements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [statement for statement in statements if "s3:ListBucket" in _actions(statement)]


def _list_prefixes(statement: dict[str, Any]) -> list[str]:
    condition = statement.get("Condition") or {}
    prefixes: list[str] = []
    for operator in ("StringLike", "StringEquals"):
        value = (condition.get(operator) or {}).get("s3:prefix")
        prefixes.extend(str(item) for item in _as_list(value))
    return prefixes


def test_snapshot_task_role_can_put_schedule_json() -> None:
    """Daily ingest writes schedule.json. PutObject must include that key."""
    res = _resources(_template())
    bucket_id = _raw_bucket_id(res)
    statements = _statements_for_role(res, _snapshot_task_role_id(res))
    put_suffixes = _suffixes_for_action(statements, "s3:PutObject", bucket_id)
    get_suffixes = _suffixes_for_action(statements, "s3:GetObject", bucket_id)
    assert SCHEDULE_KEY in put_suffixes
    assert SCHEDULE_KEY in get_suffixes
    assert CLAIMS_OBJECT_PREFIX in put_suffixes
    assert CLAIMS_OBJECT_PREFIX in get_suffixes


def test_snapshot_task_role_can_read_and_write_injury_pdfs() -> None:
    """Injury fetch puts PDFs; parse and backfill get the stored keys."""
    res = _resources(_template())
    bucket_id = _raw_bucket_id(res)
    statements = _statements_for_role(res, _snapshot_task_role_id(res))
    assert INJURY_OBJECT_PREFIX in _suffixes_for_action(statements, "s3:GetObject", bucket_id)
    assert INJURY_OBJECT_PREFIX in _suffixes_for_action(statements, "s3:PutObject", bucket_id)


def test_snapshot_task_role_can_write_the_forward_report() -> None:
    """The daily job rebuilds the whole report, so it never has to read the old one."""
    res = _resources(_template())
    bucket_id = _raw_bucket_id(res)
    statements = _statements_for_role(res, _snapshot_task_role_id(res))
    assert REPORT_OBJECT_PREFIX in _suffixes_for_action(statements, "s3:PutObject", bucket_id)


def test_snapshot_task_role_can_read_odds_history_objects() -> None:
    """Odds import GetObject is limited to the two raw-bucket history prefixes."""
    res = _resources(_template())
    bucket_id = _raw_bucket_id(res)
    statements = _statements_for_role(res, _snapshot_task_role_id(res))
    get_suffixes = _suffixes_for_action(statements, "s3:GetObject", bucket_id)
    assert ODDS_RAW_OBJECT_PREFIX in get_suffixes
    assert ODDS_DELTA_OBJECT_PREFIX in get_suffixes
    put_suffixes = _suffixes_for_action(statements, "s3:PutObject", bucket_id)
    assert ODDS_RAW_OBJECT_PREFIX not in put_suffixes
    assert ODDS_DELTA_OBJECT_PREFIX not in put_suffixes


def test_snapshot_task_role_lists_only_needed_raw_prefixes() -> None:
    """ListObjectsV2 needs ListBucket on the raw bucket, scoped by s3:prefix."""
    res = _resources(_template())
    bucket_id = _raw_bucket_id(res)
    statements = _statements_for_role(res, _snapshot_task_role_id(res))
    list_statements = [
        statement
        for statement in _list_bucket_statements(statements)
        if any(
            _is_bucket_arn(resource, bucket_id) for resource in _as_list(statement.get("Resource"))
        )
    ]
    assert list_statements
    covered: set[str] = set()
    for statement in list_statements:
        resources = _as_list(statement.get("Resource"))
        assert resources
        assert all(_is_bucket_arn(resource, bucket_id) for resource in resources)
        prefixes = _list_prefixes(statement)
        assert prefixes
        assert set(prefixes) <= SCOPED_LIST_PREFIXES
        covered.update(prefixes)
    for required in (
        "odds-history-raw/*",
        "odds-history-delta/*",
        "nba/injury-reports/*",
        "claims/*",
        "odds-history-raw",
        "odds-history-delta",
    ):
        assert required in covered


def test_snapshot_task_role_raw_access_stays_least_privilege() -> None:
    """No s3:* wildcard, no bucket-wide object grant, no unconditioned ListBucket."""
    res = _resources(_template())
    bucket_id = _raw_bucket_id(res)
    statements = _statements_for_role(res, _snapshot_task_role_id(res))
    rendered = json.dumps(statements)
    assert "s3:*" not in rendered
    assert _list_bucket_statements(statements)
    allowed_get = {
        SCHEDULE_KEY,
        CLAIMS_OBJECT_PREFIX,
        INJURY_OBJECT_PREFIX,
        ODDS_RAW_OBJECT_PREFIX,
        ODDS_DELTA_OBJECT_PREFIX,
    }
    allowed_put = {
        SCHEDULE_KEY,
        CLAIMS_OBJECT_PREFIX,
        INJURY_OBJECT_PREFIX,
        REPORT_OBJECT_PREFIX,
    }
    assert _suffixes_for_action(statements, "s3:GetObject", bucket_id) <= allowed_get
    assert _suffixes_for_action(statements, "s3:PutObject", bucket_id) <= allowed_put
    for statement in statements:
        actions = _actions(statement)
        assert "*" not in actions
        assert all(
            not action.startswith("s3:")
            or action
            in {
                "s3:GetObject",
                "s3:PutObject",
                "s3:ListBucket",
            }
            for action in actions
        )
        for resource in _as_list(statement.get("Resource")):
            suffix = _object_suffix(resource, bucket_id)
            if suffix is not None:
                assert suffix != "*"
                assert not suffix.endswith("/*") or suffix in {
                    CLAIMS_OBJECT_PREFIX,
                    INJURY_OBJECT_PREFIX,
                    ODDS_RAW_OBJECT_PREFIX,
                    ODDS_DELTA_OBJECT_PREFIX,
                    REPORT_OBJECT_PREFIX,
                }
        if "s3:ListBucket" in actions and any(
            _is_bucket_arn(resource, bucket_id) for resource in _as_list(statement.get("Resource"))
        ):
            assert statement.get("Condition")
            prefixes = _list_prefixes(statement)
            assert prefixes
            assert "*" not in prefixes
            assert "" not in prefixes
