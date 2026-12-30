"""Production AWS stack for sports-lab.

One stack, us-east-1, no staging environment. Fargate tasks use public subnets
with a public IP, so the VPC has no NAT gateway and no VPC endpoints. RDS
Postgres sits in isolated subnets.

The database is a standard Single-AZ instance. Deletion protection is on, and
AWS still allows StopDBInstance on a protected instance. Off-season is July
through September (months 7, 8, and 9). Stop it with StopDBInstance and start
it with StartDBInstance. AWS starts a stopped instance again after 7 days, so
repeat the stop through September. Automated backups are kept for 7 days, which
is what enables point-in-time recovery. The subnet group covers two
Availability Zones because RDS rejects a subnet group that does not; the
instance itself stays Single-AZ (MultiAZ false).
"""

from __future__ import annotations

from pathlib import Path

from aws_cdk import (
    Acknowledgment,
    App,
    ArnFormat,
    Aws,
    CfnOutput,
    Duration,
    Environment,
    Fn,
    RemovalPolicy,
    Stack,
    Tags,
    Validations,
)
from aws_cdk import aws_budgets as budgets
from aws_cdk import aws_cloudfront as cloudfront
from aws_cdk import aws_cloudfront_origins as origins
from aws_cdk import aws_cloudwatch as cloudwatch
from aws_cdk import aws_cloudwatch_actions as cloudwatch_actions
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_ecr as ecr
from aws_cdk import aws_ecs as ecs
from aws_cdk import aws_events as events
from aws_cdk import aws_events_targets as targets
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_rds as rds
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_secretsmanager as secretsmanager
from aws_cdk import aws_sns as sns
from aws_cdk import aws_sns_subscriptions as subscriptions
from aws_cdk import aws_ssm as ssm
from constructs import Construct

REGION = "us-east-1"
STACK_NAME = "SportsLabProd"
GITHUB_REPOSITORY = "repo:eason034056@129682160/sports-lab@1492295245"
OIDC_PROVIDER_URL = "https://token.actions.githubusercontent.com"
# Public GitHub OIDC certificate thumbprints published by AWS. Not credentials.
GITHUB_OIDC_THUMBPRINTS = [
    "6938fd4d98bab03faadb97b34396831e3780aea1",
    "1c58a3a8518e8759bf075b76b750d4f2df264fcd",
]
DEFAULT_ALERT_EMAIL = "alerts@example.com"
OFF_SEASON_STOP_MONTHS = "7,8,9"
LATEST_TTL = Duration.seconds(60)
IMMUTABLE_TTL = Duration.seconds(31_536_000)
BUDGET_LIMIT_USD = 110
BUDGET_ALERT_THRESHOLDS_USD = (50, 65)
VPC_AVAILABILITY_ZONES = ["us-east-1a", "us-east-1b"]
# Viewer-request rewrite for static export directories. default_root_object only
# covers `/`. S3 OAC returns 403 for `/picks` and `/picks/` without this.
SITE_INDEX_REWRITE_CODE = """
function handler(event) {
    var request = event.request;
    var uri = request.uri;
    if (uri.endsWith("/")) {
        request.uri = uri + "index.html";
        return request;
    }
    var lastSegment = uri.substring(uri.lastIndexOf("/") + 1);
    if (lastSegment.indexOf(".") === -1) {
        request.uri = uri + "/index.html";
    }
    return request;
}
"""
CDK_QUALIFIER = "hnb659fds"
ALERT_TOPIC_NAME = "sports-lab-alerts"
PIPELINE_METRIC_NAMESPACE = "SportsLab/Pipelines"
DAILY_SILENCE_HOURS = 19
"""The daily job runs at 06:45 and 13:45 UTC, so 17 hours without one is normal.

Two more hours cover a slow run. One skipped run leaves a 24 hour gap.
"""


def alert_email(scope: Construct) -> str:
    """Return the budget address from the alertEmail context, or the placeholder."""
    value = scope.node.try_get_context("alertEmail")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return DEFAULT_ALERT_EMAIL


def _allow_image_push(role: iam.Role, repository: ecr.Repository) -> None:
    """Let ``role`` push images to ``repository`` and to no other repository."""
    role.add_to_policy(
        iam.PolicyStatement(
            sid="EcrAuthToken",
            actions=["ecr:GetAuthorizationToken"],
            resources=["*"],
        )
    )
    role.add_to_policy(
        iam.PolicyStatement(
            sid="EcrPush",
            actions=[
                "ecr:BatchCheckLayerAvailability",
                "ecr:BatchGetImage",
                "ecr:CompleteLayerUpload",
                "ecr:DescribeImages",
                "ecr:DescribeRepositories",
                "ecr:GetDownloadUrlForLayer",
                "ecr:InitiateLayerUpload",
                "ecr:ListImages",
                "ecr:PutImage",
                "ecr:UploadLayerPart",
            ],
            resources=[repository.repository_arn],
        )
    )


def _allow_database_login(role: iam.Role, database: rds.DatabaseInstance) -> None:
    """Let ``role`` read the database user and password."""
    # database.secret is the attachment. The secret resource is the child
    # that holds sports-lab/rds/credentials.
    secret = database.node.find_child("Secret")
    role.add_to_policy(
        iam.PolicyStatement(
            sid="ReadDatabaseSecret",
            actions=["secretsmanager:GetSecretValue"],
            resources=[secret.secret_arn],
        )
    )


def _cache_policy(
    scope: Construct,
    construct_id: str,
    default_ttl: Duration,
    *,
    min_ttl: Duration | None = None,
    max_ttl: Duration | None = None,
) -> cloudfront.CachePolicy:
    """Build a cache policy that compresses with gzip and brotli."""
    return cloudfront.CachePolicy(
        scope,
        construct_id,
        min_ttl=default_ttl if min_ttl is None else min_ttl,
        default_ttl=default_ttl,
        max_ttl=default_ttl if max_ttl is None else max_ttl,
        enable_accept_encoding_gzip=True,
        enable_accept_encoding_brotli=True,
        cookie_behavior=cloudfront.CacheCookieBehavior.none(),
        header_behavior=cloudfront.CacheHeaderBehavior.none(),
        query_string_behavior=cloudfront.CacheQueryStringBehavior.none(),
    )


def _https_behavior(
    origin: cloudfront.IOrigin,
    cache_policy: cloudfront.ICachePolicy,
    function_associations: list[cloudfront.FunctionAssociation] | None = None,
) -> cloudfront.BehaviorOptions:
    """Serve one origin over HTTPS with compression turned on."""
    options: dict[str, object] = {
        "origin": origin,
        "compress": True,
        "cache_policy": cache_policy,
        "viewer_protocol_policy": cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
    }
    if function_associations is not None:
        options["function_associations"] = function_associations
    return cloudfront.BehaviorOptions(**options)


class SportsLabStack(Stack):
    """The only sports-lab environment. The construct id is SportsLabProd."""

    @property
    def availability_zones(self) -> list[str]:
        """Return fixed AZ names so synthesis does not call EC2 DescribeAvailabilityZones."""
        return list(VPC_AVAILABILITY_ZONES)

    def __init__(self, scope: Construct, construct_id: str, **kwargs: object) -> None:
        super().__init__(scope, construct_id, **kwargs)
        Validations.of(self).acknowledge(
            Acknowledgment(
                id="CloudFormation-Validate::W3010",
                reason=(
                    "Availability zone names are fixed so synthesis does not query a live account."
                ),
            )
        )
        email = alert_email(self)
        vpc = self._network()
        fargate_sg, database_sg = self._security_groups(vpc)
        database = self._database(vpc, database_sg)
        buckets = self._buckets()
        distribution = self._distribution(buckets["site"], buckets["public-data"])
        repository = self._repository("PipelineRepository", removal_policy=RemovalPolicy.RETAIN)
        bdl_secret = self._bdl_secret()
        alert_topic = self._alert_topic(email)
        dispatcher, dispatch_rule, daily_rule, cluster, snapshot_logs = self._snapshot_dispatcher(
            vpc, fargate_sg, buckets, repository, database, bdl_secret, distribution
        )
        self._pipeline_alerts(
            alert_topic, dispatcher, dispatch_rule, daily_rule, cluster, snapshot_logs
        )
        self._secrets_and_parameters(
            buckets, repository, distribution, email, bdl_secret, alert_topic
        )
        oidc_provider_arn = self._oidc_provider_arn()
        deploy_role = self._github_deploy_role(oidc_provider_arn, buckets, repository, distribution)
        self._training(oidc_provider_arn, buckets["models"], database, snapshot_logs)
        self._experiments(oidc_provider_arn, buckets["models"])
        self._budget(email)
        self._outputs(
            deploy_role,
            database,
            distribution,
            fargate_sg,
            vpc,
            alert_topic,
            repository,
            buckets,
        )

    def _network(self) -> ec2.Vpc:
        """Create a two-AZ VPC with public subnets, isolated subnets, and no NAT."""
        return ec2.Vpc(
            self,
            "Vpc",
            ip_addresses=ec2.IpAddresses.cidr("10.0.0.0/16"),
            availability_zones=list(VPC_AVAILABILITY_ZONES),
            nat_gateways=0,
            subnet_configuration=[
                ec2.SubnetConfiguration(
                    name="Public",
                    subnet_type=ec2.SubnetType.PUBLIC,
                    cidr_mask=24,
                ),
                ec2.SubnetConfiguration(
                    name="Isolated",
                    subnet_type=ec2.SubnetType.PRIVATE_ISOLATED,
                    cidr_mask=24,
                ),
            ],
        )

    def _security_groups(self, vpc: ec2.Vpc) -> tuple[ec2.SecurityGroup, ec2.SecurityGroup]:
        """Open Postgres only to the Fargate task security group, which has no inbound rules."""
        fargate_sg = ec2.SecurityGroup(
            self,
            "FargateTaskSg",
            vpc=vpc,
            description="Fargate pipeline tasks. No inbound; tasks use a public IP.",
            allow_all_outbound=True,
        )
        database_sg = ec2.SecurityGroup(
            self,
            "DatabaseSg",
            vpc=vpc,
            description="Postgres accepts TCP 5432 from Fargate tasks only.",
            allow_all_outbound=True,
        )
        database_sg.add_ingress_rule(
            fargate_sg,
            ec2.Port.tcp(5432),
            "Postgres from Fargate tasks",
        )
        return fargate_sg, database_sg

    def _database(self, vpc: ec2.Vpc, database_sg: ec2.SecurityGroup) -> rds.DatabaseInstance:
        """Create a stoppable Single-AZ Postgres 16 instance in the isolated subnets."""
        instance = rds.DatabaseInstance(
            self,
            "Postgres",
            engine=rds.DatabaseInstanceEngine.postgres(version=rds.PostgresEngineVersion.VER_16),
            instance_type=ec2.InstanceType.of(ec2.InstanceClass.T4G, ec2.InstanceSize.MICRO),
            vpc=vpc,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_ISOLATED),
            security_groups=[database_sg],
            multi_az=False,
            allocated_storage=20,
            storage_type=rds.StorageType.GP3,
            storage_encrypted=True,
            publicly_accessible=False,
            backup_retention=Duration.days(7),
            credentials=rds.Credentials.from_generated_secret(
                "postgres",
                secret_name="sports-lab/rds/credentials",
            ),
            database_name="sportslab",
            deletion_protection=True,
            removal_policy=RemovalPolicy.SNAPSHOT,
        )
        # instance.secret is the SecretTargetAttachment. Retain the DatabaseSecret
        # resource that holds sports-lab/rds/credentials.
        database_secret = instance.node.find_child("Secret")
        database_secret.apply_removal_policy(RemovalPolicy.RETAIN)
        return instance

    def _buckets(self) -> dict[str, s3.Bucket]:
        """Create the four private buckets. public-data expires gamelog/ after 3 days."""
        buckets = {
            "raw": self._bucket("RawBucket", "raw"),
            "models": self._bucket(
                "ModelsBucket",
                "models",
                versioned=True,
                lifecycle_rules=[
                    s3.LifecycleRule(
                        id="expire-noncurrent-models",
                        noncurrent_version_expiration=Duration.days(90),
                        enabled=True,
                    )
                ],
            ),
            "public-data": self._bucket(
                "PublicDataBucket",
                "public-data",
                lifecycle_rules=[
                    s3.LifecycleRule(
                        id="expire-gamelog",
                        prefix="gamelog/",
                        expiration=Duration.days(3),
                        enabled=True,
                    )
                ],
            ),
            "site": self._bucket("SiteBucket", "site"),
        }
        return buckets

    def _bucket(self, construct_id: str, purpose: str, **kwargs: object) -> s3.Bucket:
        """Create one bucket that blocks public access, encrypts with SSE-S3, and requires TLS."""
        bucket = s3.Bucket(
            self,
            construct_id,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            removal_policy=RemovalPolicy.RETAIN,
            **kwargs,
        )
        Tags.of(bucket).add("purpose", purpose)
        return bucket

    def _distribution(
        self, site_bucket: s3.Bucket, data_bucket: s3.Bucket
    ) -> cloudfront.Distribution:
        """Serve the static site and /data/v1 JSON from the default cloudfront.net hostname."""
        short_cache = _cache_policy(self, "ShortLivedJsonCache", LATEST_TTL)
        immutable_cache = _cache_policy(self, "ImmutableJsonCache", IMMUTABLE_TTL)
        site_cache = _cache_policy(
            self,
            "SiteCache",
            Duration.hours(1),
            min_ttl=Duration.seconds(0),
            max_ttl=Duration.days(365),
        )
        site_origin = origins.S3BucketOrigin.with_origin_access_control(site_bucket)
        data_origin = origins.S3BucketOrigin.with_origin_access_control(data_bucket)
        index_rewrite = cloudfront.Function(
            self,
            "SiteIndexRewrite",
            code=cloudfront.FunctionCode.from_inline(SITE_INDEX_REWRITE_CODE),
            runtime=cloudfront.FunctionRuntime.JS_2_0,
            auto_publish=True,
            comment="Rewrite subdirectory URIs to index.html",
        )
        site_rewrite = [
            cloudfront.FunctionAssociation(
                function=index_rewrite,
                event_type=cloudfront.FunctionEventType.VIEWER_REQUEST,
            )
        ]
        return cloudfront.Distribution(
            self,
            "Cdn",
            default_root_object="index.html",
            price_class=cloudfront.PriceClass.PRICE_CLASS_100,
            default_behavior=_https_behavior(site_origin, site_cache, site_rewrite),
            additional_behaviors={
                "/data/v1/public/latest/*": _https_behavior(data_origin, short_cache),
                "/data/v1/public/slates/*": _https_behavior(data_origin, short_cache),
                "/data/v1/public/games/*": _https_behavior(data_origin, immutable_cache),
                "/data/v1/*": _https_behavior(data_origin, short_cache),
            },
        )

    def _repository(self, construct_id: str, **kwargs: object) -> ecr.Repository:
        """Create an arm64 image repository and expire untagged and excess images."""
        repository = ecr.Repository(
            self,
            construct_id,
            image_scan_on_push=True,
            lifecycle_rules=[
                ecr.LifecycleRule(
                    description="Expire untagged images",
                    tag_status=ecr.TagStatus.UNTAGGED,
                    max_image_age=Duration.days(1),
                    rule_priority=1,
                ),
                ecr.LifecycleRule(
                    description="Keep the last 10 images",
                    max_image_count=10,
                    rule_priority=2,
                ),
            ],
            **kwargs,
        )
        Tags.of(repository).add("platform", "linux/arm64")
        return repository

    def _bdl_secret(self) -> secretsmanager.CfnSecret:
        """Create the empty BallDontLie secret. The value is set out of band."""
        bdl_secret = secretsmanager.CfnSecret(
            self,
            "BdlApiKey",
            name="sports-lab/bdl-api-key",
            description=(
                "Placeholder for the BallDontLie API key. "
                "Set the value out of band. Do not commit the key."
            ),
        )
        bdl_secret.apply_removal_policy(RemovalPolicy.RETAIN)
        return bdl_secret

    def _secrets_and_parameters(
        self,
        buckets: dict[str, s3.Bucket],
        repository: ecr.Repository,
        distribution: cloudfront.Distribution,
        email: str,
        bdl_secret: secretsmanager.CfnSecret,
        alert_topic: sns.Topic,
    ) -> None:
        """Publish runtime config to SSM, including the BallDontLie secret ARN."""
        parameter_values: list[tuple[str, str, str]] = [
            ("RawBucketName", "/sports-lab/buckets/raw", buckets["raw"].bucket_name),
            ("ModelsBucketName", "/sports-lab/buckets/models", buckets["models"].bucket_name),
            (
                "PublicDataBucketName",
                "/sports-lab/buckets/public-data",
                buckets["public-data"].bucket_name,
            ),
            ("SiteBucketName", "/sports-lab/buckets/site", buckets["site"].bucket_name),
            ("PipelineRepositoryUri", "/sports-lab/ecr/repository-uri", repository.repository_uri),
            (
                "DistributionId",
                "/sports-lab/cloudfront/distribution-id",
                distribution.distribution_id,
            ),
            ("AlertEmail", "/sports-lab/alerts/email", email),
            ("AlertTopicArnParameter", "/sports-lab/alerts/topic-arn", alert_topic.topic_arn),
            (
                "OffSeasonStopMonths",
                "/sports-lab/rds/off-season-stop-months",
                OFF_SEASON_STOP_MONTHS,
            ),
            ("FargateAssignPublicIp", "/sports-lab/network/fargate-assign-public-ip", "ENABLED"),
            ("FargateSubnetType", "/sports-lab/network/fargate-subnet-type", "PUBLIC"),
            ("BdlApiKeyArn", "/sports-lab/secrets/bdl-api-key-arn", bdl_secret.ref),
        ]
        for construct_id, name, value in parameter_values:
            ssm.StringParameter(self, construct_id, parameter_name=name, string_value=value)

    def _oidc_provider_arn(self) -> str:
        """Create the GitHub OIDC provider, or reuse the ARN passed in context."""
        existing = self.node.try_get_context("githubOidcProviderArn")
        if isinstance(existing, str) and existing.strip():
            return existing.strip()
        provider = iam.CfnOIDCProvider(
            self,
            "GitHubOidc",
            url=OIDC_PROVIDER_URL,
            client_id_list=["sts.amazonaws.com"],
            thumbprint_list=GITHUB_OIDC_THUMBPRINTS,
        )
        provider.apply_removal_policy(RemovalPolicy.RETAIN)
        return provider.attr_arn

    def _github_role(
        self, name: str, *, branch: str, description: str, oidc_provider_arn: str
    ) -> iam.Role:
        """Create a role that only GitHub Actions runs on ``branch`` can assume."""
        return iam.Role(
            self,
            name,
            role_name=name,
            description=description,
            assumed_by=iam.WebIdentityPrincipal(
                oidc_provider_arn,
                conditions={
                    "StringEquals": {
                        "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
                        "token.actions.githubusercontent.com:sub": (
                            f"{GITHUB_REPOSITORY}:ref:refs/heads/{branch}"
                        ),
                    }
                },
            ),
        )

    def _github_deploy_role(
        self,
        oidc_provider_arn: str,
        buckets: dict[str, s3.Bucket],
        repository: ecr.Repository,
        distribution: cloudfront.Distribution,
    ) -> iam.Role:
        """Trust GitHub Actions on master and grant only deploy, push, and invalidation rights."""
        role = self._github_role(
            "GitHubDeployRole",
            branch="master",
            description="Deploy sports-lab from GitHub Actions on the master branch.",
            oidc_provider_arn=oidc_provider_arn,
        )
        account = Aws.ACCOUNT_ID
        bootstrap_roles = [
            (f"arn:aws:iam::{account}:role/cdk-{CDK_QUALIFIER}-{name}-{account}-{REGION}")
            for name in (
                "deploy-role",
                "file-publishing-role",
                "image-publishing-role",
                "lookup-role",
            )
        ]
        role.add_to_policy(
            iam.PolicyStatement(
                sid="AssumeCdkBootstrapRoles",
                actions=["sts:AssumeRole"],
                resources=bootstrap_roles,
            )
        )
        _allow_image_push(role, repository)
        object_arns = [bucket.arn_for_objects("*") for bucket in buckets.values()]
        bucket_arns = [bucket.bucket_arn for bucket in buckets.values()]
        role.add_to_policy(
            iam.PolicyStatement(
                sid="PublishBuckets",
                actions=[
                    "s3:AbortMultipartUpload",
                    "s3:DeleteObject",
                    "s3:GetBucketLocation",
                    "s3:GetObject",
                    "s3:ListBucket",
                    "s3:ListMultipartUploadParts",
                    "s3:PutObject",
                ],
                resources=[*bucket_arns, *object_arns],
            )
        )
        distribution_arn = (
            f"arn:aws:cloudfront::{account}:distribution/{distribution.distribution_id}"
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="InvalidateDistribution",
                actions=[
                    "cloudfront:CreateInvalidation",
                    "cloudfront:GetInvalidation",
                    "cloudfront:ListInvalidations",
                ],
                resources=[distribution_arn],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="ReadStackOutputs",
                actions=["cloudformation:DescribeStacks"],
                resources=[
                    self.format_arn(
                        service="cloudformation",
                        resource="stack",
                        resource_name=f"{STACK_NAME}/*",
                        arn_format=ArnFormat.SLASH_RESOURCE_NAME,
                    )
                ],
            )
        )
        return role

    def _budget(self, email: str) -> None:
        """Email the alert address when monthly cost passes $50 and $65 on a $110 cap."""
        budgets.CfnBudget(
            self,
            "MonthlyCostBudget",
            budget=budgets.CfnBudget.BudgetDataProperty(
                budget_name="sports-lab-monthly",
                budget_type="COST",
                time_unit="MONTHLY",
                budget_limit=budgets.CfnBudget.SpendProperty(
                    amount=BUDGET_LIMIT_USD,
                    unit="USD",
                ),
            ),
            notifications_with_subscribers=[
                budgets.CfnBudget.NotificationWithSubscribersProperty(
                    notification=budgets.CfnBudget.NotificationProperty(
                        comparison_operator="GREATER_THAN",
                        notification_type="ACTUAL",
                        threshold=threshold,
                        threshold_type="ABSOLUTE_VALUE",
                    ),
                    subscribers=[
                        budgets.CfnBudget.SubscriberProperty(
                            address=email,
                            subscription_type="EMAIL",
                        )
                    ],
                )
                for threshold in BUDGET_ALERT_THRESHOLDS_USD
            ],
        )

    def _outputs(
        self,
        deploy_role: iam.Role,
        database: rds.DatabaseInstance,
        distribution: cloudfront.Distribution,
        fargate_sg: ec2.SecurityGroup,
        vpc: ec2.Vpc,
        alert_topic: sns.Topic,
        repository: ecr.Repository,
        buckets: dict[str, s3.Bucket],
    ) -> None:
        """Publish resource identifiers. Values use stack tokens, not a fixed account id."""
        public_subnet_ids = Fn.join(",", [subnet.subnet_id for subnet in vpc.public_subnets])
        outputs = (
            ("GitHubDeployRoleArn", deploy_role.role_arn),
            ("RdsInstanceIdentifier", database.instance_identifier),
            ("RdsEndpointAddress", database.db_instance_endpoint_address),
            ("DistributionDomainName", distribution.distribution_domain_name),
            ("CloudFrontDistributionId", distribution.distribution_id),
            ("FargateSecurityGroupId", fargate_sg.security_group_id),
            ("PublicSubnetIds", public_subnet_ids),
            ("AlertTopicArn", alert_topic.topic_arn),
            ("EcrRepositoryUri", repository.repository_uri),
            ("StaticSiteBucketName", buckets["site"].bucket_name),
        )
        for name, value in outputs:
            CfnOutput(self, name, value=value, export_name=f"SportsLabProd-{name}")

    def _execution_role(
        self, construct_id: str, *, description: str, repository: ecr.Repository
    ) -> iam.Role:
        """Create the role ECS uses to pull one repository's images for a task."""
        role = iam.Role(
            self,
            construct_id,
            assumed_by=iam.ServicePrincipal("ecs-tasks.amazonaws.com"),
            description=description,
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="EcrAuthToken",
                actions=["ecr:GetAuthorizationToken"],
                resources=["*"],
            )
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="EcrPull",
                actions=[
                    "ecr:BatchCheckLayerAvailability",
                    "ecr:BatchGetImage",
                    "ecr:GetDownloadUrlForLayer",
                ],
                resources=[repository.repository_arn],
            )
        )
        return role

    def _snapshot_dispatcher(
        self,
        vpc: ec2.Vpc,
        fargate_sg: ec2.SecurityGroup,
        buckets: dict[str, s3.Bucket],
        repository: ecr.Repository,
        database: rds.DatabaseInstance,
        bdl_secret: secretsmanager.CfnSecret,
        distribution: cloudfront.Distribution,
    ) -> tuple[lambda_.Function, events.Rule, events.Rule, ecs.Cluster, logs.LogGroup]:
        """Schedule a VPC-free Lambda every 5 minutes and give it one Fargate task to start.

        The function has no VPC, so it does not need a NAT gateway to read S3
        or call RunTask. The task itself uses the public subnets and the
        existing Fargate security group, which is what can reach Postgres.
        """
        raw = buckets["raw"]
        cluster = ecs.Cluster(
            self,
            "SnapshotCluster",
            vpc=vpc,
            cluster_name="sports-lab",
            container_insights_v2=ecs.ContainerInsights.DISABLED,
            enable_fargate_capacity_providers=False,
        )
        execution_role = self._execution_role(
            "SnapshotExecutionRole",
            description="Pull the snapshot image for a Fargate task.",
            repository=repository,
        )
        task_role = iam.Role(
            self,
            "SnapshotTaskRole",
            assumed_by=iam.ServicePrincipal("ecs-tasks.amazonaws.com"),
            description="Read the schedule, update claim objects, and read the database secret.",
        )
        task_role.add_to_policy(
            iam.PolicyStatement(
                sid="ReadScheduleAndClaims",
                actions=["s3:GetObject"],
                resources=[
                    raw.arn_for_objects("schedule.json"),
                    raw.arn_for_objects("claims/*"),
                ],
            )
        )
        task_role.add_to_policy(
            iam.PolicyStatement(
                sid="UpdateClaims",
                actions=["s3:PutObject"],
                resources=[raw.arn_for_objects("claims/*")],
            )
        )
        # One-off Fargate runs reuse this role for daily ingest, injury PDFs,
        # and odds-history import. Keep each grant on the prefix those commands use.
        task_role.add_to_policy(
            iam.PolicyStatement(
                sid="WriteSchedule",
                actions=["s3:PutObject"],
                resources=[raw.arn_for_objects("schedule.json")],
            )
        )
        task_role.add_to_policy(
            iam.PolicyStatement(
                sid="WriteForwardReport",
                actions=["s3:PutObject"],
                resources=[raw.arn_for_objects("reports/forward-test/*")],
            )
        )
        task_role.add_to_policy(
            iam.PolicyStatement(
                sid="ReadWriteInjuryReports",
                actions=["s3:GetObject", "s3:PutObject"],
                resources=[raw.arn_for_objects("nba/injury-reports/*")],
            )
        )
        task_role.add_to_policy(
            iam.PolicyStatement(
                sid="ReadOddsHistory",
                actions=["s3:GetObject"],
                resources=[
                    raw.arn_for_objects("odds-history-raw/*"),
                    raw.arn_for_objects("odds-history-delta/*"),
                ],
            )
        )
        task_role.add_to_policy(
            iam.PolicyStatement(
                sid="ListRawIngestPrefixes",
                actions=["s3:ListBucket"],
                resources=[raw.bucket_arn],
                conditions={
                    "StringLike": {
                        "s3:prefix": [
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
                        ]
                    }
                },
            )
        )
        _allow_database_login(task_role, database)
        task_role.add_to_policy(
            iam.PolicyStatement(
                sid="ReadBdlApiKey",
                actions=["secretsmanager:GetSecretValue"],
                resources=[bdl_secret.ref],
            )
        )
        models = buckets["models"]
        public_data = buckets["public-data"]
        task_role.add_to_policy(
            iam.PolicyStatement(
                sid="ReadModelObjects",
                actions=["s3:GetObject"],
                resources=[models.arn_for_objects("*")],
            )
        )
        task_role.add_to_policy(
            iam.PolicyStatement(
                sid="ListModelsBucket",
                actions=["s3:ListBucket"],
                resources=[models.bucket_arn],
            )
        )
        task_role.add_to_policy(
            iam.PolicyStatement(
                sid="ReadWritePublicDataObjects",
                actions=["s3:GetObject", "s3:PutObject"],
                resources=[public_data.arn_for_objects("*")],
            )
        )
        task_role.add_to_policy(
            iam.PolicyStatement(
                sid="ListPublicDataBucket",
                actions=["s3:ListBucket"],
                resources=[public_data.bucket_arn],
            )
        )
        snapshot_logs = logs.LogGroup(
            self,
            "SnapshotLogGroup",
            log_group_name="/ecs/sports-lab-snapshot",
            retention=logs.RetentionDays.TWO_WEEKS,
            removal_policy=RemovalPolicy.DESTROY,
        )
        task_definition = ecs.FargateTaskDefinition(
            self,
            "SnapshotTaskDefinition",
            family="sports-lab-snapshot",
            cpu=512,
            memory_limit_mib=1024,
            execution_role=execution_role,
            task_role=task_role,
            runtime_platform=ecs.RuntimePlatform(
                cpu_architecture=ecs.CpuArchitecture.ARM64,
                operating_system_family=ecs.OperatingSystemFamily.LINUX,
            ),
        )
        task_definition.add_container(
            "snapshot",
            container_name="snapshot",
            image=ecs.ContainerImage.from_ecr_repository(repository, "latest"),
            command=["python", "-m", "dispatcher.snapshot_task"],
            logging=ecs.LogDrivers.aws_logs(
                stream_prefix="snapshot",
                log_group=snapshot_logs,
            ),
            environment={
                "BDL_API_KEY_SECRET": "sports-lab/bdl-api-key",
                "RDS_SECRET_ID": "sports-lab/rds/credentials",
                "SCHEDULE_BUCKET": raw.bucket_name,
                "MODELS_BUCKET": models.bucket_name,
                "PUBLIC_DATA_BUCKET": public_data.bucket_name,
                "SERVES_LIVE_MODELS": "true",
                "SITE_URL": f"https://{distribution.distribution_domain_name}",
            },
        )
        dispatcher_role = iam.Role(
            self,
            "SnapshotDispatcherRole",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            description="Read schedule.json, claim snapshot points, and start one Fargate task.",
        )
        log_group_arn = self.format_arn(
            service="logs",
            resource="log-group",
            resource_name="/aws/lambda/sports-lab-snapshot-dispatcher",
            arn_format=ArnFormat.COLON_RESOURCE_NAME,
        )
        log_stream_arn = self.format_arn(
            service="logs",
            resource="log-group",
            resource_name="/aws/lambda/sports-lab-snapshot-dispatcher:*",
            arn_format=ArnFormat.COLON_RESOURCE_NAME,
        )
        dispatcher_role.add_to_policy(
            iam.PolicyStatement(
                sid="ReadSchedule",
                actions=["s3:GetObject"],
                resources=[raw.arn_for_objects("schedule.json")],
            )
        )
        dispatcher_role.add_to_policy(
            iam.PolicyStatement(
                sid="ClaimSnapshots",
                actions=["s3:GetObject", "s3:PutObject"],
                resources=[raw.arn_for_objects("claims/*")],
            )
        )
        dispatcher_role.add_to_policy(
            iam.PolicyStatement(
                sid="WriteDispatcherLogs",
                actions=["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
                resources=[log_group_arn, log_stream_arn],
            )
        )
        dispatcher_role.add_to_policy(
            iam.PolicyStatement(
                sid="RunSnapshotTask",
                actions=["ecs:RunTask"],
                resources=[task_definition.task_definition_arn],
                conditions={"ArnEquals": {"ecs:cluster": cluster.cluster_arn}},
            )
        )
        dispatcher_role.add_to_policy(
            iam.PolicyStatement(
                sid="PassSnapshotTaskRoles",
                actions=["iam:PassRole"],
                resources=[execution_role.role_arn, task_role.role_arn],
                conditions={"StringEquals": {"iam:PassedToService": "ecs-tasks.amazonaws.com"}},
            )
        )
        asset = Path(__file__).resolve().parents[3] / "packages" / "dispatcher" / "src"
        function = lambda_.Function(
            self,
            "SnapshotDispatcher",
            function_name="sports-lab-snapshot-dispatcher",
            runtime=lambda_.Runtime.PYTHON_3_12,
            architecture=lambda_.Architecture.ARM_64,
            handler="dispatcher.handler.handler",
            code=lambda_.Code.from_asset(
                str(asset),
                exclude=[
                    "**/rds_sync.py",
                    "**/live_lines.py",
                    "**/snapshot_task.py",
                    "**/daily_job.py",
                    "**/pregame.py",
                    "**/train_job.py",
                    "**/measure_edge.py",
                    "**/prepare_data.py",
                    "**/run_experiments.py",
                    "**/__pycache__/**",
                    "**/*.pyc",
                ],
            ),
            role=dispatcher_role,
            timeout=Duration.seconds(60),
            memory_size=256,
            description="Claim due snapshot points and start one Fargate task. No VPC.",
            environment={
                "SCHEDULE_BUCKET": raw.bucket_name,
                "SCHEDULE_KEY": "schedule.json",
                "ECS_CLUSTER": cluster.cluster_name,
                "ECS_TASK_DEFINITION": task_definition.task_definition_arn,
                "ECS_CONTAINER_NAME": "snapshot",
                "ECS_SUBNETS": Fn.join(",", [subnet.subnet_id for subnet in vpc.public_subnets]),
                "ECS_SECURITY_GROUPS": fargate_sg.security_group_id,
                "ECS_ASSIGN_PUBLIC_IP": "ENABLED",
            },
        )
        rule = events.Rule(
            self,
            "SnapshotDispatchSchedule",
            schedule=events.Schedule.rate(Duration.minutes(5)),
            description="Dispatch due snapshot points every 5 minutes.",
        )
        rule.add_target(targets.LambdaFunction(function))
        daily_rule = events.Rule(
            self,
            "DailyMorningPipelineSchedule",
            schedule=events.Schedule.cron(minute="45", hour="6,13"),
            description="Run the daily pipeline at 06:45 UTC, and again at 13:45 UTC.",
        )
        daily_rule.add_target(
            targets.EcsTask(
                cluster=cluster,
                task_definition=task_definition,
                subnet_selection=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PUBLIC),
                security_groups=[fargate_sg],
                assign_public_ip=True,
                container_overrides=[
                    targets.ContainerOverride(
                        container_name="snapshot",
                        command=["python", "-m", "dispatcher.daily_job"],
                    )
                ],
            )
        )
        CfnOutput(
            self,
            "SnapshotDispatcherFunctionName",
            value=function.function_name,
            export_name="SportsLabProd-SnapshotDispatcherFunctionName",
        )
        return function, rule, daily_rule, cluster, snapshot_logs

    def _training(
        self,
        oidc_provider_arn: str,
        models: s3.Bucket,
        database: rds.DatabaseInstance,
        log_group: logs.LogGroup,
    ) -> None:
        """Give training its own image, task and role, apart from what serves the site.

        The image comes from ``dev``, so it can hold code that is not released.
        A person starts the task. No schedule and no Lambda can.
        """
        repository = self._repository(
            "TrainRepository",
            repository_name="sports-lab-train",
            removal_policy=RemovalPolicy.DESTROY,
            empty_on_delete=True,
        )
        image_role = self._github_role(
            "GitHubTrainImageRole",
            branch="dev",
            description="Push the training image from GitHub Actions on the dev branch.",
            oidc_provider_arn=oidc_provider_arn,
        )
        _allow_image_push(image_role, repository)
        task_role = iam.Role(
            self,
            "TrainTaskRole",
            assumed_by=iam.ServicePrincipal("ecs-tasks.amazonaws.com"),
            description="Read the database and add model files. Cannot replace a model file.",
        )
        _allow_database_login(task_role, database)
        task_role.add_to_policy(
            iam.PolicyStatement(
                sid="ReadModelObjects",
                actions=["s3:GetObject"],
                resources=[models.arn_for_objects("*")],
            )
        )
        task_role.add_to_policy(
            iam.PolicyStatement(
                sid="AddModelObjects",
                actions=["s3:PutObject"],
                resources=[models.arn_for_objects("*")],
                conditions={"Null": {"s3:if-none-match": "false"}},
            )
        )
        task_role.add_to_policy(
            iam.PolicyStatement(
                sid="ListModelsBucket",
                actions=["s3:ListBucket"],
                resources=[models.bucket_arn],
            )
        )
        task_definition = ecs.FargateTaskDefinition(
            self,
            "TrainTaskDefinition",
            family="sports-lab-train",
            cpu=2048,
            memory_limit_mib=16384,
            execution_role=self._execution_role(
                "TrainExecutionRole",
                description="Pull the training image for a Fargate task.",
                repository=repository,
            ),
            task_role=task_role,
            runtime_platform=ecs.RuntimePlatform(
                cpu_architecture=ecs.CpuArchitecture.ARM64,
                operating_system_family=ecs.OperatingSystemFamily.LINUX,
            ),
        )
        task_definition.add_container(
            "train",
            container_name="train",
            image=ecs.ContainerImage.from_ecr_repository(repository, "latest"),
            command=["python", "-m", "dispatcher.train_job", "--help"],
            logging=ecs.LogDrivers.aws_logs(stream_prefix="train", log_group=log_group),
            environment={
                "MODELS_BUCKET": models.bucket_name,
                "RDS_SECRET_ID": "sports-lab/rds/credentials",
            },
        )

    def _experiments(self, oidc_provider_arn: str, models: s3.Bucket) -> None:
        """Let experiments on ``dev`` read the prepared data and reach nothing else in AWS."""
        role = self._github_role(
            "GitHubExperimentRole",
            branch="dev",
            description="Read prepared data for experiments in GitHub Actions on the dev branch.",
            oidc_provider_arn=oidc_provider_arn,
        )
        role.add_to_policy(
            iam.PolicyStatement(
                sid="ReadPreparedData",
                actions=["s3:GetObject"],
                resources=[models.arn_for_objects("prepared/*")],
            )
        )

    def _alert_topic(self, email: str) -> sns.Topic:
        """Create the pipeline alert topic and subscribe the alert email address."""
        topic = sns.Topic(
            self,
            "AlertTopic",
            topic_name=ALERT_TOPIC_NAME,
            display_name="sports-lab alerts",
        )
        topic.add_subscription(subscriptions.EmailSubscription(email))
        # EventBridge SnsTopic targets replace the default topic policy. Keep
        # CloudWatch alarms authorized to publish, scoped to this account.
        topic.add_to_resource_policy(
            iam.PolicyStatement(
                sid="AllowCloudWatchAlarmsPublish",
                actions=["sns:Publish"],
                principals=[iam.ServicePrincipal("cloudwatch.amazonaws.com")],
                resources=[topic.topic_arn],
                conditions={"StringEquals": {"aws:SourceAccount": Aws.ACCOUNT_ID}},
            )
        )
        return topic

    def _pipeline_alerts(
        self,
        topic: sns.Topic,
        dispatcher: lambda_.Function,
        dispatch_rule: events.Rule,
        daily_rule: events.Rule,
        cluster: ecs.Cluster,
        snapshot_logs: logs.LogGroup,
    ) -> None:
        """Alarm on failures, and on work that should have happened and did not."""
        action = cloudwatch_actions.SnsAction(topic)
        self._alarm(
            "DispatcherErrorAlarm",
            dispatcher.metric_errors(period=Duration.minutes(5), statistic="Sum"),
            "Snapshot dispatcher Lambda reported one or more errors.",
            action,
        )
        self._alarm(
            "DispatcherThrottleAlarm",
            dispatcher.metric_throttles(period=Duration.minutes(5), statistic="Sum"),
            "Snapshot dispatcher Lambda was throttled.",
            action,
        )
        self._alarm(
            "DispatcherScheduleFailureAlarm",
            cloudwatch.Metric(
                namespace="AWS/Events",
                metric_name="FailedInvocations",
                dimensions_map={"RuleName": dispatch_rule.rule_name},
                statistic="Sum",
                period=Duration.minutes(5),
            ),
            "EventBridge failed to invoke the snapshot dispatcher.",
            action,
        )
        self._alarm(
            "DailyMorningScheduleFailureAlarm",
            cloudwatch.Metric(
                namespace="AWS/Events",
                metric_name="FailedInvocations",
                dimensions_map={"RuleName": daily_rule.rule_name},
                statistic="Sum",
                period=Duration.minutes(5),
            ),
            "EventBridge failed to invoke the daily morning pipeline.",
            action,
        )
        self._alarm(
            "MissedPointsAlarm",
            cloudwatch.Metric(
                namespace=PIPELINE_METRIC_NAMESPACE,
                metric_name="MissedPoints",
                statistic="Sum",
                period=Duration.minutes(5),
            ),
            "A snapshot point was skipped. Its odds and predictions are lost.",
            action,
        )
        self._silence_alarm(
            "DispatcherSilenceAlarm",
            dispatcher.metric_invocations(period=Duration.minutes(5), statistic="Sum"),
            3,
            "The snapshot dispatcher has not run for 15 minutes.",
            action,
        )
        daily_success = logs.MetricFilter(
            self,
            "DailyJobSucceededFilter",
            log_group=snapshot_logs,
            filter_pattern=logs.FilterPattern.literal('"daily ok"'),
            metric_namespace=PIPELINE_METRIC_NAMESPACE,
            metric_name="DailyJobSucceeded",
            metric_value="1",
        )
        hourly_successes = daily_success.metric(statistic="Sum", period=Duration.hours(1))
        self._silence_alarm(
            "DailyJobSilenceAlarm",
            cloudwatch.MathExpression(
                expression="FILL(successes, 0)",
                using_metrics={"successes": hourly_successes},
                period=Duration.hours(1),
                label="Daily jobs that finished",
            ),
            DAILY_SILENCE_HOURS,
            f"No daily job has finished for {DAILY_SILENCE_HOURS} hours.",
            action,
        )
        failure_rule = events.Rule(
            self,
            "SnapshotTaskFailure",
            description="Notify when a snapshot recorder task stops with a non-zero exit.",
            event_pattern=events.EventPattern(
                source=["aws.ecs"],
                detail_type=["ECS Task State Change"],
                detail={
                    "clusterArn": [cluster.cluster_arn],
                    "lastStatus": ["STOPPED"],
                    "containers": {"exitCode": [{"anything-but": 0}]},
                },
            ),
        )
        failure_rule.add_target(targets.SnsTopic(topic))

    def _alarm(
        self,
        construct_id: str,
        metric: cloudwatch.Metric,
        description: str,
        action: cloudwatch_actions.SnsAction,
    ) -> cloudwatch.Alarm:
        """Create one alarm that emails through the alert topic and ignores missing data."""
        alarm = cloudwatch.Alarm(
            self,
            construct_id,
            metric=metric,
            threshold=1,
            evaluation_periods=1,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
            alarm_description=description,
        )
        alarm.add_alarm_action(action)
        return alarm

    def _silence_alarm(
        self,
        construct_id: str,
        metric: cloudwatch.IMetric,
        periods: int,
        description: str,
        action: cloudwatch_actions.SnsAction,
    ) -> None:
        """Create one alarm that emails after ``periods`` in a row with nothing, or no data."""
        alarm = cloudwatch.Alarm(
            self,
            construct_id,
            metric=metric,
            threshold=1,
            evaluation_periods=periods,
            comparison_operator=cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.BREACHING,
            alarm_description=description,
        )
        alarm.add_alarm_action(action)


def create_app(context: dict[str, str] | None = None) -> App:
    """Build the CDK app. It always contains the single production stack."""
    app = App(context=context)
    SportsLabStack(
        app,
        STACK_NAME,
        env=Environment(region=REGION),
        description="sports-lab production stack in us-east-1. There is no staging environment.",
    )
    return app
