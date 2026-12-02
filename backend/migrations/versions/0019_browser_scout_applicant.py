"""Careers pages, form and review hand-offs.

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-27

The SQL lives in migrations/0019_browser_scout_applicant.sql.
"""
from pathlib import Path

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

SQL = Path(__file__).resolve().parents[1] / "0019_browser_scout_applicant.sql"


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    raise NotImplementedError("Restore from a backup instead of downgrading.")
