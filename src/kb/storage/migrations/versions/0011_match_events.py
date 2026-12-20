"""Point events per player and matchday (how the points came about)

Revision ID: 0011
Revises: 0010
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "match_event",
        sa.Column("player_id", sa.Text(), sa.ForeignKey("player.id"), primary_key=True),
        sa.Column("season", sa.Text(), primary_key=True),
        sa.Column("matchday", sa.Integer(), primary_key=True),
        sa.Column("match_id", sa.Text()),
        sa.Column("points", sa.Integer()),
        sa.Column(
            "events", postgresql.JSONB(), nullable=False
        ),  # [[event type, points, minute], ...]
        sa.Column(
            "fetched_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "event_type",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("event_type")
    op.drop_table("match_event")
