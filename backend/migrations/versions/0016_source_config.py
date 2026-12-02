"""Job source settings (custom MCP servers).

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-27

The SQL lives in migrations/0016_source_config.sql.
"""
from pathlib import Path

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[1] / "0016_source_config.sql"


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    raise NotImplementedError("Restore from a backup instead of downgrading.")
