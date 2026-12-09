"""shares table and models preview status columns

Revision ID: 0801_sharing_local_import
Revises: 0701_subscriptions_refresh
Create Date: 2026-12-10 08:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0801_sharing_local_import"
down_revision: Union[str, Sequence[str], None] = "0701_subscriptions_refresh"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "shares",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("share_id", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("access_code", sa.Text(), nullable=False),
        sa.Column("access_code_hash", sa.Text(), nullable=False),
        sa.Column(
            "options",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "models_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "files_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shares")),
        sa.UniqueConstraint("share_id", name=op.f("uq_shares_share_id")),
        sa.UniqueConstraint("access_code_hash", name=op.f("uq_shares_access_code_hash")),
    )
    op.create_index("ix_shares_expires_at", "shares", ["expires_at"], unique=False)

    op.add_column(
        "models",
        sa.Column(
            "preview_status",
            sa.Text(),
            server_default=sa.text("'none'"),
            nullable=False,
        ),
    )
    op.add_column(
        "models",
        sa.Column("preview_error", sa.Text(), nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_models_preview_status"),
        "models",
        "preview_status IN ('none', 'pending', 'ready', 'failed')",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(op.f("ck_models_preview_status"), "models", type_="check")
    op.drop_column("models", "preview_error")
    op.drop_column("models", "preview_status")
    op.drop_index("ix_shares_expires_at", table_name="shares")
    op.drop_table("shares")
