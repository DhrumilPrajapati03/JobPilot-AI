"""Web push subscriptions and what was sent.

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-27

The SQL lives in migrations/0017_web_push.sql.
"""
from pathlib import Path

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[1] / "0017_web_push.sql"


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    raise NotImplementedError("Restore from a backup instead of downgrading.")
