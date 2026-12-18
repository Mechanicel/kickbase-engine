"""Lineup slot of each squad player (which players a manager has set up)

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("squad_snapshot", sa.Column("lineup_slot", sa.Integer()))


def downgrade() -> None:
    op.drop_column("squad_snapshot", "lineup_slot")
