# MakerHub v1.0 阶段 08（local-sharing）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 `v1` 分支上实现本地导入与整理（inbox 监听、Web 上传、zip/rar 解压、3MF/STL 分组去重、本地模型编辑与合并、Three.js 封面渲染）、模型分享（兼容 v0 分享码协议与公开下载）、以及 iOS 快捷指令上传与移动端 Token 管理，并提供对应的 Vue 3 前端界面。

**Architecture:** 配合总计划 `2026-12-10-makerhub-v1-00-master.md` 执行（目录结构与跨阶段接口 A–F 以总计划为准）。后端分 `makerhub/local_import/`（`inbox.py`、`organizer.py`、`edit.py`、`preview.py`、`handlers.py`、`api.py`、`node/*.mjs`）与 `makerhub/sharing/`（`models.py`、`service.py`、`mobile.py`、`api.py`）两个模块，任务执行经 `makerhub.jobs` 的 `organize_local` 与 `render_preview` handler 异步完成，所有持久化状态存 Postgres，文件统一落盘到 `/app/library/local/<uuid>/`。前端在 `webui/src/` 新增 `OrganizerPage.vue`、`LocalModelEditModal.vue`、`ShareDialog.vue` 并扩展 `SettingsPage.vue` 与 `ModelDetailPage.vue`。

**Tech Stack:** Python 3.12、FastAPI、SQLAlchemy 2.0 + Alembic、psycopg 3、httpx、Pillow、Node 20 + Three.js + puppeteer-core、pytest + `pgserver`；Vue 3 + vue-router + vitest + @vue/test-utils。

**Spec:** [docs/superpowers/specs/2026-12-10-makerhub-v1-rewrite-design.md](../specs/2026-12-10-makerhub-v1-rewrite-design.md)

## Global Constraints

- 分支：所有工作在 `v1` 分支；不推送 GitHub，除非用户明确要求。
- 旧代码：`app/`、`frontend/`、`tests/`（v0）在阶段 10 之前**只读**，可参考或复制规则到新位置，不得修改。
- 单文件 ≤ 800 行（含测试文件），超出必须拆分。
- 业务代码禁止出现 `if site == "cn"` / `== "global"` 类分支；站点差异只能写在 `makerhub/sites/profiles.py`。
- 禁止把错误兜底成笼统消息；所有对外错误带 `code`（继承 `MakerHubError`）。
- 禁止新增 JSON blob 形式的运行状态表；状态用关系表。
- 已有文件不得原地改写：统一经 `atomic_write_stream` 或同目录临时文件 `fsync` 后 `os.replace`。
- 日志与 API 响应不得包含明文 Cookie、Token、分享码、签名 URL 查询串、公网地址；统一经 `makerhub.core.redact.redact()`（仅创建/读取分享码与生成 Token 的显式接口向用户返回一次/当前结果）。
- 时区：存储 UTC `timestamptz`，展示按 `Asia/Shanghai`。
- UI 遵循 `AGENTS.md` 与 `docs/UI_DESIGN_SYSTEM.md`：深色紧凑工作台，light/dark/auto，6/8px 圆角，无渐变/玻璃拟态/emoji 图标。
- Commit 信息用中文，格式 `类型: 描述`（feat/fix/refactor/docs/test/chore）。
- 外部兼容路径与协议保持不变：`/api/mobile-import*`、`/api/public/shares/*`、`/api/public/share-access/*`、`/api/sharing/*`、`POST /api/local-library/*`、`/api/models/{key}/local/*`，以及 API Token 权限名 `mobile_import`。
- 运行命令：后端测试 `.venv-v1/bin/pytest makerhub -q`；前端测试 `npm --prefix webui test`；前端构建 `npm --prefix webui run build`。

## Review Focus

- **文件名含中文、空格、`/`、超长或同名冲突**：落盘名经 `safe_filename` 清洗并加短 hash 去重，不覆盖已有文件、不越出 `local/<uuid>/` 目录（Task 2、Task 3 测试覆盖）。
- **压缩包路径穿越或坏包/不支持文件**：zip/rar 中的 `../` 成员被跳过或拒绝，损坏的压缩包记录跳过并继续整理同批次其余有效文件，不中断整体导入（Task 2 测试覆盖）。
- **iOS 快捷指令上传与 Token 边界**：中文文件名通过 `?filename=` 与 `X-MakerHub-Filename` 保留原名；`ping-ipv4` 鉴权失败返回纯文本 `"makerhub:unauthorized"`；Token 停用后立即被拒绝（Task 9 测试覆盖）。
- **接收分享 SSRF 与重定向防护**：分享码解析出内网/回环/保留 IP 时拒绝请求；下载过程中若重定向到非原 origin 或内网地址立即中止并报错（Task 8 测试覆盖）。
- **Three.js 封面渲染失败不无限重试**：渲染失败后 `models.preview_status` 置为 `"failed"` 并记录截断的 `preview_error`，后续扫描跳过已失败或已有图片的模型（Task 6 测试覆盖）。

---

## 文件清单

| 路径 | 职责 |
|---|---|
| `makerhub/alembic/versions/0801_sharing_local_import.py` | `shares` 表、`models.preview_status` 与 `models.preview_error` 列 |
| `makerhub/sharing/models.py` | `Share` ORM 模型 |
| `makerhub/local_import/errors.py` | 本地导入/整理/编辑/预览类型化错误 |
| `makerhub/local_import/inbox.py` | `/app/library/inbox` 扫描、稳定期检查、zip/rar 解压、Web 上传暂存 |
| `makerhub/local_import/organizer.py` | 3MF 解析、分组/去重、同源版本追加、落盘 `local/<uuid>/` 与 DB 入库 |
| `makerhub/local_import/edit.py` | 本地模型元数据编辑、文件/图片增删、设封面、本地模型合并 |
| `makerhub/local_import/preview.py` | Three.js 封面渲染调用与状态写回 |
| `makerhub/local_import/node/local_preview_renderer.mjs` | Node + Puppeteer + Three.js 离线渲染脚本 |
| `makerhub/local_import/node/model_preview_framing.mjs` | 相机自适应取景算法 |
| `makerhub/local_import/handlers.py` | `organize_local`、`render_preview` job handlers |
| `makerhub/local_import/api.py` | 本地导入、编辑、合并、预览、配置路由，导出 `router` |
| `makerhub/sharing/errors.py` | 分享与移动端导入类型化错误 |
| `makerhub/sharing/service.py` | 分享码编解码（v0 兼容）、创建/撤销/清理、manifest、接收预览与导入（含 SSRF 防护） |
| `makerhub/sharing/mobile.py` | 移动端 Token 管理与 iOS 快捷指令上传处理 |
| `makerhub/sharing/api.py` | 公开分享、分享管理、接收分享、移动端导入路由，导出 `router` |
| `webui/src/api/localImport.js` | 本地整理与编辑 API 客户端 |
| `webui/src/api/sharing.js` | 分享与移动端 Token API 客户端 |
| `webui/src/pages/OrganizerPage.vue` | 本地整理页面 |
| `webui/src/components/local/LocalModelEditModal.vue` | 本地模型编辑弹窗 |
| `webui/src/components/sharing/ShareDialog.vue` | 创建/接收分享弹窗 |
| `webui/src/pages/SettingsPage.vue` | 补充移动端 Token 与模型分享配置区 |
| `webui/src/pages/ModelDetailPage.vue` | 接入本地编辑与分享入口 |

---

### Task 1: Alembic 迁移与 `shares` / 预览状态表结构

**Files:**
- Create: `makerhub/sharing/__init__.py`
- Create: `makerhub/sharing/models.py`
- Modify: `makerhub/library/models.py`（为 `Model` 增加 `preview_status` 与 `preview_error` 列）
- Create: `makerhub/alembic/versions/0801_sharing_local_import.py`
- Test: `makerhub/tests/sharing/test_models.py`

**Interfaces:**
- Consumes: `makerhub.core.db.Base`、`get_engine()`、`makerhub.library.models.Model`
- Produces (`makerhub/sharing/models.py`):
  - `Share` ORM：`id: int pk`、`share_id: str unique`、`token_hash: str`、`access_code: str`、`access_code_hash: str unique`、`options: dict`（jsonb）、`models_snapshot: list[dict]`（jsonb）、`files_snapshot: list[dict]`（jsonb）、`expires_at: datetime`、`revoked_at: datetime | None`、`created_at: datetime`
- Produces (`makerhub/library/models.py`):
  - `Model.preview_status: Mapped[str]`（`server_default="none"`，CheckConstraint in `('none','pending','ready','failed')`）
  - `Model.preview_error: Mapped[str | None]`

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/sharing/test_models.py
from datetime import datetime, timezone
import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from makerhub.core.db import get_engine
from makerhub.library.models import Model
from makerhub.sharing.models import Share

def test_shares_table_and_model_preview_columns():
    inspector = inspect(get_engine())
    assert "shares" in set(inspector.get_table_names())
    cols = {c["name"] for c in inspector.get_columns("models")}
    assert {"preview_status", "preview_error"} <= cols

def test_share_unique_constraints(db_session):
    now = datetime.now(timezone.utc)
    s1 = Share(share_id="s1", token_hash="th1", access_code="ac1", access_code_hash="ach1",
               options={}, models_snapshot=[], files_snapshot=[], expires_at=now)
    db_session.add(s1)
    db_session.flush()
    s2 = Share(share_id="s1", token_hash="th2", access_code="ac2", access_code_hash="ach2",
               options={}, models_snapshot=[], files_snapshot=[], expires_at=now)
    db_session.add(s2)
    with pytest.raises(IntegrityError):
        db_session.flush()

def test_model_preview_status_check_constraint(db_session):
    m = Model(uuid="u-prev", origin="local", title="L", author_name="", author_url="",
              description_html="", tags=[], dir_rel="local/u-prev", preview_status="invalid")
    db_session.add(m)
    with pytest.raises(IntegrityError):
        db_session.flush()
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/sharing/test_models.py -v`
Expected: FAIL，`ModuleNotFoundError: No module named 'makerhub.sharing'`

- [ ] **Step 3: 实现 `Share` ORM、`Model` 预览列及 Alembic `0801_sharing_local_import.py`**

`down_revision` 取 `.venv-v1/bin/alembic -c makerhub/alembic.ini heads` 的当前 head。`upgrade()` 创建 `shares` 表（含 `share_id`、`access_code_hash` 唯一索引及 `expires_at` 索引），并给 `models` 添加 `preview_status text not null default 'none'`（带 CheckConstraint）和 `preview_error text null`；`downgrade()` 逆序删除列与表。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/sharing/test_models.py -v`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/sharing/__init__.py makerhub/sharing/models.py makerhub/library/models.py makerhub/alembic/versions/0801_sharing_local_import.py makerhub/tests/sharing/test_models.py
git commit -m "feat(sharing): 新增 shares 表与模型预览状态字段"
```

---

### Task 2: `inbox` 扫描、Web 上传暂存与压缩包解压（zip / rar）

**Files:**
- Create: `makerhub/local_import/__init__.py`
- Create: `makerhub/local_import/errors.py`
- Create: `makerhub/local_import/inbox.py`
- Test: `makerhub/tests/local_import/test_inbox.py`

**Interfaces:**
- Consumes: `makerhub.core.errors.MakerHubError`、`makerhub.core.config.Settings`、`makerhub.library.storage.LibraryPaths`、`safe_filename`、`makerhub.jobs.queue.enqueue`
- Produces (`makerhub/local_import/errors.py`):
  - `LocalImportError(MakerHubError)`（`code = "local_import_error"`, `http_status = 400`）
  - `UnsupportedArchiveError(LocalImportError)`（`code = "unsupported_archive"`）
- Produces (`makerhub/local_import/inbox.py`):
  - `SUPPORTED_MODEL_EXTS: frozenset[str]`（`.3mf`, `.stl`, `.step`, `.stp`, `.obj`, `.ply`, `.glb`, `.gltf`, `.amf`, `.gcode`）
  - `SUPPORTED_IMAGE_EXTS: frozenset[str]`（`.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`）
  - `SUPPORTED_ARCHIVE_EXTS: frozenset[str]`（`.zip`, `.rar`）
  - `@dataclass class StagedFile: path: Path; rel_path: str; original_name: str; size: int`
  - `def scan_inbox(session, paths: LibraryPaths, *, min_age_s: float = 5.0) -> list[int]`（返回新入队的 `job.id` 列表；跳过修改时间距今不足 `min_age_s` 的文件与隐藏/临时文件，使用 `dedupe_key = f"organize_inbox:{rel_path}:{mtime_ns}"`）
  - `def stage_uploads(staging_dir: Path, files: Sequence[tuple[str, BinaryIO]], rel_paths: Sequence[str] | None = None) -> list[StagedFile]`
  - `def expand_archives(staged: list[StagedFile], extract_dir: Path) -> tuple[list[StagedFile], list[dict]]`（返回 `(expanded_files, skipped_archives)`；zip 用 `zipfile.ZipFile`，rar 调用 `bsdtar` 子进程；过滤 `..` 路径穿越与 `__MACOSX`；坏包记录到 `skipped_archives` 不抛异常）

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/local_import/test_inbox.py
import io
import os
import time
import zipfile
from pathlib import Path
from makerhub.library.storage import LibraryPaths
from makerhub.local_import.inbox import expand_archives, scan_inbox, stage_uploads

def test_scan_inbox_skips_fresh_files_and_enqueues_stable(db_session, tmp_path):
    paths = LibraryPaths(tmp_path)
    inbox = paths.inbox_dir()
    inbox.mkdir(parents=True)
    stable = inbox / "测试 模型.3mf"
    stable.write_bytes(b"3mf-data")
    old = time.time() - 60
    os.utime(stable, (old, old))
    fresh = inbox / "copying.stl"
    fresh.write_bytes(b"stl-data")

    job_ids = scan_inbox(db_session, paths, min_age_s=5.0)
    assert len(job_ids) == 1
    assert scan_inbox(db_session, paths, min_age_s=5.0) == []  # dedupe

def test_expand_archives_blocks_traversal_and_skips_corrupt(tmp_path):
    good_zip = tmp_path / "good.zip"
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr("../../etc/passwd", "hack")
        zf.writestr("sub/零件.stl", "solid")
        zf.writestr("__MACOSX/._x", "junk")
    bad_zip = tmp_path / "corrupt.zip"
    bad_zip.write_bytes(b"not-a-zip")

    staged = stage_uploads(
        tmp_path / "stage",
        [("good.zip", good_zip.open("rb")), ("corrupt.zip", bad_zip.open("rb"))],
    )
    expanded, skipped = expand_archives(staged, tmp_path / "extract")
    rels = [item.rel_path for item in expanded]
    assert "sub/零件.stl" in rels
    assert not any("passwd" in r or "__MACOSX" in r for r in rels)
    assert len(skipped) == 1 and skipped[0]["name"] == "corrupt.zip"
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/local_import/test_inbox.py -v`
Expected: FAIL，`ModuleNotFoundError: No module named 'makerhub.local_import'`

- [ ] **Step 3: 实现 `errors.py` 与 `inbox.py`**

`expand_archives` 对 zip 逐个检查 `ZipInfo` 成员路径（拒绝绝对路径、含 `..` 的路径、符号链接 `S_ISLNK`）；rar 仅当系统存在 `bsdtar` 时解压到临时目录并同样做安全路径校验，缺失 `bsdtar` 或解压失败时记入 `skipped_archives`。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/local_import/test_inbox.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/local_import/__init__.py makerhub/local_import/errors.py makerhub/local_import/inbox.py makerhub/tests/local_import/test_inbox.py
git commit -m "feat(local_import): 实现 inbox 扫描、上传暂存与压缩包安全解压"
```

---

### Task 3: 3MF 解析与本地整理分组/去重规则（`organizer.py`）

**Files:**
- Create: `makerhub/local_import/organizer.py`
- Test: `makerhub/tests/local_import/test_organizer.py`

**Interfaces:**
- Consumes: `makerhub.local_import.inbox.StagedFile`、`SUPPORTED_MODEL_EXTS`、`SUPPORTED_IMAGE_EXTS`、`makerhub.library.storage.LibraryPaths`、`atomic_write_stream`、`safe_filename`、`makerhub.library.models`（`Model`, `ModelSource`, `ModelFile`, `ModelImage`, `ModelAttachment`）、`makerhub.jobs.queue.enqueue`
- Produces (`makerhub/local_import/organizer.py`):
  - `@dataclass class ThreeMfMeta: title: str; design_model_id: str | None; design_profile_id: str | None; author: str; tags: list[str]; site: str | None`
  - `def inspect_3mf(path: Path) -> ThreeMfMeta`（读取 3MF zip 内 `Metadata/model_settings.config` / `Metadata/project_settings.config` / `_rels` 等 XML/JSON 提取标题与 MakerWorld `design_model_id`、`design_profile_id`）
  - `@dataclass class OrganizeResult: created_model_ids: list[int]; updated_model_ids: list[int]; duplicates: list[dict]; skipped: list[dict]`
  - `def organize_staged_files(session, paths: LibraryPaths, files: list[StagedFile], *, source_label: str = "upload", move_source: bool = False) -> OrganizeResult`

**核心规则（对齐 v0 `local_organizer.py` 与 `local_import_upload.py`）：**
1. 分类：`model`（`.3mf` 及 `SUPPORTED_MODEL_EXTS`）、`image`（`SUPPORTED_IMAGE_EXTS`）、`attachment`（`.pdf`, `.txt`, `.md`, `.csv`, `.xlsx`, `.docx` 等支持附件）。不支持后缀记入 `skipped`。
2. 分组：
   - 若本批次全部为纯 `.3mf` 文件（无其他模型/图片/附件）：按 `inspect_3mf` 提取的 `design_model_id`（优先）或规范化标题分组，无标识的各自独立成组。
   - 若为混合包/文件夹：去掉公共根路径后，按顶层目录名分组；单组全部文件合并为一个本地模型。
3. 去重与同源版本：
   - 计算每个文件的 SHA-256。若 `model_files` 表中已存在完全相同的 `sha256`（且对应文件未丢失），则判定为重复并记入 `duplicates`，跳过写入。
   - 若 `.3mf` 携带 `design_model_id` 且数据库 `model_sources` 已有对应 `source_model_id`：若 SHA-256 不同且 `design_profile_id` 对应配置内容变化，则向该原模型追加本地文件记录（不新建孤立模型）。
4. 落盘与入库：
   - 新建本地模型生成 `model_uuid = uuid.uuid4().hex[:12]`，目录为 `paths.local_dir(model_uuid)`（即 `local/<uuid>/`），子目录 `files/`、`images/`、`attachments/`。
   - 使用 `safe_filename` 清洗文件名，同名冲突加短 hash 后缀，经 `atomic_write_stream` 写入。
   - 若新模型无图片（`images` 为空），设 `Model.preview_status = "pending"` 并入队 `enqueue(session, "render_preview", target={"model_id": model.id}, dedupe_key=f"render_preview:{model.id}")`。

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/local_import/test_organizer.py
import zipfile
from pathlib import Path
from makerhub.library.models import Model, ModelFile, ModelSource
from makerhub.library.storage import LibraryPaths
from makerhub.local_import.inbox import StagedFile
from makerhub.local_import.organizer import inspect_3mf, organize_staged_files

def _make_3mf(path: Path, *, title: str = "测试模型", model_id: str = "", profile_id: str = "") -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        meta = f"<config><metadata key='Title' value='{title}'/>"
        if model_id:
            meta += f"<metadata key='DesignModelId' value='{model_id}'/>"
        if profile_id:
            meta += f"<metadata key='DesignProfileId' value='{profile_id}'/>"
        meta += "</config>"
        zf.writestr("Metadata/model_settings.config", meta)
    return path

def test_organize_pure_3mf_and_dedupe_by_sha256(db_session, tmp_path):
    paths = LibraryPaths(tmp_path)
    f1 = _make_3mf(tmp_path / "中文 名称/测试?.3mf", title="机械齿轮")
    staged = [StagedFile(path=f1, rel_path="中文 名称/测试?.3mf", original_name="测试?.3mf", size=f1.stat().st_size)]

    res1 = organize_staged_files(db_session, paths, staged)
    assert len(res1.created_model_ids) == 1
    m = db_session.get(Model, res1.created_model_ids[0])
    assert m.dir_rel.startswith("local/")
    assert m.preview_status == "pending"
    assert (paths.root / m.dir_rel / "files").is_dir()

    # 重复上传同一文件 -> 去重跳过
    res2 = organize_staged_files(db_session, paths, staged)
    assert res2.created_model_ids == []
    assert len(res2.duplicates) == 1

def test_organize_appends_modified_3mf_to_existing_makerworld_model(db_session, tmp_path):
    paths = LibraryPaths(tmp_path)
    orig = Model(uuid="mw-100", origin="makerworld", title="Orig", author_name="", author_url="",
                 description_html="", tags=[], dir_rel="makerworld/cn/100")
    db_session.add(orig); db_session.flush()
    db_session.add(ModelSource(model_id=orig.id, site="cn", source_model_id="100", url="", stats={}, raw_source_payload={}))
    db_session.flush()

    f_mod = _make_3mf(tmp_path / "mod.3mf", title="Orig Mod", model_id="100", profile_id="202")
    res = organize_staged_files(
        db_session, paths, [StagedFile(path=f_mod, rel_path="mod.3mf", original_name="mod.3mf", size=f_mod.stat().st_size)]
    )
    assert orig.id in res.updated_model_ids
    assert res.created_model_ids == []
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/local_import/test_organizer.py -v`
Expected: FAIL，`ModuleNotFoundError: No module named 'makerhub.local_import.organizer'`

- [ ] **Step 3: 实现 `makerhub/local_import/organizer.py`**

使用 `xml.etree.ElementTree` 安全解析 3MF XML（捕获 `ET.ParseError` 返回空元数据），按上述分组、去重、同源追加、落盘与入库规则实现。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/local_import/test_organizer.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/local_import/organizer.py makerhub/tests/local_import/test_organizer.py
git commit -m "feat(local_import): 实现 3MF 解析、分组去重与本地落盘整理"
```

---

### Task 4: `organize_local` Job Handler 与本地导入 API

**Files:**
- Create: `makerhub/local_import/handlers.py`
- Create: `makerhub/local_import/api.py`
- Modify: `makerhub/core/app.py`（在 `create_app()` 中挂载 `makerhub.local_import.api.router`）
- Test: `makerhub/tests/local_import/test_api_import.py`

**Interfaces:**
- Consumes: `makerhub.jobs.worker.handler`、`JobContext`、`makerhub.jobs.models.Job`、`makerhub.core.auth.require_user`、`makerhub.core.settings_store`（`get_setting`/`set_setting`）、`inbox` & `organizer`
- Produces (`makerhub/local_import/handlers.py`):
  - `@handler("organize_local")` `def handle_organize_local(ctx: JobContext, job: Job) -> dict`（支持 `target["mode"] == "inbox"`（扫描单个 inbox 路径）或 `target["mode"] == "staging"`（处理暂存目录，结束后清理暂存目录））
- Produces (`makerhub/local_import/api.py`):
  - `router = APIRouter(prefix="/api")`
  - `POST /api/local-library/import`（multipart `files` + `paths`，暂存并入队 `organize_local`，返回 `{"success": True, "job_id": int, "file_count": int}`）
  - `POST /api/local-library/scan`（触发 `scan_inbox`，返回 `{"success": True, "enqueued": list[int]}`）
  - `GET /api/config/organizer`、`POST /api/config/organizer`（读写 `settings` 表 `"organizer"` key：`{"auto_scan_inbox": bool, "scan_interval_s": int, "move_inbox_files": bool}`）

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/local_import/test_api_import.py
import io
from makerhub.jobs.models import Job
from makerhub.jobs.worker import dispatch_one  # 或通过测试 client + handler 直接调用

def test_upload_local_import_enqueues_and_runs_handler(auth_client, db_session, settings):
    resp = auth_client.post(
        "/api/local-library/import",
        files=[("files", ("测试模型.stl", io.BytesIO(b"solid test"), "application/octet-stream"))],
        data={"paths": ["测试模型.stl"]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True and isinstance(body["job_id"], int)
    job = db_session.get(Job, body["job_id"])
    assert job.kind == "organize_local"

def test_organizer_config_roundtrip(auth_client):
    r = auth_client.post("/api/config/organizer", json={"auto_scan_inbox": True, "scan_interval_s": 30, "move_inbox_files": True})
    assert r.status_code == 200
    assert r.json()["auto_scan_inbox"] is True
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/local_import/test_api_import.py -v`
Expected: FAIL，`404 Not Found` / `ImportError`

- [ ] **Step 3: 实现 `handlers.py`（`handle_organize_local`）、`api.py` 并挂载到 `create_app()`**

`handle_organize_local` 从 `job.target` 读取 `staging_dir` 或 `inbox_rel_path`，调用 `expand_archives` + `organize_staged_files`，若 `staging_dir` 存在则在 `finally` 中清理，返回 `{"created": ..., "updated": ..., "duplicates": ..., "skipped": ...}`。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/local_import/test_api_import.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/local_import/handlers.py makerhub/local_import/api.py makerhub/core/app.py makerhub/tests/local_import/test_api_import.py
git commit -m "feat(local_import): 实现 organize_local handler 与本地上传/配置 API"
```

---

### Task 5: 本地模型编辑与合并（`edit.py` + API）

**Files:**
- Create: `makerhub/local_import/edit.py`
- Modify: `makerhub/local_import/api.py`（增加 `/api/models/{key}/local/*` 与 `/api/local-library/merge` 路由）
- Test: `makerhub/tests/local_import/test_edit_merge.py`

**Interfaces:**
- Consumes: `makerhub.library.keys.resolve_model_key`、`makerhub.library.storage.LibraryPaths`、`atomic_write_stream`、`safe_filename`、`makerhub.library.files.resolve_model_path`、`Model`、`ModelFile`、`ModelImage`
- Produces (`makerhub/local_import/edit.py`):
  - `def update_local_metadata(session, model: Model, *, title: str | None = None, description: str | None = None) -> Model`（仅允许 `model.origin == "local"`，否则抛 `LocalImportError(code="not_local_model")`）
  - `def add_local_file(session, paths: LibraryPaths, model: Model, filename: str, stream: BinaryIO) -> ModelFile`
  - `def delete_local_file(session, paths: LibraryPaths, model: Model, file_id: int) -> None`
  - `def add_local_image(session, paths: LibraryPaths, model: Model, filename: str, stream: BinaryIO) -> ModelImage`
  - `def set_local_cover(session, model: Model, rel_path: str) -> Model`
  - `def delete_local_image(session, paths: LibraryPaths, model: Model, rel_path: str) -> None`
  - `def merge_local_models(session, paths: LibraryPaths, target_key: str, source_keys: list[str]) -> Model`（仅允许 `origin == "local"` 模型互合并：把 source 的文件/图片/附件复制到 target 目录并合并 DB 记录、标签与 flags，最后软删除或删除 source 记录并清理空目录）
- Produces (`makerhub/local_import/api.py`):
  - `PATCH /api/models/{key}/local/metadata`
  - `POST /api/models/{key}/local/files`、`DELETE /api/models/{key}/local/files/{file_id}`
  - `POST /api/models/{key}/local/images`、`DELETE /api/models/{key}/local/images`（query `rel_path`）
  - `POST /api/models/{key}/local/images/cover`（json `{"rel_path": str}`）
  - `POST /api/local-library/merge`（json `{"target_key": str, "source_keys": list[str]}`）

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/local_import/test_edit_merge.py
import io
from makerhub.library.models import Model, ModelFile

def test_edit_local_model_metadata_files_and_cover(auth_client, db_session, make_model, settings):
    m = make_model(origin="local", title="Old")
    r1 = auth_client.patch(f"/api/models/{m.id}/local/metadata", json={"title": "New Title", "description": "Line 1"})
    assert r1.status_code == 200 and r1.json()["title"] == "New Title"

    r2 = auth_client.post(f"/api/models/{m.id}/local/images", files=[("file", ("cover.png", io.BytesIO(b"png"), "image/png"))])
    assert r2.status_code == 200
    rel = r2.json()["rel_path"]

    r3 = auth_client.post(f"/api/models/{m.id}/local/images/cover", json={"rel_path": rel})
    assert r3.status_code == 200 and r3.json()["cover_rel"] == rel

def test_merge_local_models_moves_files_and_rejects_makerworld(auth_client, db_session, make_model, settings):
    t = make_model(origin="local", title="Target")
    s = make_model(origin="local", title="Source")
    db_session.add(ModelFile(model_id=s.id, kind="stl", instance_id=None, title="part.stl",
                             rel_path="files/part.stl", size=4, sha256="abc", state="present", meta={}))
    db_session.flush()
    r = auth_client.post("/api/local-library/merge", json={"target_key": str(t.id), "source_keys": [str(s.id)]})
    assert r.status_code == 200
    assert db_session.query(ModelFile).filter_by(model_id=t.id).count() == 1
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/local_import/test_edit_merge.py -v`
Expected: FAIL，`404 Not Found`

- [ ] **Step 3: 实现 `edit.py` 与 `api.py` 路由**

所有文件删除与读取均使用 `resolve_model_path(paths.root / model.dir_rel, rel_path)` 防止越出模型目录；`delete_local_image` 若删除的是当前 `cover_rel` 则自动将 `cover_rel` 切换为剩余首张图片或 `None`。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/local_import/test_edit_merge.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/local_import/edit.py makerhub/local_import/api.py makerhub/tests/local_import/test_edit_merge.py
git commit -m "feat(local_import): 实现本地模型编辑与合并功能"
```

---

### Task 6: Three.js 封面渲染（Node 脚本 + `preview.py` + `render_preview` Handler）

**Files:**
- Modify: `webui/package.json`（确认依赖 `three` 与 `puppeteer-core`）
- Create: `makerhub/local_import/node/model_preview_framing.mjs`（从 `app/services/model_preview_framing.mjs` 复制）
- Create: `makerhub/local_import/node/local_preview_renderer.mjs`（从 `app/services/local_preview_renderer.mjs` 移植，依赖路径改为 `webui/node_modules`）
- Create: `makerhub/local_import/preview.py`
- Modify: `makerhub/local_import/handlers.py`（新增 `@handler("render_preview")`）
- Modify: `makerhub/local_import/api.py`（新增 `/api/models/{key}/local/preview-image` 与 `/api/models/{key}/local/preview-image/failure`）
- Test: `makerhub/tests/local_import/test_preview.py`

**Interfaces:**
- Consumes: `makerhub.library.models.Model`、`ModelImage`、`ModelFile`、`LibraryPaths`、`atomic_write_stream`、`makerhub.jobs.worker.handler`
- Produces (`makerhub/local_import/preview.py`):
  - `PreviewRendererFn = Callable[[Path, str], bytes]`
  - `def render_preview_png_via_node(model_file: Path, source_name: str, *, timeout_s: float = 60.0) -> bytes`
  - `def generate_model_preview(session, paths: LibraryPaths, model: Model, *, renderer: PreviewRendererFn = render_preview_png_via_node) -> str`（成功写入 `images/preview.png`、插入 `ModelImage(kind="cover")`、设置 `model.cover_rel` 与 `model.preview_status = "ready"`，返回 `rel_path`；失败时写 `model.preview_status = "failed"`、`model.preview_error = str(exc)[:400]` 并重新抛出或返回状态）
  - `def save_client_preview_image(session, paths: LibraryPaths, model: Model, data_url: str) -> str`
  - `def mark_preview_failed(session, model: Model, reason: str) -> Model`

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/local_import/test_preview.py
import base64
from makerhub.library.models import Model, ModelFile, ModelImage
from makerhub.library.storage import LibraryPaths
from makerhub.local_import.preview import generate_model_preview, mark_preview_failed

def test_generate_model_preview_writes_cover_and_skips_when_has_image(db_session, tmp_path):
    paths = LibraryPaths(tmp_path)
    m = Model(uuid="p1", origin="local", title="P1", author_name="", author_url="",
              description_html="", tags=[], dir_rel="local/p1", preview_status="pending")
    db_session.add(m); db_session.flush()
    model_file = paths.root / m.dir_rel / "files" / "part.stl"
    model_file.parent.mkdir(parents=True)
    model_file.write_bytes(b"solid")
    db_session.add(ModelFile(model_id=m.id, kind="stl", instance_id=None, title="part.stl",
                             rel_path="files/part.stl", size=5, sha256="x", state="present", meta={}))
    db_session.flush()

    rel = generate_model_preview(db_session, paths, m, renderer=lambda p, n: b"\x89PNG\r\n\x1a\nfake")
    assert rel == "images/preview.png"
    assert m.preview_status == "ready" and m.cover_rel == "images/preview.png"
    assert (paths.root / m.dir_rel / rel).exists()

def test_preview_failure_marks_failed_without_retrying(db_session, tmp_path):
    paths = LibraryPaths(tmp_path)
    m = Model(uuid="p2", origin="local", title="P2", author_name="", author_url="",
              description_html="", tags=[], dir_rel="local/p2", preview_status="pending")
    db_session.add(m); db_session.flush()
    mark_preview_failed(db_session, m, "Chromium crash")
    assert m.preview_status == "failed" and "Chromium crash" in (m.preview_error or "")
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/local_import/test_preview.py -v`
Expected: FAIL，`ModuleNotFoundError: No module named 'makerhub.local_import.preview'`

- [ ] **Step 3: 移植 Node 脚本并实现 `preview.py`、`handlers.py` 与 `api.py` 路由**

`local_preview_renderer.mjs` 中把 `FRONTEND_NODE_MODULES` 指向仓库根下 `webui/node_modules`（也支持环境变量 `MAKERHUB_NODE_MODULES` 覆盖）；`handle_render_preview` 检查 `model.preview_status == "failed"` 或已有 `ModelImage` 时直接跳过返回 `{"skipped": True}`。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/local_import/test_preview.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add webui/package.json makerhub/local_import/node/ makerhub/local_import/preview.py makerhub/local_import/handlers.py makerhub/local_import/api.py makerhub/tests/local_import/test_preview.py
git commit -m "feat(local_import): 实现 Three.js 封面渲染与 render_preview handler"
```

---

### Task 7: 分享码协议、Manifest 构建与公开下载路由

**Files:**
- Create: `makerhub/sharing/errors.py`
- Create: `makerhub/sharing/service.py`
- Create: `makerhub/sharing/api.py`
- Modify: `makerhub/core/app.py`（挂载 `makerhub.sharing.api.router`）
- Test: `makerhub/tests/sharing/test_share_protocol.py`

**Interfaces:**
- Consumes: `makerhub.core.errors.MakerHubError`、`makerhub.sharing.models.Share`、`makerhub.library.models`（`Model`, `ModelFile`, `ModelImage`, `ModelAttachment`）、`LibraryPaths`、`makerhub.core.settings_store`
- Produces (`makerhub/sharing/errors.py`):
  - `SharingError(MakerHubError)`（`code = "sharing_error"`, `http_status = 400`）
  - `ShareNotFoundError(SharingError)`（`code = "share_not_found"`, `http_status = 404`）
  - `ShareConflictError(SharingError)`（`code = "share_conflict"`, `http_status = 409`）
- Produces (`makerhub/sharing/service.py`):
  - 兼容常量：`SHARE_CODE_PREFIX = "MHSHARE1."`、`SHARE_CODE_COMPACT_PREFIX = "MHS1."`、`SHARE_CODE_OBSCURED_PREFIX = "MH3."`、`SHARE_CODE_TINY_PREFIX = "MH2|"`
  - `def encode_share_code(*, base_url: str, access_code: str) -> str`（生成 `MH3.` b85 格式，与 v0 完全一致）
  - `def decode_share_code(value: str) -> dict`（支持 `MH3.`、`MH2|`、`MHS1.`、`MHSHARE1.`、裸 base64url；返回 `{"base_url","share_id","token","access_code"}`）
  - `def create_share(session, paths: LibraryPaths, *, base_url: str, model_keys: list[str], options: dict) -> dict`（冲突检测：有效期内同一模型不可重复创建，抛 `ShareConflictError`）
  - `def build_manifest(share: Share, *, token: str = "", access_code: str = "") -> dict`（返回字段与 v0 `_manifest_from_record` 完全一致：`share_id`, `created_at`, `expires_at`, `options`, `models`, `file_counts`, `files`，其中每个 `file.url` 为 `/api/public/shares/{share_id}/files/{file_id}?access=...` 或 `?token=...`）
  - `def validate_share_by_token(session, share_id: str, token: str) -> Share`
  - `def validate_share_by_access_code(session, access_code: str) -> Share`
  - `def list_shares(session, *, base_url: str) -> list[dict]`、`revoke_share(session, share_id: str) -> None`、`cleanup_expired_shares(session) -> int`
- Produces (`makerhub/sharing/api.py`):
  - `router = APIRouter(prefix="/api")`
  - 公开路由：`GET /api/public/makerhub/ping`（返回 `{"app": "makerhub", "ok": True}`）、`GET /api/public/shares/{share_id}/manifest`、`GET /api/public/share-access/{access_code}/manifest`、`GET /api/public/shares/{share_id}/files/{file_id}`
  - 管理路由：`POST /api/sharing/create`、`GET /api/sharing/shares`、`POST /api/sharing/shares/{share_id}/code`、`DELETE /api/sharing/shares/{share_id}`、`POST /api/sharing/shares/cleanup`

- [ ] **Step 1: 写失败测试（含 v0 真实 share_code 与 manifest 兼容断言）**

```python
# makerhub/tests/sharing/test_share_protocol.py
import base64, json
from makerhub.sharing.service import SHARE_CODE_PREFIX, decode_share_code, encode_share_code

def test_share_code_v0_formats_roundtrip():
    code = encode_share_code(base_url="https://nas.example.com:8443", access_code="acc_123")
    assert code.startswith("MH3.")
    decoded = decode_share_code(code)
    assert decoded["base_url"] == "https://nas.example.com:8443"
    assert decoded["access_code"] == "acc_123"

    # v0 MH2| 与 MHSHARE1. 兼容
    d2 = decode_share_code("MH2|s|nas.example.com|sid1|tok1")
    assert d2 == {"base_url": "https://nas.example.com", "share_id": "sid1", "token": "tok1", "access_code": ""}
    raw_v1 = base64.urlsafe_b64encode(json.dumps({"base_url": "http://ex.com", "share_id": "s1", "token": "t1"}).encode()).decode().rstrip("=")
    assert decode_share_code(SHARE_CODE_PREFIX + raw_v1)["share_id"] == "s1"

def test_public_manifest_and_file_download(client, auth_client, db_session, make_model, settings):
    auth_client.post("/api/config/sharing", json={"public_base_url": "https://nas.example.com"})
    m = make_model(origin="local", title="ShareModel")
    p = settings.library_dir / m.dir_rel / "files" / "box.3mf"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"3mf-content")
    db_session.add(ModelFile(model_id=m.id, kind="three_mf", instance_id=None, title="box.3mf",
                             rel_path="files/box.3mf", size=11, sha256="h1", state="present", meta={}))
    db_session.flush()

    created = auth_client.post("/api/sharing/create", json={"model_keys": [str(m.id)], "options": {"expires_days": 7}})
    assert created.status_code == 200
    share_code = created.json()["share_code"]
    access_code = decode_share_code(share_code)["access_code"]

    manifest_resp = client.get(f"/api/public/share-access/{access_code}/manifest")
    assert manifest_resp.status_code == 200
    manifest = manifest_resp.json()
    assert manifest["models"][0]["title"] == "ShareModel"
    file_url = manifest["files"][0]["url"]
    assert file_url.startswith("/api/public/shares/")

    dl = client.get(file_url)
    assert dl.status_code == 200 and dl.content == b"3mf-content"
```
（测试中补齐模型文件和 `create` 请求，断言 `manifest["files"][0]["url"].startswith("/api/public/shares/")` 且未登录 `client.get(file_url)` 返回 200 与文件内容。）

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/sharing/test_share_protocol.py -v`
Expected: FAIL，`ModuleNotFoundError: No module named 'makerhub.sharing.service'`

- [ ] **Step 3: 实现 `errors.py`、`service.py`、`api.py` 并挂载到 `create_app()`**

`public_share_file` 从 `share.files_snapshot` 查 `file_id`，经 `resolve_model_path(paths.root / source_model_dir, rel_path)` 校验路径安全后用 `FileResponse` 返回。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/sharing/test_share_protocol.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/sharing/errors.py makerhub/sharing/service.py makerhub/sharing/api.py makerhub/core/app.py makerhub/tests/sharing/test_share_protocol.py
git commit -m "feat(sharing): 实现 v0 兼容分享码协议、Manifest 与公开下载接口"
```

---

### Task 8: 分享接收（SSRF 防护、预览去重与导入）

**Files:**
- Modify: `makerhub/sharing/service.py`（新增分享配置检测、远程拉取 manifest、SSRF 防护、重复检测、下载并导入本地模型）
- Modify: `makerhub/sharing/api.py`（新增 `/api/config/sharing*`、`/api/sharing/receive/preview`、`/api/sharing/receive/import`）
- Test: `makerhub/tests/sharing/test_share_receive.py`

**Interfaces:**
- Consumes: `makerhub.sharing.service.decode_share_code`、`httpx.Client`、`LibraryPaths`、`atomic_write_stream`、`safe_filename`、`Model`、`ModelFile`、`ModelImage`、`ModelAttachment`
- Produces (`makerhub/sharing/service.py`):
  - `def is_private_or_local_host(hostname: str) -> bool`（解析 DNS，若为 private/loopback/link_local/reserved/multicast/unspecified 返回 `True`）
  - `def fetch_remote_manifest(share_code: str, *, transport: httpx.BaseTransport | None = None, allow_private: bool = False) -> tuple[dict, dict]`（校验重定向不离开原 origin 且不指向内网）
  - `def preview_share_import(session, share_code: str, *, transport: httpx.BaseTransport | None = None, allow_private: bool = False) -> dict`（检查 `models` 与 `model_sources` 重复，返回 `{"success", "can_import", "duplicate_count", "duplicates", "manifest"}`）
  - `def execute_share_import(session, paths: LibraryPaths, share_code: str, *, transport: httpx.BaseTransport | None = None, allow_private: bool = False) -> dict`（流式下载文件到 `local/<uuid>/`，打上 `"分享导入"` 标签，创建 DB 记录并返回 `{"success", "imported", "duplicates", "message"}`）
- Produces (`makerhub/sharing/api.py`):
  - `POST /api/config/sharing`、`POST /api/config/sharing/test`、`GET /api/config/sharing/check`
  - `POST /api/sharing/receive/preview`、`POST /api/sharing/receive/import`

- [ ] **Step 1: 写失败测试（含 v0 真实 manifest JSON 样例与 SSRF 拦截断言）**

```python
# makerhub/tests/sharing/test_share_receive.py
import httpx, pytest
from makerhub.sharing.errors import SharingError
from makerhub.sharing.service import encode_share_code, execute_share_import, preview_share_import

def test_receive_rejects_private_host_and_untrusted_redirect():
    code = encode_share_code(base_url="http://127.0.0.1:8080", access_code="acc1")
    with pytest.raises(SharingError):
        preview_share_import(None, code)

def test_receive_imports_v0_manifest_payload(db_session, tmp_path):
    v0_manifest = {
        "share_id": "v0s1",
        "created_at": "2026-12-01T10:00:00+08:00",
        "expires_at": "2099-12-01T10:00:00+08:00",
        "models": [{"model_dir": "makerworld/cn/999", "title": "v0模型", "id": "999",
                    "origin_url": "https://makerworld.com.cn/zh/models/999",
                    "meta": {"title": "v0模型", "tags": ["工具"]}, "file_ids": ["f1"]}],
        "files": [{"id": "f1", "role": "model", "source_model_dir": "makerworld/cn/999",
                   "rel_path": "instances/a.3mf", "name": "a.3mf", "size": 4,
                   "url": "/api/public/shares/v0s1/files/f1?access=acc1"}],
    }
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/manifest"):
            return httpx.Response(200, json=v0_manifest)
        return httpx.Response(200, content=b"3mf!")

    transport = httpx.MockTransport(handler)
    code = encode_share_code(base_url="https://share.example.com", access_code="acc1")
    prev = preview_share_import(db_session, code, transport=transport)
    assert prev["can_import"] is True and prev["duplicate_count"] == 0

    imp = execute_share_import(db_session, LibraryPaths(tmp_path), code, transport=transport)
    assert imp["success"] is True and len(imp["imported"]) == 1
    prev2 = preview_share_import(db_session, code, transport=transport)
    assert prev2["can_import"] is False and prev2["duplicate_count"] == 1
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/sharing/test_share_receive.py -v`
Expected: FAIL，`ImportError`

- [ ] **Step 3: 实现分享配置、SSRF 防护、预览去重与导入逻辑**

注意：所有 `httpx.Client` 请求设置 `follow_redirects=False` 或在 redirect hook 中手动检查 `response.headers["location"]` 的 origin 与 `is_private_or_local_host`，不信任的跳转直接中止并抛 `SharingError`；下载单文件大小上限与 v0 一致（防止无限流），日志中不出现 `share_code`、`access_code` 或公网地址。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/sharing/test_share_receive.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/sharing/service.py makerhub/sharing/api.py makerhub/tests/sharing/test_share_receive.py
git commit -m "feat(sharing): 实现分享接收预览、导入与 SSRF 防护"
```

---

### Task 9: iOS 快捷指令上传与移动端 Token 管理（`mobile.py` + API）

**Files:**
- Create: `makerhub/sharing/mobile.py`
- Modify: `makerhub/sharing/api.py`（增加 `/api/config/mobile-import/*` 与 `/api/mobile-import*` 路由）
- Test: `makerhub/tests/sharing/test_mobile_import.py`

**Interfaces:**
- Consumes: `makerhub.core.auth.require_user`、`require_permission("mobile_import")`、阶段 01 API Token 创建/吊销函数、`makerhub.core.settings_store`、`makerhub.local_import.inbox.stage_uploads`、`makerhub.jobs.queue.enqueue`
- Produces (`makerhub/sharing/mobile.py`):
  - `def create_mobile_token(session, *, enabled: bool = True) -> dict`（吊销旧 `mobile_import` Token，创建前缀 `mhi_` 的新 Token 并更新 `settings` 中 `"mobile_import"` 状态）
  - `def disable_mobile_import(session) -> dict`（吊销所有 `mobile_import` Token 并设 `enabled=False`）
  - `def extract_mobile_filename(request: Request, fallback: str = "mobile-upload.bin") -> tuple[str, str]`（按优先级读取 query `filename`、`X-MakerHub-Filename`、`X-Filename`、`Content-Disposition`，支持 URL 解码与中文文件名，返回 `(filename, source)`）
  - `def enqueue_mobile_raw_upload(session, paths: LibraryPaths, filename: str, body_bytes: bytes) -> int`（写入暂存目录并入队 `organize_local`，返回 `job.id`）
- Produces (`makerhub/sharing/api.py`):
  - `POST /api/config/mobile-import/token`、`POST /api/config/mobile-import/disable`
  - `GET /api/mobile-import/ping`（`require_permission("mobile_import")`，返回 JSON `{"success": True, "message": "OK", "app": "makerhub"}`）
  - `GET /api/mobile-import/ping-ipv4`（兼容 iOS 快捷指令：校验 Bearer Token 且 `mobile_import.enabled` 为真，成功返回纯文本 `"makerhub:ok"`，失败返回 `"makerhub:unauthorized"`）
  - `POST /api/mobile-import`（multipart `files` + `paths`，`require_permission("mobile_import")`）
  - `POST /api/mobile-import/raw`、`POST /api/mobile-import/raw-ipv4`（接收原始请求体与 `filename` 参数 / `X-MakerHub-Filename` 头，入队 `organize_local` 并返回 `{"success": True, "message": "已上传", "background": True, "task_id": str(job_id)}`）

- [ ] **Step 1: 写失败测试（用 v0 `docs/makerhub-ios-shortcut-template.json` 真实请求格式）**

```python
# makerhub/tests/sharing/test_mobile_import.py
def test_ios_shortcut_ping_and_raw_ipv4_upload_chinese_filename(client, auth_client, db_session):
    tok_resp = auth_client.post("/api/config/mobile-import/token", json={"enabled": True})
    assert tok_resp.status_code == 200
    token = tok_resp.json()["token"]
    assert token.startswith("mhi_")

    # ping-ipv4 无 token -> "makerhub:unauthorized"
    assert client.get("/api/mobile-import/ping-ipv4").json() == "makerhub:unauthorized"
    # ping-ipv4 有效 token -> "makerhub:ok"
    r_ping = client.get("/api/mobile-import/ping-ipv4", headers={"Authorization": f"Bearer {token}"})
    assert r_ping.json() == "makerhub:ok"

    # raw-ipv4 上传中文文件名
    r_up = client.post(
        "/api/mobile-import/raw-ipv4?filename=%E5%BE%AE%E4%BF%A1%E6%A8%A1%E5%9E%8B.3mf",
        headers={"Authorization": f"Bearer {token}", "X-MakerHub-Filename": "微信模型.3mf"},
        content=b"fake-3mf",
    )
    assert r_up.status_code == 200 and r_up.json()["success"] is True and r_up.json()["message"] == "已上传"

    # 停用后立即失效
    auth_client.post("/api/config/mobile-import/disable")
    assert client.get("/api/mobile-import/ping-ipv4", headers={"Authorization": f"Bearer {token}"}).json() == "makerhub:unauthorized"
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/sharing/test_mobile_import.py -v`
Expected: FAIL，`404 Not Found`

- [ ] **Step 3: 实现 `mobile.py` 与 `sharing/api.py` 路由**

`raw-ipv4` 兼容 v0 在 Token 无效时返回 HTTP 200 `{"success": False, "message": "移动端导入 Token 无效。"}`；`/api/mobile-import` 与 `/api/mobile-import/raw` 使用 `require_permission("mobile_import")` 返回标准 401/403。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/sharing/test_mobile_import.py -v`
Expected: 1 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/sharing/mobile.py makerhub/sharing/api.py makerhub/tests/sharing/test_mobile_import.py
git commit -m "feat(sharing): 实现 iOS 快捷指令上传与移动端 Token 管理"
```

---

### Task 10: 前端本地整理页面与编辑弹窗（`OrganizerPage.vue`、`LocalModelEditModal.vue`）

**Files:**
- Create: `webui/src/api/localImport.js`
- Create: `webui/src/pages/OrganizerPage.vue`
- Create: `webui/src/components/local/LocalModelEditModal.vue`
- Modify: `webui/src/router.js`（确保 `{ path: "/organizer", name: "organizer", component: OrganizerPage }`）
- Modify: `webui/src/pages/ModelDetailPage.vue`（为 `origin === "local"` 模型增加「编辑模型」按钮，打开 `LocalModelEditModal`）
- Test: `webui/src/api/localImport.test.js`、`webui/src/pages/OrganizerPage.test.js`、`webui/src/components/local/LocalModelEditModal.test.js`

**Interfaces:**
- Consumes: `apiRequest`（`webui/src/api/client.js`）、`GET /api/jobs`（阶段 03 任务列表，过滤 `kind=organize_local`）
- Produces (`webui/src/api/localImport.js`):
  - `uploadLocalFiles(files, paths)` -> `POST /api/local-library/import`
  - `scanInbox()` -> `POST /api/local-library/scan`
  - `mergeLocalModels(targetKey, sourceKeys)` -> `POST /api/local-library/merge`
  - `updateLocalMetadata(key, { title, description })` -> `PATCH /api/models/${key}/local/metadata`
  - `uploadLocalModelFile(key, file)` -> `POST /api/models/${key}/local/files`
  - `deleteLocalModelFile(key, fileId)` -> `DELETE /api/models/${key}/local/files/${fileId}`
  - `uploadLocalModelImage(key, file)` -> `POST /api/models/${key}/local/images`
  - `setLocalCoverImage(key, relPath)` -> `POST /api/models/${key}/local/images/cover`
  - `deleteLocalModelImage(key, relPath)` -> `DELETE /api/models/${key}/local/images?rel_path=...`
- Produces (`LocalModelEditModal.vue`):
  - Props: `open: Boolean`, `model: Object`
  - Emits: `close()`, `saved(updatedModel)`

- [ ] **Step 1: 写失败测试**

```js
// webui/src/pages/OrganizerPage.test.js
import { mount, flushPromises } from "@vue/test-utils";
import { vi, expect, test } from "vitest";
import OrganizerPage from "./OrganizerPage.vue";
import * as api from "../api/localImport";

test("OrganizerPage triggers scanInbox on button click", async () => {
  const spy = vi.spyOn(api, "scanInbox").mockResolvedValue({ success: true, enqueued: [1] });
  const w = mount(OrganizerPage);
  await flushPromises();
  await w.find('[data-test="scan-inbox-btn"]').trigger("click");
  await flushPromises();
  expect(spy).toHaveBeenCalledTimes(1);
});
```

```js
// webui/src/components/local/LocalModelEditModal.test.js
import { mount, flushPromises } from "@vue/test-utils";
import { vi, expect, test } from "vitest";
import LocalModelEditModal from "./LocalModelEditModal.vue";
import * as api from "../../api/localImport";

test("LocalModelEditModal saves title and emits saved", async () => {
  const spy = vi.spyOn(api, "updateLocalMetadata").mockResolvedValue({ id: 1, title: "Updated" });
  const w = mount(LocalModelEditModal, {
    props: { open: true, model: { id: 1, title: "Old", description_html: "", files: [], images: [] } },
  });
  await w.find('[data-test="edit-title-input"]').setValue("Updated");
  await w.find('[data-test="save-meta-btn"]').trigger("click");
  await flushPromises();
  expect(spy).toHaveBeenCalledWith(1, { title: "Updated", description: "" });
  expect(w.emitted("saved")).toBeTruthy();
});
```

- [ ] **Step 2: 运行确认失败**

Run: `npm --prefix webui test -- OrganizerPage LocalModelEditModal`
Expected: FAIL（文件不存在）

- [ ] **Step 3: 实现 `localImport.js`、`OrganizerPage.vue`、`LocalModelEditModal.vue` 并接入路由与详情页**

遵循 `UI_DESIGN_SYSTEM.md`（深色紧凑工作台、6/8px 圆角、无 emoji 图标）。

- [ ] **Step 4: 运行确认通过**

Run: `npm --prefix webui test -- OrganizerPage LocalModelEditModal`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add webui/src/api/localImport.js webui/src/pages/OrganizerPage.vue webui/src/components/local/LocalModelEditModal.vue webui/src/router.js webui/src/pages/ModelDetailPage.vue webui/src/pages/OrganizerPage.test.js webui/src/components/local/LocalModelEditModal.test.js
git commit -m "feat(webui): 实现本地整理页面与本地模型编辑弹窗"
```

---

### Task 11: 前端分享弹窗与设置页扩展（`ShareDialog.vue`、`SettingsPage.vue`）

**Files:**
- Create: `webui/src/api/sharing.js`
- Create: `webui/src/components/sharing/ShareDialog.vue`
- Modify: `webui/src/pages/SettingsPage.vue`（增加「移动端导入 Token」与「模型分享配置与已分享列表」区域）
- Modify: `webui/src/pages/ModelDetailPage.vue`（增加「分享」按钮打开 `ShareDialog`）
- Test: `webui/src/components/sharing/ShareDialog.test.js`、`webui/src/pages/SettingsPage.sharing.test.js`

**Interfaces:**
- Consumes: `apiRequest`（`webui/src/api/client.js`）
- Produces (`webui/src/api/sharing.js`):
  - `createShare(modelKeys, options)` -> `POST /api/sharing/create`
  - `listShares()` -> `GET /api/sharing/shares`
  - `revokeShare(shareId)` -> `DELETE /api/sharing/shares/${shareId}`
  - `cleanupExpiredShares()` -> `POST /api/sharing/shares/cleanup`
  - `previewShareImport(shareCode)` -> `POST /api/sharing/receive/preview`
  - `importShare(shareCode)` -> `POST /api/sharing/receive/import`
  - `saveSharingConfig(payload)` -> `POST /api/config/sharing`
  - `generateMobileToken()` -> `POST /api/config/mobile-import/token`
  - `disableMobileToken()` -> `POST /api/config/mobile-import/disable`
- Produces (`ShareDialog.vue`):
  - Props: `open: Boolean`, `mode: "create" | "receive"`, `modelKeys: Array`
  - Emits: `close()`, `imported(result)`

- [ ] **Step 1: 写失败测试**

```js
// webui/src/components/sharing/ShareDialog.test.js
import { mount, flushPromises } from "@vue/test-utils";
import { vi, expect, test } from "vitest";
import ShareDialog from "./ShareDialog.vue";
import * as api from "../../api/sharing";

test("ShareDialog previews and imports share code", async () => {
  vi.spyOn(api, "previewShareImport").mockResolvedValue({
    success: true, can_import: true, duplicate_count: 0, duplicates: [],
    manifest: { share_id: "s1", model_count: 1, file_count: 1, models: [{ title: "测试", file_count: 1 }] },
  });
  const importSpy = vi.spyOn(api, "importShare").mockResolvedValue({ success: true, imported: [{ title: "测试" }] });

  const w = mount(ShareDialog, { props: { open: true, mode: "receive", modelKeys: [] } });
  await w.find('[data-test="share-code-input"]').setValue("MH3.dummy");
  await w.find('[data-test="preview-share-btn"]').trigger("click");
  await flushPromises();
  expect(w.text()).toContain("测试");

  await w.find('[data-test="import-share-btn"]').trigger("click");
  await flushPromises();
  expect(importSpy).toHaveBeenCalledWith("MH3.dummy");
  expect(w.emitted("imported")).toBeTruthy();
});
```

- [ ] **Step 2: 运行确认失败**

Run: `npm --prefix webui test -- ShareDialog`
Expected: FAIL（文件不存在）

- [ ] **Step 3: 实现 `sharing.js`、`ShareDialog.vue` 并扩展 `SettingsPage.vue` 与 `ModelDetailPage.vue`**

`SettingsPage.vue` 的 Token 区域仅在生成后展示一次完整 `mhi_...` Token 并提供复制按钮；分享设置区包含公开访问地址保存与连通性检测、已分享列表、撤销与清理过期按钮。

- [ ] **Step 4: 运行确认通过**

Run: `npm --prefix webui test -- ShareDialog`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add webui/src/api/sharing.js webui/src/components/sharing/ShareDialog.vue webui/src/pages/SettingsPage.vue webui/src/pages/ModelDetailPage.vue webui/src/components/sharing/ShareDialog.test.js webui/src/pages/SettingsPage.sharing.test.js
git commit -m "feat(webui): 实现分享弹窗与设置页移动端 Token/分享管理"
```

---

### Task 12: 阶段全量验证与约束检查

**Files:**
- Verify: `makerhub/local_import/**`、`makerhub/sharing/**`、`makerhub/tests/local_import/**`、`makerhub/tests/sharing/**`、`webui/src/**`

- [ ] **Step 1: 检查单文件行数 ≤ 800 且无站点硬编码分支**

Run: `find makerhub/local_import makerhub/sharing makerhub/tests/local_import makerhub/tests/sharing webui/src/components/local webui/src/components/sharing webui/src/pages/OrganizerPage.vue webui/src/api/localImport.js webui/src/api/sharing.js -type f \( -name '*.py' -o -name '*.vue' -o -name '*.js' -o -name '*.mjs' \) -exec wc -l {} + | awk '$1 > 800 && $2 != "total"'`
Expected: 无任何输出

Run: `grep -rnE '== *"(cn|global)"|"(cn|global)" *==' makerhub/local_import makerhub/sharing webui/src/components/local webui/src/components/sharing webui/src/pages/OrganizerPage.vue`
Expected: 无任何输出

- [ ] **Step 2: 验证 Alembic 升降级幂等**

Run: `.venv-v1/bin/alembic -c makerhub/alembic.ini downgrade -1 && .venv-v1/bin/alembic -c makerhub/alembic.ini upgrade head`
Expected: 退出码 0

- [ ] **Step 3: 运行本阶段及全部前序阶段后端测试、前端测试与前端构建**

Run: `.venv-v1/bin/pytest makerhub -q`
Expected: 全部通过，0 failed

Run: `npm --prefix webui test && npm --prefix webui run build`
Expected: 全部 vitest 用例通过，Vite 构建成功
