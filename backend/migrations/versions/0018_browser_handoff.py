"""Agent browser hand-offs.

Revision ID: 0018
Revises: 0017
Create Date: 2026-11-27

The SQL lives in migrations/0018_browser_handoff.sql.
"""
from pathlib import Path

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[1] / "0018_browser_handoff.sql"


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    raise NotImplementedError("Restore from a backup instead of downgrading.")
