"""Expert memory, settings and reactions.

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-27

The SQL lives in migrations/0015_expert_memory.sql.
"""
from pathlib import Path

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[1] / "0015_expert_memory.sql"


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    raise NotImplementedError("Restore from a backup instead of downgrading.")
