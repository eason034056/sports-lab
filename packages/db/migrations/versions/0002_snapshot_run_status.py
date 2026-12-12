"""Allow snapshot_runs to store dispatcher claim statuses.

Revision ID: 0002_snapshot_run_status
Revises: 0001_core_schema
Create Date: 2026-12-12
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

revision = "0002_snapshot_run_status"
down_revision = "0001_core_schema"
branch_labels = None
depends_on = None

SQL_DIR = Path(__file__).resolve().parents[1] / "sql"


def _statements(filename: str) -> list[str]:
    text = (SQL_DIR / filename).read_text()
    statements = []
    for part in text.split("\n-- statement-break\n"):
        statement = part.strip()
        if statement:
            statements.append(statement)
    return statements


def upgrade() -> None:
    """Accept claim statuses on snapshot_runs while keeping done and superseded."""
    for statement in _statements("0002_upgrade.sql"):
        op.execute(statement)


def downgrade() -> None:
    """Map completed to done and claimed or running to failed, then restore the check."""
    for statement in _statements("0002_downgrade.sql"):
        op.execute(statement)
