"""Opening player props from the BallDontLie historical endpoint.

Revision ID: 0004_bdl_opening_props
Revises: 0003_prop_line_observations
Create Date: 2026-12-12
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

revision = "0004_bdl_opening_props"
down_revision = "0003_prop_line_observations"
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
    """Create bdl_opening_props. A rerun updates the same book line."""
    for statement in _statements("0004_upgrade.sql"):
        op.execute(statement)


def downgrade() -> None:
    """Drop opening props. Games, box scores, and the live ladder stay."""
    for statement in _statements("0004_downgrade.sql"):
        op.execute(statement)
