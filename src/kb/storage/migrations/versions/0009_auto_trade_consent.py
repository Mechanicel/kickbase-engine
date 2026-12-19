"""When a user accepted the risk of automatic trading

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("app_user", sa.Column("auto_trade_consent_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("app_user", "auto_trade_consent_at")
