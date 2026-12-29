"""Independent CloudFormation probes for the sports-lab production stack.

These checks synthesize SportsLabProd the same way cdk.json does and read the
template. They do not call AWS.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
from aws_cdk import assertions

RDS_SECRET_NAME = "sports-lab/rds/credentials"
BDL_SECRET_NAME = "sports-lab/bdl-api-key"
GITHUB_SUB = "repo:eason034056@129682160/sports-lab@1492295245:ref:refs/heads/master"
LATEST_PATHS = ("/data/v1/public/latest/*", "/data/v1/public/slates/*")
GAMES_PATH = "/data/v1/public/games/*"
DATA_PATH = "/data/v1/*"
ACCOUNT_IN_ARN = re.compile(r"arn:aws:[a-z0-9-]+:[a-z0-9-]*:\d{12}:")


@pytest.fixture(scope="module")
def template() -> assertions.Template:
    """Synthesize the default production stack once for this module."""
    from infra.stack import create_app

    app = create_app()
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


def subnet_ids_by_type(res: dict[str, Any]) -> dict[str, set[str]]:
    """Map aws-cdk:subnet-type tag values to subnet logical ids."""
    found: dict[str, set[str]] = {}
    for logical_id, resource in of_type(res, "AWS::EC2::Subnet").items():
        tags = {tag["Key"]: tag["Value"] for tag in resource["Properties"].get("Tags", [])}
        subnet_type = tags.get("aws-cdk:subnet-type")
        if isinstance(subnet_type, str):
            found.setdefault(subnet_type, set()).add(logical_id)
    return found


def route_table_for_subnet(res: dict[str, Any]) -> dict[str, str]:
    """Map a subnet logical id to the route table associated with it."""
    found: dict[str, str] = {}
    for resource in of_type(res, "AWS::EC2::SubnetRouteTableAssociation").values():
        props = resource["Properties"]
        subnet_id = ref_id(props.get("SubnetId"))
        table_id = ref_id(props.get("RouteTableId"))
        if subnet_id and table_id:
            found[subnet_id] = table_id
    return found


def default_routes(res: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Map a route table logical id to its 0.0.0.0/0 route properties."""
    found: dict[str, dict[str, Any]] = {}
    for resource in of_type(res, "AWS::EC2::Route").values():
        props = resource["Properties"]
        if props.get("DestinationCidrBlock") != "0.0.0.0/0":
            continue
        table_id = ref_id(props.get("RouteTableId"))
        if table_id:
            found[table_id] = props
    return found


def bucket_ids_by_purpose(res: dict[str, Any]) -> dict[str, str]:
    """Map the purpose tag to the bucket logical id."""
    found: dict[str, str] = {}
    for logical_id, resource in of_type(res, "AWS::S3::Bucket").items():
        for tag in resource["Properties"].get("Tags", []):
            if tag.get("Key") == "purpose":
                found[tag["Value"]] = logical_id
    return found


def secret_by_name(res: dict[str, Any], name: str) -> dict[str, Any]:
    """Return the only secret whose Name property equals name."""
    matches = [
        resource
        for resource in of_type(res, "AWS::SecretsManager::Secret").values()
        if resource["Properties"].get("Name") == name
    ]
    assert len(matches) == 1
    return matches[0]


def distribution_config(res: dict[str, Any]) -> dict[str, Any]:
    """Return the only CloudFront distribution config."""
    distributions = list(of_type(res, "AWS::CloudFront::Distribution").values())
    assert len(distributions) == 1
    return distributions[0]["Properties"]["DistributionConfig"]


def cache_ttl(res: dict[str, Any], policy_id: str) -> tuple[int, int, int]:
    """Return min, default, and max TTL for a cache policy logical id."""
    config = res[policy_id]["Properties"]["CachePolicyConfig"]
    return int(config["MinTTL"]), int(config["DefaultTTL"]), int(config["MaxTTL"])


def statement_list(statement: Any) -> list[dict[str, Any]]:
    """Normalize a policy Statement value to a list of statements."""
    if isinstance(statement, list):
        return [item for item in statement if isinstance(item, dict)]
    if isinstance(statement, dict):
        return [statement]
    return []


def as_list(value: Any) -> list[Any]:
    """Return value as a list, wrapping a single string or object."""
    if isinstance(value, list):
        return value
    if value is None:
        return []
    return [value]


def test_cost_traps_are_absent(template: assertions.Template) -> None:
    """The template does not create the usual always-on cost traps."""
    for type_name in (
        "AWS::EC2::NatGateway",
        "AWS::EC2::EIP",
        "AWS::EC2::Instance",
        "AWS::EC2::VPCEndpoint",
        "AWS::KMS::Key",
        "AWS::RDS::DBCluster",
        "AWS::RDS::DBInstanceReadReplica",
    ):
        template.resource_count_is(type_name, 0)
    template.resource_count_is("AWS::EC2::VPC", 1)
    template.resource_count_is("AWS::RDS::DBInstance", 1)
    props = next(iter(of_type(resources(template), "AWS::RDS::DBInstance").values()))["Properties"]
    assert props["DBInstanceClass"] == "db.t4g.micro"
    assert props["MultiAZ"] is False
    assert props["StorageType"] == "gp3"
    assert int(props["AllocatedStorage"]) == 20
    for absent in (
        "MaxAllocatedStorage",
        "Iops",
        "StorageThroughput",
        "MonitoringInterval",
        "EnablePerformanceInsights",
        "EnableCloudwatchLogsExports",
    ):
        assert absent not in props
    config = distribution_config(resources(template))
    assert config["PriceClass"] == "PriceClass_100"


def test_public_subnets_reach_the_igw_and_isolated_subnets_do_not(
    template: assertions.Template,
) -> None:
    """Fargate can use a public IP. The database subnets have no internet route."""
    res = resources(template)
    by_type = subnet_ids_by_type(res)
    assert set(by_type) == {"Public", "Isolated"}
    assert len(by_type["Public"]) == 2
    assert len(by_type["Isolated"]) == 2
    tables = route_table_for_subnet(res)
    routes = default_routes(res)
    igw_ids = set(of_type(res, "AWS::EC2::InternetGateway"))
    assert len(igw_ids) == 1
    for subnet_id in by_type["Public"]:
        props = res[subnet_id]["Properties"]
        assert props["MapPublicIpOnLaunch"] is True
        route = routes[tables[subnet_id]]
        assert ref_id(route.get("GatewayId")) in igw_ids
        assert "NatGatewayId" not in route
        assert "InstanceId" not in route
    for subnet_id in by_type["Isolated"]:
        props = res[subnet_id]["Properties"]
        assert props["MapPublicIpOnLaunch"] is False
        assert tables[subnet_id] not in routes
    groups = list(of_type(res, "AWS::RDS::DBSubnetGroup").values())
    assert len(groups) == 1
    db_subnets = {ref_id(item) for item in groups[0]["Properties"]["SubnetIds"]}
    assert db_subnets == by_type["Isolated"]
    params = {
        resource["Properties"]["Name"]: resource["Properties"]["Value"]
        for resource in of_type(res, "AWS::SSM::Parameter").values()
    }
    assert params["/sports-lab/network/fargate-subnet-type"] == "PUBLIC"
    assert params["/sports-lab/network/fargate-assign-public-ip"] == "ENABLED"


def test_fargate_can_open_postgres_and_nothing_else_can(template: assertions.Template) -> None:
    """TCP 5432 is open only from the task security group, which can egress."""
    res = resources(template)
    db = next(iter(of_type(res, "AWS::RDS::DBInstance").values()))["Properties"]
    assert db["PubliclyAccessible"] is False
    assert "Port" not in db or int(db["Port"]) == 5432
    ingresses = list(of_type(res, "AWS::EC2::SecurityGroupIngress").values())
    assert len(ingresses) == 1
    rule = ingresses[0]["Properties"]
    assert rule["IpProtocol"] == "tcp"
    assert int(rule["FromPort"]) == 5432
    assert int(rule["ToPort"]) == 5432
    assert "CidrIp" not in rule
    assert "CidrIpv6" not in rule
    source = ref_id(rule.get("SourceSecurityGroupId"))
    destination = ref_id(rule.get("GroupId"))
    assert source and destination and source != destination
    fargate = res[source]["Properties"]
    assert not fargate.get("SecurityGroupIngress")
    assert any(
        item.get("IpProtocol") == "-1" and item.get("CidrIp") == "0.0.0.0/0"
        for item in fargate.get("SecurityGroupEgress", [])
    )
    db_group_ids = {ref_id(item) for item in db["VPCSecurityGroups"]}
    assert db_group_ids == {destination}


def test_rds_instance_is_snapshotted_not_destroyed(template: assertions.Template) -> None:
    """Removing the database keeps a snapshot. Backups cover seven days."""
    res = resources(template)
    resource = next(iter(of_type(res, "AWS::RDS::DBInstance").values()))
    assert resource["DeletionPolicy"] == "Snapshot"
    assert resource["UpdateReplacePolicy"] == "Snapshot"
    props = resource["Properties"]
    assert props["Engine"] == "postgres"
    assert str(props["EngineVersion"]).startswith("16")
    assert int(props["BackupRetentionPeriod"]) == 7
    assert props["StorageEncrypted"] is True
    password = json.dumps(props["MasterUserPassword"])
    assert "resolve:secretsmanager:" in password
    assert ":SecretString:password:" in password


def test_rds_master_secret_is_retained_on_delete(template: assertions.Template) -> None:
    """The generated RDS password secret survives stack delete and replacement."""
    secret = secret_by_name(resources(template), RDS_SECRET_NAME)
    assert secret.get("DeletionPolicy") == "Retain"
    assert secret.get("UpdateReplacePolicy") == "Retain"


def test_bdl_secret_is_retained_and_templates_have_no_password(
    template: assertions.Template,
) -> None:
    """The BallDontLie placeholder is retained, and no secret value is committed."""
    res = resources(template)
    bdl = secret_by_name(res, BDL_SECRET_NAME)
    assert bdl.get("DeletionPolicy") == "Retain"
    assert bdl.get("UpdateReplacePolicy") == "Retain"
    assert "SecretString" not in bdl["Properties"]
    rendered = json.dumps(template.to_json())
    assert "AKIA" not in rendered
    assert "ASIA" not in rendered
    assert not re.search(r"postgres(?:ql)?://[^:\s\"]+:[^@\s\"]+@", rendered)
    rds = secret_by_name(res, RDS_SECRET_NAME)
    generated = rds["Properties"]["GenerateSecretString"]
    assert generated["GenerateStringKey"] == "password"
    assert "password" not in generated["SecretStringTemplate"]
    assert '"username":"postgres"' in generated["SecretStringTemplate"]


def test_buckets_stay_private_encrypted_and_retained(template: assertions.Template) -> None:
    """All four buckets block public access, require TLS, encrypt, and are retained."""
    res = resources(template)
    purposes = bucket_ids_by_purpose(res)
    assert set(purposes) == {"raw", "models", "public-data", "site"}
    for purpose, bucket_id in purposes.items():
        resource = res[bucket_id]
        assert resource["DeletionPolicy"] == "Retain"
        assert resource["UpdateReplacePolicy"] == "Retain"
        props = resource["Properties"]
        assert props["PublicAccessBlockConfiguration"] == {
            "BlockPublicAcls": True,
            "BlockPublicPolicy": True,
            "IgnorePublicAcls": True,
            "RestrictPublicBuckets": True,
        }
        encryption = props["BucketEncryption"]["ServerSideEncryptionConfiguration"]
        assert encryption[0]["ServerSideEncryptionByDefault"]["SSEAlgorithm"] == "AES256"
        assert "KMSMasterKeyID" not in encryption[0]["ServerSideEncryptionByDefault"]
        assert _denies_insecure_transport(res, bucket_id)
        if purpose != "models":
            assert "VersioningConfiguration" not in props
    assert res[purposes["models"]]["Properties"]["VersioningConfiguration"]["Status"] == "Enabled"
    rules = res[purposes["public-data"]]["Properties"]["LifecycleConfiguration"]["Rules"]
    gamelog = [rule for rule in rules if rule.get("Prefix") == "gamelog/"]
    assert len(gamelog) == 1
    assert int(gamelog[0]["ExpirationInDays"]) == 3
    assert gamelog[0]["Status"] == "Enabled"


def _denies_insecure_transport(res: dict[str, Any], bucket_id: str) -> bool:
    """Return whether the bucket policy denies requests that are not TLS."""
    for resource in of_type(res, "AWS::S3::BucketPolicy").values():
        if ref_id(resource["Properties"].get("Bucket")) != bucket_id:
            continue
        for statement in statement_list(resource["Properties"]["PolicyDocument"]["Statement"]):
            secure = statement.get("Condition", {}).get("Bool", {}).get("aws:SecureTransport")
            resources = statement.get("Resource")
            covers_bucket = ref_id(resources) == bucket_id or any(
                ref_id(item) == bucket_id for item in as_list(resources)
            )
            if (
                statement.get("Effect") == "Deny"
                and statement.get("Action") in ("s3:*", ["s3:*"])
                and secure == "false"
                and covers_bucket
            ):
                return True
    return False


def test_cloudfront_oac_https_and_cache_ttls(template: assertions.Template) -> None:
    """OAC signs S3 reads, viewers are redirected to HTTPS, and TTLs match the spec."""
    res = resources(template)
    template.resource_count_is("AWS::CloudFront::OriginAccessControl", 2)
    template.resource_count_is("AWS::CloudFront::CloudFrontOriginAccessIdentity", 0)
    template.resource_count_is("AWS::CertificateManager::Certificate", 0)
    for resource in of_type(res, "AWS::CloudFront::OriginAccessControl").values():
        config = resource["Properties"]["OriginAccessControlConfig"]
        assert config["OriginAccessControlOriginType"] == "s3"
        assert config["SigningBehavior"] == "always"
        assert config["SigningProtocol"] == "sigv4"
    config = distribution_config(res)
    assert config["DefaultRootObject"] == "index.html"
    assert not config.get("Aliases")
    behaviors = [config["DefaultCacheBehavior"], *config["CacheBehaviors"]]
    for behavior in behaviors:
        assert behavior["ViewerProtocolPolicy"] == "redirect-to-https"
        assert behavior["Compress"] is True
    by_path = {item["PathPattern"]: item for item in config["CacheBehaviors"]}
    assert list(by_path) == [*LATEST_PATHS, GAMES_PATH, DATA_PATH]
    for path in (*LATEST_PATHS, DATA_PATH):
        policy_id = ref_id(by_path[path]["CachePolicyId"])
        assert policy_id
        assert cache_ttl(res, policy_id) == (60, 60, 60)
    games_policy = ref_id(by_path[GAMES_PATH]["CachePolicyId"])
    assert games_policy
    assert cache_ttl(res, games_policy) == (31_536_000, 31_536_000, 31_536_000)
    site_policy = ref_id(config["DefaultCacheBehavior"]["CachePolicyId"])
    assert site_policy
    assert cache_ttl(res, site_policy) == (0, 3600, 31_536_000)
    purposes = bucket_ids_by_purpose(res)
    for origin in config["Origins"]:
        assert origin["S3OriginConfig"]["OriginAccessIdentity"] == ""
        assert ref_id(origin.get("OriginAccessControlId"))
        assert "OriginPath" not in origin
    origin_buckets = {ref_id(origin["DomainName"]) for origin in config["Origins"]}
    assert origin_buckets == {purposes["site"], purposes["public-data"]}
    _assert_oac_object_read(res, purposes["site"])
    _assert_oac_object_read(res, purposes["public-data"])


def _assert_oac_object_read(res: dict[str, Any], bucket_id: str) -> None:
    """Require the CloudFront allow to be GetObject on this bucket, scoped to the distribution."""
    allows = []
    for resource in of_type(res, "AWS::S3::BucketPolicy").values():
        if ref_id(resource["Properties"].get("Bucket")) != bucket_id:
            continue
        for statement in statement_list(resource["Properties"]["PolicyDocument"]["Statement"]):
            if statement.get("Effect") == "Allow":
                allows.append(statement)
    assert len(allows) == 1
    allow = allows[0]
    assert allow["Action"] == "s3:GetObject"
    assert allow["Principal"] == {"Service": "cloudfront.amazonaws.com"}
    condition = allow["Condition"]["StringEquals"]["AWS:SourceArn"]
    assert ref_id(condition) is None
    rendered = json.dumps(condition)
    assert "cloudfront" in rendered
    assert ":distribution/" in rendered


def test_ecr_lifecycle_expires_untagged_after_one_day_and_keeps_ten(
    template: assertions.Template,
) -> None:
    """The pipeline repository scans on push, keeps ten images, and expires untagged ones."""
    [repo] = [
        repo
        for logical_id, repo in of_type(resources(template), "AWS::ECR::Repository").items()
        if logical_id.startswith("PipelineRepository")
    ]
    assert repo["DeletionPolicy"] == "Retain"
    assert repo["UpdateReplacePolicy"] == "Retain"
    assert repo["Properties"]["ImageScanningConfiguration"]["ScanOnPush"] is True
    policy = json.loads(repo["Properties"]["LifecyclePolicy"]["LifecyclePolicyText"])
    rules = {rule["rulePriority"]: rule for rule in policy["rules"]}
    assert set(rules) == {1, 2}
    untagged = rules[1]["selection"]
    assert untagged["tagStatus"] == "untagged"
    assert untagged["countType"] == "sinceImagePushed"
    assert untagged["countUnit"] == "days"
    assert int(untagged["countNumber"]) == 1
    assert rules[1]["action"]["type"] == "expire"
    keep = rules[2]["selection"]
    assert keep["tagStatus"] == "any"
    assert keep["countType"] == "imageCountMoreThan"
    assert int(keep["countNumber"]) == 10
    assert "countUnit" not in keep
    assert rules[2]["action"]["type"] == "expire"


def test_deploy_role_star_is_only_the_ecr_auth_token(template: assertions.Template) -> None:
    """Allow statements name specific resources, except ecr:GetAuthorizationToken."""
    res = resources(template)
    template.resource_count_is("AWS::IAM::User", 0)
    template.resource_count_is("AWS::IAM::AccessKey", 0)
    statements = []
    for resource in of_type(res, "AWS::IAM::Policy").values():
        statements.extend(statement_list(resource["Properties"]["PolicyDocument"]["Statement"]))
    for resource in of_type(res, "AWS::IAM::Role").values():
        trust_doc = resource["Properties"].get("AssumeRolePolicyDocument", {})
        trust = json.dumps(trust_doc)
        assert '"Action": "*"' not in trust
        if "token.actions.githubusercontent.com" in trust:
            assert GITHUB_SUB in trust
        else:
            assert GITHUB_SUB not in trust
            statement = trust_doc["Statement"][0]
            assert "Service" in statement["Principal"]
        for policy in resource["Properties"].get("Policies", []) or []:
            statements.extend(statement_list(policy["PolicyDocument"]["Statement"]))
    assert statements
    for statement in statements:
        assert statement.get("Effect", "Allow") == "Allow"
        actions = as_list(statement.get("Action"))
        assert actions
        assert "*" not in actions
        assert all(not action.endswith(":*") for action in actions)
        assert "NotAction" not in statement
        resources_value = as_list(statement.get("Resource"))
        if actions == ["ecr:GetAuthorizationToken"]:
            assert resources_value == ["*"]
            continue
        assert "*" not in resources_value
    rendered = json.dumps(template.to_json())
    assert ACCOUNT_IN_ARN.search(rendered) is None
    assert "arn:aws:iam::" in rendered
    assert '{"Ref": "AWS::AccountId"}' in rendered
