"""App users (web login) and per-manager budget

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_user",
        sa.Column("manager_id", sa.Text(), sa.ForeignKey("manager.id"), primary_key=True),
        sa.Column("kickbase_email", sa.Text(), nullable=False),
        sa.Column("credentials_enc", sa.Text()),
        sa.Column(
            "consent_store_credentials", sa.Boolean(), nullable=False, server_default="false"
        ),
        sa.Column("auto_trade_enabled", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("last_login_at", sa.DateTime(timezone=True)),
    )

    # my_budget: single-user so far -> add manager_id, backfill with the collector account, new PK
    op.add_column("my_budget", sa.Column("manager_id", sa.Text()))
    op.execute("UPDATE my_budget SET manager_id = (SELECT id FROM manager WHERE is_me LIMIT 1)")
    # Rows that could not be attributed (no collector manager known yet) are dropped.
    op.execute("DELETE FROM my_budget WHERE manager_id IS NULL")
    op.alter_column("my_budget", "manager_id", nullable=False)
    op.drop_constraint("my_budget_pkey", "my_budget", type_="primary")
    op.create_primary_key("my_budget_pkey", "my_budget", ["manager_id", "fetched_at"])
    op.create_foreign_key(
        "my_budget_manager_id_fkey", "my_budget", "manager", ["manager_id"], ["id"]
    )

    op.add_column("recommendation", sa.Column("manager_id", sa.Text(), sa.ForeignKey("manager.id")))


def downgrade() -> None:
    op.drop_column("recommendation", "manager_id")
    op.drop_constraint("my_budget_manager_id_fkey", "my_budget", type_="foreignkey")
    op.drop_constraint("my_budget_pkey", "my_budget", type_="primary")
    # keep one row per timestamp (the collector's) when going back to the single-user key
    op.execute(
        "DELETE FROM my_budget a USING my_budget b "
        "WHERE a.fetched_at = b.fetched_at AND a.manager_id > b.manager_id"
    )
    op.drop_column("my_budget", "manager_id")
    op.create_primary_key("my_budget_pkey", "my_budget", ["fetched_at"])
    op.drop_table("app_user")
