"""library catalog flags, legacy keys, attachment origin, and trigram search

Revision ID: 0601_library_catalog
Revises: 0007_archive_quota
Create Date: 2026-12-10 04:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0601_library_catalog"
down_revision: Union[str, Sequence[str], None] = "0007_archive_quota"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_names(table_name: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {col["name"] for col in inspector.get_columns(table_name)}


def upgrade() -> None:
    """Upgrade schema."""
    model_cols = _column_names("models")
    if "favorite" not in model_cols:
        op.add_column(
            "models",
            sa.Column(
                "favorite",
                sa.Boolean(),
                server_default=sa.text("false"),
                nullable=False,
            ),
        )
    if "printed" not in model_cols:
        op.add_column(
            "models",
            sa.Column(
                "printed",
                sa.Boolean(),
                server_default=sa.text("false"),
                nullable=False,
            ),
        )
    if "deleted_at" not in model_cols:
        op.add_column(
            "models",
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        )
    if "legacy_dir" not in model_cols:
        op.add_column("models", sa.Column("legacy_dir", sa.Text(), nullable=True))
        op.create_unique_constraint(
            op.f("uq_models_legacy_dir"), "models", ["legacy_dir"]
        )
    if "legacy_short_key" not in model_cols:
        op.add_column("models", sa.Column("legacy_short_key", sa.Text(), nullable=True))
        op.create_unique_constraint(
            op.f("uq_models_legacy_short_key"), "models", ["legacy_short_key"]
        )
    if "search_text" not in model_cols:
        op.add_column(
            "models",
            sa.Column(
                "search_text",
                sa.Text(),
                server_default=sa.text("''"),
                nullable=False,
            ),
        )

    attachment_cols = _column_names("model_attachments")
    if "origin" not in attachment_cols:
        op.add_column(
            "model_attachments",
            sa.Column(
                "origin",
                sa.Text(),
                server_default=sa.text("'source'"),
                nullable=False,
            ),
        )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION models_search_text_fn() RETURNS trigger AS $$
        BEGIN
          NEW.search_text := lower(coalesce(NEW.title,'') || ' ' || coalesce(NEW.author_name,'')
                             || ' ' || coalesce(array_to_string(NEW.tags, ' '), ''));
          RETURN NEW;
        END $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER models_search_text_trg BEFORE INSERT OR UPDATE OF title, author_name, tags
          ON models FOR EACH ROW EXECUTE FUNCTION models_search_text_fn()
        """
    )
    op.execute("UPDATE models SET title = title")
    has_trgm = (
        op.get_bind()
        .execute(
            sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'pg_trgm'")
        )
        .scalar()
        is not None
    )
    if has_trgm:
        op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_models_search_text_trgm "
            "ON models USING gin (search_text gin_trgm_ops)"
        )
    op.execute(
        "CREATE INDEX ix_models_deleted_created ON models (deleted_at, created_at DESC, id DESC)"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP INDEX IF EXISTS ix_models_deleted_created")
    op.execute("DROP INDEX IF EXISTS ix_models_search_text_trgm")
    op.execute("DROP TRIGGER IF EXISTS models_search_text_trg ON models")
    op.execute("DROP FUNCTION IF EXISTS models_search_text_fn()")

    attachment_cols = _column_names("model_attachments")
    if "origin" in attachment_cols:
        op.drop_column("model_attachments", "origin")

    model_cols = _column_names("models")
    if "search_text" in model_cols:
        op.drop_column("models", "search_text")
    if "legacy_short_key" in model_cols:
        op.drop_column("models", "legacy_short_key")
    if "legacy_dir" in model_cols:
        op.drop_column("models", "legacy_dir")
