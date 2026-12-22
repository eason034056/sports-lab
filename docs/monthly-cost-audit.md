# Monthly cost audit

This note estimates monthly spend for sports-lab production. Every dollar figure below is **estimated** from public list prices and the BallDontLie plan page. None of these numbers is a **measured** AWS bill.

Account: `031976263011`  
Region: `us-east-1`  
Cap: **$110** per month, including BallDontLie  
Budget: `sports-lab-monthly`, alerts at **$50** and **$65** (NEW-2 / SPO-176)  
Network: no NAT gateway, no VPC endpoints

Reproduce the estimate:

```bash
uv run python scripts/monthly_cost_audit.py
```

`uv run python scripts/monthly_cost_audit.py --live` exits 2 and does not query AWS.

## Estimated monthly breakdown

Hours use 730 per month. Prices are us-east-1 on-demand list prices.

| Item | Estimate | Basis |
| --- | --- | --- |
| RDS `db.t4g.micro` Single-AZ | $11.68 | $0.016/hour × 730 |
| RDS gp3 20 GB | $2.30 | $0.115/GB-month × 20 |
| Secrets Manager, 2 secrets | $0.80 | $0.40/secret |
| Fargate ARM snapshot tasks | $0.79 | 80 task-hours, 0.25 vCPU, 0.5 GB |
| Lambda dispatcher | $0.50 | 5 minute schedule |
| S3, four buckets | $1.00 | low storage and requests |
| CloudFront `PriceClass_100` | $2.00 | static site and JSON |
| ECR | $0.50 | one arm64 repository |
| CloudWatch logs | $2.00 | default Lambda logs; this stack creates 0 `AWS::Logs::LogGroup` resources; default logs never expire unless retention is set |
| CloudWatch alarms | $0.00 | first 10 standard alarms free |
| SNS email | $0.00 | first 1,000 emails free |
| BallDontLie NBA GOAT | $39.99 | props and box scores need GOAT |
| **Estimated total** | **$61.56** | under $110 |

The script prints the same lines. Treat a later list-price change as a reason to rerun the script, not as a live invoice.

This stack creates 0 `AWS::Logs::LogGroup` resources. Lambda writes to the default `/aws/lambda/...` group. Those default logs never expire unless retention is configured on the group.

Odds API historical credits are a download cost, not a monthly AWS line. The 2026-12-12 delta fetch is a one-time credit spend after launch.

## What is not in this estimate

- Live Cost Explorer totals
- Taxes, credits, or support plans
- A measured BallDontLie invoice
- Off-season RDS stop (July–September), which lowers instance hours

## Live AWS billing check

Eason or QA runs this in the school account. Replace the dates with the month under review. This command was not run from the implementation environment.

```bash
aws ce get-cost-and-usage --region us-east-1 \
  --time-period Start=2026-12-01,End=2027-01-01 \
  --granularity MONTHLY \
  --metrics UnblendedCost \
  --group-by Type=DIMENSION,Key=SERVICE
```

Confirm the caller identity first:

```bash
aws sts get-caller-identity --region us-east-1
```

The account id must be `031976263011`. Add the BallDontLie invoice to the Cost Explorer total. The sum must stay at or under $110. Budget emails at $50 and $65 are the early warning, not a substitute for this check.
