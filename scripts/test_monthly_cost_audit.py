"""Monthly cost audit uses labeled estimates and never invents a live bill."""

from __future__ import annotations


def test_estimate_includes_bdl_goat_and_stays_within_cap() -> None:
    from monthly_cost_audit import MONTHLY_CAP_USD, estimate_monthly_cost

    report = estimate_monthly_cost()
    names = {item.name for item in report.items}
    assert "BallDontLie NBA GOAT" in names
    assert "RDS db.t4g.micro" in names
    assert "RDS gp3 storage 20 GB" in names
    bdl = next(item for item in report.items if item.name == "BallDontLie NBA GOAT")
    assert bdl.monthly_usd == 39.99
    assert bdl.kind == "estimated"
    assert report.total_usd <= MONTHLY_CAP_USD
    assert report.within_cap is True
    assert report.cap_usd == 110
    assert all(item.kind == "estimated" for item in report.items)
    assert report.measured_aws_usd is None


def test_estimate_records_account_region_and_no_nat() -> None:
    from monthly_cost_audit import estimate_monthly_cost

    report = estimate_monthly_cost()
    assert report.account_id == "031976263011"
    assert report.region == "us-east-1"
    assert report.nat_gateways == 0
    assert report.vpc_endpoints == 0
    assert report.budget_alert_usd == (50, 65)
    rendered = report.render()
    assert "estimated" in rendered.lower()
    assert "measured" in rendered.lower()
    assert "031976263011" in rendered
    assert "us-east-1" in rendered
    assert "NAT" in rendered
    assert "$50" in rendered and "$65" in rendered
    assert "aws ce get-cost-and-usage" in rendered


def test_cli_prints_estimate_and_exits_zero_when_under_cap(capsys) -> None:
    from monthly_cost_audit import main

    code = main([])
    captured = capsys.readouterr()
    assert code == 0
    assert "within cap: yes" in captured.out.lower() or "within_cap=yes" in captured.out.lower()
    assert "live AWS billing was not queried" in captured.out


def test_live_flag_is_rejected_without_explicit_aws_query() -> None:
    from monthly_cost_audit import main

    code = main(["--live"])
    assert code == 2


def test_exceeding_the_monthly_cap_is_a_breach(capsys) -> None:
    from monthly_cost_audit import estimate_monthly_cost, main

    report = estimate_monthly_cost(cap_usd=1.0)
    assert report.within_cap is False
    assert report.cap_usd == 1.0
    assert report.total_usd > 1.0
    code = main(["--cap-usd", "1"])
    captured = capsys.readouterr()
    assert code != 0
    assert "within cap: no" in captured.out.lower()
