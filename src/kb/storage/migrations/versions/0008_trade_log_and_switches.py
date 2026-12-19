"""Append-only log of planned trades, global switches, failed-credential marker

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "trade_action",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("manager_id", sa.Text(), sa.ForeignKey("manager.id"), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("player_id", sa.Text(), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("expected_gain", sa.Float(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("outcome", postgresql.JSONB()),
    )
    # one decision per player, kind and day: re-running the planner adds nothing twice
    op.create_index(
        "uq_trade_action", "trade_action", ["manager_id", "day", "kind", "player_id"], unique=True
    )
    op.create_table(
        "app_setting",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("value", postgresql.JSONB(), nullable=False),
    )
    op.add_column("app_user", sa.Column("credentials_failed_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("app_user", "credentials_failed_at")
    op.drop_table("app_setting")
    op.drop_table("trade_action")
