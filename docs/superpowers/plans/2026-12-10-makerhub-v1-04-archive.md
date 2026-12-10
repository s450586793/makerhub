# MakerHub v1 阶段 04：归档（archive）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 交付 library 全部表与文件存储、MakerWorld 解析器移植、普通 HTTP 优先的元数据抓取、`archive_model` / `discover_batch` / `download_3mf` 三个 job handler、3MF 额度与节奏控制、基于 `model_files.state` 的缺失 3MF 视图，以及路径与参数兼容 v0 的 `POST /api/archive`。

**Architecture:** 配合总计划 `2026-12-10-makerhub-v1-00-master.md` 执行（目录结构与跨阶段接口 A–F 以总计划为准）。`makerhub/library` 负责表、落盘与 upsert（接口 F）；`makerhub/archive` 内部分层：`parsers/`（纯函数，无 IO）→ `fetch.py`（`plain_get_*` 优先，被拒再降级 `BrowserGateway`）/ `assets.py`（httpx 流式下载静态资源与 3MF 签名直链）→ `pipeline.py` / `three_mf.py` / `discovery.py`（编排）→ `handlers.py`（注册到 jobs）→ `api.py`。额度与节奏放在关系表里，用行锁保证多 worker 串行，额度用尽时以 `Deferred` 推迟到上海时间次日零点，不消耗 attempts。

**Tech Stack:** Python 3.12、SQLAlchemy 2.0 + Alembic、psycopg 3、httpx（含 `MockTransport` 测试）、BeautifulSoup4、pytest + pgserver；Vue 3 + vitest + @vue/test-utils。

**Spec:** [docs/superpowers/specs/2026-12-10-makerhub-v1-rewrite-design.md](../specs/2026-12-10-makerhub-v1-rewrite-design.md)

## Global Constraints

- 所有工作在 `v1` 分支；`app/`、`frontend/`、`tests/`（v0）只读，可复制代码到新位置，不得修改。
- 单文件 ≤ 800 行（含测试文件）；v0 `discovery.py`（2941 行）/ `archive.py`（2817 行）只能挑选移植，不得整体搬运。
- 业务代码（含 `archive/parsers/`）禁止 `if site == "cn"` / `== "global"` 类分支；站点识别只能遍历 `all_sites()` 比对 `SiteProfile.web_origin` 的 host。
- 禁止任何自动解验证码/自动点击逻辑；3MF 遇到验证只抛 `VerificationRequired`，由阶段 05 卡片处理。
- 所有对外错误带 `code`；不得兜底成「服务不可用」。
- 禁止 JSON blob 运行状态：额度、节奏、文件状态都用关系表列。
- 写文件只能经 `atomic_write_stream`（同目录 `.<name>.tmp-<uuid>`，`fsync` 后 `os.replace`）。
- 日志与 API 响应不得含 Cookie、Token、签名 URL 查询串；记录 URL 一律经 `makerhub.core.redact.redact()`。
- 存储 UTC `timestamptz`；3MF 每日额度按 `Asia/Shanghai` 自然日计算（v0 `china_now()` 行为）。
- 元数据普通 HTTP 优先：先 `plain_get_json` / `plain_get_html`，仅在 `AuthExpired`、`VerificationRequired`、`CloudflareChallenge`、HTTP 403 时降级 `BrowserGateway`。
- handler 门禁：`archive_model`、`discover_batch` 用 `requires=("browse",)`；`download_3mf` 用 `requires=("three_mf",)`。
- 3MF 必须保留每日额度（`SiteProfile.three_mf_daily_quota`，`<= 0` 表示不限）、最小间隔（`SiteProfile.three_mf_min_interval_s`，实际间隔乘随机系数 1.0–1.5）与单站点串行授权。
- `POST /api/archive` 请求体字段保持 v0：`url: str`、`preview_token: str = ""`、`create_subscription: bool = False`、`subscription_name: str = ""`；权限 `archive_write`。
- 新目录规范：`makerworld/<site>/<source_model_id>/{images,files,attachments}/`，文件名保留可读原名、去非法字符，同名冲突加 8 位短 hash 后缀。
- Commit 信息中文，`类型: 描述`；运行命令：`.venv-v1/bin/pytest makerhub -q`、`npm --prefix webui test`、`npm --prefix webui run build`。

## Review Focus

- **文件名含中文、空格、`/`、`..`、超长或两个配置同名**：落盘名合法、保留中文、不越出模型目录、不覆盖别的配置的文件 → Task 2 `test_safe_filename_*`、`test_unique_child_path_*`。
- **普通 HTTP 返回 200 但内容是 Cloudflare 页，或返回 403**：必须降级到浏览器网关而不是解析失败；`NotFound`/`NetworkError`/`ProxyError` 不降级、原样上抛（避免把网络问题变成浏览器负载）→ Task 6 `test_html_cloudflare_body_falls_back`、`test_network_error_does_not_fall_back`。
- **3MF 下载中 worker 重启 / 文件已存在 / 重复入队**：已 present 且文件存在的配置不再预留额度、不再授权；同一配置只存在一个活动 job → Task 9 `test_present_file_skips_without_quota`、Task 8 `test_rearchive_does_not_duplicate_3mf_jobs`。
- **夜里额度用尽**：job 推迟到上海时间次日 00:00（UTC 16:00），不算失败、不增加 attempts、不触发门禁 → Task 7 `test_quota_exhausted_defers_to_shanghai_midnight`。
- **批量发现数量与源端总数不一致**：已发现的照常入队，结果 `complete=False` 并带 `expected_total`，不报错、不标记任何删除 → Task 10 `test_discovery_incomplete_is_reported_not_failed`。

---

## 文件结构（本阶段新增）

```text
makerhub/library/models.py         # Model/ModelSource/ModelFile/ModelImage/ModelAttachment/Comment
makerhub/library/storage.py        # LibraryPaths, safe_filename, unique_child_path, atomic_write_stream
makerhub/library/repository.py     # SourceModel, upsert_source_model, add_file, add_image, add_attachment, get_source
makerhub/alembic/versions/0004_library.py
makerhub/alembic/versions/0005_archive_quota.py
makerhub/archive/__init__.py
makerhub/archive/parsers/{__init__,common,model,listing,comments,design}.py
makerhub/archive/fetch.py          # MakerWorldFetcher：plain 优先 + 网关降级
makerhub/archive/assets.py         # httpx 流式下载 → atomic_write_stream
makerhub/archive/models.py         # three_mf_quota_usage, three_mf_pacing（总计划未列，见 interface_changes）
makerhub/archive/quota.py          # 额度预留、节奏槽位、QuotaExhausted/PacingDeferred
makerhub/archive/pipeline.py       # archive_model 编排
makerhub/archive/three_mf.py       # 3MF 校验 + download_3mf 编排
makerhub/archive/discovery.py      # 作者页/收藏夹/合集发现
makerhub/archive/missing.py        # 缺失 3MF 视图与重试/取消
makerhub/archive/service.py        # enqueue_archive（POST /api/archive 与阶段 07/08 复用）
makerhub/archive/handlers.py       # 三个 handler 注册
makerhub/archive/api.py            # router
makerhub/tests/archive/{fakes.py,fixtures/*,test_*.py}
makerhub/tests/library/test_*.py
webui/src/api/archive.js
webui/src/components/archive/{ArchiveSubmitForm.vue,MissingThreeMfPanel.vue}
webui/src/components/archive/__tests__/*.spec.js
```

## 本阶段约定（所有任务共用）

- 测试数据库：使用阶段 01 `makerhub/tests/conftest.py` 提供的数据库 fixture（下文记作 `db_session`：已执行 `alembic upgrade head`、每个测试回滚）与 `session_factory`（返回 `ContextManager[Session]`）。若阶段 01 名称不同，以实际名称替换，不新造第二套。
- 文件根：`makerhub/tests/archive/conftest.py` 与 `makerhub/tests/library/conftest.py` 各放一个 autouse fixture，用 `override_settings(library_dir=tmp_path)` 把数据根指向当前测试的 `tmp_path`。
- jobs 导入：`enqueue`、`handler`、`cancel`、`JobContext` 按阶段 03 实际模块导入（预期 `makerhub.jobs.queue`；`Job` 在 `makerhub.jobs.models`）。下文代码块按此书写，名称不同时只改 import。
- 外部依赖替身集中在 `makerhub/tests/archive/fakes.py`：
  - `FakeGateway`：实现 `fetch_page / fetch_api / authorize_3mf`，构造参数 `pages: dict[str, PageResult | Exception]`、`apis: dict[str, Any | Exception]`、`authorizations: list[ThreeMfAuthorization | Exception]`（按调用顺序弹出），记录 `calls: list[tuple[str, ...]]`。
  - `install_plain(monkeypatch, json: dict[str, Any | Exception], html: dict[str, PageResult | Exception])`：替换 `makerhub.archive.fetch.plain_get_json` / `plain_get_html`；未登记的 key 抛 `NotFound`。
  - `asset_transport(routes: dict[str, httpx.Response | Exception]) -> httpx.MockTransport`。
  - `make_ctx(session_factory, gateway) -> JobContext`。
- 夹具 `makerhub/tests/archive/fixtures/`：从 v0 `tests/test_makerworld_parser_*.py`、`tests/test_comment_replies.py`、`tests/test_batch_discovery.py`、`tests/test_profile_details.py`、`tests/test_crowdfunding_archive.py`、`tests/test_model_license.py` 中的内联载荷复制并脱敏，存为：`design_basic.json`（id `2416065`，2 个实例 `101`/`102`，`designExtension.design_pictures` 3 张、`design_guide` 1 个、`design_bom` 1 个）、`design_crowdfunding.json`（`crowdfundingInfo.projectId > 0`）、`design_ppo.json`（license 含 `SDFL-PPO`）、`model_page.html`（含 `__NEXT_DATA__`）、`cloudflare.html`、`not_found.html`、`comments_p1.json`/`comments_p2.json`（共 23 条根评论，其中 1 条 `replyCount=3` 只带 1 条回复）、`replies_c1.json`、`author_profile.json`（handle → uid `9001`）、`author_hits_p1.json`/`author_hits_p2.json`（total 25）、`collection_hits.json`（total 7，返回 5）。不得含真实 Cookie/Token。
- dedupe key（全阶段唯一来源 `makerhub/archive/service.py`）：
  - `archive_dedupe_key(site, source_model_id) -> f"archive:{site}:{source_model_id}"`
  - `three_mf_dedupe_key(site, source_model_id, instance_id) -> f"3mf:{site}:{source_model_id}:{instance_id}"`
  - `discover_dedupe_key(url) -> f"discover:{normalize_source_url(url)}"`
- MakerWorld 服务路径（两站相同，非站点差异，常量放在使用它的模块顶部）；传给 `plain_get_json(site, path)` / `gateway.fetch_api(site, path)` 的 `path` 不含 `/api` 前缀，由阶段 02 按 `SiteProfile` 拼接：
  - 设计：`/v1/design-service/design/{id}`
  - 评论：`/v1/comment-service/commentandrating?designId={id}&offset={offset}&limit=20&type=0&sort=0`
  - 回复：`/v1/comment-service/comment/{cid}/reply?offset=0&limit=50`（评分类评论用 `/rating/{cid}/reply`）
  - 作者 uid：`/v1/design-service/profile/{handle}`
  - 作者上传：`/v1/design-service/published/{uid}/design?offset={offset}&limit=20`
  - 收藏夹详情：`/v1/design-service/favorites/{collection_id}/designs?offset={offset}&limit=20`
  - 默认收藏夹：`/v1/design-service/favorites/designs/{uid}?offset={offset}&limit=20`
- 模型页规范 URL：`f"{site.web_origin}/zh/models/{id}"`（v0 `normalize_model_url` 对两站都用 `/zh/`）。

---

### Task 1: library 表与 Alembic 迁移

**Files:**
- Create: `makerhub/library/__init__.py`、`makerhub/library/models.py`
- Create: `makerhub/alembic/versions/0004_library.py`（`down_revision` = 执行时 `alembic heads` 输出的阶段 03 revision）
- Test: `makerhub/tests/library/test_models.py`

**Interfaces:**
- Consumes: `makerhub.core.db.Base`、`get_engine()`
- Produces（`makerhub/library/models.py`，ORM 类名即后续任务使用的名字）：
  - `Model`：`id: int pk`、`uuid: str unique`、`origin: str`（`"makerworld"|"local"`）、`title: str`、`author_name: str`、`author_url: str`、`author_avatar_rel: str | None`、`description_html: str`、`tags: list[str]`（`ARRAY(Text)`）、`favorite: bool=False`、`printed: bool=False`、`deleted_at: datetime | None`、`dir_rel: str unique`、`cover_rel: str | None`、`created_at`、`updated_at`
  - `ModelSource`：`id`、`model_id fk(models.id, ondelete=CASCADE)`、`site: str`、`source_model_id: str`、`url: str`、`stats: dict`（jsonb，源端快照，非运行状态）、`published_at: datetime | None`、`raw_source_payload: dict`（jsonb）、`source_deleted: bool=False`、`source_deleted_at: datetime | None`、`three_mf_skip_reason: str | None`（`"crowdfunding"|"license"|"source_deleted"`）、`last_fetched_at: datetime | None`；`UniqueConstraint(site, source_model_id)`
  - `ModelFile`：`id`、`model_id fk`、`kind: str`（`"three_mf"|"stl"|"other"`）、`instance_id: str | None`、`title: str`、`rel_path: str`、`size: int`（BigInteger）、`sha256: str`、`state: str`（`CheckConstraint state in ('present','missing','verification_required')`）、`meta: dict`（jsonb：打印配置详情）、`last_error_code: str | None`、`created_at`、`updated_at`；唯一索引 `(model_id, kind, instance_id) WHERE instance_id IS NOT NULL`；索引 `(kind, state)`
  - `ModelImage`：`id`、`model_id fk`、`kind: str`（`"cover"|"design"|"summary"|"instance"`）、`instance_id: str | None`、`rel_path: str`、`source_url: str`、`position: int`、`size: int`、`sha256: str`；`UniqueConstraint(model_id, rel_path)`
  - `ModelAttachment`：`id`、`model_id fk`、`category: str`（`"guide"|"bom"|"other"`）、`name: str`、`rel_path: str`、`source_url: str`、`size: int`、`sha256: str`、`state: str`（`'present'|'missing'`）；`UniqueConstraint(model_id, rel_path)`
  - `Comment`：`id`、`model_id fk`、`source_comment_id: str`、`parent_source_id: str | None`、`author_name: str`、`author_avatar_url: str`、`content: str`、`commented_at: datetime | None`、`like_count: int`、`images: list[str]`（jsonb）、`is_rating: bool`、`rating: int | None`；`UniqueConstraint(model_id, source_comment_id)`

- [ ] **Step 1: 写失败测试**

```python
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
import pytest
from makerhub.core.db import get_engine
from makerhub.library.models import Model, ModelSource, ModelFile

def test_library_tables_exist():
    names = set(inspect(get_engine()).get_table_names())
    assert {"models", "model_sources", "model_files", "model_images",
            "model_attachments", "comments"} <= names

def _model(db_session, uuid="u1"):
    m = Model(uuid=uuid, origin="makerworld", title="T", author_name="", author_url="",
              description_html="", tags=[], dir_rel=f"makerworld/cn/{uuid}")
    db_session.add(m); db_session.flush(); return m

def test_source_unique_per_site(db_session):
    m = _model(db_session)
    db_session.add(ModelSource(model_id=m.id, site="cn", source_model_id="1", url="u", stats={}, raw_source_payload={}))
    db_session.flush()
    db_session.add(ModelSource(model_id=m.id, site="cn", source_model_id="1", url="u", stats={}, raw_source_payload={}))
    with pytest.raises(IntegrityError):
        db_session.flush()

def test_file_state_check_constraint(db_session):
    m = _model(db_session, "u2")
    db_session.add(ModelFile(model_id=m.id, kind="three_mf", instance_id="9", title="", rel_path="files/a.3mf",
                             size=0, sha256="", state="bogus", meta={}))
    with pytest.raises(IntegrityError):
        db_session.flush()
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_models.py -v`
Expected: FAIL，`ModuleNotFoundError: makerhub.library.models`

- [ ] **Step 3: 实现 `makerhub/library/models.py` 与 `0004_library.py`**

按上方 Interfaces 定义 ORM（SQLAlchemy 2 `Mapped[...]` 风格）；迁移手写 `op.create_table`，包含部分唯一索引 `postgresql_where=sa.text("instance_id IS NOT NULL")` 与 CheckConstraint；`downgrade()` 逆序 drop。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_models.py -v`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/library/__init__.py makerhub/library/models.py makerhub/alembic/versions/0004_library.py makerhub/tests/library/test_models.py
git commit -m "feat: 新增 library 模型库表与迁移"
```

---

### Task 2: 文件存储工具（LibraryPaths / safe_filename / atomic_write_stream）

**Files:**
- Create: `makerhub/library/storage.py`
- Test: `makerhub/tests/library/test_storage.py`

**Interfaces:**
- Consumes: `makerhub.sites.profiles.SiteKey`
- Produces（`makerhub/library/storage.py`）：
  - `class LibraryPaths: __init__(self, root: Path)`；`makerworld_dir(site: SiteKey, source_model_id: str) -> Path`（`root/"makerworld"/site/id`，`id` 不匹配 `^[A-Za-z0-9_-]{1,64}$` 时 `ValueError`）；`local_dir(model_uuid: str) -> Path`（`root/"local"/uuid`，需是合法 UUID）；`inbox_dir() -> Path`（`root/"inbox"`）；`rel(path: Path) -> str`（相对 root 的 posix 路径，路径不在 root 下抛 `ValueError`）；`abs(rel_path: str) -> Path`（拼回并校验不越出 root）
  - `safe_filename(name: str) -> str`
  - `unique_child_path(directory: Path, filename: str, *, salt: str) -> Path`
  - `atomic_write_stream(dest: Path, chunks: Iterable[bytes]) -> tuple[int, str]`

规则（spec §5.7 + 总计划 Global Constraints）：
- `safe_filename`：`<>:"/\|?*` 与 `\x00-\x1f\x7f` 替换为 `_`；连续空白折叠为一个空格；去首尾空格和点；结果为 `""`、`.`、`..` 时返回 `"file"`；UTF-8 编码超过 200 字节时截断主名（保留扩展名，不切断多字节字符）；中文原样保留。
- `unique_child_path`：`directory/safe_filename(filename)` 不存在则返回它；否则返回 `<stem>-<sha1(salt)[:8]><suffix>`（同 salt 稳定，不再追加）。返回路径的 `parent.resolve()` 必须等于 `directory.resolve()`。
- `atomic_write_stream`：创建父目录；写 `dest.parent/f".{dest.name}.tmp-{uuid4().hex}"`，边写边算 sha256；`flush`+`os.fsync`；`os.replace`；任何异常时删除临时文件后原样上抛。

- [ ] **Step 1: 写失败测试**

```python
import hashlib, pytest
from makerhub.library.storage import LibraryPaths, safe_filename, unique_child_path, atomic_write_stream

def test_safe_filename_strips_illegal_keeps_chinese():
    assert safe_filename('  龙/猫:模型?.3mf ') == "龙_猫_模型_.3mf"
    assert safe_filename("..") == "file"
    assert safe_filename("a\x00b\tc.stl") == "a_b_c.stl"

def test_safe_filename_truncates_long_utf8_keeping_extension():
    out = safe_filename("模" * 150 + ".3mf")
    assert out.endswith(".3mf") and len(out.encode("utf-8")) <= 200
    out.encode("utf-8").decode("utf-8")

def test_unique_child_path_suffixes_with_salt(tmp_path):
    first = unique_child_path(tmp_path, "Plate 1.3mf", salt="101")
    first.write_bytes(b"x")
    second = unique_child_path(tmp_path, "Plate 1.3mf", salt="102")
    assert second.name == f"Plate 1-{hashlib.sha1(b'102').hexdigest()[:8]}.3mf"
    assert unique_child_path(tmp_path, "Plate 1.3mf", salt="102") == second

def test_unique_child_path_never_escapes(tmp_path):
    p = unique_child_path(tmp_path, "../../etc/passwd", salt="s")
    assert p.parent == tmp_path

def test_makerworld_dir_rejects_traversal(tmp_path):
    paths = LibraryPaths(tmp_path)
    assert paths.makerworld_dir("cn", "2416065") == tmp_path / "makerworld/cn/2416065"
    with pytest.raises(ValueError):
        paths.makerworld_dir("cn", "../x")
    with pytest.raises(ValueError):
        paths.abs("../outside.txt")

def test_atomic_write_returns_size_and_sha(tmp_path):
    dest = tmp_path / "files" / "a.bin"
    size, sha = atomic_write_stream(dest, [b"ab", b"cd"])
    assert (size, sha) == (4, hashlib.sha256(b"abcd").hexdigest())
    assert dest.read_bytes() == b"abcd"

def test_atomic_write_failure_leaves_old_file_and_no_tmp(tmp_path):
    dest = tmp_path / "a.bin"; dest.write_bytes(b"old")
    def boom():
        yield b"new"; raise IOError("disk")
    with pytest.raises(IOError):
        atomic_write_stream(dest, boom())
    assert dest.read_bytes() == b"old"
    assert [p.name for p in tmp_path.iterdir()] == ["a.bin"]
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_storage.py -v`
Expected: FAIL，`ModuleNotFoundError`

- [ ] **Step 3: 实现 `makerhub/library/storage.py`**（签名与规则见 Interfaces）

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_storage.py -v`
Expected: 7 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/library/storage.py makerhub/tests/library/test_storage.py
git commit -m "feat: 新增模型库路径规范与原子写入工具"
```

---

### Task 3: library 仓储（SourceModel / upsert_source_model / add_file）

**Files:**
- Create: `makerhub/library/repository.py`
- Test: `makerhub/tests/library/test_repository.py`

**Interfaces:**
- Consumes: Task 1 ORM 类；Task 2 `LibraryPaths`
- Produces（`makerhub/library/repository.py`）：
  - `@dataclass class SourceModel`：字段与总计划 F 完全一致：`site, source_model_id, url, title, author, description_html, tags, stats, published_at, images, instances, attachments, comments, raw`。各 dict 结构锁定如下（解析器产出、迁移输入共用）：
    - `author = {"name": str, "url": str, "avatar_url": str, "uid": str}`
    - `stats = {"likes","favorites","downloads","prints","views","comments"}` 全为 `int`
    - `images[i] = {"kind": "cover"|"design"|"summary", "url": str, "position": int}`
    - `instances[i] = {"instance_id": str, "title": str, "cover_url": str, "downloadable": bool, "meta": dict}`（`meta` 含 `plate_count`、`print_time_s`、`filaments`、`printer`，缺省为 `None`/`[]`）
    - `attachments[i] = {"category": "guide"|"bom"|"other", "name": str, "url": str}`
    - `comments[i] = {"source_comment_id": str, "parent_source_id": str | None, "author_name": str, "author_avatar_url": str, "content": str, "commented_at": datetime | None, "like_count": int, "images": list[str], "is_rating": bool, "rating": int | None}`
  - `upsert_source_model(session, src: SourceModel) -> Model`：按 `(site, source_model_id)` 找 `ModelSource`；不存在则新建 `Model(uuid=uuid4, origin="makerworld", dir_rel=f"makerworld/{site}/{id}")` 与来源；存在则更新 `Model.title/author_*/description_html/tags` 与来源的 `url/stats/published_at/raw_source_payload/last_fetched_at=now`；**不改** `favorite/printed/deleted_at/source_deleted`；评论按 `source_comment_id` upsert（不删除源端已消失的评论）；`flush` 后返回。
  - `add_file(session, model: Model, *, kind: str, rel_path: str, size: int, sha256: str, instance_id: str | None = None, state: str = "present") -> ModelFile`：幂等 upsert。键：有 `instance_id` 时 `(model_id, kind, instance_id)`，否则 `(model_id, rel_path)`；命中则更新 `rel_path/size/sha256/state/updated_at`，`state == "present"` 时清空 `last_error_code`。（内部新增）可选关键字 `title: str = ""`、`meta: dict | None = None`、`last_error_code: str | None = None`，仅在传入时覆盖。
  - `add_image(session, model: Model, *, kind: str, rel_path: str, source_url: str, position: int, size: int, sha256: str, instance_id: str | None = None) -> ModelImage`：按 `(model_id, rel_path)` upsert
  - `add_attachment(session, model: Model, *, category: str, name: str, rel_path: str, source_url: str, size: int, sha256: str, state: str = "present") -> ModelAttachment`：按 `(model_id, rel_path)` upsert
  - `get_source(session, site: SiteKey, source_model_id: str) -> ModelSource | None`
  - `find_image_by_url(session, model: Model, source_url: str) -> ModelImage | None`、`find_attachment_by_url(session, model: Model, source_url: str) -> ModelAttachment | None`（供重复归档跳过已下载资源）

- [ ] **Step 1: 写失败测试**

```python
from makerhub.library.repository import SourceModel, upsert_source_model, add_file, get_source
from makerhub.library.models import Comment

def _src(**kw):
    base = dict(site="cn", source_model_id="2416065", url="https://makerworld.com.cn/zh/models/2416065",
                title="Demo", author={"name": "A", "url": "", "avatar_url": "", "uid": "9"},
                description_html="<p>x</p>", tags=["t"], stats={"likes": 1, "favorites": 0, "downloads": 0,
                "prints": 0, "views": 0, "comments": 1}, published_at=None, images=[], instances=[],
                attachments=[], comments=[{"source_comment_id": "c1", "parent_source_id": None, "author_name": "B",
                "author_avatar_url": "", "content": "hi", "commented_at": None, "like_count": 0, "images": [],
                "is_rating": False, "rating": None}], raw={"id": 2416065})
    base.update(kw); return SourceModel(**base)

def test_upsert_creates_then_updates_without_touching_flags(db_session):
    m = upsert_source_model(db_session, _src())
    assert m.dir_rel == "makerworld/cn/2416065" and m.title == "Demo"
    m.favorite = True; m.printed = True
    m2 = upsert_source_model(db_session, _src(title="Demo v2"))
    assert m2.id == m.id and m2.title == "Demo v2" and m2.favorite and m2.printed
    assert get_source(db_session, "cn", "2416065").raw_source_payload == {"id": 2416065}
    assert db_session.query(Comment).filter_by(model_id=m.id).count() == 1

def test_add_file_is_idempotent_by_instance(db_session):
    m = upsert_source_model(db_session, _src())
    f1 = add_file(db_session, m, kind="three_mf", rel_path="files/a.3mf", size=0, sha256="",
                  instance_id="101", state="missing")
    f2 = add_file(db_session, m, kind="three_mf", rel_path="files/A real.3mf", size=10, sha256="ab",
                  instance_id="101")
    assert f1.id == f2.id and f2.state == "present" and f2.rel_path == "files/A real.3mf"
    assert f2.last_error_code is None
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_repository.py -v`
Expected: FAIL，`ModuleNotFoundError`

- [ ] **Step 3: 实现 `makerhub/library/repository.py`**（签名见 Interfaces；upsert 用 ORM 查询 + 赋值，不用原生 `ON CONFLICT`，便于在同一 session 内返回对象）

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/library -v`
Expected: 全部 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/library/repository.py makerhub/tests/library/test_repository.py
git commit -m "feat: 新增来源模型 upsert 与文件记录仓储"
```

---

### Task 4: 解析器移植（URL / 页面检测 / 列表）

**Files:**
- Create: `makerhub/archive/__init__.py`、`makerhub/archive/parsers/__init__.py`、`common.py`、`model.py`、`listing.py`
- Create: `makerhub/tests/archive/fixtures/`（见「本阶段约定」，本任务至少放 `model_page.html`、`cloudflare.html`、`not_found.html`、`author_hits_p1.json`、`collection_hits.json`）
- Test: `makerhub/tests/archive/test_parsers_common.py`、`test_parsers_model.py`、`test_parsers_listing.py`

**Interfaces:**
- Consumes: `makerhub.sites.profiles.all_sites()`、`SiteProfile.web_origin`、`makerhub.browser.errors.ParseError`
- Produces：
  - `parsers/common.py`（从 v0 `app/services/makerworld_parsers/common.py` 复制并清理）：
    - `ArchiveMode = Literal["single_model", "author_upload", "collection_models", "unknown"]`
    - `normalize_source_url(url: str) -> str`（v0 同名函数；相对路径的默认 origin 改为 `all_sites()[0].web_origin`）
    - `site_for_url(url: str) -> SiteKey | None`（遍历 `all_sites()`，host 等于 `web_origin` 的 host 或其 `www.` 变体）
    - `extract_model_id(url: str) -> str`
    - `canonical_model_url(site: SiteProfile, source_model_id: str) -> str`（`f"{site.web_origin}/zh/models/{id}"`）
    - `detect_archive_mode(url: str) -> ArchiveMode`（从 v0 `app/services/archive_worker.py:detect_archive_mode` 复制，含 `COLLECTION_DETAIL_RE`）
    - `extract_author_handle(url: str) -> str`、`extract_collection_id(url: str) -> str`（v0 `discovery.py` 同名私有函数）
  - `parsers/model.py`（从 v0 `makerworld_parsers/model.py` 复制）：`extract_next_data(html: str) -> dict`（找不到时抛 `ParseError`，替换 v0 的 `RuntimeError`）、`extract_design_from_next_data(next_data: dict) -> dict | None`、`unwrap_design_payload(payload: object) -> dict | None`、`design_payload_error(design: object, source_url: str) -> str`、`is_cloudflare_challenge(html: str) -> bool`、`is_makerworld_not_found_page(html: str) -> bool`
  - `parsers/listing.py`（从 v0 `makerworld_parsers/listing.py` 只复制以下公开函数及其私有依赖）：`extract_hits_payload(payload: Any) -> dict | None`、`extract_total_count(payload: dict, fallback: int) -> int | None`、`extract_has_next(payload: dict) -> bool | None`、`extract_model_source_items(payload: dict, base_url: str, start_order: int = 0) -> list[dict]`、`extract_page_links(html: str, base_url: str) -> list[str]`、`extract_uid(payload: Any) -> str`（v0 `discovery._extract_uid`）。删掉 `_platform_origin` / `_makerworld_model_path_lang` 的站点分支，模型 URL 统一 `/zh/models/{id}`。

- [ ] **Step 1: 写失败测试**（同时把 v0 `tests/test_makerworld_parser_common.py`、`test_makerworld_parser_model.py`、`test_makerworld_parser_listing.py` 中的用例改 import 后复制进来，`RuntimeError` 断言改为 `ParseError`）

```python
from makerhub.archive.parsers.common import site_for_url, detect_archive_mode, extract_model_id, normalize_source_url
from makerhub.archive.parsers.model import is_cloudflare_challenge, is_makerworld_not_found_page, extract_next_data
from makerhub.archive.parsers.listing import extract_hits_payload, extract_total_count, extract_model_source_items

def test_site_for_url_uses_profiles():
    assert site_for_url("https://makerworld.com.cn/zh/models/1") == "cn"
    assert site_for_url("https://www.makerworld.com/en/models/1") == "global"
    assert site_for_url("https://example.com/models/1") is None

def test_detect_archive_mode():
    assert detect_archive_mode("https://makerworld.com.cn/zh/models/2416065-demo") == "single_model"
    assert detect_archive_mode("https://makerworld.com.cn/zh/@maker/upload") == "author_upload"
    assert detect_archive_mode("https://makerworld.com/en/collections/123-abc") == "collection_models"
    assert detect_archive_mode("https://makerworld.com.cn/zh/@maker/collections/models") == "collection_models"
    assert detect_archive_mode("https://makerworld.com.cn/zh") == "unknown"
    assert extract_model_id("https://makerworld.com/en/models/2416065-demo#profile") == "2416065"
    assert normalize_source_url("makerworld.com.cn/zh/@maker") == "https://makerworld.com.cn/zh/@maker/upload"

def test_page_detectors(fixtures_dir):
    assert is_cloudflare_challenge((fixtures_dir / "cloudflare.html").read_text())
    assert is_makerworld_not_found_page((fixtures_dir / "not_found.html").read_text())
    assert extract_next_data((fixtures_dir / "model_page.html").read_text())["props"]

def test_listing_hits(fixtures_dir, load_json):
    payload = load_json("author_hits_p1.json")
    hits = extract_hits_payload(payload)
    assert extract_total_count(hits, 0) == 25
    items = extract_model_source_items(hits, "https://makerworld.com.cn/zh/@maker/upload")
    assert len(items) == 20 and items[0]["url"].startswith("https://makerworld.com.cn/zh/models/")
```

`fixtures_dir` / `load_json` 定义在 `makerhub/tests/archive/conftest.py`。

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/archive/test_parsers_common.py makerhub/tests/archive/test_parsers_model.py makerhub/tests/archive/test_parsers_listing.py -v`
Expected: FAIL，`ModuleNotFoundError: makerhub.archive`

- [ ] **Step 3: 复制并清理 v0 解析器**：去掉 `requests`、日志、状态存储依赖；删除所有 `platform == ...` 分支；保持纯函数。

- [ ] **Step 4: 运行确认通过 + 站点分支检查**

Run: `.venv-v1/bin/pytest makerhub/tests/archive -v && ! grep -rnE "== *['\"](cn|global)['\"]" makerhub/archive`
Expected: 全部 passed，grep 无输出

- [ ] **Step 5: Commit**

```bash
git add makerhub/archive makerhub/tests/archive
git commit -m "feat: 移植 MakerWorld URL、页面与列表解析器"
```

---

### Task 5: 设计与评论解析为 SourceModel

**Files:**
- Create: `makerhub/archive/parsers/comments.py`、`makerhub/archive/parsers/design.py`
- Fixtures: `design_basic.json`、`design_crowdfunding.json`、`design_ppo.json`、`comments_p1.json`、`comments_p2.json`、`replies_c1.json`
- Test: `makerhub/tests/archive/test_parsers_design.py`、`test_parsers_comments.py`

**Interfaces:**
- Consumes: Task 3 `SourceModel`；Task 4 `canonical_model_url`
- Produces：
  - `parsers/comments.py`（从 v0 `makerworld_parsers/comments.py` 复制，保留 `extract_comment_list_items`、`extract_comment_replies`、`normalize_threaded_comments`、`resolve_comment_count` 及其私有依赖），新增 `flatten_comments(threaded: list[dict]) -> list[dict]`：把 v0 线程结构展开为 Task 3 锁定的 `comments[i]` 结构（回复的 `parent_source_id` = 根评论 id；`commented_at` 解析为 UTC `datetime`，失败为 `None`），按 `source_comment_id` 去重；以及 `needs_reply_hydration(item: dict) -> bool`（`replyCount > len(replies)`）。
  - `parsers/design.py`：
    - `parse_design(design: dict, *, site: SiteKey, url: str, comments: list[dict]) -> SourceModel`：字段映射来自 v0 `app/services/legacy_archiver.py`：`build_meta`（stats 键与回退顺序）、`_normalize_design_pictures`（图片）、`extract_design_attachments`（`designExtension.design_guide/design_bom/design_other` → `guide/bom/other`）、`extract_instances`（实例候选键顺序）、`normalize_profile_details`（只取 `plate_count`、`print_time_s`、`filaments`、`printer` 四项进 `meta`）。`cover` 图 position 0，design 图从 1 起。`url` 用 `canonical_model_url`。`raw` 为原始 `design`。
    - `three_mf_skip_reason(design: dict) -> str | None`：从 v0 `app/services/three_mf.py` 的 `is_crowdfunding_model` / `is_three_mf_download_prohibited` 移植，返回 `"crowdfunding"`、`"license"`（`SDFL-PPO` / `platform print only` / `threeMfDownloadAllowed is False`）或 `None`。实例 `downloadable` = 模型无 skip reason 且实例 `downloadState != "not_downloadable"`。

- [ ] **Step 1: 写失败测试**（并复制 v0 `tests/test_makerworld_parser_comments.py`、`tests/test_comment_replies.py` 中与上述函数相关的用例）

```python
from makerhub.archive.parsers.design import parse_design, three_mf_skip_reason
from makerhub.archive.parsers.comments import extract_comment_list_items, normalize_threaded_comments, flatten_comments

def test_parse_design_basic(load_json):
    src = parse_design(load_json("design_basic.json"), site="cn",
                       url="https://makerworld.com.cn/zh/models/2416065-x", comments=[])
    assert src.source_model_id == "2416065"
    assert src.url == "https://makerworld.com.cn/zh/models/2416065"
    assert [i["instance_id"] for i in src.instances] == ["101", "102"]
    assert all(i["downloadable"] for i in src.instances)
    assert src.images[0]["kind"] == "cover" and len([i for i in src.images if i["kind"] == "design"]) == 3
    assert {a["category"] for a in src.attachments} == {"guide", "bom"}
    assert set(src.stats) == {"likes", "favorites", "downloads", "prints", "views", "comments"}

def test_skip_reasons(load_json):
    assert three_mf_skip_reason(load_json("design_crowdfunding.json")) == "crowdfunding"
    assert three_mf_skip_reason(load_json("design_ppo.json")) == "license"
    assert three_mf_skip_reason(load_json("design_basic.json")) is None
    src = parse_design(load_json("design_ppo.json"), site="global", url="https://makerworld.com/en/models/5", comments=[])
    assert not any(i["downloadable"] for i in src.instances)

def test_flatten_comments_links_replies(load_json):
    items = extract_comment_list_items(load_json("comments_p1.json")) + extract_comment_list_items(load_json("comments_p2.json"))
    flat = flatten_comments(normalize_threaded_comments(items))
    roots = [c for c in flat if c["parent_source_id"] is None]
    assert len(roots) == 23
    assert all(c["parent_source_id"] in {r["source_comment_id"] for r in roots} for c in flat if c["parent_source_id"])
    assert len({c["source_comment_id"] for c in flat}) == len(flat)
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/archive/test_parsers_design.py makerhub/tests/archive/test_parsers_comments.py -v`
Expected: FAIL，`ModuleNotFoundError`

- [ ] **Step 3: 实现 `parse_design` / `three_mf_skip_reason` / `flatten_comments` / `needs_reply_hydration`**

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/archive -v`
Expected: 全部 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/archive/parsers makerhub/tests/archive
git commit -m "feat: 解析设计与评论为统一 SourceModel"
```

---

### Task 6: 普通 HTTP 优先抓取器与静态资源下载

**Files:**
- Create: `makerhub/archive/fetch.py`、`makerhub/archive/assets.py`
- Create: `makerhub/tests/archive/fakes.py`（`FakeGateway`、`install_plain`、`asset_transport`、`make_ctx`）
- Test: `makerhub/tests/archive/test_fetch.py`、`test_assets.py`

**Interfaces:**
- Consumes: `makerhub.browser.http.plain_get_json(site, path) -> Any`、`plain_get_html(site, url) -> PageResult`；`BrowserGateway.fetch_api / fetch_page`；`makerhub.browser.errors.*`；`makerhub.sites.profiles.site_proxy(session, key)`；Task 2 `atomic_write_stream`；Task 4 `is_cloudflare_challenge`、`is_makerworld_not_found_page`
- Produces：
  - `fetch.py`：
    - `FALLBACK_ERRORS = (AuthExpired, VerificationRequired, CloudflareChallenge)`
    - `class MakerWorldFetcher: __init__(self, gateway: BrowserGateway, site: SiteKey)`；`json(self, path: str) -> Any`；`html(self, url: str) -> PageResult`；属性 `used_browser: bool`（本实例是否发生过降级，写入 job result 便于诊断）
    - 降级判定 `should_fall_back(error: BrowserError) -> bool`：`isinstance(error, FALLBACK_ERRORS)` 或 `error.detail.get("status") == 403`
    - `html()` 额外规则：plain 返回 200 但 `is_cloudflare_challenge(html)` 为真 → 降级；网关结果仍是 Cloudflare 页 → 抛 `CloudflareChallenge(detail={"site": site})`；结果为 MW 404 页 → 抛 `NotFound`
  - `assets.py`：
    - `class SignedUrlExpired(MakerHubError): code = "signed_url_expired"`
    - `make_asset_client(proxy: str | None) -> httpx.Client`（`timeout=httpx.Timeout(60, connect=15)`、`follow_redirects=True`、`trust_env=False`、`proxy=proxy`）
    - `download_to(client: httpx.Client, url: str, dest: Path, *, signed: bool = False) -> tuple[int, str]`：`client.stream("GET", url)` → `atomic_write_stream(dest, resp.iter_bytes(65536))`。错误映射：`httpx.ProxyError` → `ProxyError`；`httpx.TimeoutException`/`httpx.TransportError` → `NetworkError`；404/410 → `NotFound`；429 → `RateLimited(detail={"retry_after_s": int(Retry-After) 或 60})`；`signed=True` 且 401/403 → `SignedUrlExpired`；其它 401/403 → `AuthExpired`；5xx → `NetworkError`。错误 `detail` 中的 URL 经 `redact()`，不含查询串。

- [ ] **Step 1: 写失败测试**

```python
import httpx, pytest
from makerhub.browser.errors import CloudflareChallenge, NetworkError, NotFound, AuthExpired
from makerhub.browser.gateway import PageResult
from makerhub.archive.fetch import MakerWorldFetcher
from makerhub.archive.assets import download_to, SignedUrlExpired
from makerhub.tests.archive.fakes import FakeGateway, install_plain, asset_transport

P = "/v1/design-service/design/1"

def test_json_plain_first_no_browser(monkeypatch):
    install_plain(monkeypatch, json={P: {"id": 1}}, html={})
    gw = FakeGateway()
    f = MakerWorldFetcher(gw, "cn")
    assert f.json(P) == {"id": 1} and gw.calls == [] and f.used_browser is False

@pytest.mark.parametrize("err", [AuthExpired("x"), CloudflareChallenge("x")])
def test_json_falls_back_on_auth_or_challenge(monkeypatch, err):
    install_plain(monkeypatch, json={P: err}, html={})
    gw = FakeGateway(apis={P: {"id": 1}})
    f = MakerWorldFetcher(gw, "cn")
    assert f.json(P) == {"id": 1} and gw.calls == [("fetch_api", "cn", P)] and f.used_browser

def test_network_error_does_not_fall_back(monkeypatch):
    install_plain(monkeypatch, json={P: NetworkError("reset")}, html={})
    gw = FakeGateway()
    with pytest.raises(NetworkError):
        MakerWorldFetcher(gw, "cn").json(P)
    assert gw.calls == []

def test_html_cloudflare_body_falls_back(monkeypatch, fixtures_dir):
    url = "https://makerworld.com.cn/zh/models/1"
    cf = (fixtures_dir / "cloudflare.html").read_text(); ok = (fixtures_dir / "model_page.html").read_text()
    install_plain(monkeypatch, json={}, html={url: PageResult(200, url, cf)})
    gw = FakeGateway(pages={url: PageResult(200, url, ok)})
    assert MakerWorldFetcher(gw, "cn").html(url).html == ok

def test_download_maps_signed_403(tmp_path):
    client = httpx.Client(transport=asset_transport({"https://cdn.test/a.3mf?sig=s": httpx.Response(403)}))
    with pytest.raises(SignedUrlExpired) as ei:
        download_to(client, "https://cdn.test/a.3mf?sig=s", tmp_path / "a.3mf", signed=True)
    assert "sig=s" not in str(ei.value.to_dict())
    assert not any(tmp_path.iterdir())

def test_download_writes_file(tmp_path):
    client = httpx.Client(transport=asset_transport({"https://cdn.test/i.jpg": httpx.Response(200, content=b"img")}))
    assert download_to(client, "https://cdn.test/i.jpg", tmp_path / "images/i.jpg")[0] == 3
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/archive/test_fetch.py makerhub/tests/archive/test_assets.py -v`
Expected: FAIL，`ModuleNotFoundError`

- [ ] **Step 3: 实现 `fetch.py`、`assets.py`、`fakes.py`**（`fetch.py` 用 `from makerhub.browser.http import plain_get_json, plain_get_html` 导入到模块命名空间，供 `install_plain` 替换）

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/archive/test_fetch.py makerhub/tests/archive/test_assets.py -v`
Expected: 全部 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/archive/fetch.py makerhub/archive/assets.py makerhub/tests/archive/fakes.py makerhub/tests/archive/test_fetch.py makerhub/tests/archive/test_assets.py
git commit -m "feat: 新增普通 HTTP 优先抓取器与静态资源下载"
```

---

### Task 7: 3MF 每日额度与授权节奏

**Files:**
- Create: `makerhub/archive/models.py`、`makerhub/archive/quota.py`、`makerhub/alembic/versions/0005_archive_quota.py`
- Modify（仅当阶段 03 未提供）：`makerhub/jobs/retry.py`、`makerhub/jobs/worker.py` —— 新增 `Deferred`（见 interface_changes）
- Test: `makerhub/tests/archive/test_quota.py`（若新增 `Deferred` 另加 `makerhub/tests/jobs/test_deferred.py`）

**Interfaces:**
- Consumes: `get_site(key).three_mf_daily_quota`、`.three_mf_min_interval_s`；`makerhub.jobs.retry.Deferred`
- 依赖 `Deferred`（若阶段 03 已有同等机制则沿用其名字）：`class Deferred(MakerHubError): code = "deferred"`，`__init__(self, until: datetime, *, code: str, message: str, detail: dict | None = None)`；worker 捕获后：`state=queued`、`next_run_at=until`、`attempts` 不变、`last_error_code=code`，不调用 `decide()`、不 trip 门禁。
- Produces：
  - `archive/models.py`：`ThreeMfQuotaUsage(site: str, day: date, used: int)` PK `(site, day)`；`ThreeMfPacing(site: str pk, next_allowed_at: datetime)`
  - `quota.py`：
    - `class QuotaExhausted(Deferred)`：`code="three_mf_quota_exhausted"`，`detail={"site", "limit", "used", "reset_at"}`
    - `class PacingDeferred(Deferred)`：`code="three_mf_pacing"`
    - `shanghai_day(now: datetime) -> date`；`next_reset_at(now: datetime) -> datetime`（下一个上海 00:00，返回 UTC aware）
    - `reserve_three_mf_slot(session, site: SiteKey, *, now: datetime | None = None) -> int`：返回预留后的 `used`；limit `<= 0` 时不写表直接返回 0；满额抛 `QuotaExhausted(until=next_reset_at(now))`
    - `quota_status(session, site: SiteKey, *, now: datetime | None = None) -> dict`：`{"site","limit","used","remaining","reset_at"}`（`remaining=None` 表示不限）
    - `acquire_authorization_slot(session_factory, site: SiteKey, *, now_fn=utcnow, sleep=time.sleep, rand=random.uniform) -> None`
  - 常量 `MAX_INLINE_WAIT_S = 120`（v0 `three_mf_pacing.py` 上限）

预留必须原子，用单条语句：

```sql
INSERT INTO three_mf_quota_usage(site, day, used) VALUES (:site, :day, 1)
ON CONFLICT (site, day) DO UPDATE SET used = three_mf_quota_usage.used + 1
WHERE three_mf_quota_usage.used < :limit
RETURNING used;   -- 无返回行 = 已满
```

节奏算法（行锁串行化多 worker；锁内等待是有意为之，等价 v0 的「持浏览器锁等待」）：

```text
with session_factory() as s:
    row = SELECT ... FROM three_mf_pacing WHERE site=:site FOR UPDATE   (不存在则 INSERT next_allowed_at=now 再锁)
    wait = row.next_allowed_at - now_fn()
    if wait > MAX_INLINE_WAIT_S: raise PacingDeferred(until=row.next_allowed_at)
    if wait > 0: sleep(wait)
    row.next_allowed_at = now_fn() + three_mf_min_interval_s * rand(1.0, 1.5)
    commit
```

- [ ] **Step 1: 写失败测试**

```python
from datetime import datetime, timezone
import pytest
from makerhub.core.config import override_settings
from makerhub.archive.quota import (reserve_three_mf_slot, QuotaExhausted, next_reset_at, quota_status,
                                    acquire_authorization_slot, PacingDeferred)

NIGHT = datetime(2026, 12, 10, 15, 30, tzinfo=timezone.utc)   # 上海 23:30

def test_next_reset_is_shanghai_midnight():
    assert next_reset_at(NIGHT) == datetime(2026, 12, 10, 16, 0, tzinfo=timezone.utc)

def test_quota_exhausted_defers_to_shanghai_midnight(db_session, monkeypatch):
    monkeypatch.setattr("makerhub.archive.quota._daily_limit", lambda site: 2)
    assert reserve_three_mf_slot(db_session, "cn", now=NIGHT) == 1
    assert reserve_three_mf_slot(db_session, "cn", now=NIGHT) == 2
    with pytest.raises(QuotaExhausted) as ei:
        reserve_three_mf_slot(db_session, "cn", now=NIGHT)
    assert ei.value.until == datetime(2026, 12, 10, 16, 0, tzinfo=timezone.utc)
    assert ei.value.code == "three_mf_quota_exhausted"
    assert reserve_three_mf_slot(db_session, "global", now=NIGHT) == 1        # 站点隔离
    next_day = datetime(2026, 12, 10, 16, 1, tzinfo=timezone.utc)
    assert reserve_three_mf_slot(db_session, "cn", now=next_day) == 1        # 上海新的一天
    assert quota_status(db_session, "cn", now=next_day)["remaining"] == 1

def test_pacing_waits_then_defers(session_factory, monkeypatch):
    monkeypatch.setattr("makerhub.archive.quota._min_interval", lambda site: 60)
    clock = [NIGHT]; slept = []
    kw = dict(now_fn=lambda: clock[0], sleep=lambda s: slept.append(s), rand=lambda a, b: 1.0)
    acquire_authorization_slot(session_factory, "cn", **kw)
    assert slept == []
    acquire_authorization_slot(session_factory, "cn", **kw)
    assert slept == [60.0]
    monkeypatch.setattr("makerhub.archive.quota._min_interval", lambda site: 600)
    acquire_authorization_slot(session_factory, "global", **kw)
    with pytest.raises(PacingDeferred):
        acquire_authorization_slot(session_factory, "global", **kw)
```

（`_daily_limit(site) -> int` / `_min_interval(site) -> int` 为 `quota.py` 内部函数，读取 `get_site(site)` 对应字段，供测试替换。）

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/archive/test_quota.py -v`
Expected: FAIL，`ModuleNotFoundError`

- [ ] **Step 3: 检查 `Deferred`**：`grep -n "class Deferred" makerhub/jobs/*.py`。若不存在，在 `makerhub/jobs/retry.py` 新增并在 `worker.py` 的异常处理分支中按上方语义处理，先写 `makerhub/tests/jobs/test_deferred.py::test_deferred_requeues_without_attempt`（断言 `job.state == "queued"`、`job.next_run_at == until`、`job.attempts` 不变、`job.last_error_code == "three_mf_quota_exhausted"`），并在总计划接口 E 补一行、commit 说明中注明。

- [ ] **Step 4: 实现 `archive/models.py`、`0005_archive_quota.py`、`quota.py`**

- [ ] **Step 5: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/archive/test_quota.py makerhub/tests/jobs -v`
Expected: 全部 passed

- [ ] **Step 6: Commit**

```bash
git add makerhub/archive/models.py makerhub/archive/quota.py makerhub/alembic/versions/0005_archive_quota.py makerhub/tests/archive/test_quota.py
git add makerhub/jobs makerhub/tests/jobs docs/superpowers/plans/2026-12-10-makerhub-v1-00-master.md   # 仅当本任务新增了 Deferred
git commit -m "feat: 新增 3MF 每日额度与授权节奏控制"
```

---

### Task 8: `archive_model` handler（单模型归档编排）

**Files:**
- Create: `makerhub/archive/service.py`（本任务只放三个 dedupe key 函数，Task 12 再扩展）、`makerhub/archive/pipeline.py`、`makerhub/archive/handlers.py`
- Test: `makerhub/tests/archive/test_pipeline.py`、`test_handlers.py`

**Interfaces:**
- Consumes: Task 3 `upsert_source_model`、`add_file`、`add_image`、`add_attachment`、`get_source`、`find_image_by_url`、`find_attachment_by_url`；Task 2 `LibraryPaths`、`unique_child_path`；Task 5 `parse_design`、`three_mf_skip_reason`、`extract_comment_list_items`、`extract_comment_replies`、`normalize_threaded_comments`、`flatten_comments`、`needs_reply_hydration`；Task 6 `MakerWorldFetcher`、`make_asset_client`、`download_to`；`makerhub.jobs.enqueue`、`handler`、`JobContext`、`Job`；`site_proxy`、`log_event`
- Produces：
  - `service.py`：`archive_dedupe_key`、`three_mf_dedupe_key`、`discover_dedupe_key`（格式见「本阶段约定」）
  - `pipeline.py`：
    - `MAX_COMMENT_PAGES = 50`
    - `fetch_design(fetcher: MakerWorldFetcher, site: SiteProfile, source_model_id: str) -> dict`：先 `fetcher.json(DESIGN_PATH)` + `unwrap_design_payload`；为空或 `design_payload_error` 非空时降级 `fetcher.html(canonical_model_url)` → `extract_next_data` → `extract_design_from_next_data`；仍失败抛 `ParseError(detail={"source_model_id": id, "reason": <design_payload_error 文本>})`
    - `fetch_comments(fetcher, source_model_id: str) -> tuple[list[dict], str | None]`：分页直到某页为空或达到 `MAX_COMMENT_PAGES`；对 `needs_reply_hydration` 的根评论拉回复；任何 `BrowserError` 都不中断归档，返回 `(已取到的评论, error.code)`
    - `archive_model(ctx: JobContext, job: Job) -> dict`：`job.target = {"url": str, "site": SiteKey, "source_model_id": str}`；返回 `{"model_id": int, "images": int, "attachments": int, "comments": int, "comments_error": str | None, "three_mf_enqueued": int, "three_mf_skip_reason": str | None, "used_browser": bool}`
  - `handlers.py`：`ARCHIVE_HANDLERS: dict[JobKind, tuple[Callable, tuple[GateKind, ...]]]`，本任务登记 `"archive_model": (pipeline.archive_model, ("browse",))`；模块底部循环 `handler(kind, requires=requires)(fn)` 完成注册。

`archive_model` 步骤（顺序固定，每一步之间 `ctx.progress`）：
1. `fetch_design` → `fetch_comments` → `parse_design(..., comments=flatten_comments(...))`。
2. 独立事务：`upsert_source_model`；`source.three_mf_skip_reason = three_mf_skip_reason(design)`；commit（元数据先落库，资源失败也能在库里看到模型）。
3. 图片：目标 `images/`，文件名取 URL path 的 basename，用 `unique_child_path(dir, name, salt=url)`；`find_image_by_url` 命中且文件存在则跳过；单张失败 `log_event("archive","warning",...)` 后继续。封面成功后设置 `Model.cover_rel`。
4. 附件：目标 `attachments/`，文件名用解析出的 `name`；失败记 `add_attachment(..., state="missing", size=0, sha256="")`。
5. 3MF：对每个 `downloadable` 实例：若已有 `ModelFile(kind="three_mf", instance_id)` 且 `state=="present"` 且文件存在 → 跳过；否则 `add_file(kind="three_mf", rel_path=f"files/{safe_filename(title or instance_id)}.3mf", size=0, sha256="", instance_id=..., state="missing", title=..., meta=instance["meta"])`（已有行保留原 `rel_path`），并 `enqueue(session, "download_3mf", site=site, target={"site","source_model_id","instance_id","model_file_id"}, parent_id=job.id, dedupe_key=three_mf_dedupe_key(...))`。
6. `NotFound` 不捕获（由 jobs 直接终止）；门禁类错误不捕获（由 jobs 置 blocked）。

- [ ] **Step 1: 写失败测试**

```python
import httpx
from makerhub.archive.pipeline import archive_model
from makerhub.archive.handlers import ARCHIVE_HANDLERS
from makerhub.browser.errors import NetworkError
from makerhub.library.models import ModelFile, ModelImage
from makerhub.jobs.queue import enqueue
from makerhub.tests.archive.fakes import FakeGateway, install_plain, make_ctx, asset_transport

TARGET = {"url": "https://makerworld.com.cn/zh/models/2416065", "site": "cn", "source_model_id": "2416065"}
C0 = "/v1/comment-service/commentandrating?designId=2416065&offset=0&limit=20&type=0&sort=0"

def _setup(monkeypatch, load_json, tmp_path, *, design="design_basic.json", comments_error=None):
    install_plain(monkeypatch, json={
        "/v1/design-service/design/2416065": load_json(design),
        C0: comments_error or load_json("comments_p1.json"),
        "/v1/comment-service/commentandrating?designId=2416065&offset=20&limit=20&type=0&sort=0": load_json("comments_p2.json"),
        "/v1/comment-service/commentandrating?designId=2416065&offset=40&limit=20&type=0&sort=0": {"hits": [], "total": 23},
        "/v1/comment-service/comment/c1/reply?offset=0&limit=50": load_json("replies_c1.json"),
    }, html={})
    monkeypatch.setattr("makerhub.archive.pipeline.make_asset_client",
                        lambda proxy: httpx.Client(transport=asset_transport({"*": httpx.Response(200, content=b"x")})))

def _run(db_session, session_factory, dedupe_key=None):
    job = enqueue(db_session, "archive_model", site="cn", target=TARGET, dedupe_key=dedupe_key); db_session.commit()
    return archive_model(make_ctx(session_factory, FakeGateway()), job)

def test_archive_model_writes_metadata_assets_and_enqueues_3mf(monkeypatch, load_json, tmp_path, db_session, session_factory):
    _setup(monkeypatch, load_json, tmp_path)
    result = _run(db_session, session_factory)
    assert result["three_mf_enqueued"] == 2 and result["comments"] >= 23 and result["used_browser"] is False
    files = db_session.query(ModelFile).filter_by(model_id=result["model_id"]).all()
    assert {f.state for f in files} == {"missing"} and {f.instance_id for f in files} == {"101", "102"}
    assert db_session.query(ModelImage).filter_by(model_id=result["model_id"]).count() == 4
    assert (tmp_path / "makerworld/cn/2416065/images").is_dir()

def test_rearchive_does_not_duplicate_3mf_jobs(monkeypatch, load_json, tmp_path, db_session, session_factory):
    _setup(monkeypatch, load_json, tmp_path)
    _run(db_session, session_factory)
    _run(db_session, session_factory, dedupe_key="again")
    from makerhub.jobs.models import Job
    assert db_session.query(Job).filter_by(kind="download_3mf").count() == 2

def test_crowdfunding_skips_3mf(monkeypatch, load_json, tmp_path, db_session, session_factory):
    _setup(monkeypatch, load_json, tmp_path, design="design_crowdfunding.json")   # 夹具 id 同为 2416065
    result = _run(db_session, session_factory)
    assert result["three_mf_enqueued"] == 0 and result["three_mf_skip_reason"] == "crowdfunding"

def test_comment_failure_is_not_fatal(monkeypatch, load_json, tmp_path, db_session, session_factory):
    _setup(monkeypatch, load_json, tmp_path, comments_error=NetworkError("reset"))
    result = _run(db_session, session_factory)
    assert result["comments_error"] == "network_error" and result["model_id"]

def test_handlers_registered():
    assert ARCHIVE_HANDLERS["archive_model"][1] == ("browse",)
```

（`asset_transport` 支持 `"*"` 通配键。）

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/archive/test_pipeline.py makerhub/tests/archive/test_handlers.py -v`
Expected: FAIL，`ModuleNotFoundError: makerhub.archive.pipeline`

- [ ] **Step 3: 实现 `service.py`（dedupe key）、`pipeline.py`、`handlers.py`**；确认 worker 启动会导入 `makerhub.archive.handlers`（按阶段 03 的 handler 发现机制登记该模块）。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/archive -v`
Expected: 全部 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/archive/service.py makerhub/archive/pipeline.py makerhub/archive/handlers.py makerhub/tests/archive
git commit -m "feat: 新增单模型归档 handler"
```

---

### Task 9: `download_3mf` handler（授权、下载、校验）

**Files:**
- Create: `makerhub/archive/three_mf.py`
- Modify: `makerhub/archive/handlers.py`（登记 `"download_3mf": (three_mf.download_three_mf, ("three_mf",))`）
- Fixtures: `makerhub/tests/archive/fixtures/sample.3mf`（用 `zipfile` 生成：含 `[Content_Types].xml`、`3D/3dmodel.model`、`Metadata/model_settings.config`，metadata `DesignProfileId=101`）
- Test: `makerhub/tests/archive/test_three_mf.py`

**Interfaces:**
- Consumes: Task 7 `reserve_three_mf_slot`、`acquire_authorization_slot`；Task 6 `make_asset_client`、`download_to`、`SignedUrlExpired`；Task 3 `add_file`；Task 2 `LibraryPaths`、`unique_child_path`；`BrowserGateway.authorize_3mf(site, model_id, instance_id) -> ThreeMfAuthorization`
- Produces（`three_mf.py`）：
  - `@dataclass ThreeMfInfo: design_model_id: str; design_profile_id: str; title: str; profile_title: str`
  - `inspect_3mf(path: Path) -> ThreeMfInfo`：从 v0 `app/services/three_mf.py:parse_3mf_metadata` / `inspect_3mf_file` 移植（去掉缓存）；不是 zip 或缺 `3D/3dmodel.model` 抛 `ParseError(detail={"reason": "invalid_3mf"})`
  - `download_three_mf(ctx: JobContext, job: Job) -> dict`：`job.target = {"site","source_model_id","instance_id","model_file_id"}`；返回 `{"model_file_id": int, "rel_path": str, "size": int, "skipped": str | None, "reauthorized": bool}`

`download_three_mf` 流程：
1. 读 `ModelFile`；`state=="present"` 且 `LibraryPaths.abs(rel_path)` 存在且大小等于 `size` → 返回 `skipped="present"`（**不预留额度、不授权**）。
2. 来源 `three_mf_skip_reason` 非空 → 返回 `skipped=<reason>`。
3. `reserve_three_mf_slot`（独立事务提交）→ `acquire_authorization_slot` → `ctx.gateway.authorize_3mf(...)`。
4. 授权异常：`VerificationRequired` → 独立事务 `add_file(..., state="verification_required", last_error_code="verification_required")`，再抛 `VerificationRequired(detail={**原 detail, "site", "gate_kind": "three_mf", "model_id": source_model_id, "instance_id": instance_id})`；其它 `BrowserError` → 独立事务写 `last_error_code=error.code`（state 保持 `missing`）后原样上抛。
5. 文件名：签名 URL path 的 basename（`unquote`），不以 `.3mf` 结尾时用 `f"{title or instance_id}.3mf"`；落盘 `unique_child_path(files_dir, name, salt=instance_id)`；已有行 `rel_path` 非占位且父目录相同则复用。
6. `download_to(..., signed=True)`；`SignedUrlExpired` → 重新 `reserve` + `acquire` + `authorize` 一次，再失败原样上抛（v0「当轮最多重新授权一次」）。
7. `inspect_3mf`；失败删除文件、写 `last_error_code="parse_error"` 后上抛。
8. `add_file(..., state="present", size, sha256, rel_path)`；`log_event("archive","info","3mf downloaded", site=..., model_id=..., instance_id=..., url=redact(url))`。

- [ ] **Step 1: 写失败测试**

```python
import pytest
from datetime import datetime
from makerhub.browser.errors import VerificationRequired, ParseError
from makerhub.browser.gateway import ThreeMfAuthorization
from makerhub.archive.three_mf import download_three_mf, inspect_3mf
from makerhub.archive.handlers import ARCHIVE_HANDLERS
from makerhub.archive.models import ThreeMfQuotaUsage
from makerhub.tests.archive.fakes import FakeGateway, make_ctx, asset_transport

SIGNED = "https://cdn.test/files/Plate%201.3mf?sig=secret"

def test_inspect_3mf(fixtures_dir):
    assert inspect_3mf(fixtures_dir / "sample.3mf").design_profile_id == "101"

def test_download_success_marks_present(seeded_missing_file, session_factory, db_session, monkeypatch, fixtures_dir, tmp_path, caplog):
    job, mf = seeded_missing_file          # fixture：Task 8 产物的一行 missing ModelFile 与对应 download_3mf job
    monkeypatch.setattr("makerhub.archive.three_mf.make_asset_client", lambda proxy: httpx_client({SIGNED: (fixtures_dir / "sample.3mf").read_bytes()}))
    monkeypatch.setattr("makerhub.archive.three_mf.acquire_authorization_slot", lambda *a, **k: None)
    gw = FakeGateway(authorizations=[ThreeMfAuthorization(SIGNED, None)])
    out = download_three_mf(make_ctx(session_factory, gw), job)
    db_session.refresh(mf)
    assert mf.state == "present" and mf.rel_path == "files/Plate 1.3mf" and mf.size > 0
    assert (tmp_path / "makerworld/cn/2416065/files/Plate 1.3mf").exists()
    assert "secret" not in caplog.text

def test_present_file_skips_without_quota(seeded_missing_file, session_factory, db_session, monkeypatch, fixtures_dir):
    job, mf = seeded_missing_file
    monkeypatch.setattr("makerhub.archive.three_mf.make_asset_client", lambda proxy: httpx_client({SIGNED: (fixtures_dir / "sample.3mf").read_bytes()}))
    monkeypatch.setattr("makerhub.archive.three_mf.acquire_authorization_slot", lambda *a, **k: None)
    gw = FakeGateway(authorizations=[ThreeMfAuthorization(SIGNED, None)])
    ctx = make_ctx(session_factory, gw)
    download_three_mf(ctx, job)
    out = download_three_mf(ctx, job)                       # 模拟 worker 重启后重跑
    assert out["skipped"] == "present"
    assert [c[0] for c in gw.calls].count("authorize_3mf") == 1
    assert db_session.query(ThreeMfQuotaUsage).filter_by(site="cn").one().used == 1

def test_verification_required_marks_state_and_enriches_detail(seeded_missing_file, session_factory, db_session, monkeypatch):
    job, mf = seeded_missing_file
    monkeypatch.setattr("makerhub.archive.three_mf.acquire_authorization_slot", lambda *a, **k: None)
    gw = FakeGateway(authorizations=[VerificationRequired("captcha", detail={"site": "cn", "gate_kind": "three_mf"})])
    with pytest.raises(VerificationRequired) as ei:
        download_three_mf(make_ctx(session_factory, gw), job)
    assert ei.value.detail["instance_id"] == "101" and ei.value.detail["model_id"] == "2416065"
    db_session.refresh(mf); assert mf.state == "verification_required"

def test_expired_signed_url_reauthorizes_once(...):
    # httpx_client 中 SIGNED 返回 403、SIGNED2 返回 sample.3mf；authorizations=[SIGNED, SIGNED2]
    # assert out["reauthorized"] is True and authorize_3mf 调用 2 次 and ThreeMfQuotaUsage.used == 2

def test_invalid_zip_is_rejected(seeded_missing_file, session_factory, db_session, monkeypatch, tmp_path):
    job, mf = seeded_missing_file
    monkeypatch.setattr("makerhub.archive.three_mf.make_asset_client", lambda proxy: httpx_client({SIGNED: b"<html>"}))
    monkeypatch.setattr("makerhub.archive.three_mf.acquire_authorization_slot", lambda *a, **k: None)
    with pytest.raises(ParseError):
        download_three_mf(make_ctx(session_factory, FakeGateway(authorizations=[ThreeMfAuthorization(SIGNED, None)])), job)
    db_session.refresh(mf)
    assert mf.state == "missing" and mf.last_error_code == "parse_error"
    assert not (tmp_path / "makerworld/cn/2416065/files/Plate 1.3mf").exists()

def test_handler_gate():
    assert ARCHIVE_HANDLERS["download_3mf"][1] == ("three_mf",)
```

（`seeded_missing_file`（cn 站 `2416065` 模型、实例 `101` 的 missing 行 + 对应 `download_3mf` job）与 `httpx_client(routes: dict[str, bytes | int]) -> httpx.Client`（`bytes` → 200 带内容，`int` → 该状态码）放在 `makerhub/tests/archive/conftest.py`；`test_expired_signed_url_reauthorizes_once` 按注释中的路由与断言补全。）

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/archive/test_three_mf.py -v`
Expected: FAIL，`ModuleNotFoundError: makerhub.archive.three_mf`

- [ ] **Step 3: 实现 `three_mf.py` 并登记 handler**

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/archive -v`
Expected: 全部 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/archive/three_mf.py makerhub/archive/handlers.py makerhub/tests/archive
git commit -m "feat: 新增 3MF 授权下载 handler 与文件校验"
```

---

### Task 10: 批量发现与 `discover_batch` handler

**Files:**
- Create: `makerhub/archive/discovery.py`
- Modify: `makerhub/archive/handlers.py`（登记 `"discover_batch": (discovery.discover_batch, ("browse",))`）
- Fixtures: `author_profile.json`、`author_hits_p1.json`、`author_hits_p2.json`、`collection_hits.json`、作者上传页 HTML `author_upload.html`（HTML 兜底用）
- Test: `makerhub/tests/archive/test_discovery.py`

**Interfaces:**
- Consumes: Task 4 `detect_archive_mode`、`extract_author_handle`、`extract_collection_id`、`normalize_source_url`、listing 解析函数、`extract_uid`；Task 6 `MakerWorldFetcher`；Task 8 `archive_dedupe_key`；`enqueue`
- Produces（`discovery.py`）：
  - `@dataclass DiscoveredModel: source_model_id: str; url: str; title: str`
  - `@dataclass DiscoveryResult: items: list[DiscoveredModel]; expected_total: int | None; complete: bool; strategy: Literal["author_api","collection_api","favorites_api","html"]; source_name: str`
  - `PAGE_SIZE = 20`、`MAX_PAGES = 100`
  - `discover_source(fetcher: MakerWorldFetcher, site: SiteProfile, url: str, *, max_pages: int = MAX_PAGES) -> DiscoveryResult`
  - `discover_batch(ctx: JobContext, job: Job) -> dict`：`job.target={"url","site","mode"}`；对每个发现项 `enqueue("archive_model", site=..., target={"url","site","source_model_id"}, parent_id=job.id, dedupe_key=archive_dedupe_key(...))`；返回 `{"discovered": int, "enqueued": int, "expected_total": int | None, "complete": bool, "strategy": str, "source_name": str}`

策略（从 v0 `makerworld_pipeline/discovery.py` 挑选，其余 fallback 不搬）：
- `author_upload`：`fetcher.json(PROFILE_PATH)` → `extract_uid`（handle 形如 `user_<数字>` 时直接取数字，v0 `_is_synthetic_user_handle`）→ 分页 `AUTHOR_DESIGNS`。
- `collection_models` 且 URL 含 `/collections/<id>`：分页 `COLLECTION_DESIGNS`。
- `collection_models`（`/@handle/collections/models`，默认收藏夹）：解析 uid 后分页 `FAVORITES_DESIGNS`。
- 分页终止：本页无新项、`extract_has_next is False`、已达 `expected_total`、或达到 `max_pages`。
- API 策略抛 `ParseError` 或首屏 0 项时回退 `html`：`fetcher.html(url)` + `extract_page_links`，按 v0 `_page_variants` 的前两种变体（`?page=N`、`?page=N&limit=20`）翻页。
- `complete = expected_total is None or len(items) >= expected_total`；按 `source_model_id` 去重并保持源端顺序。
- `source_name`：作者 handle 或合集标题（从 hits/next_data 中取，取不到用 URL）。

- [ ] **Step 1: 写失败测试**

```python
from makerhub.archive.discovery import discover_source, discover_batch
from makerhub.archive.fetch import MakerWorldFetcher
from makerhub.sites.profiles import get_site
from makerhub.tests.archive.fakes import FakeGateway, install_plain, make_ctx

AUTHOR = "https://makerworld.com.cn/zh/@maker/upload"

def test_author_upload_paginates_api(monkeypatch, load_json):
    install_plain(monkeypatch, json={
        "/v1/design-service/profile/maker": load_json("author_profile.json"),
        "/v1/design-service/published/9001/design?offset=0&limit=20": load_json("author_hits_p1.json"),
        "/v1/design-service/published/9001/design?offset=20&limit=20": load_json("author_hits_p2.json"),
    }, html={})
    r = discover_source(MakerWorldFetcher(FakeGateway(), "cn"), get_site("cn"), AUTHOR)
    assert r.strategy == "author_api" and len(r.items) == 25 and r.expected_total == 25 and r.complete
    assert len({i.source_model_id for i in r.items}) == 25

def test_discovery_incomplete_is_reported_not_failed(monkeypatch, load_json, db_session, session_factory):
    url = "https://makerworld.com.cn/zh/collections/77-abc"
    install_plain(monkeypatch, json={
        "/v1/design-service/favorites/77/designs?offset=0&limit=20": load_json("collection_hits.json"),
        "/v1/design-service/favorites/77/designs?offset=20&limit=20": {"hits": [], "total": 7},
    }, html={})
    from makerhub.jobs.queue import enqueue
    job = enqueue(db_session, "discover_batch", site="cn", target={"url": url, "site": "cn", "mode": "collection_models"})
    db_session.commit()
    out = discover_batch(make_ctx(session_factory, FakeGateway()), job)
    assert (out["discovered"], out["enqueued"], out["expected_total"], out["complete"]) == (5, 5, 7, False)

def test_discover_batch_dedupes_children(...):
    # 连续两次 discover_batch：第二次 out["enqueued"] == 0（dedupe 命中已有 queued archive_model）

def test_html_fallback_when_api_empty(...):
    # profile 接口抛 ParseError，作者页 HTML 含 3 个 /zh/models/ 链接：r.strategy == "html" 且 len(r.items) == 3
```

（`enqueued` 只统计本次新建的 job：`enqueue` 返回的 job 若 `parent_id == 当前 discover job.id` 计为新建，dedupe 命中别的父任务创建的 job 不计。）

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/archive/test_discovery.py -v`
Expected: FAIL，`ModuleNotFoundError`

- [ ] **Step 3: 实现 `discovery.py` 并登记 handler**（文件 ≤ 800 行）

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/archive -v && wc -l makerhub/archive/discovery.py`
Expected: 全部 passed；行数 < 800

- [ ] **Step 5: Commit**

```bash
git add makerhub/archive/discovery.py makerhub/archive/handlers.py makerhub/tests/archive
git commit -m "feat: 新增作者页与合集批量发现 handler"
```

---

### Task 11: 缺失 3MF 视图与重试/取消 API

**Files:**
- Create: `makerhub/archive/missing.py`、`makerhub/archive/api.py`（本任务建 `router` 与缺失/额度接口）
- Modify: `makerhub/core/app.py`（若阶段 01 不是自动发现 router，则在 `create_app()` 中 `include_router(archive.api.router)`）
- Test: `makerhub/tests/archive/test_missing.py`、`test_api_missing.py`

**Interfaces:**
- Consumes: `ModelFile`、`Model`、`ModelSource`；`makerhub.jobs.models.Job`、`enqueue`、`cancel`；Task 8 `three_mf_dedupe_key`；Task 7 `quota_status`；`require_user()`、`get_session`；`all_sites()`
- Produces：
  - `missing.py`：
    - `@dataclass MissingThreeMf: file_id: int; model_id: int; model_title: str; instance_title: str; site: str; source_model_id: str; instance_id: str; url: str; state: str; last_error_code: str | None; job_id: int | None; job_state: str | None; updated_at: datetime`
    - `list_missing_three_mf(session, *, site: SiteKey | None = None, state: str | None = None, limit: int = 100, offset: int = 0) -> tuple[list[MissingThreeMf], int]`：`kind='three_mf' AND state <> 'present'`，排除 `models.deleted_at IS NOT NULL` 与 `model_sources.three_mf_skip_reason IS NOT NULL`；`job_*` 取 `jobs.dedupe_key = three_mf_dedupe_key(...)` 的最新一条；按 `updated_at desc` 排序；返回 `(items, total)`
    - `retry_missing(session, file_id: int) -> Job`（dedupe 入队 `download_3mf`；文件不存在或已 present 抛 `MakerHubError(code="not_missing", http_status=404)`）
    - `retry_all_missing(session, *, site: SiteKey | None = None) -> int`（返回新入队数）
    - `cancel_missing(session, file_id: int) -> bool`（取消该配置的活动 job；无活动 job 返回 `False`）
  - `api.py` 路由（`router = APIRouter(prefix="/api")`，均 `Depends(require_user())`）：
    - `GET /api/archive/missing-3mf?site=&state=&limit=&offset=` → `{"items": [MissingThreeMf...], "total": int}`
    - `POST /api/archive/missing-3mf/{file_id}/retry` → `{"job_id": int}`
    - `POST /api/archive/missing-3mf/retry-all`（body `{"site": SiteKey | null}`）→ `{"queued": int}`
    - `POST /api/archive/missing-3mf/{file_id}/cancel` → `{"cancelled": bool}`
    - `GET /api/archive/three-mf-quota` → `{"items": [quota_status(site) for site in all_sites()]}`

- [ ] **Step 1: 写失败测试**

```python
from makerhub.archive.missing import list_missing_three_mf, retry_missing, retry_all_missing, cancel_missing

def test_missing_view_filters_by_state(db_session, seed_model_files):
    seed_model_files(states=["present", "missing", "verification_required"], deleted_extra=True, skipped_extra=True)
    items, total = list_missing_three_mf(db_session)
    assert total == 2 and {i.state for i in items} == {"missing", "verification_required"}
    assert list_missing_three_mf(db_session, state="verification_required")[1] == 1
    assert list_missing_three_mf(db_session, site="global")[1] == 0

def test_retry_is_deduped_and_cancel(db_session, seed_model_files):
    fid = seed_model_files(states=["missing"])[0]
    j1 = retry_missing(db_session, fid); j2 = retry_missing(db_session, fid)
    assert j1.id == j2.id
    assert retry_all_missing(db_session) == 0
    assert list_missing_three_mf(db_session)[0][0].job_state == "queued"
    assert cancel_missing(db_session, fid) is True and cancel_missing(db_session, fid) is False

def test_api_missing_requires_login(anon_client):
    assert anon_client.get("/api/archive/missing-3mf").status_code == 401

def test_api_missing_list_and_quota(auth_client, seed_model_files):
    seed_model_files(states=["missing"])
    body = auth_client.get("/api/archive/missing-3mf").json()
    assert body["total"] == 1 and body["items"][0]["instance_id"]
    quota = auth_client.get("/api/archive/three-mf-quota").json()["items"]
    assert {q["site"] for q in quota} == {"cn", "global"}
```

（`anon_client` / `auth_client` 使用阶段 01 conftest 中已有的 TestClient fixture；`seed_model_files` 放在 `makerhub/tests/archive/conftest.py`，返回 file_id 列表。）

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/archive/test_missing.py makerhub/tests/archive/test_api_missing.py -v`
Expected: FAIL，`ModuleNotFoundError: makerhub.archive.missing`

- [ ] **Step 3: 实现 `missing.py`、`api.py` 并挂载 router**

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/archive -v`
Expected: 全部 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/archive/missing.py makerhub/archive/api.py makerhub/core/app.py makerhub/tests/archive
git commit -m "feat: 新增缺失 3MF 视图与重试取消接口"
```

---

### Task 12: `POST /api/archive`（兼容 v0）与 `enqueue_archive`

**Files:**
- Modify: `makerhub/archive/service.py`、`makerhub/archive/api.py`
- Test: `makerhub/tests/archive/test_service.py`、`test_api_archive.py`

**Interfaces:**
- Consumes: Task 4 `normalize_source_url`、`site_for_url`、`detect_archive_mode`、`extract_model_id`、`canonical_model_url`；Task 8 dedupe key；`enqueue`；`require_permission("archive_write")`；`log_event`
- Produces：
  - `service.py`：
    - `@dataclass ArchiveSubmitResult: accepted: bool; mode: ArchiveMode; task_id: int | None; message: str; code: str | None; deduplicated: bool`
    - `enqueue_archive(session, url: str, *, priority: int = 0) -> ArchiveSubmitResult`：空 URL → `code="empty_url"`；`site_for_url` 为 `None` → `code="unsupported_site"`；mode `unknown` → `code="unsupported_url"`（三者 `accepted=False`、不入队）。`single_model` → `enqueue("archive_model", target={"url": canonical_model_url, "site", "source_model_id"}, dedupe_key=archive_dedupe_key)`；`author_upload`/`collection_models` → `enqueue("discover_batch", target={"url": normalized, "site", "mode"}, dedupe_key=discover_dedupe_key)`。`deduplicated` = 返回的 job 在调用前已存在。message 固定文案：新建 `"归档任务已加入队列。"`，dedupe `"该链接已在队列中。"`。
  - `api.py`：
    - `class ArchiveRequest(BaseModel): url: str; preview_token: str = ""; create_subscription: bool = False; subscription_name: str = ""`
    - `POST /api/archive`（`Depends(require_permission("archive_write"))`）→ HTTP 200，`{"accepted","mode","task_id","message","code","deduplicated"}`；`create_subscription=True` 时额外返回 `"subscription_created": false, "subscription_error": "subscriptions_unavailable"`（阶段 07 接管该分支）；`preview_token` 接受并忽略。每次调用 `log_event("archive","info","archive_submitted", url=redact(url), mode=..., task_id=..., accepted=...)`。

- [ ] **Step 1: 写失败测试**

```python
from makerhub.archive.service import enqueue_archive

def test_single_model_enqueues_archive_job(db_session):
    r = enqueue_archive(db_session, "https://makerworld.com.cn/zh/models/2416065-demo?from=search")
    assert r.accepted and r.mode == "single_model" and r.task_id and not r.deduplicated
    r2 = enqueue_archive(db_session, "makerworld.com.cn/zh/models/2416065")
    assert r2.task_id == r.task_id and r2.deduplicated and r2.message == "该链接已在队列中。"

def test_batch_url_enqueues_discover(db_session):
    r = enqueue_archive(db_session, "https://makerworld.com/en/@maker/upload")
    assert r.mode == "author_upload"
    from makerhub.jobs.models import Job
    assert db_session.get(Job, r.task_id).kind == "discover_batch"

def test_rejects_unknown(db_session):
    assert enqueue_archive(db_session, "").code == "empty_url"
    assert enqueue_archive(db_session, "https://thingiverse.com/thing:1").code == "unsupported_site"
    assert enqueue_archive(db_session, "https://makerworld.com.cn/zh").code == "unsupported_url"

def test_post_archive_with_api_token(client, api_token_factory):
    token = api_token_factory(["archive_write"])
    resp = client.post("/api/archive", json={"url": "https://makerworld.com.cn/zh/models/2416065"},
                       headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert set(resp.json()) >= {"accepted", "mode", "task_id", "message"} and resp.json()["accepted"] is True

def test_post_archive_requires_permission(client, api_token_factory):
    token = api_token_factory(["models_read"])
    assert client.post("/api/archive", json={"url": "x"}, headers={"Authorization": f"Bearer {token}"}).status_code == 403

def test_post_archive_create_subscription_is_explicit(auth_client):
    body = auth_client.post("/api/archive", json={"url": "https://makerworld.com.cn/zh/@maker/upload",
                                                  "create_subscription": True}).json()
    assert body["subscription_created"] is False and body["subscription_error"] == "subscriptions_unavailable"
```

（`client`、`auth_client`、`api_token_factory` 用阶段 01 conftest 中的 fixture；Token 传递方式以阶段 01 鉴权实现为准。）

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/archive/test_service.py makerhub/tests/archive/test_api_archive.py -v`
Expected: FAIL，`ImportError: cannot import name 'enqueue_archive'`

- [ ] **Step 3: 实现 `enqueue_archive` 与 `POST /api/archive`**

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/archive -v`
Expected: 全部 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/archive/service.py makerhub/archive/api.py makerhub/tests/archive
git commit -m "feat: 新增兼容 v0 的 POST /api/archive 归档入口"
```

---

### Task 13: 前端归档表单与缺失 3MF 面板

**Files:**
- Create: `webui/src/api/archive.js`
- Create: `webui/src/components/archive/ArchiveSubmitForm.vue`、`webui/src/components/archive/MissingThreeMfPanel.vue`
- Modify: 阶段 03 的任务页（`webui/src/pages/TasksPage.vue`，以实际文件名为准）：顶部放 `ArchiveSubmitForm`，任务列表下方放 `MissingThreeMfPanel`
- Test: `webui/src/components/archive/__tests__/ArchiveSubmitForm.spec.js`、`MissingThreeMfPanel.spec.js`

**Interfaces:**
- Consumes: 阶段 01 的前端请求封装（`webui/src/api/` 下，返回解析后的 JSON，失败抛带 `code`/`message` 的错误）；Task 11/12 的 HTTP 接口
- Produces：
  - `archive.js`：`submitArchive(url: string)` → `POST /api/archive {url}`；`listMissing3mf({site, state, limit, offset})` → `GET /api/archive/missing-3mf`；`retryMissing3mf(fileId)` → `POST /api/archive/missing-3mf/${fileId}/retry`；`retryAllMissing3mf(site = null)` → `POST /api/archive/missing-3mf/retry-all {site}`；`cancelMissing3mf(fileId)` → `POST /api/archive/missing-3mf/${fileId}/cancel`；`getThreeMfQuota()` → `GET /api/archive/three-mf-quota`
  - `ArchiveSubmitForm`：无 props；emits `submitted(result)`（result 为后端 JSON）。输入框 + 「归档」按钮；空白输入时按钮 `disabled`；`accepted=false` 时显示 `message` 并在元素上带 `data-code`；提交成功清空输入。
  - `MissingThreeMfPanel`：props `site: 'cn' | 'global' | null = null`、`refreshKey: number = 0`（变化即重新加载）；无 emits。挂载时并行请求 `listMissing3mf` 与 `getThreeMfQuota`；表格列：模型、配置、站点、状态（`missing` 显示「缺失」，`verification_required` 显示「需要验证」）、原因 `last_error_code`、任务状态、操作（重试 / 取消，取消仅在 `job_state` 为 `queued|blocked|running` 时显示）；表头右侧「全部重试」与额度文字 `今日 ${used}/${limit}`（`limit <= 0` 显示「不限」）；操作后重新加载。样式遵循 `docs/UI_DESIGN_SYSTEM.md`（紧凑表格、6/8px 圆角、无 emoji）。

- [ ] **Step 1: 写失败测试**

```js
import { mount, flushPromises } from '@vue/test-utils'
import { vi, test, expect } from 'vitest'
vi.mock('../../../api/archive.js', () => ({
  submitArchive: vi.fn(), listMissing3mf: vi.fn(), retryMissing3mf: vi.fn(),
  retryAllMissing3mf: vi.fn(), cancelMissing3mf: vi.fn(), getThreeMfQuota: vi.fn(),
}))
import * as api from '../../../api/archive.js'
import ArchiveSubmitForm from '../ArchiveSubmitForm.vue'
import MissingThreeMfPanel from '../MissingThreeMfPanel.vue'

test('submit form disables on blank and emits result', async () => {
  api.submitArchive.mockResolvedValue({ accepted: true, task_id: 7, message: '归档任务已加入队列。' })
  const w = mount(ArchiveSubmitForm)
  expect(w.find('button').attributes('disabled')).toBeDefined()
  await w.find('input').setValue('https://makerworld.com.cn/zh/models/1')
  await w.find('form').trigger('submit'); await flushPromises()
  expect(api.submitArchive).toHaveBeenCalledWith('https://makerworld.com.cn/zh/models/1')
  expect(w.emitted('submitted')[0][0].task_id).toBe(7)
  expect(w.find('input').element.value).toBe('')
})

test('submit form shows rejection code', async () => {
  api.submitArchive.mockResolvedValue({ accepted: false, code: 'unsupported_site', message: '不支持的站点' })
  const w = mount(ArchiveSubmitForm)
  await w.find('input').setValue('https://x.test'); await w.find('form').trigger('submit'); await flushPromises()
  expect(w.find('[data-code="unsupported_site"]').text()).toContain('不支持的站点')
})

test('missing panel lists rows, quota and retries', async () => {
  api.listMissing3mf.mockResolvedValue({ total: 1, items: [{ file_id: 3, model_title: 'Demo', instance_title: 'P1',
    site: 'cn', state: 'verification_required', last_error_code: 'verification_required', job_state: 'blocked' }] })
  api.getThreeMfQuota.mockResolvedValue({ items: [{ site: 'cn', used: 3, limit: 100 }, { site: 'global', used: 0, limit: 0 }] })
  api.retryMissing3mf.mockResolvedValue({ job_id: 9 })
  const w = mount(MissingThreeMfPanel); await flushPromises()
  expect(w.text()).toContain('需要验证'); expect(w.text()).toContain('今日 3/100'); expect(w.text()).toContain('不限')
  await w.find('[data-action="retry"]').trigger('click'); await flushPromises()
  expect(api.retryMissing3mf).toHaveBeenCalledWith(3)
  expect(api.listMissing3mf).toHaveBeenCalledTimes(2)
  expect(w.find('[data-action="cancel"]').exists()).toBe(true)
})
```

- [ ] **Step 2: 运行确认失败**

Run: `npm --prefix webui test -- src/components/archive`
Expected: FAIL，找不到组件文件

- [ ] **Step 3: 实现 `archive.js` 与两个组件，挂到任务页**

- [ ] **Step 4: 运行确认通过并构建**

Run: `npm --prefix webui test -- src/components/archive && npm --prefix webui run build`
Expected: 3 passed；build 成功

- [ ] **Step 5: Commit**

```bash
git add webui/src/api/archive.js webui/src/components/archive webui/src/pages
git commit -m "feat: 新增归档提交表单与缺失 3MF 面板"
```

---

### Task 14: 阶段收尾：全量测试与约束检查

**Files:**
- 无新增；仅修复本步骤发现的问题

- [ ] **Step 1: 后端全量测试（含阶段 01–03）**

Run: `.venv-v1/bin/pytest makerhub -q`
Expected: 全部 passed，0 failed / 0 error

- [ ] **Step 2: 前端测试与构建**

Run: `npm --prefix webui test && npm --prefix webui run build`
Expected: 全部 passed；build 成功

- [ ] **Step 3: 迁移可往返**

Run: `.venv-v1/bin/alembic -c makerhub/alembic.ini downgrade -2 && .venv-v1/bin/alembic -c makerhub/alembic.ini upgrade head`（`alembic.ini` 位置以阶段 01 为准）
Expected: 两条命令均无报错

- [ ] **Step 4: 约束检查**

Run:
```bash
! grep -rnE "== *['\"](cn|global)['\"]|platform *==" makerhub/archive makerhub/library
! grep -rniE "geetest|turnstile|captcha_vision|opencv" makerhub/archive
find makerhub/archive makerhub/library makerhub/tests/archive makerhub/tests/library webui/src/components/archive -name "*.py" -o -name "*.vue" -o -name "*.js" | xargs wc -l | awk '$1>800 && $2!="total"'
```
Expected: 三条命令均无输出

- [ ] **Step 5: Commit（仅当前面步骤有修复）**

```bash
git add -A makerhub webui
git commit -m "test: 阶段 04 归档全量测试通过"
```

---

## Self-Review 记录

1. **Spec 覆盖**：§2 归档（单模型 Task 8、作者页/收藏夹/合集 Task 10、图片/评论/附件/打印配置 Task 5/8、3MF Task 9、缺失 3MF Task 11/13）；§3 3MF 额度/间隔/并发 Task 7；§5.3 普通 HTTP 优先 Task 6；§5.4 门禁分维度（handler `requires`）Task 8/9/10；§5.6 handler kinds `archive_model`/`discover_batch`/`download_3mf` 已覆盖；§5.7 表与目录规范、原子写、同名短 hash Task 1–3；§5.8.1 `POST /api/archive` 兼容 Task 12；§5.8 迁移「缺失 3MF 由 `model_files.state` 生成」—— Task 11 视图直接基于 `state`，迁移只需写入 `state="missing"` 行。验证卡片（§5.5）属阶段 05，本阶段只负责抛带 `model_id/instance_id` 的 `VerificationRequired` 并把文件置为 `verification_required`。
2. **步骤检查**：已把注释形式的测试都写明断言条件；算法只在原子预留 SQL 与节奏锁处给出。
3. **类型一致**：`MakerWorldFetcher.json/html`、`download_to(client, url, dest, *, signed)`、`ARCHIVE_HANDLERS`、dedupe key 函数、`add_file` 关键字在 Task 3/8/9/11 中一致；`ThreeMfInfo`、`MissingThreeMf`、`ArchiveSubmitResult`、`DiscoveryResult` 只在定义任务与使用任务出现，字段一致。
4. **Review Focus**：五条均已在对应任务中加入同名测试（Task 2、6、7、8/9、10）。
5. **比例**：代码块以测试断言为主，生产代码只有 SQL 与节奏伪代码。
