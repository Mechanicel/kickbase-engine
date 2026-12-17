"""Unique keys for predictions and recommendations (idempotent daily forecast jobs)

Revision ID: 0004
Revises: 0003
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_prediction",
        "prediction",
        ["model_version", "player_id", "made_on", "target", "horizon_days"],
        unique=True,
    )
    op.create_index(
        "uq_recommendation",
        "recommendation",
        ["day", "manager_id", "action", "player_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_recommendation", table_name="recommendation")
    op.drop_index("uq_prediction", table_name="prediction")
