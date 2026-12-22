"""Pre-launch docs name the required go-live checks and the Odds API handoff."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(relative: str) -> str:
    path = ROOT / relative
    assert path.is_file(), f"missing {relative}"
    return path.read_text(encoding="utf-8")


def test_runbook_covers_triage_rollback_and_reruns() -> None:
    text = _read("docs/runbook.md")
    for needle in (
        "CloudWatch",
        "sports-lab-alerts",
        "rollback_live_model",
        "python -m ingest daily",
        "snapshot",
        "2026-12-11",
        "2026-12-12",
        "python -m odds_history download",
        "--start-date",
        "--end-date",
        "python -m odds_history import",
        "do not yet emit",
        "SportsLab/Pipelines",
    ):
        assert needle in text


def test_pre_launch_checklist_covers_required_gates() -> None:
    text = _read("docs/pre-launch-checklist.md")
    for needle in (
        "db.migrate",
        "backfill",
        "injury-backfill",
        "odds_history import",
        "alert email",
        "$110",
        "7-day",
        "CloudFront",
        "dev",
        "master",
        "Eason",
        "k6",
        "DEFERRED",
        "2026-12-11",
        "2026-12-12",
        "cutoff",
        "do not yet emit",
        "SportsLab/Pipelines",
    ):
        assert needle in text
    assert "k6 load test is DEFERRED" in text or "k6 load test is deferred" in text.lower()


def test_cost_audit_doc_labels_estimates_and_live_commands() -> None:
    text = _read("docs/monthly-cost-audit.md")
    for needle in (
        "estimated",
        "measured",
        "031976263011",
        "us-east-1",
        "$50",
        "$65",
        "$110",
        "BallDontLie",
        "NAT",
        "aws ce get-cost-and-usage",
        "no NAT gateway",
        "never expire",
        "AWS::Logs::LogGroup",
    ):
        assert needle in text
    assert "short retention" not in text


def test_task_summary_exists_and_progress_md_is_untouched() -> None:
    text = _read("docs/task-summaries/SPO-199-pre-launch-checklist.md")
    assert "SPO-199" in text
    assert "2026-12-11" in text
    assert "2026-12-12" in text
    assert "do not yet emit" in text
    assert "SportsLab/Pipelines" in text
    for needle in (
        "Workflow",
        "Prove-it-works",
        "Blast-radius",
        "uv run pytest",
        "uv run ruff check .",
        "cdk synth",
    ):
        assert needle in text
    assert not (ROOT / "docs/progress.md").exists()
