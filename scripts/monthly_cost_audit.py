#!/usr/bin/env python3
"""Print the sports-lab monthly cost estimate.

Every figure in the default report is an estimate from public list prices
and the BallDontLie GOAT plan. The script does not query Cost Explorer.
Live billing is checked with the AWS CLI commands printed in the report.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import dataclass

ACCOUNT_ID = "031976263011"
REGION = "us-east-1"
MONTHLY_CAP_USD = 110.0
BUDGET_ALERT_USD = (50, 65)
HOURS_PER_MONTH = 730

# Public us-east-1 list prices used for the estimate. Not a live bill.
RDS_T4G_MICRO_HOURLY = 0.016
RDS_GP3_GB_MONTH = 0.115
RDS_STORAGE_GB = 20
SECRETS_MANAGER_SECRET_MONTH = 0.40
SECRET_COUNT = 2
FARGATE_ARM_VCPU_HOUR = 0.03238
FARGATE_ARM_GB_HOUR = 0.00356
FARGATE_VCPU = 0.25
FARGATE_MEMORY_GB = 0.5
FARGATE_TASK_HOURS = 80
LAMBDA_ESTIMATE_USD = 0.50
S3_ESTIMATE_USD = 1.00
CLOUDFRONT_ESTIMATE_USD = 2.00
ECR_ESTIMATE_USD = 0.50
CLOUDWATCH_LOGS_ESTIMATE_USD = 2.00
CLOUDWATCH_ALARMS_USD = 0.00
SNS_EMAIL_USD = 0.00
BDL_GOAT_USD = 39.99

LIVE_BILLING_COMMAND = (
    "aws ce get-cost-and-usage --region us-east-1 "
    "--time-period Start=YYYY-MM-01,End=YYYY-MM-01 "
    "--granularity MONTHLY --metrics UnblendedCost "
    "--group-by Type=DIMENSION,Key=SERVICE"
)


@dataclass(frozen=True)
class CostItem:
    """One estimated monthly line."""

    name: str
    monthly_usd: float
    kind: str
    notes: str


@dataclass(frozen=True)
class CostReport:
    """Estimated monthly spend for the production stack plus BDL."""

    items: tuple[CostItem, ...]
    total_usd: float
    cap_usd: float
    within_cap: bool
    account_id: str
    region: str
    nat_gateways: int
    vpc_endpoints: int
    budget_alert_usd: tuple[int, int]
    measured_aws_usd: float | None

    def render(self) -> str:
        """Return a plain-text report that labels estimates and live checks."""
        lines = [
            "sports-lab monthly cost audit",
            f"account: {self.account_id}",
            f"region: {self.region}",
            f"NAT gateways: {self.nat_gateways} (no NAT gateway)",
            f"VPC endpoints: {self.vpc_endpoints}",
            f"budget alerts: ${self.budget_alert_usd[0]} and ${self.budget_alert_usd[1]}",
            f"monthly cap: ${self.cap_usd:.0f}",
            "",
            "line items (estimated, not measured):",
        ]
        for item in self.items:
            lines.append(f"- {item.name}: ${item.monthly_usd:.2f} ({item.kind}) — {item.notes}")
        lines.extend(
            [
                "",
                f"estimated total: ${self.total_usd:.2f}",
                f"within cap: {'yes' if self.within_cap else 'no'}",
                "measured AWS spend: not queried",
                "live AWS billing was not queried",
                "",
                "Verify live AWS billing in the school account:",
                f"  {LIVE_BILLING_COMMAND}",
                "Replace YYYY-MM-01 with the month start and the next month start.",
                "BallDontLie is billed outside AWS; confirm the GOAT invoice separately.",
            ]
        )
        return "\n".join(lines) + "\n"


def estimate_monthly_cost(cap_usd: float | None = None) -> CostReport:
    """Build the labeled estimate. This function does not call AWS."""
    cap = MONTHLY_CAP_USD if cap_usd is None else cap_usd
    fargate = FARGATE_TASK_HOURS * (
        FARGATE_VCPU * FARGATE_ARM_VCPU_HOUR + FARGATE_MEMORY_GB * FARGATE_ARM_GB_HOUR
    )
    items = (
        CostItem(
            "RDS db.t4g.micro",
            round(RDS_T4G_MICRO_HOURLY * HOURS_PER_MONTH, 2),
            "estimated",
            "Single-AZ PostgreSQL on-demand, 730 hours",
        ),
        CostItem(
            "RDS gp3 storage 20 GB",
            round(RDS_STORAGE_GB * RDS_GP3_GB_MONTH, 2),
            "estimated",
            "gp3 $0.115 per GB-month, Single-AZ",
        ),
        CostItem(
            "Secrets Manager",
            round(SECRET_COUNT * SECRETS_MANAGER_SECRET_MONTH, 2),
            "estimated",
            "RDS credentials and BallDontLie API key",
        ),
        CostItem(
            "Fargate snapshot recorder",
            round(fargate, 2),
            "estimated",
            "ARM 0.25 vCPU / 0.5 GB, 80 task-hours",
        ),
        CostItem("Lambda dispatcher", LAMBDA_ESTIMATE_USD, "estimated", "5 minute schedule"),
        CostItem("S3 four buckets", S3_ESTIMATE_USD, "estimated", "raw, models, public-data, site"),
        CostItem("CloudFront", CLOUDFRONT_ESTIMATE_USD, "estimated", "PriceClass_100"),
        CostItem("ECR", ECR_ESTIMATE_USD, "estimated", "one arm64 repository"),
        CostItem(
            "CloudWatch logs",
            CLOUDWATCH_LOGS_ESTIMATE_USD,
            "estimated",
            "default Lambda logs; 0 LogGroup resources; logs never expire unless retention is set",
        ),
        CostItem(
            "CloudWatch alarms",
            CLOUDWATCH_ALARMS_USD,
            "estimated",
            "first 10 standard alarms free",
        ),
        CostItem("SNS email", SNS_EMAIL_USD, "estimated", "first 1,000 emails free"),
        CostItem(
            "BallDontLie NBA GOAT",
            BDL_GOAT_USD,
            "estimated",
            "player props and box scores require GOAT",
        ),
    )
    total = round(sum(item.monthly_usd for item in items), 2)
    return CostReport(
        items=items,
        total_usd=total,
        cap_usd=cap,
        within_cap=total <= cap,
        account_id=ACCOUNT_ID,
        region=REGION,
        nat_gateways=0,
        vpc_endpoints=0,
        budget_alert_usd=BUDGET_ALERT_USD,
        measured_aws_usd=None,
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the cost-audit CLI."""
    parser = argparse.ArgumentParser(prog="monthly_cost_audit")
    parser.add_argument(
        "--live",
        action="store_true",
        help="rejected: this script never queries live billing; use the printed AWS CLI command",
    )
    parser.add_argument(
        "--cap-usd",
        type=float,
        default=MONTHLY_CAP_USD,
        help="monthly cap in USD; the default is the $110 production cap",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Print the estimate. ``--live`` exits 2 without calling AWS."""
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    if args.live:
        print(
            "live AWS billing is not queried by this script. "
            "Run the Cost Explorer command in docs/monthly-cost-audit.md.",
        )
        return 2
    report = estimate_monthly_cost(cap_usd=args.cap_usd)
    print(report.render(), end="")
    return 0 if report.within_cap else 1


if __name__ == "__main__":
    raise SystemExit(main())
