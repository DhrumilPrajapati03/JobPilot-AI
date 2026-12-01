"""Typed cards on chat replies.

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-27

The SQL lives in migrations/0014_chat_cards.sql.
"""
from pathlib import Path

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[1] / "0014_chat_cards.sql"


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    raise NotImplementedError("Restore from a backup instead of downgrading.")
