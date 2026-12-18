"""League activity feed: all events and parsed transfers

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "league_event",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("event_hash", sa.Text(), nullable=False, unique=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("type", sa.Integer(), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
    )
    op.create_index("ix_league_event_occurred_at", "league_event", ["occurred_at"])
    op.create_table(
        "league_transfer",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("event_hash", sa.Text(), nullable=False, unique=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("manager_name", sa.Text(), nullable=False),
        sa.Column("player_id", sa.Text(), nullable=False),
        sa.Column("player_name", sa.Text(), nullable=False, server_default=""),
        sa.Column("team_id", sa.Text()),
        sa.Column("price", sa.BigInteger(), nullable=False),
    )
    op.create_index("ix_league_transfer_occurred_at", "league_transfer", ["occurred_at"])
    op.create_index("ix_league_transfer_player_id", "league_transfer", ["player_id"])


def downgrade() -> None:
    op.drop_table("league_transfer")
    op.drop_table("league_event")
