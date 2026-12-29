"""CloudFormation assertions for the sports-lab production stack.

The checks follow the production spec: one us-east-1 stack, no NAT gateway,
no VPC endpoints, a private Postgres instance, four locked-down buckets,
CloudFront on the default domain, and GitHub OIDC deploy access.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
from aws_cdk import Stack, assertions

GITHUB_SUB = "repo:eason034056@129682160/sports-lab@1492295245:ref:refs/heads/master"
OIDC_URL = "https://token.actions.githubusercontent.com"
DEFAULT_ALERT_EMAIL = "alerts@example.com"
IMPORTED_OIDC_ARN = "arn:aws:iam::111111111111:oidc-provider/token.actions.githubusercontent.com"
LATEST_PATHS = ("/data/v1/public/latest/*", "/data/v1/public/slates/*")
GAMES_PATH = "/data/v1/public/games/*"
DATA_PATH = "/data/v1/*"
BUCKET_PARAMETERS = {
    "/sports-lab/buckets/raw": "raw",
    "/sports-lab/buckets/models": "models",
    "/sports-lab/buckets/public-data": "public-data",
    "/sports-lab/buckets/site": "site",
}
SECRET_ASSIGNMENT = re.compile(r"(?i)(?:api[_-]?key|balldontlie)[\"'\s]*[:=][\"'\s]*[0-9a-f]{31,}")


def synthesize(context: dict[str, str] | None = None) -> assertions.Template:
    """Synthesize the production stack and return its CloudFormation template."""
    from infra.stack import create_app

    app = create_app(context)
    stack = app.node.find_child("SportsLabProd")
    return assertions.Template.from_stack(stack)


@pytest.fixture(scope="module")
def template() -> assertions.Template:
    """Template shared by the tests that use the default context."""
    return synthesize()


def resources(template: assertions.Template) -> dict[str, Any]:
    """Return the template Resources map."""
    return template.to_json()["Resources"]


def of_type(res: dict[str, Any], type_name: str) -> dict[str, Any]:
    """Return resources of one CloudFormation type, keyed by logical id."""
    return {key: value for key, value in res.items() if value["Type"] == type_name}


def logical_refs(value: Any) -> list[str]:
    """Collect logical ids referenced by Ref and Fn::GetAtt."""
    found: list[str] = []
    if isinstance(value, dict):
        if set(value) == {"Ref"} and isinstance(value["Ref"], str):
            found.append(value["Ref"])
        target = value.get("Fn::GetAtt")
        if isinstance(target, list) and target and isinstance(target[0], str):
            found.append(target[0])
        for child in value.values():
            found.extend(logical_refs(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(logical_refs(child))
    return found


def ref_id(value: Any) -> str | None:
    """Return the logical id from a Ref or Fn::GetAtt value."""
    if isinstance(value, dict) and isinstance(value.get("Ref"), str):
        return value["Ref"]
    if isinstance(value, dict) and isinstance(value.get("Fn::GetAtt"), list):
        target = value["Fn::GetAtt"]
        if target and isinstance(target[0], str):
            return target[0]
    return None


def bucket_ids_by_purpose(res: dict[str, Any]) -> dict[str, str]:
    """Map the purpose tag to the bucket logical id."""
    found: dict[str, str] = {}
    for logical_id, resource in of_type(res, "AWS::S3::Bucket").items():
        for tag in resource["Properties"].get("Tags", []):
            if tag.get("Key") == "purpose":
                found[tag["Value"]] = logical_id
    return found


def denies_insecure_transport(res: dict[str, Any], bucket_id: str) -> bool:
    """Return whether the bucket policy denies requests that are not TLS."""
    for resource in of_type(res, "AWS::S3::BucketPolicy").values():
        if ref_id(resource["Properties"].get("Bucket")) != bucket_id:
            continue
        for statement in resource["Properties"]["PolicyDocument"]["Statement"]:
            secure = statement.get("Condition", {}).get("Bool", {}).get("aws:SecureTransport")
            if statement.get("Effect") == "Deny" and secure == "false":
                return True
    return False


def public_subnet_ids(res: dict[str, Any]) -> set[str]:
    """Return subnet logical ids whose route table sends 0.0.0.0/0 to an internet gateway."""
    igw_ids = set(of_type(res, "AWS::EC2::InternetGateway"))
    public_tables: set[str] = set()
    for resource in of_type(res, "AWS::EC2::Route").values():
        props = resource["Properties"]
        if props.get("DestinationCidrBlock") != "0.0.0.0/0":
            continue
        if ref_id(props.get("GatewayId")) in igw_ids:
            table_id = ref_id(props.get("RouteTableId"))
            if table_id:
                public_tables.add(table_id)
    public: set[str] = set()
    for resource in of_type(res, "AWS::EC2::SubnetRouteTableAssociation").values():
        props = resource["Properties"]
        if ref_id(props.get("RouteTableId")) in public_tables:
            subnet_id = ref_id(props.get("SubnetId"))
            if subnet_id:
                public.add(subnet_id)
    return public


def ingress_rules(res: dict[str, Any]) -> list[dict[str, Any]]:
    """Return every security group ingress rule, with the destination group id."""
    rules: list[dict[str, Any]] = []
    for logical_id, resource in of_type(res, "AWS::EC2::SecurityGroup").items():
        for rule in resource["Properties"].get("SecurityGroupIngress", []) or []:
            rules.append({**rule, "_group": logical_id})
    for resource in of_type(res, "AWS::EC2::SecurityGroupIngress").values():
        props = dict(resource["Properties"])
        props["_group"] = ref_id(props.get("GroupId"))
        rules.append(props)
    return rules


def group_allows_all_outbound(res: dict[str, Any], group_id: str) -> bool:
    """Return whether the security group allows every outbound protocol to the internet."""
    rules = list(res[group_id]["Properties"].get("SecurityGroupEgress") or [])
    for resource in of_type(res, "AWS::EC2::SecurityGroupEgress").values():
        if ref_id(resource["Properties"].get("GroupId")) == group_id:
            rules.append(resource["Properties"])
    return any(
        rule.get("IpProtocol") == "-1" and rule.get("CidrIp") == "0.0.0.0/0" for rule in rules
    )


def distribution_config(res: dict[str, Any]) -> dict[str, Any]:
    """Return the only CloudFront distribution config."""
    distributions = list(of_type(res, "AWS::CloudFront::Distribution").values())
    assert len(distributions) == 1
    return distributions[0]["Properties"]["DistributionConfig"]


def cache_ttl(res: dict[str, Any], policy_id: str) -> tuple[int, int, int]:
    """Return min, default, and max TTL for a cache policy logical id."""
    config = res[policy_id]["Properties"]["CachePolicyConfig"]
    return int(config["MinTTL"]), int(config["DefaultTTL"]), int(config["MaxTTL"])


def policy_accepts_compressed_encoding(res: dict[str, Any], policy_id: str) -> bool:
    """Return whether a cache policy forwards gzip and brotli accept-encoding."""
    params = res[policy_id]["Properties"]["CachePolicyConfig"][
        "ParametersInCacheKeyAndForwardedToOrigin"
    ]
    return bool(params.get("EnableAcceptEncodingGzip") and params.get("EnableAcceptEncodingBrotli"))


def github_deploy_role(res: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Return the role whose trust policy names the sports-lab master branch."""
    matches = [
        (logical_id, resource)
        for logical_id, resource in of_type(res, "AWS::IAM::Role").items()
        if GITHUB_SUB in json.dumps(resource["Properties"].get("AssumeRolePolicyDocument", {}))
    ]
    assert len(matches) == 1
    return matches[0]


def statements_for_role(res: dict[str, Any], role_id: str) -> list[dict[str, Any]]:
    """Return identity-policy statements attached to a role logical id."""
    found: list[dict[str, Any]] = []
    for resource in of_type(res, "AWS::IAM::Policy").values():
        role_ids = [ref_id(role) for role in resource["Properties"].get("Roles", [])]
        if role_id not in role_ids:
            continue
        statement = resource["Properties"]["PolicyDocument"]["Statement"]
        found.extend(statement if isinstance(statement, list) else [statement])
    for resource in of_type(res, "AWS::IAM::Role").values():
        if GITHUB_SUB not in json.dumps(resource):
            continue
        for policy in resource["Properties"].get("Policies", []) or []:
            statement = policy["PolicyDocument"]["Statement"]
            found.extend(statement if isinstance(statement, list) else [statement])
    return found


def statement_actions(statement: dict[str, Any]) -> list[str]:
    """Return the actions on a policy statement as a list."""
    action = statement.get("Action", [])
    if isinstance(action, str):
        return [action]
    return list(action)


def ssm_parameters(res: dict[str, Any]) -> dict[str, Any]:
    """Map SSM parameter names to their values."""
    return {
        resource["Properties"]["Name"]: resource["Properties"]["Value"]
        for resource in of_type(res, "AWS::SSM::Parameter").values()
    }


def db_instance(res: dict[str, Any]) -> dict[str, Any]:
    """Return the only RDS DB instance properties."""
    instances = list(of_type(res, "AWS::RDS::DBInstance").values())
    assert len(instances) == 1
    return instances[0]["Properties"]


def test_single_production_stack_in_us_east_1() -> None:
    """The app defines one production stack in us-east-1."""
    from infra.stack import create_app

    app = create_app()
    stacks = [child for child in app.node.children if isinstance(child, Stack)]
    assert len(stacks) == 1
    assert stacks[0].node.id == "SportsLabProd"
    assert stacks[0].region == "us-east-1"
    assert "staging" not in stacks[0].stack_name.lower()


def test_stage_context_does_not_add_a_staging_stack() -> None:
    """A stage context value does not create a second environment."""
    from infra.stack import create_app

    app = create_app({"stage": "staging"})
    stacks = [child for child in app.node.children if isinstance(child, Stack)]
    assert [stack.node.id for stack in stacks] == ["SportsLabProd"]


def test_no_nat_gateways_or_vpc_endpoints(template: assertions.Template) -> None:
    """Public tasks use public IPs, so the VPC has no NAT gateway and no interface endpoints."""
    template.resource_count_is("AWS::EC2::NatGateway", 0)
    template.resource_count_is("AWS::EC2::VPCEndpoint", 0)
    template.resource_count_is("AWS::EC2::VPC", 1)


def test_public_subnets_and_isolated_database_subnets(template: assertions.Template) -> None:
    """Fargate can use public subnets, and the database subnet group stays off those routes."""
    res = resources(template)
    public = public_subnet_ids(res)
    assert public
    groups = list(of_type(res, "AWS::RDS::DBSubnetGroup").values())
    assert len(groups) == 1
    db_subnets = {ref_id(item) for item in groups[0]["Properties"]["SubnetIds"]}
    assert db_subnets
    assert None not in db_subnets
    assert db_subnets.isdisjoint(public)


def test_fargate_sg_has_no_inbound_and_rds_allows_only_5432(template: assertions.Template) -> None:
    """The task security group has no inbound rules, and Postgres accepts only that group."""
    res = resources(template)
    rules = ingress_rules(res)
    assert len(rules) == 1
    rule = rules[0]
    assert rule.get("IpProtocol") == "tcp"
    assert int(rule["FromPort"]) == 5432
    assert int(rule["ToPort"]) == 5432
    assert "CidrIp" not in rule
    assert "CidrIpv6" not in rule
    source = ref_id(rule.get("SourceSecurityGroupId"))
    assert source
    assert rule["_group"] != source
    assert group_allows_all_outbound(res, source)
    fargate = res[source]["Properties"]
    assert not fargate.get("SecurityGroupIngress")


def test_rds_postgres_16_micro_single_az_gp3_encrypted_private(
    template: assertions.Template,
) -> None:
    """Postgres 16 runs as a single-AZ db.t4g.micro with encrypted gp3 storage."""
    props = db_instance(resources(template))
    assert props["Engine"] == "postgres"
    assert str(props["EngineVersion"]).startswith("16")
    assert props["DBInstanceClass"] == "db.t4g.micro"
    assert props["MultiAZ"] is False
    assert props["StorageType"] == "gp3"
    assert int(props["AllocatedStorage"]) == 20
    assert props["StorageEncrypted"] is True
    assert props["PubliclyAccessible"] is False


def test_rds_backup_retention_enables_pitr_and_instance_can_be_stopped(
    template: assertions.Template,
) -> None:
    """Seven-day backups enable PITR. Deletion protection stays on, and the instance can stop."""
    res = resources(template)
    props = db_instance(res)
    assert int(props["BackupRetentionPeriod"]) == 7
    assert props["DeletionProtection"] is True
    assert props["Engine"] == "postgres"
    assert props["MultiAZ"] is False
    assert "SourceDBInstanceIdentifier" not in props
    assert of_type(res, "AWS::RDS::DBCluster") == {}
    params = ssm_parameters(res)
    assert params["/sports-lab/rds/off-season-stop-months"] == "7,8,9"


def test_rds_password_comes_from_secrets_manager(template: assertions.Template) -> None:
    """The database password is a generated Secrets Manager field, not a string in the template."""
    res = resources(template)
    props = db_instance(res)
    assert props["MasterUsername"] == "postgres"
    password = json.dumps(props["MasterUserPassword"])
    assert "resolve:secretsmanager:" in password
    assert "SecretString:password" in password
    secrets = [
        resource
        for resource in of_type(res, "AWS::SecretsManager::Secret").values()
        if resource["Properties"].get("Name") == "sports-lab/rds/credentials"
    ]
    assert len(secrets) == 1
    generated = secrets[0]["Properties"]["GenerateSecretString"]
    assert generated["GenerateStringKey"] == "password"
    assert '"username":"postgres"' in generated["SecretStringTemplate"]
    assert secrets[0]["DeletionPolicy"] == "Retain"
    assert secrets[0]["UpdateReplacePolicy"] == "Retain"


def test_exactly_four_locked_down_buckets(template: assertions.Template) -> None:
    """Four buckets block public access, use SSE-S3, and deny non-TLS requests."""
    res = resources(template)
    template.resource_count_is("AWS::S3::Bucket", 4)
    purposes = bucket_ids_by_purpose(res)
    assert set(purposes) == {"raw", "models", "public-data", "site"}
    for bucket_id in purposes.values():
        props = res[bucket_id]["Properties"]
        encryption = props["BucketEncryption"]["ServerSideEncryptionConfiguration"]
        assert encryption[0]["ServerSideEncryptionByDefault"]["SSEAlgorithm"] == "AES256"
        block = props["PublicAccessBlockConfiguration"]
        assert block == {
            "BlockPublicAcls": True,
            "BlockPublicPolicy": True,
            "IgnorePublicAcls": True,
            "RestrictPublicBuckets": True,
        }
        assert denies_insecure_transport(res, bucket_id)


def test_models_bucket_is_versioned(template: assertions.Template) -> None:
    """Model artifacts, feature lists, and eval outputs are kept with S3 versioning."""
    res = resources(template)
    bucket_id = bucket_ids_by_purpose(res)["models"]
    props = res[bucket_id]["Properties"]
    assert props["VersioningConfiguration"]["Status"] == "Enabled"
    rules = props["LifecycleConfiguration"]["Rules"]
    noncurrent = [
        rule["NoncurrentVersionExpiration"]["NoncurrentDays"]
        for rule in rules
        if "NoncurrentVersionExpiration" in rule
    ]
    assert noncurrent == [90]


def test_public_data_expires_gamelog_after_three_days(template: assertions.Template) -> None:
    """Only the public-data bucket expires the gamelog prefix after three days."""
    res = resources(template)
    purposes = bucket_ids_by_purpose(res)
    rules = res[purposes["public-data"]]["Properties"]["LifecycleConfiguration"]["Rules"]
    gamelog = [
        rule
        for rule in rules
        if rule.get("Prefix") == "gamelog/" or rule.get("Filter", {}).get("Prefix") == "gamelog/"
    ]
    assert len(gamelog) == 1
    assert int(gamelog[0]["ExpirationInDays"]) == 3
    assert gamelog[0]["Status"] == "Enabled"
    for purpose, bucket_id in purposes.items():
        if purpose == "public-data":
            continue
        other_rules = (
            res[bucket_id]["Properties"].get("LifecycleConfiguration", {}).get("Rules", [])
        )
        assert all(rule.get("Prefix") != "gamelog/" for rule in other_rules)


def test_cloudfront_uses_default_domain_and_oac(template: assertions.Template) -> None:
    """The distribution has no custom domain and reads both buckets through OAC."""
    res = resources(template)
    template.resource_count_is("AWS::CertificateManager::Certificate", 0)
    template.resource_count_is("AWS::Route53::HostedZone", 0)
    template.resource_count_is("AWS::Route53::RecordSet", 0)
    config = distribution_config(res)
    assert not config.get("Aliases")
    assert "ViewerCertificate" not in config or "AcmCertificateArn" not in json.dumps(
        config.get("ViewerCertificate")
    )
    assert config["DefaultRootObject"] == "index.html"
    purposes = bucket_ids_by_purpose(res)
    origins = {origin["Id"]: origin for origin in config["Origins"]}
    assert len(origins) == 2
    for origin in origins.values():
        assert origin["S3OriginConfig"]["OriginAccessIdentity"] == ""
        assert ref_id(origin.get("OriginAccessControlId"))
    origin_buckets = {ref_id(origin["DomainName"]) for origin in origins.values()}
    assert origin_buckets == {purposes["site"], purposes["public-data"]}
    default_origin = origins[config["DefaultCacheBehavior"]["TargetOriginId"]]
    assert ref_id(default_origin["DomainName"]) == purposes["site"]
    data_patterns = {item["PathPattern"] for item in config["CacheBehaviors"]}
    assert data_patterns == {*LATEST_PATHS, GAMES_PATH, DATA_PATH}
    for behavior in config["CacheBehaviors"]:
        origin = origins[behavior["TargetOriginId"]]
        assert ref_id(origin["DomainName"]) == purposes["public-data"]
    order = [item["PathPattern"] for item in config["CacheBehaviors"]]
    assert order.index(DATA_PATH) > order.index(LATEST_PATHS[0])
    assert order.index(DATA_PATH) > order.index(GAMES_PATH)


def test_cloudfront_compresses_site_and_json(template: assertions.Template) -> None:
    """Site and JSON behaviors compress responses and accept gzip and brotli."""
    res = resources(template)
    config = distribution_config(res)
    behaviors = [config["DefaultCacheBehavior"], *config["CacheBehaviors"]]
    assert behaviors
    for behavior in behaviors:
        assert behavior["Compress"] is True
        policy_id = ref_id(behavior["CachePolicyId"])
        assert policy_id
        assert policy_accepts_compressed_encoding(res, policy_id)


def test_cloudfront_cache_ttls(template: assertions.Template) -> None:
    """Latest and slates stay cached for 60 seconds. Dated games stay cached for one year."""
    res = resources(template)
    config = distribution_config(res)
    by_path = {item["PathPattern"]: item for item in config["CacheBehaviors"]}
    for path in LATEST_PATHS:
        assert cache_ttl(res, ref_id(by_path[path]["CachePolicyId"]) or "") == (60, 60, 60)
    assert cache_ttl(res, ref_id(by_path[GAMES_PATH]["CachePolicyId"]) or "") == (
        31_536_000,
        31_536_000,
        31_536_000,
    )


def pipeline_repository(res: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Return the repository that holds the production image."""
    [match] = [
        (logical_id, repo)
        for logical_id, repo in of_type(res, "AWS::ECR::Repository").items()
        if logical_id.startswith("PipelineRepository")
    ]
    return match


def test_ecr_prunes_untagged_and_old_images(template: assertions.Template) -> None:
    """The arm64 pipeline repository expires untagged and excess images."""
    logical_id, repo = pipeline_repository(resources(template))
    tags = {tag["Key"]: tag["Value"] for tag in repo["Properties"].get("Tags", [])}
    assert tags.get("platform") == "linux/arm64"
    policy = json.loads(repo["Properties"]["LifecyclePolicy"]["LifecyclePolicyText"])
    rules = policy["rules"]
    assert any(rule["selection"].get("tagStatus") == "untagged" for rule in rules)
    assert any(rule["selection"].get("countType") == "imageCountMoreThan" for rule in rules)
    assert any(rule["action"]["type"] == "expire" for rule in rules)
    assert logical_id


def test_bdl_secret_is_a_placeholder_without_a_committed_key(
    template: assertions.Template,
) -> None:
    """The BallDontLie secret exists so a value can be set later, and the value is not in git."""
    secrets = list(of_type(resources(template), "AWS::SecretsManager::Secret").values())
    assert len(secrets) == 2
    matches = [
        secret for secret in secrets if secret["Properties"].get("Name") == "sports-lab/bdl-api-key"
    ]
    assert len(matches) == 1
    props = matches[0]["Properties"]
    assert "SecretString" not in props
    rendered = json.dumps(props)
    assert SECRET_ASSIGNMENT.search(rendered) is None
    assert "AKIA" not in rendered
    assert "placeholder" in props["Description"].lower()


def test_ssm_parameters_publish_runtime_config(template: assertions.Template) -> None:
    """SSM holds bucket names, the repository URI, the distribution id, and the alert email."""
    res = resources(template)
    params = ssm_parameters(res)
    purposes = bucket_ids_by_purpose(res)
    for name, purpose in BUCKET_PARAMETERS.items():
        assert purposes[purpose] in logical_refs(params[name])
    repo_id, _repo = pipeline_repository(res)
    assert repo_id in logical_refs(params["/sports-lab/ecr/repository-uri"])
    distribution_id = next(iter(of_type(res, "AWS::CloudFront::Distribution")))
    assert distribution_id in logical_refs(params["/sports-lab/cloudfront/distribution-id"])
    assert params["/sports-lab/alerts/email"] == DEFAULT_ALERT_EMAIL
    assert params["/sports-lab/network/fargate-assign-public-ip"] == "ENABLED"
    assert params["/sports-lab/network/fargate-subnet-type"] == "PUBLIC"
    secret_ids = [
        logical_id
        for logical_id, secret in of_type(res, "AWS::SecretsManager::Secret").items()
        if secret["Properties"].get("Name") == "sports-lab/bdl-api-key"
    ]
    assert secret_ids[0] in logical_refs(params["/sports-lab/secrets/bdl-api-key-arn"])


def test_github_oidc_trusts_only_master(template: assertions.Template) -> None:
    """The default stack creates a GitHub OIDC provider and trusts only the master branch."""
    res = resources(template)
    providers = list(of_type(res, "AWS::IAM::OIDCProvider").values())
    assert len(providers) == 1
    props = providers[0]["Properties"]
    assert props["Url"] == OIDC_URL
    assert "sts.amazonaws.com" in props["ClientIdList"]
    _role_id, role = github_deploy_role(res)
    statement = role["Properties"]["AssumeRolePolicyDocument"]["Statement"][0]
    assert statement["Action"] == "sts:AssumeRoleWithWebIdentity"
    conditions = statement["Condition"]["StringEquals"]
    assert conditions["token.actions.githubusercontent.com:sub"] == GITHUB_SUB
    assert conditions["token.actions.githubusercontent.com:aud"] == "sts.amazonaws.com"
    assert "*" not in conditions["token.actions.githubusercontent.com:sub"]


def test_existing_oidc_provider_arn_is_reused() -> None:
    """Context can point at an OIDC provider that already exists in the account."""
    res = resources(synthesize({"githubOidcProviderArn": IMPORTED_OIDC_ARN}))
    assert of_type(res, "AWS::IAM::OIDCProvider") == {}
    _role_id, role = github_deploy_role(res)
    statement = role["Properties"]["AssumeRolePolicyDocument"]["Statement"][0]
    assert statement["Principal"]["Federated"] == IMPORTED_OIDC_ARN
    sub = statement["Condition"]["StringEquals"]["token.actions.githubusercontent.com:sub"]
    assert sub == GITHUB_SUB


def test_deploy_role_is_least_privilege_without_iam_users(template: assertions.Template) -> None:
    """Deploy rights cover CDK bootstrap, ECR, S3, and CloudFront. No IAM users or keys."""
    template.resource_count_is("AWS::IAM::User", 0)
    template.resource_count_is("AWS::IAM::AccessKey", 0)
    res = resources(template)
    role_id, _role = github_deploy_role(res)
    statements = statements_for_role(res, role_id)
    rendered = json.dumps(statements)
    for required in (
        "sts:AssumeRole",
        "cdk-hnb659fds-deploy-role-",
        "cdk-hnb659fds-file-publishing-role-",
        "cdk-hnb659fds-image-publishing-role-",
        "cdk-hnb659fds-lookup-role-",
        "ecr:PutImage",
        "s3:PutObject",
        "cloudfront:CreateInvalidation",
    ):
        assert required in rendered
    for statement in statements:
        actions = statement_actions(statement)
        assert "*" not in actions
        assert all(not action.startswith("iam:") for action in actions)
        raw_resources = statement.get("Resource", [])
        resource_list = raw_resources if isinstance(raw_resources, list) else [raw_resources]
        if actions == ["ecr:GetAuthorizationToken"]:
            assert resource_list == ["*"]
            continue
        assert "*" not in resource_list


def test_monthly_budget_alerts_at_50_and_65(template: assertions.Template) -> None:
    """A $110 monthly cost budget emails the alert address at $50 and $65."""
    budgets = list(of_type(resources(template), "AWS::Budgets::Budget").values())
    assert len(budgets) == 1
    props = budgets[0]["Properties"]
    budget = props["Budget"]
    assert int(budget["BudgetLimit"]["Amount"]) == 110
    assert budget["BudgetLimit"]["Unit"] == "USD"
    assert budget["BudgetType"] == "COST"
    assert budget["TimeUnit"] == "MONTHLY"
    notes = props["NotificationsWithSubscribers"]
    assert sorted(int(note["Notification"]["Threshold"]) for note in notes) == [50, 65]
    for note in notes:
        assert note["Notification"]["ThresholdType"] == "ABSOLUTE_VALUE"
        assert note["Notification"]["NotificationType"] == "ACTUAL"
        subscribers = note["Subscribers"]
        assert len(subscribers) == 1
        assert subscribers[0]["SubscriptionType"] == "EMAIL"
        assert subscribers[0]["Address"] == DEFAULT_ALERT_EMAIL


def test_outputs_publish_runtime_identifiers(template: assertions.Template) -> None:
    """Outputs name the deploy role, database, distribution, task group, and public subnets."""
    res = resources(template)
    outputs = template.to_json()["Outputs"]
    expected = {
        "GitHubDeployRoleArn",
        "RdsInstanceIdentifier",
        "RdsEndpointAddress",
        "DistributionDomainName",
        "FargateSecurityGroupId",
        "PublicSubnetIds",
    }
    assert expected <= set(outputs)
    role_id, _role = github_deploy_role(res)
    database_id = next(iter(of_type(res, "AWS::RDS::DBInstance")))
    distribution_id = next(iter(of_type(res, "AWS::CloudFront::Distribution")))
    source = ref_id(ingress_rules(res)[0].get("SourceSecurityGroupId"))
    public = public_subnet_ids(res)
    assert role_id in logical_refs(outputs["GitHubDeployRoleArn"]["Value"])
    assert database_id in logical_refs(outputs["RdsInstanceIdentifier"]["Value"])
    assert database_id in logical_refs(outputs["RdsEndpointAddress"]["Value"])
    assert distribution_id in logical_refs(outputs["DistributionDomainName"]["Value"])
    assert source in logical_refs(outputs["FargateSecurityGroupId"]["Value"])
    assert public <= set(logical_refs(outputs["PublicSubnetIds"]["Value"]))
    for name, output in outputs.items():
        assert output["Export"]["Name"] == f"SportsLabProd-{name}"
        assert "111111111111" not in json.dumps(output)


def test_alert_email_can_be_overridden_from_context() -> None:
    """The alert email context value is the budget subscriber and the SSM parameter."""
    res = resources(synthesize({"alertEmail": "ops@example.com"}))
    params = ssm_parameters(res)
    assert params["/sports-lab/alerts/email"] == "ops@example.com"
    budget = next(iter(of_type(res, "AWS::Budgets::Budget").values()))
    for note in budget["Properties"]["NotificationsWithSubscribers"]:
        assert note["Subscribers"][0]["Address"] == "ops@example.com"
