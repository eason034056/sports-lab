"""Drop the unused per-prediction gate_open flag.

Revision ID: 0007_drop_prediction_gate_open
Revises: 0006_player_game_stats_team_id
Create Date: 2026-12-26
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

revision = "0007_drop_prediction_gate_open"
down_revision = "0006_player_game_stats_team_id"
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
    """Drop prediction_snapshots.gate_open. market_gate stays the gate source."""
    for statement in _statements("0007_upgrade.sql"):
        op.execute(statement)


def downgrade() -> None:
    """Restore gate_open as NOT NULL boolean. Existing rows are filled false."""
    for statement in _statements("0007_downgrade.sql"):
        op.execute(statement)
