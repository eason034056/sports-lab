"""Core tables for teams, games, stats, odds, and snapshots.

Revision ID: 0001_core_schema
Revises:
Create Date: 2026-12-11
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

revision = "0001_core_schema"
down_revision = None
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
    """Create the core schema."""
    for statement in _statements("0001_upgrade.sql"):
        op.execute(statement)


def downgrade() -> None:
    """Drop the core schema."""
    for statement in _statements("0001_downgrade.sql"):
        op.execute(statement)
