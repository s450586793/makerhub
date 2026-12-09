"""archive quota and pacing tables

Revision ID: 0007_archive_quota
Revises: 0006_library
Create Date: 2026-12-10 03:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0007_archive_quota"
down_revision: Union[str, Sequence[str], None] = "0006_library"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "three_mf_quota_usage",
        sa.Column("site", sa.Text(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("used", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.PrimaryKeyConstraint("site", "day", name=op.f("pk_three_mf_quota_usage")),
    )
    op.create_table(
        "three_mf_pacing",
        sa.Column("site", sa.Text(), nullable=False),
        sa.Column("next_allowed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("site", name=op.f("pk_three_mf_pacing")),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("three_mf_pacing")
    op.drop_table("three_mf_quota_usage")
