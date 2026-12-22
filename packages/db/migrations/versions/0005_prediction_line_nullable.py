"""Allow a prediction snapshot to omit the median line and its edge.

Revision ID: 0005_prediction_line_nullable
Revises: 0004_bdl_opening_props
Create Date: 2026-12-18
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

revision = "0005_prediction_line_nullable"
down_revision = "0004_bdl_opening_props"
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
    """Let line and edge be NULL together when no median was visible."""
    for statement in _statements("0005_upgrade.sql"):
        op.execute(statement)


def downgrade() -> None:
    """Restore NOT NULL. Fail when a NULL row would have to be deleted."""
    for statement in _statements("0005_downgrade.sql"):
        op.execute(statement)
