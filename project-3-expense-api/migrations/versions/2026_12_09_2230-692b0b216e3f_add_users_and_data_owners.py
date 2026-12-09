"""add users and data owners

Reviewed by hand after autogenerate. Two things autogenerate did not handle:
1. budgets' primary key must become (user_id, month, category); Alembic does not
   detect primary-key changes, so it is done explicitly below.
2. Rows created before M4 have no owner. A NOT NULL user_id cannot be added to them,
   so the upgrade stops with a clear message instead of a confusing database error.

Revision ID: 692b0b216e3f
Revises: 448b2b8d193f
Create Date: 2026-12-09 22:30:39.591395

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "692b0b216e3f"
down_revision: str | Sequence[str] | None = "448b2b8d193f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    ownerless = op.get_bind().scalar(
        sa.text("SELECT (SELECT count(*) FROM transactions) + (SELECT count(*) FROM budgets)")
    )
    if ownerless:
        raise RuntimeError(
            f"{ownerless} transactions/budgets were created before logins existed and have no "
            "owner. Export them, empty both tables, run this migration, then import them "
            "again while logged in."
        )
    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("email = lower(email)", name=op.f("ck_users_email_lower_case")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
    )
    op.add_column("budgets", sa.Column("user_id", sa.BigInteger(), nullable=False))
    # One food budget per month PER USER, not per database.
    op.drop_constraint(op.f("pk_budgets"), "budgets", type_="primary")
    op.create_primary_key(op.f("pk_budgets"), "budgets", ["user_id", "month", "category"])
    op.create_foreign_key(
        op.f("fk_budgets_user_id_users"),
        "budgets",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.add_column("transactions", sa.Column("user_id", sa.BigInteger(), nullable=False))
    op.drop_index(op.f("ix_transactions_occurred_on_id"), table_name="transactions")
    op.create_index(
        "ix_transactions_user_id_occurred_on_id",
        "transactions",
        ["user_id", "occurred_on", "id"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_transactions_user_id_users"),
        "transactions",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(op.f("fk_transactions_user_id_users"), "transactions", type_="foreignkey")
    op.drop_index("ix_transactions_user_id_occurred_on_id", table_name="transactions")
    op.create_index(
        op.f("ix_transactions_occurred_on_id"), "transactions", ["occurred_on", "id"], unique=False
    )
    op.drop_column("transactions", "user_id")
    op.drop_constraint(op.f("fk_budgets_user_id_users"), "budgets", type_="foreignkey")
    # Fails if two users have a budget for the same month and category: going back to
    # "one budget per month and category" would have to throw one of them away.
    op.drop_constraint(op.f("pk_budgets"), "budgets", type_="primary")
    op.create_primary_key(op.f("pk_budgets"), "budgets", ["month", "category"])
    op.drop_column("budgets", "user_id")
    op.drop_table("users")
