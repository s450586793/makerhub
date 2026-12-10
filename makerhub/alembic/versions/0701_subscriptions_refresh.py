"""subscriptions, subscription_items, and model_sources refresh columns

Revision ID: 0701_subscriptions_refresh
Revises: 0601_library_catalog
Create Date: 2026-12-10 05:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0701_subscriptions_refresh"
down_revision: Union[str, Sequence[str], None] = "0601_library_catalog"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_names(table_name: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {col["name"] for col in inspector.get_columns(table_name)}


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "subscriptions",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("site", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("source_key", sa.Text(), nullable=False),
        sa.Column("cron", sa.Text(), nullable=False),
        sa.Column(
            "enabled",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "origin",
            sa.Text(),
            server_default=sa.text("'manual'"),
            nullable=False,
        ),
        sa.Column(
            "initialize_from_source",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column("owner_name", sa.Text(), nullable=True),
        sa.Column("avatar_url", sa.Text(), nullable=True),
        sa.Column("expected_total", sa.Integer(), nullable=True),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.Text(), nullable=True),
        sa.Column("last_error_message", sa.Text(), nullable=True),
        sa.Column(
            "last_discovered_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "last_new_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "last_removed_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_subscriptions")),
        sa.UniqueConstraint(
            "site",
            "source_key",
            name="uq_subscriptions_site_source_key",
        ),
    )
    op.create_index(
        "ix_subscriptions_enabled_next_run_at",
        "subscriptions",
        ["enabled", "next_run_at"],
        unique=False,
    )

    op.create_table(
        "subscription_items",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("subscription_id", sa.BigInteger(), nullable=False),
        sa.Column("source_model_id", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column(
            "position",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("favorited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "baseline",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("last_enqueued_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
            name=op.f("fk_subscription_items_subscription_id_subscriptions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_subscription_items")),
        sa.UniqueConstraint(
            "subscription_id",
            "source_model_id",
            name="uq_subscription_items_subscription_id_source_model_id",
        ),
    )

    source_cols = _column_names("model_sources")
    if "source_deleted_at" not in source_cols:
        op.add_column(
            "model_sources",
            sa.Column("source_deleted_at", sa.DateTime(timezone=True), nullable=True),
        )
    if "last_refreshed_at" not in source_cols:
        op.add_column(
            "model_sources",
            sa.Column("last_refreshed_at", sa.DateTime(timezone=True), nullable=True),
        )
    if "refresh_error_code" not in source_cols:
        op.add_column(
            "model_sources",
            sa.Column("refresh_error_code", sa.Text(), nullable=True),
        )


def downgrade() -> None:
    """Downgrade schema."""
    source_cols = _column_names("model_sources")
    if "refresh_error_code" in source_cols:
        op.drop_column("model_sources", "refresh_error_code")
    if "last_refreshed_at" in source_cols:
        op.drop_column("model_sources", "last_refreshed_at")

    op.drop_table("subscription_items")
    op.drop_index("ix_subscriptions_enabled_next_run_at", table_name="subscriptions")
    op.drop_table("subscriptions")
