"""Chat with each expert.

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-27

The SQL lives in migrations/0012_expert_chat.sql.
"""
from pathlib import Path

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[1] / "0012_expert_chat.sql"


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    raise NotImplementedError("Restore from a backup instead of downgrading.")
