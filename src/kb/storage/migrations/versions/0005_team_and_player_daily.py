"""Team names and daily player details (status, start probability)

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "team",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
    )
    op.create_table(
        "player_daily",
        sa.Column("player_id", sa.Text(), sa.ForeignKey("player.id"), primary_key=True),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("status", sa.Integer(), nullable=False),
        sa.Column("status_list", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("start_prob", sa.Integer()),
        sa.Column("extra", postgresql.JSONB(), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_table("player_daily")
    op.drop_table("team")
