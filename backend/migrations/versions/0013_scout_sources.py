"""Scout sources: MCP servers and boards found by search.

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-27

The SQL lives in migrations/0013_scout_sources.sql.
"""
from pathlib import Path

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[1] / "0013_scout_sources.sql"


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    raise NotImplementedError("Restore from a backup instead of downgrading.")
