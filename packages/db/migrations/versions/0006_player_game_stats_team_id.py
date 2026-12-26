"""Store the club a player suited up for on each box-score row.

Revision ID: 0006_player_game_stats_team_id
Revises: 0005_prediction_line_nullable
Create Date: 2026-12-26
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

revision = "0006_player_game_stats_team_id"
down_revision = "0005_prediction_line_nullable"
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
    """Add nullable player_game_stats.team_id, its foreign key, and an index."""
    for statement in _statements("0006_upgrade.sql"):
        op.execute(statement)


def downgrade() -> None:
    """Drop the per-game club. Box-score rows themselves stay."""
    for statement in _statements("0006_downgrade.sql"):
        op.execute(statement)
