"""Live over/under ladder for the four snapshot points.

Revision ID: 0003_prop_line_observations
Revises: 0002_snapshot_run_status
Create Date: 2026-12-12
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

revision = "0003_prop_line_observations"
down_revision = "0002_snapshot_run_status"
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
    """Create prop_line_observations. A rerun may update a stored price."""
    for statement in _statements("0003_upgrade.sql"):
        op.execute(statement)


def downgrade() -> None:
    """Drop the live ladder. Historical odds_raw and odds_median stay."""
    for statement in _statements("0003_downgrade.sql"):
        op.execute(statement)
