"""ORM model and migration tests for migration_items and migration_files tables."""

from __future__ import annotations

import pytest
from sqlalchemy import inspect

from makerhub.core.db import get_engine, session_scope
from makerhub.migration.models import (
    FileState,
    ItemKind,
    ItemState,
    MigrationFile,
    MigrationItem,
    config_source_key,
    get_or_create_item,
    model_source_key,
)

pytestmark = pytest.mark.usefixtures("db_session")


def test_tables_exist_after_upgrade():
    names = set(inspect(get_engine()).get_table_names())
    assert {"migration_items", "migration_files"} <= names


def test_source_keys():
    assert model_source_key("MW_101_Benchy") == "model:MW_101_Benchy"
    assert config_source_key("api_tokens") == "config:api_tokens"


def test_get_or_create_item_is_idempotent():
    with session_scope() as s:
        a = get_or_create_item(s, ItemKind.model, "model:MW_1_x")
        assert a.state == ItemState.pending and a.attempts == 0
    with session_scope() as s:
        b = get_or_create_item(s, ItemKind.model, "model:MW_1_x")
        assert b.id == a.id
        assert s.query(MigrationItem).count() == 1


def test_files_cascade_with_item():
    with session_scope() as s:
        item = get_or_create_item(s, ItemKind.model, "model:MW_2_y")
        s.flush()
        s.add(
            MigrationFile(
                item_id=item.id,
                src_rel="MW_2_y/images/a.jpg",
                dst_rel="makerworld/cn/2/images/a.jpg",
                size=3,
                sha256="0" * 64,
                state=FileState.verified,
            )
        )
    with session_scope() as s:
        s.delete(s.query(MigrationItem).one())
    with session_scope() as s:
        assert s.query(MigrationFile).count() == 0
