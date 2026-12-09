# MakerHub v1 阶段 09：v0 → v1 迁移 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 交付 `scripts/migrate_from_v0.py`（`dry-run` / `migrate` / `cleanup`）：把 v0 归档目录与旧库 `makerhub` 一次性**复制**到 v1 新数据根 `/app/library` 与新库 `makerhub_v1`，逐文件 size + sha256 校验、可断点续跑、输出 `migration-report.json`，并提供带前置条件与 `--confirm` 的清理；附 `docs/MIGRATION.md` 与 README「从 v0.x 升级」。

**Architecture:** 配合总计划 `2026-12-10-makerhub-v1-00-master.md` 执行（目录结构与接口 A–F 以总计划为准）。全部逻辑在 `makerhub/migration/` 包内：`scan`（只读扫描旧目录）→ `legacy_db`（只读连接旧库）→ `preflight`（v0 运行检测、空间、路径）→ `copy`（流式复制 + 校验 + `migration_files` 记录）→ `targets` / `config_import`（经接口 F 与各模块 ORM 写新库，所有对其他模块表的写入只集中在这两个文件）→ `runner`（`migration_items` 状态机、断点续跑）→ `report` / `cleanup`；`cli.py` 是唯一入口，`scripts/migrate_from_v0.py` 与 `python -m makerhub migrate` 都是薄壳。迁移阶段对旧目录、旧库只读；只有 `cleanup --confirm` 会删除，且只删已校验目录与旧库。

**Tech Stack:** Python 3.12、SQLAlchemy 2.0 + Alembic、psycopg 3、argparse、hashlib、httpx（cleanup 健康检查）、pytest + `pgserver`（嵌入式 Postgres 16，在同一实例上建合成旧库）、PyYAML（仅测试解析 `compose.v1.yaml`）。本阶段无前端任务。

**Spec:** [docs/superpowers/specs/2026-12-10-makerhub-v1-rewrite-design.md](../specs/2026-12-10-makerhub-v1-rewrite-design.md)（§5.7、§5.8、§5.8.1、§5.10）

## Global Constraints

- 总计划 Global Constraints 全部适用（`v1` 分支、v0 代码只读、单文件 ≤ 800 行含测试、中文 commit、`redact()`、临时文件 `.<name>.tmp-<uuid>` + `fsync` + `os.replace`、UTC `timestamptz`）。
- **复制，不移动、不硬链接**。迁移阶段旧目录与旧库只读访问，绝不修改（反目标：「迁移脚本改动或删除旧归档目录」——只有 `cleanup --confirm` 例外）。
- 旧库连接一律 `default_transaction_read_only=on`、`application_name=makerhub-migrate`。
- 正式迁移前必须停 v0：检测到 v0 在运行则拒绝，`dry-run` 除外。
- 空间：所需 = 待复制源字节 × 1.10（`SPACE_MARGIN = 0.10`），不足拒绝执行。
- 每个文件复制后校验大小与 sha256，结果记录在 `migration_files`（归属 `migration_items`）；重跑跳过已成功项。
- 不迁移：任务队列、业务日志（`makerhub_logs`）、Runtime Engine 状态（`runtime_*`、`archive_queue`、`missing_3mf`、`organize_tasks`、`source_refresh_*` 等 JSON state）、登录 session（`auth_sessions`）、锁/marker/临时文件。缺失 3MF 体现为 `model_files.state = "missing"`。
- cleanup 前置：迁移失败数 0、无待处理项、目标文件仍在且大小一致、v1 健康接口 200、所有已迁移模型在 `models` 表存在且数量不少于成功数、必须 `--confirm`。只删除已校验的旧模型目录与旧库 `makerhub`；残留项只列出不删除；输出「清理后无法回退到 v0」警告。
- 实测参考（写进文档与测试）：旧归档 `/vol4/1000/entertainment/3D打印/makerhub` 777G，`/vol4` 剩余 1.5T；新数据根建议 `/vol4/1000/entertainment/3D打印/makerhub-v1`；回退目标版本 `v0.23.5`。
- 运行命令：`docker compose run --rm makerhub-worker python scripts/migrate_from_v0.py <dry-run|migrate|cleanup>`。
- 本模块代码不得出现 `if site == "cn"` 类分支；v0 来源字符串用查表（`_V0_SOURCE_ALIASES`）映射。

## Review Focus

- **v0 没真正停住或文件在复制中被改写**：源文件大小与扫描时不一致 → 该模型 `failed(source_changed)`，不标记成功，重跑重新复制（Task 6 `test_source_changed_is_detected`）。
- **符号链接 / 中文、空格、`:` 文件名**：符号链接一律不跟随、不复制，列为残留；非法字符经 `safe_filename` 清洗，清洗后撞名加短 hash，绝不越出模型目录（Task 2 `test_dedupe_names_*`、Task 3 `test_symlink_not_followed`）。
- **复制中磁盘写满（ENOSPC）**：当前文件临时文件被清掉，模型 `failed(disk_full)`，立即停止后续模型并以退出码 1 结束，不留下半个文件（Task 6 `test_disk_full_leaves_no_temp`、Task 10 `test_disk_full_aborts_run`）。
- **挂载配错：新数据根就在旧目录里面（或反过来）**：拒绝执行，原因 `library_inside_legacy` / `legacy_inside_library`（Task 5 `test_nested_roots_refused`）。
- **迁移后又启动过 v0 并新增了文件 / 模型**：这些目录和文件不被 cleanup 删除，列入残留 `new_since_migration`（Task 11 `test_files_added_after_migration_are_kept`）。

---

## 文件结构

```text
makerhub/migration/
  __init__.py
  models.py         # migration_items / migration_files 表与状态枚举（Task 1）
  mapping.py        # 纯函数：v0 来源/ID/时间解析、文件分类、目标路径、重名处理（Task 2）
  scan.py           # 只读扫描旧数据根（Task 3）
  legacy_db.py      # 只读读取旧库 + v0 运行检测（Task 4）
  preflight.py      # 路径/空间/v0 运行检查、临时文件清理（Task 5）
  copy.py           # 流式复制 + 校验 + migration_files（Task 6）
  targets.py        # 模型级写新库（接口 F + library ORM）（Task 7）
  config_import.py  # 用户/Token/账号/代理/设置/订阅/分享写新库（Task 8）
  report.py         # 报告构建、写盘、终端摘要（Task 9）
  runner.py         # dry-run / migrate 编排、断点续跑（Task 10）
  cleanup.py        # cleanup 计划、前置条件、删除、删旧库（Task 11）
  cli.py            # argparse 入口（Task 12）
makerhub/alembic/versions/0009_migration_items.py      # Task 1
makerhub/__main__.py                                   # Modify：migrate 子命令分发（Task 12）
scripts/migrate_from_v0.py                             # 薄壳（Task 12）
compose.v1.yaml                                        # Modify：worker 只读挂载旧数据 + 旧库 DSN（Task 12）
docs/MIGRATION.md、README.md                           # Task 13
makerhub/tests/migration/
  v0_fixture.py  v0_db.py  conftest.py                 # 合成 v0 目录与旧库夹具（Task 3、4）
  test_models.py test_mapping.py test_scan.py test_legacy_db.py test_preflight.py
  test_copy.py test_targets.py test_config_import.py test_report.py test_runner.py
  test_cleanup.py test_cli.py test_docs.py test_e2e.py
```

总计划目录表中 `migration/` 只列了 `scan.py copy.py legacy_db.py report.py cleanup.py`；本阶段在模块内部新增 `models.py mapping.py preflight.py targets.py config_import.py runner.py cli.py`（见 finish 的 interface_changes）。

## v0 数据事实（实现时以此为准，来源已核对 v0 代码）

| 事实 | v0 来源 |
|---|---|
| 归档根 `/app/data`；模型目录 = 含 `meta.json` 的目录（`rglob("meta.json")`），MW 目录名 `MW_<id>_<title>`，本地 `LOCAL_<title>[_N]` | `legacy_archiver.choose_archive_base_name`、`local_import_upload._prepare_model_root` |
| 本地导入入口（inbox）默认 `/app/data/local`（`config.organizer.source_dir`） | `app/core/settings.py` `LOCAL_DIR` |
| 模型目录子目录：`images/`、`instances/`、`file/`、`attachments/`，根下 `meta.json`、`index.html`、`screenshot.*` | `legacy_archiver` 4742-4790、4964 |
| `meta.source`：`mw_cn` / `mw_global` / `local`（别名 `cn`、`global`、`makerworld_cn`、`makerworld_global`）；路径首段为 `local` 视为本地 | `catalog._normalize_source` |
| `meta` 主要字段：`id url title titleTranslated tags stats author{name,url,avatarUrl,avatarLocal,avatarRelPath} images{cover,design[],summary[]} designImages summary{html,text} comments[] instances[]{id,profileId,title,fileName,publishTime,...} attachments[]{localName,name,url} collectDate remote_sync.source_deleted` | `legacy_archiver.build_meta`、`local_organizer` 2466 |
| 旧库表 `makerhub_json_state(key,value jsonb,revision,updated_at)`、`archive_model_index`、`makerhub_logs` | `app/core/database.py`、`archive_model_index.py` |
| `makerhub_json_state` 要读的 key：`app_config`（`AppConfig`：`user`、`api_tokens`、`mobile_import`、`cookies`、`proxy`、`subscriptions`、`subscription_settings`、`sharing`、`notifications`、`three_mf_limits`、`remote_refresh`）、`model_flags`（`{favorites,printed,deleted: [model_dir]}`）、`model_shares`（`{items:[...]}`）、`subscriptions_state`、`worker_heartbeat`（`updated_at_epoch`） | `app/schemas/models.py`、`state_contracts.py`、`app/api/config.py:187`、`self_update.py:42` |
| 密码 `pbkdf2_sha256$390000$<salt>$<hex>`；API Token / 分享 token 存 `sha256(token)` hex；分享访问码 hash `sha256("makerhub-share-access:"+code)`，记录里同时存明文 `access_code` | `app/core/security.py`、`app/api/config.py:344-399` |
| 分享记录：`id token_hash access_code access_code_hash created_at expires_at options models[] files[]{id,role,source_model_dir,rel_path,name,size,mime_type}` | `app/api/config.py:957-983` |
| 代理：全局 `{enabled,http_proxy,https_proxy,no_proxy}`，v0 对国内站（cn）默认绕过代理 | `proxy_policy.should_bypass_proxy_for_target` |

---

### Task 1: migration_items / migration_files 表

**Files:**
- Create: `makerhub/migration/__init__.py`（空）
- Create: `makerhub/migration/models.py`
- Create: `makerhub/alembic/versions/0009_migration_items.py`（`down_revision` = 执行时 `alembic heads` 的结果，即阶段 08 的 head；文件命名沿用 `versions/` 中已有约定）
- Test: `makerhub/tests/migration/__init__.py`（若阶段 01 的测试目录使用包）、`makerhub/tests/migration/test_models.py`

**Interfaces:**
- Consumes: `makerhub.core.db.Base`、`session_scope()`、`get_engine()`（接口 A）；`models.id`（接口 F 的 `models` 表）。
- Produces:
```python
class ItemKind(StrEnum): model = "model"; config = "config"
class ItemState(StrEnum):
    pending = "pending"; copying = "copying"; succeeded = "succeeded"
    failed = "failed"; skipped = "skipped"; duplicate = "duplicate"
class FileState(StrEnum): verified = "verified"; failed = "failed"
class MigrationItem(Base):   # __tablename__ = "migration_items"
    id: int; kind: str; source_key: str  # unique；"model:<v0 相对目录 posix>" / "config:<domain>"
    state: str; target_model_id: int | None   # FK models.id ON DELETE SET NULL
    target_rel_dir: str | None                # 相对新数据根，如 "makerworld/cn/101"
    files_total: int; bytes_total: int (BigInteger); missing_count: int; attempts: int
    error_code: str | None; error_detail: str | None   # detail 已 redact
    created_at: datetime; updated_at: datetime
class MigrationFile(Base):   # __tablename__ = "migration_files"；UNIQUE(item_id, src_rel)
    id: int; item_id: int   # FK migration_items.id ON DELETE CASCADE
    src_rel: str            # 相对旧数据根，如 "MW_101_Benchy/instances/a.3mf"
    dst_rel: str            # 相对新数据根，如 "makerworld/cn/101/files/a.3mf"
    size: int (BigInteger); sha256: str; state: str; verified_at: datetime | None
def get_or_create_item(session, kind: ItemKind, source_key: str) -> MigrationItem: ...
def model_source_key(v0_rel_dir: str) -> str: ...      # "model:" + v0_rel_dir
def config_source_key(domain: str) -> str: ...         # "config:" + domain
```

- [ ] **Step 1: 写失败测试** `makerhub/tests/migration/test_models.py`

```python
from sqlalchemy import inspect
from makerhub.core.db import get_engine, session_scope
from makerhub.migration.models import (ItemKind, ItemState, MigrationFile, MigrationItem,
    get_or_create_item, model_source_key, config_source_key)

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
        s.add(MigrationFile(item_id=item.id, src_rel="MW_2_y/images/a.jpg",
                            dst_rel="makerworld/cn/2/images/a.jpg", size=3, sha256="0" * 64, state="verified"))
    with session_scope() as s:
        s.delete(s.query(MigrationItem).one())
    with session_scope() as s:
        assert s.query(MigrationFile).count() == 0
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_models.py -q`
Expected: FAIL（`ModuleNotFoundError: makerhub.migration.models`）

- [ ] **Step 3: 实现 `makerhub/migration/models.py` 与 Alembic revision**

`state` 列用 `String(16)` 存枚举值（不建 PG enum，便于后续加状态）；`migration_items.state` 加索引；revision 的 `upgrade()` 建两表与约束，`downgrade()` 删两表。确保 `makerhub/alembic/env.py` 的 metadata 导入了 `makerhub.migration.models`（按阶段 01 的模型注册方式添加一行 import）。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_models.py -q && .venv-v1/bin/alembic -c makerhub/alembic.ini heads`
Expected: 4 passed；heads 只有一个（`0009_migration_items`）。`alembic.ini` 路径按阶段 01 实际位置。

- [ ] **Step 5: Commit**

```bash
git add makerhub/migration/__init__.py makerhub/migration/models.py makerhub/alembic/versions/0009_migration_items.py makerhub/alembic/env.py makerhub/tests/migration/
git commit -m "feat: 新增迁移进度表 migration_items 与 migration_files"
```

---

### Task 2: 映射规则（纯函数）

**Files:**
- Create: `makerhub/migration/mapping.py`
- Test: `makerhub/tests/migration/test_mapping.py`

**Interfaces:**
- Consumes: `safe_filename(name: str) -> str`、`LibraryPaths`（接口 F）；`SiteKey`（接口 B）。
- Produces:
```python
V0Source = Literal["cn", "global", "local"]
FileClass = Literal["image", "model_file", "attachment", "metadata", "ignored"]
MIGRATION_NAMESPACE: uuid.UUID   # uuid5(NAMESPACE_URL, "https://github.com/s450586793/makerhub/v0-migration")
V0_PROXY_BYPASS_SITES: frozenset[str]   # frozenset({"cn"})——v0 数据事实，仅供 Task 8 使用
def normalize_v0_source(meta_source: str | None, url: str | None, rel_dir: PurePosixPath) -> V0Source: ...
def parse_design_id(meta: dict, dir_name: str) -> str | None: ...
def parse_v0_time(value: Any) -> datetime | None: ...          # 返回 UTC aware
def classify_file(rel_in_model: PurePosixPath) -> FileClass: ...
def target_subpath(rel_in_model: PurePosixPath, cls: FileClass) -> PurePosixPath: ...
def dedupe_names(paths: list[PurePosixPath]) -> dict[PurePosixPath, PurePosixPath]: ...
def local_model_uuid(v0_rel_dir: str) -> str: ...
def target_rel_dir(paths: LibraryPaths, source: V0Source, source_model_id: str | None, v0_rel_dir: str) -> str: ...
```

规则（测试即用这些值）：

| 函数 | 规则 |
|---|---|
| `normalize_v0_source` | 路径首段 `local` 或目录名以 `LOCAL_` 开头 → `local`；否则查 `_V0_SOURCE_ALIASES = {"mw_cn":"cn","cn":"cn","makerworld_cn":"cn","mw_global":"global","global":"global","makerworld_global":"global","local":"local"}`（小写去空格）；仍未知时按 url：host 为 `makerworld.com.cn` → `cn`，`makerworld.com` → `global`；再未知且目录名以 `MW_` 开头 → `cn`（与 v0 `build_meta` 默认一致）；其他 → `local` |
| `parse_design_id` | `meta["id"]` 去非数字后非空则用之；否则匹配目录名 `^MW_(\d+)_`；都没有 → `None` |
| `parse_v0_time` | `int/float`：> 1e12 视为毫秒，否则秒；ISO 字符串用 `datetime.fromisoformat`；无时区按 `Asia/Shanghai`；空/非法 → `None` |
| `classify_file` | 根下 `meta.json` → `metadata`；根下 `index.html`、`*.html`、`style.css` → `ignored`；任意层文件名匹配 `.*\.tmp(-[0-9a-fA-F-]+)?$`、`*.copying`、`*.part`、`*.lock`、`.DS_Store`、`Thumbs.db` → `ignored`；首段 `images` 或根下 `screenshot.*` → `image`；首段 `instances` 或 `file` → `model_file`；首段 `attachments` → `attachment`；根下后缀 `.3mf .stl .step .stp .obj` → `model_file`；其他任何文件 → `attachment`（宁可多搬，不丢数据） |
| `target_subpath` | `image` → `images/<去掉首段 images 后的相对路径>`（`screenshot.*` → `images/screenshot.*`）；`model_file` → `files/<去掉首段 instances/file 后>`；`attachment` → `attachments/<去掉首段 attachments 后>`；`metadata`/`ignored` → `ValueError` |
| `dedupe_names` | 对每个路径逐段 `safe_filename`；按原路径排序，先到者保留清洗名；撞名者在扩展名前加 `-<sha1(原路径)[:6]>` |
| `target_rel_dir` | MW → `paths.makerworld_dir(source, id)` 相对 `paths` 根的 posix 串；local → `paths.local_dir(local_model_uuid(v0_rel_dir))` 相对串 |

- [ ] **Step 1: 写失败测试** `makerhub/tests/migration/test_mapping.py`

```python
from datetime import timezone
from pathlib import Path, PurePosixPath as P
import pytest
from makerhub.library.storage import LibraryPaths
from makerhub.migration.mapping import (classify_file, dedupe_names, local_model_uuid,
    normalize_v0_source, parse_design_id, parse_v0_time, target_rel_dir, target_subpath)

@pytest.mark.parametrize("src,url,rel,expected", [
    ("mw_cn", "", "MW_1_a", "cn"), ("mw_global", "", "MW_1_a", "global"),
    ("makerworld_global", "", "MW_1_a", "global"), ("", "https://makerworld.com/en/models/9", "MW_9_a", "global"),
    ("", "https://makerworld.com.cn/zh/models/9", "MW_9_a", "cn"), ("", "", "MW_9_a", "cn"),
    ("mw_cn", "", "local/LOCAL_x", "local"), ("", "", "LOCAL_齿轮", "local"), ("local", "", "x", "local"),
])
def test_normalize_v0_source(src, url, rel, expected):
    assert normalize_v0_source(src, url, P(rel)) == expected

def test_parse_design_id():
    assert parse_design_id({"id": 101}, "MW_999_x") == "101"
    assert parse_design_id({}, "MW_202_Vase") == "202"
    assert parse_design_id({}, "LOCAL_x") is None

def test_parse_v0_time():
    assert parse_v0_time(1700000000).tzinfo is not None
    assert parse_v0_time(1700000000000) == parse_v0_time(1700000000)
    assert parse_v0_time("2026-01-01T08:00:00").astimezone(timezone.utc).hour == 0
    assert parse_v0_time("2026-01-01T08:00:00+08:00").astimezone(timezone.utc).hour == 0
    assert parse_v0_time("garbage") is None and parse_v0_time(None) is None

@pytest.mark.parametrize("rel,cls,sub", [
    ("images/cover.jpg", "image", "images/cover.jpg"), ("screenshot.png", "image", "images/screenshot.png"),
    ("instances/a.3mf", "model_file", "files/a.3mf"), ("file/b.stl", "model_file", "files/b.stl"),
    ("attachments/m.pdf", "attachment", "attachments/m.pdf"), ("c.step", "model_file", "files/c.step"),
    ("notes.txt", "attachment", "attachments/notes.txt"),
])
def test_classify_and_target(rel, cls, sub):
    assert classify_file(P(rel)) == cls
    assert target_subpath(P(rel), cls) == P(sub)

@pytest.mark.parametrize("rel,cls", [("meta.json", "metadata"), ("index.html", "ignored"),
    ("images/.a.jpg.tmp-0f3c9a2e", "ignored"), ("x.lock", "ignored"), ("instances/b.3mf.part", "ignored"),
    (".DS_Store", "ignored")])
def test_classify_skipped(rel, cls):
    assert classify_file(P(rel)) == cls
    with pytest.raises(ValueError):
        target_subpath(P(rel), cls)

def test_dedupe_names_collision_gets_short_hash():
    out = dedupe_names([P("images/a:b.png"), P("images/a_b.png")])
    assert out[P("images/a:b.png")] != out[P("images/a_b.png")]
    assert sorted(v.name for v in out.values())[0] == "a_b.png"
    other = [v for v in out.values() if v.name != "a_b.png"][0]
    assert other.parent == P("images") and other.suffix == ".png" and len(other.stem) == len("a_b-") + 6

def test_dedupe_names_never_escapes_dir():
    out = dedupe_names([P("images/../../etc/passwd")])
    assert ".." not in out[P("images/../../etc/passwd")].parts

def test_local_uuid_is_deterministic_and_target_dirs(tmp_path: Path):
    assert local_model_uuid("LOCAL_齿轮") == local_model_uuid("LOCAL_齿轮") != local_model_uuid("LOCAL_齿轮_2")
    paths = LibraryPaths(tmp_path)
    assert target_rel_dir(paths, "cn", "101", "MW_101_Benchy") == "makerworld/cn/101"
    assert target_rel_dir(paths, "local", None, "LOCAL_齿轮") == f"local/{local_model_uuid('LOCAL_齿轮')}"
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_mapping.py -q`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现 `makerhub/migration/mapping.py`**

按上表实现。`dedupe_names` 处理 `..` 与空段：清洗前先丢弃 `.`、`..`、空段（`safe_filename` 之外的额外保护）。不得写 `if source == "cn"` 分支，一律查表。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_mapping.py -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/migration/mapping.py makerhub/tests/migration/test_mapping.py
git commit -m "feat: 迁移映射规则（来源、ID、时间、文件分类与重名处理）"
```

---

### Task 3: 合成 v0 目录夹具 + 只读扫描

**Files:**
- Create: `makerhub/tests/migration/v0_fixture.py`
- Create: `makerhub/tests/migration/conftest.py`（本任务只放 `v0_tree`、`library_root` fixture）
- Create: `makerhub/migration/scan.py`
- Test: `makerhub/tests/migration/test_scan.py`

**Interfaces:**
- Consumes: Task 2 全部函数；`LibraryPaths`。
- Produces:
```python
@dataclass(frozen=True)
class ScannedFile: src_rel: str; dst_rel: str; size: int; cls: FileClass   # src 相对旧根，dst 相对新根
@dataclass
class ScannedModel:
    v0_rel_dir: str; source: V0Source | None; source_model_id: str | None
    target_rel_dir: str | None; meta: dict | None; meta_mtime: float
    files: list[ScannedFile]; missing: list[str]     # meta 引用但磁盘不存在的 v0 相对路径（相对模型目录）
    ignored: list[str]; error_code: str | None; error_detail: str | None
    duplicate_of: str | None = None                  # 胜出者的 v0_rel_dir
    @property
    def source_key(self) -> str: ...                 # model_source_key(v0_rel_dir)
    @property
    def bytes_total(self) -> int: ...
ResidualReason = Literal["inbox", "no_meta", "symlink", "duplicate", "skipped_by_user",
                         "failed", "new_since_migration", "changed_since_migration"]
@dataclass(frozen=True)
class ResidualEntry: path: str; reason: ResidualReason; size: int
@dataclass
class ScanResult: models: list[ScannedModel]; residual: list[ResidualEntry]; total_bytes: int
    def by_key(self) -> dict[str, ScannedModel]: ...
def scan_legacy_root(root: Path, *, library_paths: LibraryPaths, inbox_rel: str = "local") -> ScanResult: ...
def scan_model_dir(root: Path, v0_rel_dir: str, *, library_paths: LibraryPaths) -> ScannedModel: ...
# 测试夹具
@dataclass
class V0Fixture: root: Path; file_bytes: dict[str, bytes]   # src_rel -> 内容
def build_v0_tree(root: Path) -> V0Fixture: ...
```

`build_v0_tree` 生成（内容用确定性字节，如 `b"benchy" * 1000`）：

| 目录 / 文件 | 用途 |
|---|---|
| `MW_101_Benchy/meta.json`（`source:"mw_cn"`、`id:101`、`url:https://makerworld.com.cn/zh/models/101`、`title:"Benchy"`、`images:{cover:"cover.jpg",design:["design_1.jpg"]}`、`instances:[{id:9001,title:"0.2mm",fileName:"小船 0.2mm.3mf",publishTime:"2025-05-01T10:00:00+08:00"}]`、`attachments:[{localName:"manual.pdf",name:"说明书"}]`、`comments:` 2 条、`collectDate:1700000000`）+ `images/cover.jpg`、`images/design_1.jpg`、`instances/小船 0.2mm.3mf`、`attachments/manual.pdf`、`index.html`、`images/.cover.jpg.tmp-0f3c9a2e` | 正常 CN 模型、中文空格文件名、忽略 html/临时文件 |
| `MW_202_Vase/meta.json`（`source:"mw_global"`、`id:202`）+ `file/vase.stl`、`images/a:b.png`、`images/a_b.png` | Global、`file/` 子目录、清洗后重名 |
| `MW_303_Broken/meta.json` 内容 `{not json`，另有 `images/x.jpg` | 损坏 meta |
| `MW_404_Missing/meta.json`（`instances:[{fileName:"missing.3mf"}]`、`images:{cover:"cover.jpg"}`）+ `images/cover.jpg` | 缺文件 |
| `MW_505_Old/`、`MW_505_New/`（均 `source:"mw_cn"`、`id:505`；`os.utime` 使 New 的 `meta.json` 更新） | 同站同 ID 重复 |
| `LOCAL_齿轮/meta.json`（`source:"local"`、`title:"齿轮"`、`instances:[{id:"local-default",fileName:"gear.3mf"}]`）+ `instances/gear.3mf`、`images/preview.png` | 本地模型 |
| `MW_606_Link/meta.json`（`source:"mw_cn"`、`id:606`）+ `images/ok.jpg` + `images/evil.jpg` → 符号链接指向 `root.parent / "outside.txt"` | 符号链接 |
| `local/upload_batch/pending.stl` | inbox 残留 |
| `random.txt`（根下） | 无 meta 残留 |

- [ ] **Step 1: 写夹具与失败测试** `makerhub/tests/migration/test_scan.py`

```python
from makerhub.library.storage import LibraryPaths
from makerhub.migration.scan import scan_legacy_root

def _scan(v0_tree, library_root):
    return scan_legacy_root(v0_tree.root, library_paths=LibraryPaths(library_root))

def test_model_dirs_discovered(v0_tree, library_root):
    keys = set(_scan(v0_tree, library_root).by_key())
    assert keys == {f"model:{d}" for d in ["MW_101_Benchy", "MW_202_Vase", "MW_303_Broken", "MW_404_Missing",
                                            "MW_505_Old", "MW_505_New", "LOCAL_齿轮", "MW_606_Link"]}

def test_benchy_files_mapped(v0_tree, library_root):
    m = _scan(v0_tree, library_root).by_key()["model:MW_101_Benchy"]
    assert (m.source, m.source_model_id, m.target_rel_dir) == ("cn", "101", "makerworld/cn/101")
    assert {f.dst_rel for f in m.files} == {"makerworld/cn/101/images/cover.jpg", "makerworld/cn/101/images/design_1.jpg",
        "makerworld/cn/101/files/小船 0.2mm.3mf", "makerworld/cn/101/attachments/manual.pdf"}
    assert sorted(m.ignored) == sorted(["index.html", "images/.cover.jpg.tmp-0f3c9a2e"])
    assert m.bytes_total == sum(len(v0_tree.file_bytes[f.src_rel]) for f in m.files)

def test_collision_and_global(v0_tree, library_root):
    m = _scan(v0_tree, library_root).by_key()["model:MW_202_Vase"]
    dsts = [f.dst_rel for f in m.files]
    assert m.target_rel_dir == "makerworld/global/202" and len(set(dsts)) == len(dsts) == 3

def test_broken_meta_marked(v0_tree, library_root):
    m = _scan(v0_tree, library_root).by_key()["model:MW_303_Broken"]
    assert m.error_code == "meta_invalid" and m.meta is None

def test_missing_files_listed(v0_tree, library_root):
    m = _scan(v0_tree, library_root).by_key()["model:MW_404_Missing"]
    assert m.missing == ["instances/missing.3mf"] and m.error_code is None

def test_duplicates_newest_wins(v0_tree, library_root):
    r = _scan(v0_tree, library_root).by_key()
    assert r["model:MW_505_New"].duplicate_of is None
    assert r["model:MW_505_Old"].duplicate_of == "MW_505_New"

def test_symlink_not_followed(v0_tree, library_root):
    r = _scan(v0_tree, library_root)
    m = r.by_key()["model:MW_606_Link"]
    assert all("evil" not in f.src_rel for f in m.files)
    assert any(e.path == "MW_606_Link/images/evil.jpg" and e.reason == "symlink" for e in r.residual)

def test_residuals(v0_tree, library_root):
    reasons = {(e.path, e.reason) for e in _scan(v0_tree, library_root).residual}
    assert ("local/upload_batch", "inbox") in reasons and ("random.txt", "no_meta") in reasons

def test_scan_is_read_only(v0_tree, library_root, legacy_snapshot):
    before = legacy_snapshot(v0_tree.root)
    _scan(v0_tree, library_root)
    assert legacy_snapshot(v0_tree.root) == before and not any(library_root.rglob("*"))
```

`conftest.py` 本任务新增 fixture：`v0_tree(tmp_path) -> V0Fixture`（`build_v0_tree(tmp_path / "v0data")`）、`library_root(tmp_path) -> Path`（`tmp_path / "library"`，不预先创建）、`legacy_snapshot` → 返回函数 `(root) -> dict[str, tuple[int, int, str]]`（相对路径 → `(size, mtime_ns, sha256)`，`os.walk(followlinks=False)`，符号链接记 `readlink` 文本）。

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_scan.py -q`
Expected: FAIL（`makerhub.migration.scan` 不存在）

- [ ] **Step 3: 实现 `scan_legacy_root` / `scan_model_dir`**

- `os.walk(root, followlinks=False)` 自顶向下；`inbox_rel` 子树整体不进入模型发现，其一级子项各记一条 `inbox` 残留（size 为子树总字节）。
- 目录含 `meta.json` 即模型目录，`dirnames.clear()` 不再向下找嵌套模型，其整棵子树归属该模型。
- 根下不属于任何模型目录的文件/目录（子树内无 `meta.json`）记 `no_meta`；文件符号链接与目录符号链接一律记 `symlink`，不读取目标。
- `meta.json` 解析失败或不是 dict → `error_code="meta_invalid"`，`error_detail` 为异常类型名，`files` 仍按目录内容列出（供报告与 cleanup 判定），但 runner 不会复制它。
- `missing`：只检查 `meta.instances[].fileName`（在 `instances/` 或 `file/` 下找）、`meta.attachments[].localName`（`attachments/`）、`meta.images.cover/design/summary`（`images/`）；不存在者按 `instances/<name>` 等 v0 相对形式列出并排序。
- 重复：按 `(source, source_model_id)` 分组（仅 MW），`meta_mtime` 最大者胜，平局取 `v0_rel_dir` 字典序最小；其余设 `duplicate_of`。
- `total_bytes` 只累计非重复、无 error 模型的 `bytes_total`。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_scan.py -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/migration/scan.py makerhub/tests/migration/v0_fixture.py makerhub/tests/migration/conftest.py makerhub/tests/migration/test_scan.py
git commit -m "feat: v0 归档目录只读扫描与合成测试夹具"
```

---

### Task 4: 旧库只读读取 + v0 运行检测

**Files:**
- Create: `makerhub/migration/legacy_db.py`
- Create: `makerhub/tests/migration/v0_db.py`（`V0_DDL`：从 `app/core/database.py` 复制 `makerhub_json_state`、`makerhub_logs` 建表语句，从 `archive_model_index.py` 复制 `archive_model_index` 建表语句（可去掉索引）；`seed_default_state(url) -> dict` 写入下表种子并返回明文值供断言）
- Modify: `makerhub/tests/migration/conftest.py`（新增 `legacy_db_url` fixture）
- Test: `makerhub/tests/migration/test_legacy_db.py`

**Interfaces:**
- Consumes: `get_engine()`（接口 A，用其 URL 在同一 pgserver 实例上 `CREATE DATABASE`）。
- Produces:
```python
MIGRATE_APP_NAME = "makerhub-migrate"
@dataclass
class LegacyState:
    app_config: dict; model_flags: dict[str, list[str]]; shares: list[dict]
    subscriptions_state: list[dict]; index_count: int
def open_legacy_engine(url: str) -> Engine: ...
def load_legacy_state(engine: Engine) -> LegacyState: ...
@dataclass
class V0Activity: running: bool; reasons: list[str]
def detect_v0_activity(engine: Engine, *, now: float | None = None, heartbeat_max_age_s: int = 120) -> V0Activity: ...
def legacy_database_name(url: str) -> str: ...
```

种子（`seed_default_state`）：`app_config` = `user{username:"admin",display_name:"站长",password_hash:<v0 格式 pbkdf2 of "secret">,theme_preference:"dark"}`、`api_tokens`（`tok-a` 有效 `permissions:["archive_write","models_read"]`；`tok-b` `revoked_at` 非空）、`mobile_import{enabled:true,token_prefix:"mhm_ab",token_hash:sha256("mobile-secret")}`、`cookies`（cn：`cookie:"secret-cookie-cn"`、`username:"u_cn"`；global：`cookie:"secret-cookie-gl"`）、`proxy{enabled:true,http_proxy:"http://10.0.0.2:7890",https_proxy:""}`、`subscriptions`（`author_upload` 与 `collection_models` 各一）、`subscription_settings`、`sharing{public_base_url:"https://nas.example.com",...}`、`notifications`、`three_mf_limits{cn_daily_limit:80,global_daily_limit:60}`、`remote_refresh{enabled:true,cron:"0 3 * * *"}`；`model_flags` = `{favorites:["MW_101_Benchy"],printed:["LOCAL_齿轮"],deleted:["MW_202_Vase"]}`；`model_shares.items` = 一条有效（`files` 指向 `MW_101_Benchy` 的 `instances/小船 0.2mm.3mf` 与 `images/cover.jpg`，`expires_at` 为当前 +7 天）、一条已过期；`worker_heartbeat.updated_at_epoch` = 当前 − 3600；`archive_model_index` 插 7 行；`makerhub_logs` 插 1 行。

- [ ] **Step 1: 写失败测试** `makerhub/tests/migration/test_legacy_db.py`

```python
import time
import pytest
import sqlalchemy as sa
from makerhub.migration.legacy_db import (detect_v0_activity, legacy_database_name,
    load_legacy_state, open_legacy_engine)

def test_load_state(legacy_db_url):
    st = load_legacy_state(open_legacy_engine(legacy_db_url))
    assert st.app_config["user"]["username"] == "admin"
    assert st.model_flags["favorites"] == ["MW_101_Benchy"]
    assert len(st.shares) == 2 and st.index_count == 7

def test_missing_keys_default_empty(empty_legacy_db_url):
    st = load_legacy_state(open_legacy_engine(empty_legacy_db_url))
    assert st.app_config == {} and st.model_flags == {} and st.shares == [] and st.index_count == 0

def test_engine_is_read_only(legacy_db_url):
    eng = open_legacy_engine(legacy_db_url)
    with pytest.raises(sa.exc.DBAPIError, match="read-only"):
        with eng.begin() as c:
            c.execute(sa.text("DELETE FROM makerhub_logs"))

def test_idle_v0_not_running(legacy_db_url):
    assert detect_v0_activity(open_legacy_engine(legacy_db_url)).running is False

def test_foreign_connection_means_running(legacy_db_url):
    other = sa.create_engine(legacy_db_url, connect_args={"application_name": "makerhub-app"})
    with other.connect():
        act = detect_v0_activity(open_legacy_engine(legacy_db_url))
    assert act.running and any("makerhub-app" in r for r in act.reasons)

def test_fresh_heartbeat_means_running(legacy_db_url, set_heartbeat):
    set_heartbeat(time.time() - 10)
    act = detect_v0_activity(open_legacy_engine(legacy_db_url))
    assert act.running and "worker_heartbeat" in act.reasons[0]

def test_database_name():
    assert legacy_database_name("postgresql://u:p@h:5432/makerhub") == "makerhub"
```

`conftest.py` 新增：`legacy_db_url`（建库 `v0_<uuid hex[:8]>` → 执行 `V0_DDL` → `seed_default_state` → yield URL → 结束时 `pg_terminate_backend` 该库连接并 `DROP DATABASE IF EXISTS`）、`empty_legacy_db_url`（只建表不播种）、`legacy_seed`（返回 `seed_default_state` 的明文字典）、`set_heartbeat`（返回函数，用可写引擎更新 `worker_heartbeat`）。种子与改心跳用普通（可写）引擎，被测代码只用 `open_legacy_engine`。

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_legacy_db.py -q`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现 `makerhub/migration/legacy_db.py`**

- `open_legacy_engine`：`connect_args={"options": "-c default_transaction_read_only=on", "application_name": MIGRATE_APP_NAME}`，`pool_pre_ping=True`。
- `load_legacy_state`：一次查询 `SELECT key, value FROM makerhub_json_state WHERE key = ANY(:keys)`；`model_shares` 取 `value["items"]`，`subscriptions_state` 取 `value["items"]`；类型不对时回落为空；`archive_model_index` 不存在（`to_regclass` 为 NULL）→ `index_count=0`。
- `detect_v0_activity`：①`SELECT pid, application_name, client_addr FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid() AND coalesce(application_name,'') <> :me`，有行 → 原因 `db_connections: <n> (<去重 application_name 列表>)`；② `worker_heartbeat.updated_at_epoch` 距 `now` ≤ `heartbeat_max_age_s` → 原因 `worker_heartbeat: <秒数>s ago`。任一成立 `running=True`。
- `legacy_database_name`：`sqlalchemy.engine.make_url(url).database`。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_legacy_db.py -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/migration/legacy_db.py makerhub/tests/migration/v0_db.py makerhub/tests/migration/conftest.py makerhub/tests/migration/test_legacy_db.py
git commit -m "feat: 旧库只读读取与 v0 运行检测"
```

---

### Task 5: 预检（路径、空间、v0 运行）与临时文件清理

**Files:**
- Create: `makerhub/migration/preflight.py`
- Test: `makerhub/tests/migration/test_preflight.py`

**Interfaces:**
- Consumes: `MakerHubError`（接口 A）；Task 4 `detect_v0_activity`、`V0Activity`。
- Produces:
```python
SPACE_MARGIN = 0.10
TEMP_FILE_RE = re.compile(r"^\..+\.tmp-[0-9a-fA-F-]{8,}$")
class PreflightRefused(MakerHubError):
    code = "migration_preflight_refused"    # detail: {"reason": str, ...}
@dataclass
class SpaceEstimate: source_bytes: int; required_bytes: int; available_bytes: int; ok: bool
@dataclass
class PreflightResult: activity: V0Activity; space: SpaceEstimate; swept: list[str]
def estimate_space(pending_bytes: int, library_root: Path) -> SpaceEstimate: ...
def check_paths(legacy_root: Path, library_root: Path) -> None: ...
def sweep_temp_files(library_root: Path) -> list[str]: ...
def run_preflight(*, legacy_root: Path, library_root: Path, legacy_engine: Engine,
                  pending_bytes: int, enforce: bool) -> PreflightResult: ...
```

reason 取值固定：`legacy_root_missing`、`library_inside_legacy`、`legacy_inside_library`、`library_not_writable`、`v0_running`（detail 带 `reasons`）、`insufficient_space`（detail 带三个字节数）。`enforce=False`（dry-run）时只做 `check_paths` 中的 `legacy_root_missing` 与嵌套检查，其余只记录不抛出，也不创建目录、不清理临时文件。

- [ ] **Step 1: 写失败测试** `makerhub/tests/migration/test_preflight.py`

```python
import math, shutil
from collections import namedtuple
import pytest
from makerhub.migration.preflight import (PreflightRefused, check_paths, estimate_space,
    run_preflight, sweep_temp_files)

GiB, TiB = 1 << 30, 1 << 40
Usage = namedtuple("Usage", "total used free")

def test_spec_numbers_fit(monkeypatch, tmp_path):
    monkeypatch.setattr(shutil, "disk_usage", lambda p: Usage(0, 0, int(1.5 * TiB)))
    est = estimate_space(777 * GiB, tmp_path / "makerhub-v1")
    assert est.required_bytes == math.ceil(777 * GiB * 1.10) and est.ok

def test_insufficient_space(monkeypatch, tmp_path):
    monkeypatch.setattr(shutil, "disk_usage", lambda p: Usage(0, 0, 800 * GiB))
    assert estimate_space(777 * GiB, tmp_path).ok is False

def test_nested_roots_refused(tmp_path):
    (tmp_path / "data").mkdir()
    with pytest.raises(PreflightRefused) as e:
        check_paths(tmp_path / "data", tmp_path / "data" / "library")
    assert e.value.detail["reason"] == "library_inside_legacy"
    with pytest.raises(PreflightRefused) as e:
        check_paths(tmp_path / "data", tmp_path)
    assert e.value.detail["reason"] == "legacy_inside_library"

def test_missing_legacy_root(tmp_path):
    with pytest.raises(PreflightRefused) as e:
        check_paths(tmp_path / "nope", tmp_path / "lib")
    assert e.value.detail["reason"] == "legacy_root_missing"

def test_sweep_temp_files_only_in_model_trees(tmp_path):
    t = tmp_path / "makerworld/cn/1/files/.a.3mf.tmp-0f3c9a2e7b"; t.parent.mkdir(parents=True); t.write_bytes(b"x")
    keep = tmp_path / "makerworld/cn/1/files/a.3mf"; keep.write_bytes(b"y")
    inbox = tmp_path / "inbox/.b.tmp-0f3c9a2e7b"; inbox.parent.mkdir(); inbox.write_bytes(b"z")
    assert sweep_temp_files(tmp_path) == ["makerworld/cn/1/files/.a.3mf.tmp-0f3c9a2e7b"]
    assert keep.exists() and inbox.exists() and not t.exists()

def test_running_v0_refused_only_when_enforced(monkeypatch, tmp_path, v0_tree, legacy_db_url):
    from makerhub.migration import preflight
    from makerhub.migration.legacy_db import V0Activity, open_legacy_engine
    monkeypatch.setattr(preflight, "detect_v0_activity", lambda e, **k: V0Activity(True, ["worker_heartbeat: 5s ago"]))
    eng = open_legacy_engine(legacy_db_url)
    res = run_preflight(legacy_root=v0_tree.root, library_root=tmp_path / "lib", legacy_engine=eng, pending_bytes=10, enforce=False)
    assert res.activity.running and not (tmp_path / "lib").exists()
    with pytest.raises(PreflightRefused) as e:
        run_preflight(legacy_root=v0_tree.root, library_root=tmp_path / "lib", legacy_engine=eng, pending_bytes=10, enforce=True)
    assert e.value.detail["reason"] == "v0_running"
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_preflight.py -q`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现 `makerhub/migration/preflight.py`**

- `estimate_space`：`required = math.ceil(pending_bytes * (1 + SPACE_MARGIN))`；`available` 取 `library_root` 最近的已存在祖先目录的 `shutil.disk_usage(...).free`。
- `check_paths`：两者 `resolve()` 后用 `Path.is_relative_to` 双向判定嵌套；可写性检查（`enforce` 时）：`mkdir(parents=True, exist_ok=True)` 后写入并删除 `.write-probe.tmp-<uuid4 hex>`，失败 → `library_not_writable`。
- `sweep_temp_files`：只遍历 `library_root/makerworld` 与 `library_root/local`，删除文件名匹配 `TEMP_FILE_RE` 的文件，返回排序后的相对路径。
- `run_preflight` 顺序：路径 → v0 运行 → 空间 → （enforce 时）清理临时文件。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_preflight.py -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/migration/preflight.py makerhub/tests/migration/test_preflight.py
git commit -m "feat: 迁移预检（空间源加 10%、v0 运行检测、路径嵌套、临时文件清理）"
```

---

### Task 6: 流式复制与逐文件校验

**Files:**
- Create: `makerhub/migration/copy.py`
- Test: `makerhub/tests/migration/test_copy.py`

**Interfaces:**
- Consumes: `atomic_write_stream(dest, chunks) -> (size, sha256)`（接口 F）；Task 1 `MigrationFile`、`FileState`；Task 3 `ScannedModel`、`ScannedFile`；`session_scope`。
- Produces:
```python
class CopyError(MakerHubError):
    code = "migration_copy_failed"   # 实例的 code 覆盖为下列之一
COPY_ERROR_CODES = ("source_changed", "verify_mismatch", "disk_full", "source_unreadable")
def file_sha256(path: Path, chunk_size: int = 1 << 20) -> str: ...
def copy_verified(src: Path, dest: Path, *, expected_size: int) -> tuple[int, str]: ...
def copy_model_files(session_factory: Callable[[], ContextManager[Session]], item_id: int,
                     model: ScannedModel, legacy_root: Path, library_root: Path,
                     *, on_file: Callable[[ScannedFile], None] | None = None) -> list[MigrationFile]: ...
```

`copy_verified` 语义：以 1 MiB 块读 `src` 交给 `atomic_write_stream`（得到写入字节数与源流 sha256）；写入字节数 ≠ `expected_size` → 删除 `dest`，`CopyError(code="source_changed")`；随后重新读 `dest` 计算 `file_sha256`，与流 sha 或大小不一致 → 删除 `dest`，`verify_mismatch`；`OSError.errno == ENOSPC` → `disk_full`；读源 `OSError` → `source_unreadable`。用 `os.open` 读取源，绝不调用 `os.link` / `shutil.move` / `os.rename` 作用于源。

`copy_model_files` 语义：对 `model.files` 逐个：若已存在 `MigrationFile(item_id, src_rel)` 且 `state=verified`、目标存在且 `st_size == record.size` → 跳过；否则 `copy_verified` 后在**独立事务**里 upsert 该记录（`state=verified`、`verified_at=now`）。失败时把记录写成 `state=failed` 后重新抛出 `CopyError`。

- [ ] **Step 1: 写失败测试** `makerhub/tests/migration/test_copy.py`

```python
import errno, hashlib, os
import pytest
from makerhub.migration import copy as mcopy
from makerhub.migration.copy import CopyError, copy_model_files, copy_verified

def _src(tmp_path, data=b"abc" * 100000):
    p = tmp_path / "src.bin"; p.write_bytes(data); return p, data

def test_copy_verified_returns_size_and_sha(tmp_path):
    src, data = _src(tmp_path)
    size, sha = copy_verified(src, tmp_path / "out/dest.bin", expected_size=len(data))
    assert size == len(data) and sha == hashlib.sha256(data).hexdigest()
    assert (tmp_path / "out/dest.bin").read_bytes() == data
    assert os.stat(src).st_nlink == 1 and os.stat(src).st_ino != os.stat(tmp_path / "out/dest.bin").st_ino

def test_source_changed_is_detected(tmp_path):
    src, data = _src(tmp_path)
    with pytest.raises(CopyError) as e:
        copy_verified(src, tmp_path / "d.bin", expected_size=len(data) - 1)
    assert e.value.code == "source_changed" and not (tmp_path / "d.bin").exists()

def test_verify_mismatch_removes_dest(tmp_path, monkeypatch):
    src, data = _src(tmp_path)
    monkeypatch.setattr(mcopy, "file_sha256", lambda p, chunk_size=0: "0" * 64)
    with pytest.raises(CopyError) as e:
        copy_verified(src, tmp_path / "d.bin", expected_size=len(data))
    assert e.value.code == "verify_mismatch" and not (tmp_path / "d.bin").exists()

def test_disk_full_leaves_no_temp(tmp_path, monkeypatch):
    src, data = _src(tmp_path)
    real_write = os.write
    def boom(fd, b):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(os, "write", boom)
    with pytest.raises(CopyError) as e:
        copy_verified(src, tmp_path / "o/d.bin", expected_size=len(data))
    monkeypatch.setattr(os, "write", real_write)
    assert e.value.code == "disk_full"
    assert not [p for p in (tmp_path / "o").rglob("*") if p.is_file()]

def test_copy_model_files_resumes(tmp_path, v0_tree, library_root, scanned_benchy, migration_item_id, monkeypatch):
    from makerhub.core.db import session_scope
    first = copy_model_files(session_scope, migration_item_id, scanned_benchy, v0_tree.root, library_root)
    assert len(first) == 4 and all(r.state == "verified" for r in first)
    calls = []
    monkeypatch.setattr(mcopy, "copy_verified", lambda *a, **k: calls.append(a) or (0, ""))
    copy_model_files(session_scope, migration_item_id, scanned_benchy, v0_tree.root, library_root)
    assert calls == []
    (library_root / first[0].dst_rel).unlink()
    copy_model_files(session_scope, migration_item_id, scanned_benchy, v0_tree.root, library_root)
    assert len(calls) == 1
```

`disk_full` 测试按 `atomic_write_stream` 的实际写入方式打桩（若它用 `file.write` 而非 `os.write`，改桩该调用；断言不变）。conftest 新增 `scanned_benchy`（`scan_model_dir(v0_tree.root, "MW_101_Benchy", ...)`）与 `migration_item_id`（为其建 `MigrationItem` 并返回 id）。若 `atomic_write_stream` 异常时残留临时文件导致 `test_disk_full_leaves_no_temp` 失败，修复点在 `makerhub/library/storage.py`（补一个对应单测），不得在本模块绕过。

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_copy.py -q`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现 `makerhub/migration/copy.py`**（按上面语义）

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_copy.py -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/migration/copy.py makerhub/tests/migration/test_copy.py makerhub/tests/migration/conftest.py
git commit -m "feat: 迁移文件流式复制与 size/sha256 校验、断点跳过"
```

---

### Task 7: 模型写入新库（targets）

**Files:**
- Create: `makerhub/migration/targets.py`
- Test: `makerhub/tests/migration/test_targets.py`

**Interfaces:**
- Consumes: `SourceModel`、`upsert_source_model(session, src) -> Model`、`add_file(session, model, *, kind, rel_path, size, sha256, instance_id=None, state="present") -> ModelFile`（接口 F）；`makerhub.library.models` 中的 `Model`、`ModelSource`、`ModelImage`、`ModelAttachment`（阶段 04/06 定义的 ORM）；Task 1–3、6 的类型。
- Produces:
```python
@dataclass(frozen=True)
class ModelFlags: favorite: bool; printed: bool; deleted: bool; source_deleted: bool
def flags_for(v0_rel_dir: str, model_flags: dict[str, list[str]], meta: dict) -> ModelFlags: ...
def build_source_model(scanned: ScannedModel, files: list[MigrationFile]) -> SourceModel: ...
def import_model(session: Session, scanned: ScannedModel, files: list[MigrationFile], flags: ModelFlags) -> int: ...  # 返回 models.id
def lookup_migrated_path(session: Session, v0_rel_dir: str, v0_rel_in_model: str) -> tuple[int, str] | None: ...
# 返回 (models.id, 相对模型目录的新路径，如 "files/小船 0.2mm.3mf")；未迁移返回 None
```

字段映射（`build_source_model`，MW 模型）：

| SourceModel 字段 | 取值 |
|---|---|
| `site` / `source_model_id` | `scanned.source` / `scanned.source_model_id` |
| `url` / `title` | `meta.url` / `meta.title` 或 `meta.titleTranslated` 或目录名去 `MW_<id>_` 前缀 |
| `author` | `{"name": author.name, "url": author.url, "avatar_url": author.avatarUrl, "avatar_rel_path": <images/author_avatar.* 迁移后的相对模型目录路径或 None>}` |
| `description_html` / `tags` / `stats` | `meta.summary.html` / `meta.tags` / `meta.stats` |
| `published_at` | `instances[].publishTime` 中最早一个经 `parse_v0_time`；无则 `None` |
| `images` | 每个已迁移图片文件一项：`{"rel_path": <相对模型目录>, "kind": "cover"|"design"|"summary"|"avatar"|"other", "url": <meta 中对应 originalUrl/url 或 "">}`；kind 按 `meta.images.cover/design/summary` 与 `author_avatar.*` 文件名判定 |
| `instances` | `meta.instances` 原样，每项追加 `"file_rel_path"`（匹配到的已迁移文件相对路径，无则 `None`） |
| `attachments` | `meta.attachments` 原样，每项追加 `"rel_path"` |
| `comments` | `meta.comments` 原样 |
| `raw` | 整个 `meta`（即 `model_sources.raw_source_payload`） |

`import_model`：MW → `upsert_source_model`；本地 → 直接建 `Model`（目录 `local/<local_model_uuid>`、标题 `meta.title`、描述 `meta.summary.html`、标签 `meta.tags`、作者名 `meta.author.name`、图片行）。之后对每个 `cls == "model_file"` 的 `MigrationFile` 调 `add_file(kind=<小写后缀，如 "3mf">, rel_path=<相对模型目录>, size, sha256, instance_id=<instances[].fileName 匹配到的 id 转 str>)`；对 `scanned.missing` 中以 `instances/` 或 `file/` 开头的项调 `add_file(state="missing", size=0, sha256="", rel_path="files/<name>")`。附件行写 `ModelAttachment`。最后写 flags 与 `models.created_at = parse_v0_time(meta.collectDate)`（非空时）。函数**不** commit（由 runner 的事务控制）。

> 实现前先打开 `makerhub/library/models.py` 核对：flags 列（期望 `favorite`、`printed`、`deleted_at`）、`model_sources.source_deleted`、图片/附件表列名、`model_files.rel_path` 是否相对模型目录。本表规定**写什么**；列名以阶段 04/06 实际为准。若缺少所需列，停止并报告，不在本阶段给其他模块加列。

- [ ] **Step 1: 写失败测试** `makerhub/tests/migration/test_targets.py`

```python
from makerhub.core.db import session_scope
from makerhub.library.models import Model, ModelFile
from makerhub.migration.targets import flags_for, import_model, lookup_migrated_path

FLAGS = {"favorites": ["MW_101_Benchy"], "printed": ["LOCAL_齿轮"], "deleted": ["MW_202_Vase"]}

def test_flags_for():
    f = flags_for("MW_101_Benchy", FLAGS, {"remote_sync": {"source_deleted": "true"}})
    assert (f.favorite, f.printed, f.deleted, f.source_deleted) == (True, False, False, True)
    assert flags_for("LOCAL_齿轮", FLAGS, {}).printed is True

def test_import_mw_model(copied):          # copied(rel_dir) -> (scanned, files)，已执行 Task 6 复制
    scanned, files = copied("MW_101_Benchy")
    with session_scope() as s:
        mid = import_model(s, scanned, files, flags_for("MW_101_Benchy", FLAGS, scanned.meta))
    with session_scope() as s:
        m = s.get(Model, mid)
        assert m.title == "Benchy" and m.favorite is True
        mf = s.query(ModelFile).filter_by(model_id=mid).one()
        rec = next(f for f in files if f.dst_rel.endswith(".3mf"))
        assert (mf.rel_path, mf.size, mf.sha256, mf.state, mf.instance_id) == \
               ("files/小船 0.2mm.3mf", rec.size, rec.sha256, "present", "9001")

def test_missing_3mf_becomes_missing_file(copied):
    scanned, files = copied("MW_404_Missing")
    with session_scope() as s:
        mid = import_model(s, scanned, files, flags_for("MW_404_Missing", FLAGS, scanned.meta))
    with session_scope() as s:
        mf = s.query(ModelFile).filter_by(model_id=mid).one()
        assert (mf.state, mf.rel_path, mf.size) == ("missing", "files/missing.3mf", 0)

def test_local_model_and_lookup(copied):
    scanned, files = copied("LOCAL_齿轮")
    with session_scope() as s:
        mid = import_model(s, scanned, files, flags_for("LOCAL_齿轮", FLAGS, scanned.meta))
    with session_scope() as s:
        m = s.get(Model, mid)
        assert m.printed is True and m.dir_path == scanned.target_rel_dir   # 目录列名按阶段 04 实际
        assert lookup_migrated_path(s, "LOCAL_齿轮", "instances/gear.3mf") == (mid, "files/gear.3mf")
        assert lookup_migrated_path(s, "LOCAL_齿轮", "instances/none.3mf") is None

def test_deleted_flag(copied):
    scanned, files = copied("MW_202_Vase")
    with session_scope() as s:
        mid = import_model(s, scanned, files, flags_for("MW_202_Vase", FLAGS, scanned.meta))
    with session_scope() as s:
        assert s.get(Model, mid).deleted_at is not None
```

conftest 新增 `copied` fixture：扫描 `v0_tree`、为该模型建 `MigrationItem`、调用 `copy_model_files`，返回 `(scanned, records)`。`lookup_migrated_path` 通过 `migration_items`（`source_key == model_source_key(v0_rel_dir)`、`state=succeeded` 或本测试中的当前事务）+ `migration_files.src_rel` 查询；测试里 `import_model` 后由 fixture 把 item 置为 `succeeded` 并写 `target_model_id`（与 runner 行为一致）。

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_targets.py -q`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现 `makerhub/migration/targets.py`**（按映射表）

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_targets.py -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/migration/targets.py makerhub/tests/migration/test_targets.py makerhub/tests/migration/conftest.py
git commit -m "feat: 迁移模型元数据、文件、图片、附件、评论与 flags 写入新库"
```

---

### Task 8: 配置类数据写入新库（config_import）

**Files:**
- Create: `makerhub/migration/config_import.py`
- Test: `makerhub/tests/migration/test_config_import.py`

**Interfaces:**
- Consumes: `set_setting(session, key, value)`（接口 A）；`all_sites()`（接口 B）；`makerhub.core.users` 的用户 ORM、`makerhub.core.auth` 的 API Token ORM（阶段 01）；`makerhub.accounts.models` 的账号 ORM（阶段 02）；`makerhub.subscriptions.models.Subscription`（阶段 07）；`makerhub.sharing.models.Share`（阶段 08）；Task 2 `V0_PROXY_BYPASS_SITES`、`parse_v0_time`；Task 7 `lookup_migrated_path`。
- Produces:
```python
CONFIG_DOMAINS: tuple[str, ...] = ("user", "api_tokens", "accounts", "proxy", "settings", "subscriptions")
# "shares" 不在其中：依赖模型迁移完成，由 runner 最后单独调用
def import_user(session, app_config: dict) -> dict: ...
def import_api_tokens(session, app_config: dict) -> dict: ...
def import_accounts(session, app_config: dict) -> dict: ...
def import_proxy(session, app_config: dict) -> dict: ...
def import_settings(session, app_config: dict) -> dict: ...
def import_subscriptions(session, app_config: dict, subscriptions_state: list[dict]) -> dict: ...
def import_shares(session, shares: list[dict], *, now: datetime) -> dict: ...
IMPORTERS: dict[str, Callable[[Session, LegacyState], dict]]   # domain -> 适配函数
```
每个函数返回**已脱敏**摘要（只含计数与非敏感 id/名称，如 `{"imported": 2, "skipped": 0}`），写入报告 `config` 段。

映射（与其他阶段的约定，列名以对应模块实际 ORM 为准，缺列则停止并报告）：

| domain | v0 → v1 |
|---|---|
| user | `user.username/display_name/password_hash`（原样保存 `pbkdf2_sha256$...`，阶段 01 校验密码需兼容此格式）`/theme_preference`；同时 `set_setting("ui.theme", theme_preference)`；不迁 `password_hint`、session |
| api_tokens | 每条 `ApiTokenRecord` → API Token 行：保留 `id name token_prefix token_hash permissions expires_at last_used_at disabled revoked_at created_at`（时间经 `parse_v0_time`）；未知权限名丢弃；`mobile_import.enabled && token_hash` → 额外一行 `name="iOS 快捷指令（v0 迁移）"`、`token_prefix=mobile_import.token_prefix`、`token_hash` 原样、`permissions=["mobile_import"]`（保证旧快捷指令无需重装） |
| accounts | `cookies[]` 每项按 `platform` → 账号行：`site`、`cookie`（敏感，原样存，摘要中不出现）、`username display_name account_id handle avatar_url browser_profile_id`；cookie 为空的项跳过；门禁不迁（新库从 `unknown` 开始） |
| proxy | `proxy.enabled` 时 `url = https_proxy or http_proxy`，否则 `""`；对 `all_sites()` 每个 `site.key`：在 `V0_PROXY_BYPASS_SITES` 中写 `""`，否则写 `url`；键 `proxy.<key>` |
| settings | `set_setting("sharing", sharing)`、`("subscriptions.defaults", subscription_settings)`、`("three_mf.daily_limit.cn", cn_daily_limit)`、`("three_mf.daily_limit.global", global_daily_limit)`、`("refresh.schedule", {"enabled","cron"})`、`("notifications", notifications)`；不迁 `advanced runtime paths organizer` |
| subscriptions | `subscriptions[]` → 订阅行：`id(作为 legacy_id 或主键) name url mode cron enabled created_at`；`subscriptions_state` 同 id 的 `last_run_at last_success_at` 写入对应列（若有）；`current_items/tracked_items` 不迁 |
| shares | 跳过 `expires_at < now`（计 `expired`）；其余对每个 `files[]` 用 `lookup_migrated_path(source_model_dir, rel_path)` 映射为 `(model_id, 新 rel_path)`，任何一个文件映射失败 → 整条跳过（计 `model_not_migrated`）；保留 `id token_hash access_code access_code_hash created_at expires_at options models`（`models[]` 中 `model_dir` 替换为新 `model_id`） |

- [ ] **Step 1: 写失败测试** `makerhub/tests/migration/test_config_import.py`

```python
import json
from datetime import datetime, timezone
from makerhub.core.db import session_scope
from makerhub.core.settings_store import get_setting
from makerhub.migration import config_import as ci
from makerhub.migration.legacy_db import load_legacy_state, open_legacy_engine

def _state(url):
    return load_legacy_state(open_legacy_engine(url))

def test_user_keeps_v0_password_hash(legacy_db_url, legacy_seed, user_row):
    with session_scope() as s:
        ci.import_user(s, _state(legacy_db_url).app_config)
    with session_scope() as s:
        u = user_row(s, "admin")
        assert u.password_hash == legacy_seed["password_hash"] and u.display_name == "站长"
        assert get_setting(s, "ui.theme") == "dark"

def test_tokens_and_mobile_token(legacy_db_url, legacy_seed, token_rows):
    with session_scope() as s:
        out = ci.import_api_tokens(s, _state(legacy_db_url).app_config)
    assert out == {"imported": 3, "skipped": 0}
    with session_scope() as s:
        rows = {r.name: r for r in token_rows(s)}
        assert rows["iOS 快捷指令（v0 迁移）"].permissions == ["mobile_import"]
        assert rows["iOS 快捷指令（v0 迁移）"].token_hash == legacy_seed["mobile_token_hash"]
        assert rows["tok-b"].revoked_at is not None

def test_proxy_follows_v0_bypass(legacy_db_url):
    with session_scope() as s:
        ci.import_proxy(s, _state(legacy_db_url).app_config)
        assert get_setting(s, "proxy.global") == "http://10.0.0.2:7890"
        assert get_setting(s, "proxy.cn") == ""

def test_settings_mapped(legacy_db_url):
    with session_scope() as s:
        ci.import_settings(s, _state(legacy_db_url).app_config)
        assert get_setting(s, "three_mf.daily_limit.cn") == 80
        assert get_setting(s, "refresh.schedule") == {"enabled": True, "cron": "0 3 * * *"}

def test_accounts_and_summary_has_no_secrets(legacy_db_url, account_rows):
    st = _state(legacy_db_url)
    with session_scope() as s:
        out = ci.import_accounts(s, st.app_config)
    assert out["imported"] == 2 and "secret-cookie" not in json.dumps(out)
    with session_scope() as s:
        assert {a.site for a in account_rows(s)} == {"cn", "global"}

def test_subscriptions(legacy_db_url, subscription_rows):
    with session_scope() as s:
        ci.import_subscriptions(s, _state(legacy_db_url).app_config, [])
    with session_scope() as s:
        assert sorted(r.mode for r in subscription_rows(s)) == ["author_upload", "collection_models"]

def test_shares_skip_expired_and_unmigrated(legacy_db_url, migrated_benchy, share_rows):
    st = _state(legacy_db_url)
    with session_scope() as s:
        out = ci.import_shares(s, st.shares, now=datetime.now(timezone.utc))
    assert out == {"imported": 1, "expired": 1, "model_not_migrated": 0}
    with session_scope() as s:
        sh = share_rows(s)[0]
        assert sh.id == st.shares[0]["id"] and sh.access_code_hash == st.shares[0]["access_code_hash"]
```

conftest 新增小型查询 fixture（`user_row`、`token_rows`、`account_rows`、`subscription_rows`、`share_rows`），每个只是对相应 ORM 的 `select`，把列名差异隔离在 conftest；`migrated_benchy` 先用 Task 6/7 迁移 `MW_101_Benchy` 并把 item 置 `succeeded`。

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_config_import.py -q`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现 `makerhub/migration/config_import.py`**（按映射表；每个 import 函数幂等：按 v0 `id`/`username`/`site`/分享 `id` upsert，重跑不产生重复行）

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_config_import.py -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/migration/config_import.py makerhub/tests/migration/test_config_import.py makerhub/tests/migration/conftest.py
git commit -m "feat: 迁移用户、API Token、账号、代理、设置、订阅与分享记录"
```

---

### Task 9: 迁移报告

**Files:**
- Create: `makerhub/migration/report.py`
- Test: `makerhub/tests/migration/test_report.py`

**Interfaces:**
- Consumes: `redact()`（接口 A）；Task 1 表；Task 3 `ScanResult`、`ResidualEntry`；Task 5 `SpaceEstimate`。
- Produces:
```python
REPORT_VERSION = 1
@dataclass
class ReportItem:
    source_key: str; kind: str; state: str; target_rel_dir: str | None
    files: int; bytes: int; missing: list[str]; error_code: str | None; error_detail: str | None
def items_from_scan(scan: ScanResult, skip_items: Iterable[str] = ()) -> list[ReportItem]: ...   # dry-run 计划态
def items_from_db(session: Session, scan: ScanResult) -> list[ReportItem]: ...
def build_report(*, mode: Literal["dry_run", "migrate"], items: list[ReportItem], scan: ScanResult,
                 space: SpaceEstimate, activity_reasons: list[str], config: dict, index_count: int,
                 legacy_root: Path, library_root: Path, started_at: datetime, finished_at: datetime) -> dict: ...
def write_report(report: dict, path: Path) -> None: ...
def format_summary(report: dict) -> str: ...
```

报告 JSON 结构（键名固定）：

```json
{"version": 1, "mode": "dry_run|migrate", "started_at": "...Z", "finished_at": "...Z",
 "legacy_root": "/app/data", "library_root": "/app/library",
 "space": {"source_bytes": 0, "required_bytes": 0, "available_bytes": 0, "ok": true},
 "v0_activity": ["..."], "legacy_index_count": 7,
 "totals": {"models": 0, "succeeded": 0, "planned": 0, "skipped": 0, "duplicate": 0, "failed": 0,
            "pending": 0, "missing_files": 0, "files": 0, "bytes": 0},
 "items": [{"source_key": "...", "kind": "model", "state": "...", "target_rel_dir": "...", "files": 0,
            "bytes": 0, "missing": [], "error_code": null, "error_detail": null}],
 "missing_files": [{"source_key": "...", "path": "instances/missing.3mf"}],
 "duplicates": [{"source_key": "model:MW_505_Old", "duplicate_of": "MW_505_New"}],
 "failed": [{"source_key": "...", "error_code": "...", "error_detail": "..."}],
 "residual": [{"path": "...", "reason": "inbox", "size": 0}],
 "config": {"user": {}, "api_tokens": {}}}
```

dry-run 计划态：正常模型 `state="planned"`，`duplicate_of` 非空 → `duplicate`，`error_code` 非空 → `failed`，在 `skip_items` 中 → `skipped`。`items_from_db`：以 `migration_items` 为准，扫描到但无 item 的模型记 `pending`。

- [ ] **Step 1: 写失败测试** `makerhub/tests/migration/test_report.py`

```python
import json
from datetime import datetime, timezone
from makerhub.migration.preflight import SpaceEstimate
from makerhub.migration.report import build_report, format_summary, items_from_scan, write_report

NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)

def _report(scan, library_root, **kw):
    items = items_from_scan(scan, kw.pop("skip", ()))
    return build_report(mode="dry_run", items=items, scan=scan, space=SpaceEstimate(10, 11, 100, True),
        activity_reasons=[], config={}, index_count=7, legacy_root=scan_root(scan), library_root=library_root,
        started_at=NOW, finished_at=NOW)

def test_dry_run_totals(scan_result, library_root):
    r = _report(scan_result, library_root)
    t = r["totals"]
    assert (t["models"], t["planned"], t["duplicate"], t["failed"], t["missing_files"]) == (8, 6, 1, 1, 1)
    assert r["duplicates"] == [{"source_key": "model:MW_505_Old", "duplicate_of": "MW_505_New"}]
    assert r["failed"][0]["error_code"] == "meta_invalid"

def test_skip_items_counted(scan_result, library_root):
    t = _report(scan_result, library_root, skip=["MW_303_Broken"])["totals"]
    assert (t["failed"], t["skipped"]) == (0, 1)

def test_write_report_atomic_and_redacted(scan_result, library_root, tmp_path):
    r = _report(scan_result, library_root)
    r["failed"][0]["error_detail"] = "token=abcdef123456 cookie=secret"
    write_report(r, tmp_path / "migration-report.json")
    text = (tmp_path / "migration-report.json").read_text(encoding="utf-8")
    assert json.loads(text)["version"] == 1 and "abcdef123456" not in text
    assert not list(tmp_path.glob(".*.tmp-*"))

def test_summary_is_chinese(scan_result, library_root):
    s = format_summary(_report(scan_result, library_root))
    for word in ("成功", "跳过", "缺文件", "重复", "失败", "所需空间"):
        assert word in s
```

（`scan_result` fixture = `scan_legacy_root(v0_tree.root, ...)`；`scan_root` 是测试内 helper，返回 `v0_tree.root`——实际实现时直接用 fixture 传值，不新增 `ScanResult` 字段。）

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_report.py -q`
Expected: FAIL

- [ ] **Step 3: 实现 `makerhub/migration/report.py`**

`write_report`：`redact(report)` 后 `json.dumps(ensure_ascii=False, indent=2)`，写同目录 `.migration-report.json.tmp-<uuid4 hex>`、`fsync`、`os.replace`。`format_summary` 输出多行中文：总数、成功/计划、跳过、重复、缺文件、失败（列出前 20 条 `source_key: error_code`）、所需/可用空间（GiB，保留 1 位小数）、残留条数、报告路径提示。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_report.py -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/migration/report.py makerhub/tests/migration/test_report.py makerhub/tests/migration/conftest.py
git commit -m "feat: 迁移报告 migration-report.json 与终端摘要"
```

---

### Task 10: 编排 dry-run / migrate 与断点续跑

**Files:**
- Create: `makerhub/migration/runner.py`
- Test: `makerhub/tests/migration/test_runner.py`

**Interfaces:**
- Consumes: Task 1–9 全部 Produces。
- Produces:
```python
@dataclass
class RunOptions:
    legacy_root: Path; library_root: Path; legacy_url: str; report_path: Path
    skip_items: tuple[str, ...] = ()
@dataclass
class RunResult: report: dict; exit_code: int     # 0 全部完成且失败为 0；1 有失败/中止；2 预检拒绝
def run_dry_run(opts: RunOptions) -> RunResult: ...
def run_migrate(opts: RunOptions, *, session_factory=session_scope,
                copy_fn=copy_model_files, import_fn=import_model) -> RunResult: ...
```

`run_dry_run`：打开旧库 → `load_legacy_state` → `scan_legacy_root` → `run_preflight(enforce=False, pending_bytes=scan.total_bytes)` → `items_from_scan` → 写报告 → 打印摘要。**不连接新库、不复制、不建 `library_root` 下除报告外的任何文件**。退出码：有 `failed` 计划项为 1，否则 0。

`run_migrate` 流程（算法不由签名决定，按此实现）：

```text
1. legacy = open_legacy_engine; state = load_legacy_state; scan = scan_legacy_root
2. pending_bytes = Σ 非 succeeded/duplicate/skipped 模型的 bytes_total − 其已 verified 文件字节
3. run_preflight(enforce=True)；PreflightRefused → 写报告(带 reason) 并返回 exit 2
4. for domain in CONFIG_DOMAINS: item=config:<domain>；已 succeeded 跳过；
   否则一个事务内 IMPORTERS[domain](session, state) + item.succeeded；异常 → 新事务写 failed(code=异常 code 或类名)
5. for model in sorted(scan.models, key=v0_rel_dir):
     item = get_or_create_item(model)；succeeded → 跳过
     if v0_rel_dir in skip_items → skipped；elif duplicate_of → duplicate(error_detail=duplicate_of)
     elif error_code → failed(error_code)
     else:
       事务：state=copying, attempts+=1
       files = copy_fn(...)                      # CopyError → failed(code)；code == disk_full → 中止循环
       事务：model_id = import_fn(...)；item.succeeded, target_model_id, target_rel_dir,
             files_total, bytes_total, missing_count, error_* 清空      # 同一事务，崩溃即整体回滚
       import 异常 → 新事务写 failed(code="import_failed", detail=类名+redact(str))
6. config:shares（同第 4 步方式，调用 import_shares(now=utcnow)）
7. items_from_db → build_report(mode="migrate") → write_report → 打印摘要
8. exit 0 当且仅当 failed==0 且 pending==0 且未中止；否则 1
```

每处状态变更调用 `log_event("migration", ...)`（接口 A），字段只放 `source_key`、`state`、`error_code`。

- [ ] **Step 1: 写失败测试** `makerhub/tests/migration/test_runner.py`

```python
import hashlib
from makerhub.core.db import session_scope
from makerhub.migration.copy import CopyError
from makerhub.migration.models import MigrationFile, MigrationItem
from makerhub.migration.runner import RunOptions, run_dry_run, run_migrate

def _opts(v0_tree, library_root, legacy_db_url, **kw):
    return RunOptions(legacy_root=v0_tree.root, library_root=library_root, legacy_url=legacy_db_url,
                      report_path=library_root / "migration-report.json", **kw)

def test_dry_run_writes_only_report(v0_tree, library_root, legacy_db_url, legacy_snapshot):
    before = legacy_snapshot(v0_tree.root)
    res = run_dry_run(_opts(v0_tree, library_root, legacy_db_url))
    assert res.exit_code == 1 and res.report["totals"]["planned"] == 6
    assert [p.name for p in library_root.rglob("*")] == ["migration-report.json"]
    with session_scope() as s:
        assert s.query(MigrationItem).count() == 0
    assert legacy_snapshot(v0_tree.root) == before

def test_migrate_full_run(v0_tree, library_root, legacy_db_url, legacy_snapshot):
    before = legacy_snapshot(v0_tree.root)
    res = run_migrate(_opts(v0_tree, library_root, legacy_db_url))
    t = res.report["totals"]
    assert res.exit_code == 1 and (t["succeeded"], t["duplicate"], t["failed"]) == (6, 1, 1)
    assert legacy_snapshot(v0_tree.root) == before
    with session_scope() as s:
        for f in s.query(MigrationFile):
            assert hashlib.sha256((library_root / f.dst_rel).read_bytes()).hexdigest() == f.sha256 \
                == hashlib.sha256(v0_tree.file_bytes[f.src_rel]).hexdigest()

def test_skip_item_gives_clean_exit(v0_tree, library_root, legacy_db_url):
    res = run_migrate(_opts(v0_tree, library_root, legacy_db_url, skip_items=("MW_303_Broken",)))
    assert res.exit_code == 0 and res.report["totals"]["skipped"] == 1

def test_resume_after_crash_skips_done(v0_tree, library_root, legacy_db_url):
    from makerhub.migration.copy import copy_model_files
    calls = []
    def crashing(sf, item_id, model, *a, **k):
        calls.append(model.v0_rel_dir)
        if len(calls) == 3:
            raise KeyboardInterrupt
        return copy_model_files(sf, item_id, model, *a, **k)
    try:
        run_migrate(_opts(v0_tree, library_root, legacy_db_url), copy_fn=crashing)
    except KeyboardInterrupt:
        pass
    (library_root / "makerworld/cn/101/files/.x.3mf.tmp-0f3c9a2e7b").parent.mkdir(parents=True, exist_ok=True)
    (library_root / "makerworld/cn/101/files/.x.3mf.tmp-0f3c9a2e7b").write_bytes(b"half")
    seen = []
    def spy(sf, item_id, model, *a, **k):
        seen.append(model.v0_rel_dir); return copy_model_files(sf, item_id, model, *a, **k)
    res = run_migrate(_opts(v0_tree, library_root, legacy_db_url, skip_items=("MW_303_Broken",)), copy_fn=spy)
    assert res.exit_code == 0 and not set(calls[:2]) & set(seen)
    assert not list(library_root.rglob(".*.tmp-*"))

def test_import_crash_rolls_back_model(v0_tree, library_root, legacy_db_url):
    from makerhub.library.models import Model
    from makerhub.migration.targets import import_model
    def bad(session, scanned, *a):
        if scanned.v0_rel_dir == "MW_101_Benchy":
            import_model(session, scanned, *a); raise RuntimeError("boom")
        return import_model(session, scanned, *a)
    run_migrate(_opts(v0_tree, library_root, legacy_db_url), import_fn=bad)
    with session_scope() as s:
        item = s.query(MigrationItem).filter_by(source_key="model:MW_101_Benchy").one()
        assert item.state == "failed" and item.error_code == "import_failed" and item.target_model_id is None
        assert s.query(Model).filter(Model.title == "Benchy").count() == 0

def test_disk_full_aborts_run(v0_tree, library_root, legacy_db_url):
    def full(*a, **k):
        raise CopyError(code="disk_full", message="磁盘已满")
    res = run_migrate(_opts(v0_tree, library_root, legacy_db_url), copy_fn=full)
    assert res.exit_code == 1 and res.report["totals"]["failed"] >= 1 and res.report["totals"]["pending"] >= 1

def test_running_v0_refused(v0_tree, library_root, legacy_db_url, set_heartbeat):
    import time
    set_heartbeat(time.time())
    res = run_migrate(_opts(v0_tree, library_root, legacy_db_url))
    assert res.exit_code == 2 and not (library_root / "makerworld").exists()
```

（`CopyError` 构造参数按 Task 6 实现的签名；若 `MakerHubError` 构造方式不同，测试按其实际方式构造，断言不变。）

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_runner.py -q`
Expected: FAIL

- [ ] **Step 3: 实现 `makerhub/migration/runner.py`**（按上面流程）

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_runner.py -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/migration/runner.py makerhub/tests/migration/test_runner.py
git commit -m "feat: 迁移编排（dry-run、正式迁移、断点续跑、磁盘满中止）"
```

---

### Task 11: cleanup（前置条件、删除已校验目录、删除旧库、残留清单）

**Files:**
- Create: `makerhub/migration/cleanup.py`
- Test: `makerhub/tests/migration/test_cleanup.py`

**Interfaces:**
- Consumes: Task 1–5、9 的 Produces；`get_engine()`；`httpx`。
- Produces:
```python
NO_ROLLBACK_WARNING = "警告：清理会删除旧归档中已迁移的模型目录和旧库 makerhub，完成后无法再回退到 v0。"
@dataclass
class CleanupOptions:
    legacy_root: Path; library_root: Path; legacy_url: str; v1_url: str; confirm: bool; report_path: Path
@dataclass
class CleanupPlan:
    delete_dirs: list[str]; residual: list[ResidualEntry]; drop_database: str; blockers: list[str]
def check_v1_health(v1_url: str, *, timeout: float = 5.0) -> str | None: ...   # None 正常；否则返回 blocker 文本
def plan_cleanup(session: Session, *, legacy_root: Path, library_root: Path, scan: ScanResult,
                 legacy_db_name: str, v1_db_name: str) -> CleanupPlan: ...
def run_cleanup(opts: CleanupOptions, *, health=check_v1_health, session_factory=session_scope) -> RunResult: ...
```

blocker 文本前缀固定：`items_failed:<n>`、`items_pending:<n>`、`dest_missing:<dst_rel>`、`dest_size_mismatch:<dst_rel>`、`model_row_missing:<source_key>`、`models_count_lower:<models>/<succeeded>`、`v1_unhealthy:<detail>`、`v0_running:<reasons>`、`legacy_readonly`、`same_database`、`no_migration`（无任何 `migration_items`）。

判定规则：
- 每个 `succeeded` 模型 item：遍历其旧目录（不跟随符号链接）；每个文件若 `classify_file` 为 `metadata`/`ignored` → 可删；若在其 `migration_files`（verified）中且当前大小等于记录 → 可删；大小不同 → 残留 `changed_since_migration`；不在记录中 → 残留 `new_since_migration`。任一残留 → 该目录整个保留，否则加入 `delete_dirs`。同时检查其所有 `migration_files.dst_rel` 存在且大小一致（否则 blocker），`target_model_id` 在 `models` 表存在（否则 blocker）。
- `skipped` / `duplicate` / `failed` 模型 → 残留（reason 分别 `skipped_by_user` / `duplicate` / `failed`）；扫描到但无 item 的模型目录 → `new_since_migration`；扫描残留（inbox、no_meta、symlink）原样并入。
- `SELECT count(*) FROM models` < succeeded 数 → blocker。
- `legacy_db_name == v1_db_name` → blocker `same_database`。
- 可写性：`os.access(legacy_root, os.W_OK)` 为假 → `legacy_readonly`（文档里给出以读写方式重新挂载的命令）。

`run_cleanup` 流程：扫描 → 计划 → v0 运行检测 → `health(opts.v1_url)` → 有 blocker：打印 blocker 列表、写 `cleanup-report.json`、exit 2；无 blocker 且 `confirm=False`：打印 `NO_ROLLBACK_WARNING` + 将删除的目录清单 + 「加 --confirm 执行」，exit 2；`confirm=True`：打印警告 → 逐个 `shutil.rmtree(legacy_root / d)`（每删一个 `log_event`）→ 全部成功后 `legacy_engine.dispose()`，用 `get_engine()` 的 AUTOCOMMIT 连接执行 `DROP DATABASE <quoted name>`（名字经 SQLAlchemy identifier preparer 引用；失败记入 errors 不重试）→ 写 `cleanup-report.json`（`deleted_dirs`、`dropped_database`、`residual`、`errors`）→ 有 errors exit 1，否则 0。任何目录删除失败则**不删旧库**。

- [ ] **Step 1: 写失败测试** `makerhub/tests/migration/test_cleanup.py`

```python
import os, sys
import pytest
import sqlalchemy as sa
from makerhub.core.db import get_engine
from makerhub.migration.cleanup import CleanupOptions, run_cleanup

OK = lambda url, **k: None

def _opts(v0_tree, library_root, legacy_db_url, confirm):
    return CleanupOptions(legacy_root=v0_tree.root, library_root=library_root, legacy_url=legacy_db_url,
        v1_url="http://v1.test", confirm=confirm, report_path=library_root / "cleanup-report.json")

def _db_exists(name):
    with get_engine().connect() as c:
        return c.execute(sa.text("SELECT 1 FROM pg_database WHERE datname=:n"), {"n": name}).first() is not None

def test_without_confirm_deletes_nothing(migrated_clean, v0_tree, library_root, legacy_db_url, legacy_snapshot):
    before = legacy_snapshot(v0_tree.root)
    res = run_cleanup(_opts(v0_tree, library_root, legacy_db_url, False), health=OK)
    assert res.exit_code == 2 and "MW_101_Benchy" in res.report["plan"]["delete_dirs"]
    assert legacy_snapshot(v0_tree.root) == before

def test_confirm_deletes_verified_and_drops_db(migrated_clean, v0_tree, library_root, legacy_db_url, capsys):
    name = sa.engine.make_url(legacy_db_url).database
    res = run_cleanup(_opts(v0_tree, library_root, legacy_db_url, True), health=OK)
    assert res.exit_code == 0 and "无法再回退到 v0" in capsys.readouterr().out
    for d in ["MW_101_Benchy", "MW_202_Vase", "MW_404_Missing", "MW_505_New", "LOCAL_齿轮"]:
        assert not (v0_tree.root / d).exists()
    for d in ["MW_505_Old", "MW_303_Broken", "local/upload_batch", "random.txt"]:
        assert (v0_tree.root / d).exists()
    reasons = {(e["path"], e["reason"]) for e in res.report["residual"]}
    assert ("model:MW_505_Old", "duplicate") in reasons or ("MW_505_Old", "duplicate") in reasons
    assert not _db_exists(name)

def test_symlink_dir_kept(migrated_clean, v0_tree, library_root, legacy_db_url):
    run_cleanup(_opts(v0_tree, library_root, legacy_db_url, True), health=OK)
    assert (v0_tree.root / "MW_606_Link" / "images" / "evil.jpg").is_symlink()

def test_files_added_after_migration_are_kept(migrated_clean, v0_tree, library_root, legacy_db_url):
    (v0_tree.root / "MW_101_Benchy/instances/new.3mf").write_bytes(b"new")
    (v0_tree.root / "MW_707_New").mkdir(); (v0_tree.root / "MW_707_New/meta.json").write_text("{}")
    res = run_cleanup(_opts(v0_tree, library_root, legacy_db_url, True), health=OK)
    assert (v0_tree.root / "MW_101_Benchy/instances/new.3mf").exists() and (v0_tree.root / "MW_707_New").exists()
    assert {"new_since_migration"} <= {e["reason"] for e in res.report["residual"]}

def test_failed_item_blocks(migrated_with_failure, v0_tree, library_root, legacy_db_url):
    res = run_cleanup(_opts(v0_tree, library_root, legacy_db_url, True), health=OK)
    assert res.exit_code == 2 and any(b.startswith("items_failed:") for b in res.report["blockers"])
    assert (v0_tree.root / "MW_101_Benchy").exists()

def test_unhealthy_v1_blocks(migrated_clean, v0_tree, library_root, legacy_db_url):
    res = run_cleanup(_opts(v0_tree, library_root, legacy_db_url, True), health=lambda u, **k: "v1_unhealthy:503")
    assert res.exit_code == 2 and "v1_unhealthy:503" in res.report["blockers"]

def test_missing_destination_blocks(migrated_clean, v0_tree, library_root, legacy_db_url):
    (library_root / "makerworld/cn/101/files/小船 0.2mm.3mf").unlink()
    res = run_cleanup(_opts(v0_tree, library_root, legacy_db_url, True), health=OK)
    assert any(b.startswith("dest_missing:") for b in res.report["blockers"])

@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="root 无视权限位")
def test_readonly_legacy_blocks(migrated_clean, v0_tree, library_root, legacy_db_url):
    os.chmod(v0_tree.root, 0o555)
    try:
        res = run_cleanup(_opts(v0_tree, library_root, legacy_db_url, True), health=OK)
        assert "legacy_readonly" in res.report["blockers"]
    finally:
        os.chmod(v0_tree.root, 0o755)
```

conftest 新增：`migrated_clean`（`run_migrate(skip_items=("MW_303_Broken",))` 且断言 exit 0）、`migrated_with_failure`（不跳过，保留 `meta_invalid` 失败）。`run_cleanup` 的 `report` 字典包含 `plan`（`delete_dirs`）、`blockers`、`residual`、`deleted_dirs`、`dropped_database`、`errors`。残留 `path` 统一用旧根相对路径（实现以此为准，上面第二个测试的 `or` 只为兼容，确定后删去多余分支）。

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_cleanup.py -q`
Expected: FAIL

- [ ] **Step 3: 实现 `makerhub/migration/cleanup.py`**（按上面规则；`check_v1_health` 用 `httpx.get(f"{v1_url.rstrip('/')}/api/health", timeout=timeout)`，非 200 或异常返回 `v1_unhealthy:<status 或异常类名>`）

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_cleanup.py -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/migration/cleanup.py makerhub/tests/migration/test_cleanup.py makerhub/tests/migration/conftest.py
git commit -m "feat: 迁移清理（前置条件校验、--confirm、只删已校验目录与旧库、残留清单）"
```

---

### Task 12: CLI、脚本薄壳、`python -m makerhub migrate`、compose 挂载

**Files:**
- Create: `makerhub/migration/cli.py`
- Create: `scripts/migrate_from_v0.py`
- Modify: `makerhub/__main__.py`（`migrate` 分发；若阶段 01 已留桩则替换桩）
- Modify: `compose.v1.yaml`（`makerhub-worker` 服务）
- Modify: `requirements-v1-dev.txt`（若尚无 `PyYAML`）
- Test: `makerhub/tests/migration/test_cli.py`

**Interfaces:**
- Consumes: Task 10 `RunOptions`、`run_dry_run`、`run_migrate`；Task 11 `CleanupOptions`、`run_cleanup`；`get_settings().library_dir`；Task 5 `PreflightRefused`。
- Produces:
```python
def build_parser() -> argparse.ArgumentParser: ...
def main(argv: list[str] | None = None) -> int: ...
```

参数（固定）：

| 子命令 | 参数 |
|---|---|
| 公共 | `--legacy-root`（默认 env `MAKERHUB_V0_DATA_DIR`，否则 `/app/data`）、`--legacy-database-url`（默认 env `MAKERHUB_V0_DATABASE_URL`，缺失 → stderr 中文提示，exit 3）、`--library-dir`（默认 `get_settings().library_dir`）、`--report`（默认 `<library-dir>/migration-report.json`；cleanup 默认 `<library-dir>/cleanup-report.json`） |
| `dry-run` | 无 |
| `migrate` | `--dry-run`（等价于 `dry-run` 子命令）、`--skip-item REL_DIR`（可重复） |
| `cleanup` | `--confirm`、`--v1-url`（默认 env `MAKERHUB_V1_URL`，否则 `http://makerhub-app:8000`） |

退出码：0 成功；1 有失败/中止；2 预检或前置条件拒绝；3 参数/配置错误。`PreflightRefused` 输出 `迁移被拒绝：<reason>` 与中文处理建议（`v0_running` → 「请先 docker compose stop 旧版 makerhub-app 与 makerhub-worker」；`insufficient_space` → 显示所需/可用 GiB）。

`compose.v1.yaml` 的 `makerhub-worker` 增加：volume `${MAKERHUB_V0_ARCHIVE_PATH:-./data/archive}:/app/data:ro`；environment `MAKERHUB_V0_DATABASE_URL: postgresql://makerhub:${MAKERHUB_POSTGRES_PASSWORD:?set MAKERHUB_POSTGRES_PASSWORD in .env}@makerhub-postgres:5432/makerhub`；两行上方加注释「仅迁移期间需要，cleanup 后删除」。

- [ ] **Step 1: 写失败测试** `makerhub/tests/migration/test_cli.py`

```python
import subprocess, sys
from pathlib import Path
import yaml
from makerhub.migration import cli

ROOT = Path(__file__).resolve().parents[3]

def test_parser_subcommands():
    p = cli.build_parser()
    a = p.parse_args(["migrate", "--skip-item", "MW_1_a", "--skip-item", "MW_2_b", "--legacy-database-url", "postgresql://x/makerhub"])
    assert a.command == "migrate" and a.skip_item == ["MW_1_a", "MW_2_b"]
    assert p.parse_args(["cleanup", "--confirm", "--legacy-database-url", "u"]).confirm is True

def test_migrate_dry_run_flag_routes_to_dry_run(monkeypatch):
    called = {}
    monkeypatch.setattr(cli, "run_dry_run", lambda o: called.setdefault("dry", o) and type("R", (), {"exit_code": 0})())
    monkeypatch.setattr(cli, "run_migrate", lambda o: called.setdefault("mig", o))
    assert cli.main(["migrate", "--dry-run", "--legacy-database-url", "postgresql://x/makerhub"]) == 0
    assert "dry" in called and "mig" not in called

def test_missing_legacy_url_exit_3(monkeypatch, capsys):
    monkeypatch.delenv("MAKERHUB_V0_DATABASE_URL", raising=False)
    assert cli.main(["dry-run"]) == 3 and "MAKERHUB_V0_DATABASE_URL" in capsys.readouterr().err

def test_script_help():
    out = subprocess.run([sys.executable, "scripts/migrate_from_v0.py", "--help"], cwd=ROOT,
                         capture_output=True, text=True)
    assert out.returncode == 0 and all(w in out.stdout for w in ("dry-run", "migrate", "cleanup"))

def test_module_entry_help():
    out = subprocess.run([sys.executable, "-m", "makerhub", "migrate", "--help"], cwd=ROOT,
                         capture_output=True, text=True)
    assert out.returncode == 0 and "cleanup" in out.stdout

def test_compose_worker_mounts_legacy_read_only():
    svc = yaml.safe_load((ROOT / "compose.v1.yaml").read_text(encoding="utf-8"))["services"]["makerhub-worker"]
    assert any(str(v).endswith(":/app/data:ro") for v in svc["volumes"])
    env = svc["environment"]
    assert "MAKERHUB_V0_DATABASE_URL" in env and str(env["MAKERHUB_V0_DATABASE_URL"]).endswith("/makerhub")
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_cli.py -q`
Expected: FAIL

- [ ] **Step 3: 实现 `cli.py`、`scripts/migrate_from_v0.py`、`__main__` 分发与 compose 修改**

`scripts/migrate_from_v0.py`：把仓库根目录插入 `sys.path[0]` 后 `from makerhub.migration.cli import main; raise SystemExit(main())`，不含其他逻辑。`__main__.py`：`argv[0] == "migrate"` 时 `return cli.main(argv[1:])`。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_cli.py -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/migration/cli.py scripts/migrate_from_v0.py makerhub/__main__.py compose.v1.yaml requirements-v1-dev.txt makerhub/tests/migration/test_cli.py
git commit -m "feat: 迁移命令行入口 scripts/migrate_from_v0.py 与 compose 旧数据只读挂载"
```

---

### Task 13: `docs/MIGRATION.md` 与 README「从 v0.x 升级」

**Files:**
- Create: `docs/MIGRATION.md`
- Modify: `README.md`（在 `## 从旧版迁移` 之前插入 `## 从 v0.x 升级` 一节，约 25 行，正文指向 `docs/MIGRATION.md`）
- Test: `makerhub/tests/migration/test_docs.py`

**Interfaces:**
- Consumes: Task 12 的命令与参数、退出码；Task 11 `NO_ROLLBACK_WARNING` 的含义。
- Produces: 文档（无代码接口）。

`docs/MIGRATION.md` 必须包含以下二级标题（顺序固定）与内容：

| 标题 | 内容要点 |
|---|---|
| `## 概览` | 复制不移动、旧目录与旧库只读；v0 与 v1 不同时运行；cleanup 前随时可回退 |
| `## 前置条件` | v0 版本 `v0.23.5`；同一 postgres 实例；`.env` 中 `MAKERHUB_POSTGRES_PASSWORD`；创建 `makerhub_v1` 库的方式（按阶段 01 的 compose/entrypoint 实际行为写） |
| `## 空间估算` | 规则：源大小 + 10%；实测 777G 旧归档、`/vol4` 剩 1.5T、复制后约剩 0.7T；`du -sh` 与 `df -h` 自查命令；脚本不足即拒绝 |
| `## Compose 变更` | `compose.v1.yaml` 片段：新数据根 `MAKERHUB_LIBRARY_PATH=/vol4/1000/entertainment/3D打印/makerhub-v1` → `/app/library`；worker 只读挂载旧 `/app/data` 与 `MAKERHUB_V0_DATABASE_URL`；变量名按 `compose.v1.yaml` 实际 |
| `## 步骤 1：在 v0 运行中 dry-run` | `docker compose -f compose.v1.yaml run --rm makerhub-worker python scripts/migrate_from_v0.py dry-run`；如何读 `migration-report.json`（`failed`、`duplicates`、`missing_files`、`residual`） |
| `## 步骤 2：停止 v0` | `docker compose stop makerhub-app makerhub-worker`（旧 compose 目录内执行）；脚本检测到旧库仍有连接或 worker 心跳 120 秒内会拒绝 |
| `## 步骤 3：正式迁移` | `... migrate`；中断后直接重跑即可续跑；`--skip-item <目录>` 的用法与后果（不迁移、cleanup 不删除）；退出码表 0/1/2/3 |
| `## 步骤 4：启动 v1 并验收` | `docker compose -f compose.v1.yaml up -d`；验收清单：模型数与报告 `succeeded` 一致、抽查详情与下载、登录（旧密码可用）、旧 iOS 快捷指令上传、旧分享码、订阅列表、代理设置 |
| `## 步骤 5：清理旧数据（不可回退）` | 显著的警告；先不带 `--confirm` 查看计划；以读写方式挂载旧目录运行：`docker compose -f compose.v1.yaml run --rm -v "${MAKERHUB_V0_ARCHIVE_PATH}:/app/data" makerhub-worker python scripts/migrate_from_v0.py cleanup --confirm`；前置条件列表；只删已校验目录与旧库 `makerhub`；`cleanup-report.json` 残留项说明；完成后从 compose 删掉旧挂载与 `MAKERHUB_V0_DATABASE_URL` |
| `## 回退到 v0.23.5（仅限 cleanup 前）` | 停 v1 → 旧 compose 中镜像固定 `ghcr.io/s450586793/makerhub:v0.23.5` → `docker compose up -d`；旧数据未被改动；v1 新库与新目录可保留或删除 |
| `## 不迁移的内容` | 任务队列、业务日志、Runtime Engine 状态、登录 session（需重新登录）、锁/临时文件；缺失 3MF 迁移后由 `model_files.state` 重新生成 |
| `## 常见问题` | `v0_running`、`insufficient_space`、`library_inside_legacy`、`meta_invalid`、`source_changed`、`disk_full`、`legacy_readonly` 各一条原因与处理 |

- [ ] **Step 1: 写失败测试** `makerhub/tests/migration/test_docs.py`

```python
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
HEADINGS = ["## 概览", "## 前置条件", "## 空间估算", "## Compose 变更", "## 步骤 1：在 v0 运行中 dry-run",
            "## 步骤 2：停止 v0", "## 步骤 3：正式迁移", "## 步骤 4：启动 v1 并验收",
            "## 步骤 5：清理旧数据（不可回退）", "## 回退到 v0.23.5（仅限 cleanup 前）", "## 不迁移的内容", "## 常见问题"]

def test_migration_doc_structure():
    text = (ROOT / "docs/MIGRATION.md").read_text(encoding="utf-8")
    positions = [text.index(h) for h in HEADINGS]
    assert positions == sorted(positions)
    for needle in ("scripts/migrate_from_v0.py dry-run", "scripts/migrate_from_v0.py migrate",
                   "cleanup --confirm", "777G", "1.5T", "/vol4/1000/entertainment/3D打印/makerhub-v1",
                   "v0.23.5", "无法回退", "--skip-item", "migration-report.json", "cleanup-report.json"):
        assert needle in text
    for code in ("v0_running", "insufficient_space", "library_inside_legacy", "meta_invalid",
                 "source_changed", "disk_full", "legacy_readonly"):
        assert code in text

def test_readme_upgrade_section():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    sec = text[text.index("## 从 v0.x 升级"):]
    sec = sec[: sec.index("\n## ", 5)]
    assert "docs/MIGRATION.md" in sec and "dry-run" in sec and "cleanup" in sec
    assert text.index("## 从 v0.x 升级") < text.index("## 从旧版迁移")
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_docs.py -q`
Expected: FAIL（文件不存在 / 章节不存在）

- [ ] **Step 3: 编写 `docs/MIGRATION.md` 与 README 章节**（按上表；中英文间加空格，命令用代码块；不写任何真实密码、Token、公网地址）

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_docs.py -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add docs/MIGRATION.md README.md makerhub/tests/migration/test_docs.py
git commit -m "docs: 新增 v0 到 v1 迁移指南与 README 从 v0.x 升级章节"
```

---

### Task 14: 端到端演练 + 全量回归

**Files:**
- Create: `makerhub/tests/migration/test_e2e.py`

**Interfaces:**
- Consumes: Task 12 的 CLI（以子进程调用 `scripts/migrate_from_v0.py`）；conftest 的 `v0_tree`、`legacy_db_url`、`library_root`、`legacy_snapshot`。
- Produces: 无新接口。

- [ ] **Step 1: 写端到端测试** `makerhub/tests/migration/test_e2e.py`

```python
import json, os, subprocess, sys, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]

class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/api/health" else 404); self.end_headers()
    def log_message(self, *a): pass

def _cli(args, env):
    return subprocess.run([sys.executable, "scripts/migrate_from_v0.py", *args], cwd=ROOT, env=env,
                          capture_output=True, text=True)

def test_full_upgrade_rehearsal(v0_tree, legacy_db_url, library_root, legacy_snapshot):
    env = {**os.environ, "MAKERHUB_V0_DATABASE_URL": legacy_db_url, "MAKERHUB_V0_DATA_DIR": str(v0_tree.root),
           "MAKERHUB_LIBRARY_DIR": str(library_root)}
    before = legacy_snapshot(v0_tree.root)
    assert _cli(["dry-run"], env).returncode == 1
    assert json.loads((library_root / "migration-report.json").read_text())["mode"] == "dry_run"
    r = _cli(["migrate"], env); assert r.returncode == 1 and "失败" in r.stdout
    assert legacy_snapshot(v0_tree.root) == before
    assert _cli(["migrate", "--skip-item", "MW_303_Broken"], env).returncode == 0
    srv = HTTPServer(("127.0.0.1", 0), Health); threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}"
    assert _cli(["cleanup", "--v1-url", url], env).returncode == 2
    assert legacy_snapshot(v0_tree.root) == before
    r = _cli(["cleanup", "--confirm", "--v1-url", url], env)
    srv.shutdown()
    assert r.returncode == 0 and "无法再回退到 v0" in r.stdout
    assert not (v0_tree.root / "MW_101_Benchy").exists() and (v0_tree.root / "local/upload_batch").exists()
    rep = json.loads((library_root / "cleanup-report.json").read_text())
    assert rep["dropped_database"] and rep["errors"] == []
```

子进程需要连到测试用 v1 库：把阶段 01 测试夹具使用的 `MAKERHUB_DATABASE_URL` 一并放进 `env`（从 `get_settings().database_url` 取）。

- [ ] **Step 2: 运行端到端测试**

Run: `.venv-v1/bin/pytest makerhub/tests/migration/test_e2e.py -q`
Expected: PASS（若失败，回到对应任务修复，不在 e2e 中打补丁）

- [ ] **Step 3: 本阶段全部测试**

Run: `.venv-v1/bin/pytest makerhub/tests/migration -q`
Expected: 全部 PASS，0 failed

- [ ] **Step 4: 之前阶段 + 全量后端、前端测试与构建**

Run: `.venv-v1/bin/pytest makerhub -q && npm --prefix webui test && npm --prefix webui run build`
Expected: pytest 0 failed；vitest 全部通过；vite build 成功

- [ ] **Step 5: 约束自检**

Run: `wc -l makerhub/migration/*.py makerhub/tests/migration/*.py | sort -n | tail -5 && grep -rnE 'site *== *"(cn|global)"|source *== *"(cn|global)"' makerhub/migration || echo OK && git status --short app frontend tests`
Expected: 单文件均 ≤ 800 行；grep 输出 `OK`；`app/ frontend/ tests/`（v0）无改动

- [ ] **Step 6: Commit**

```bash
git add makerhub/tests/migration/test_e2e.py
git commit -m "test: 迁移端到端演练（dry-run、migrate、续跑、cleanup）"
```

---

## Self-Review 记录

1. **Spec 覆盖（§5.8 逐条）**：输入只读旧根 + 旧库（Task 4 只读引擎、Task 3/10 快照断言）；`docker compose run` 运行方式（Task 12/13）；v0 运行拒绝、dry-run 除外（Task 4/5/10）；复制不移动不硬链接（Task 6 inode/nlink 断言）；逐文件 size + sha256 记录（Task 1/6）；空间源 + 10%、777G/1.5T（Task 5/13）；新数据根建议路径（Task 13）；cleanup 前置条件、`--confirm`、删除范围、残留、不可回退提示（Task 11/13）；dry-run 只扫描出报告（Task 10）；断点续跑（Task 10）；迁移内容清单（Task 7/8：元数据、图片、文件、附件、评论、四类 flags、订阅、账号、代理、Token、分享、设置、用户）；不迁移清单（Global Constraints、Task 2 ignored、Task 13）；缺失 3MF → `model_files.state`（Task 7）；报告终端 + JSON（Task 9）；文档与回退 `v0.23.5`（Task 13）。§5.8.1：旧 Token/iOS 快捷指令 Token、有效分享码保留（Task 8）。§5.10：只读挂载与旧库 DSN（Task 12）。§5.7：目录规范 `makerworld/<site>/<id>`、`local/<uuid>`、重名短 hash、不跨站去重（Task 2/3）。用户要求的夹具（MW_*、LOCAL_*、损坏 meta、缺文件、重名）在 Task 3。
2. **步骤扫描**：已去掉「处理边界情况」类空话；Task 11 测试中的 `or` 兼容分支已注明实现确定后删除；`atomic_write_stream` 临时文件残留的修复归属已写明。
3. **类型一致性**：`ScannedModel.source_key`、`model_source_key()`、`MigrationFile.dst_rel`（相对新根）与 `lookup_migrated_path` 返回的相对模型目录路径已区分；`RunResult` 由 runner 定义、cleanup 复用；`CopyError.code` 取值与 runner/文档一致；`CONFIG_DOMAINS` 不含 `shares`，runner 第 6 步单独处理。
4. **Review Focus**：五条各有对应测试（Task 6、2/3、6/10、5、11）。
5. **篇幅**：代码块以测试断言与签名为主；函数体只给了 runner 编排伪代码（算法不由签名决定）。
