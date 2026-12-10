# MakerHub v1 阶段 06：模型库（library）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在阶段 04 已建好的 library 表与存储之上，交付模型库目录 API（列表/搜索/筛选/排序/分页、标签与作者 facets、详情、评论、flags、软删除、文件下载、全部下载、Bambu Studio 链接、手动附件）和 `webui` 的模型库页、模型详情页；`models_read` Token 接口路径与 v0 兼容。

**Architecture:** 配合总计划 `2026-12-10-makerhub-v1-00-master.md` 执行（目录结构与跨阶段接口 A–F 以总计划为准）。后端全部写在 `makerhub/library/` 内：`catalog.py`（列表查询，纯 SQLAlchemy 查询 + Postgres `pg_trgm`）、`detail.py`（详情/评论序列化）、`flags.py`、`files.py`（路径守卫与下载）、`downloads.py`（zip 与签名链接）、`attachments.py`、`keys.py`（模型 key 解析）、`errors.py`，路由集中在 `api.py`；数据库是唯一数据源，磁盘只存文件，所有文件访问经 `files.resolve_model_path()` 限制在模型目录内。前端在 `webui/src/pages/` 新增 `ModelsPage.vue`、`ModelDetailPage.vue`，组件放 `webui/src/components/library/`，API 调用集中在 `webui/src/api/library.js`。

**Tech Stack:** Python 3.12、FastAPI、SQLAlchemy 2.0 + Alembic、psycopg 3、Postgres 16 `pg_trgm`、BeautifulSoup4（描述 HTML 清洗）、pytest + `pgserver`；Vue 3 + vue-router + vitest + @vue/test-utils。

**Spec:** [docs/superpowers/specs/2026-12-10-makerhub-v1-rewrite-design.md](../specs/2026-12-10-makerhub-v1-rewrite-design.md)（同时读总计划 [2026-12-10-makerhub-v1-00-master.md](2026-12-10-makerhub-v1-00-master.md)）

## Global Constraints

- 所有工作在 `v1` 分支；不推送 GitHub。`app/`、`frontend/`、`tests/`（v0）只读，只能复制代码到新位置。
- 单文件 ≤ 800 行（含测试文件），超出必须拆分。
- 业务代码禁止 `if site == "cn"` / `== "global"` 分支；站点显示名一律取 `makerhub.sites.get_site(key).label`。
- 所有对外错误带 `code`：本阶段错误类全部继承 `MakerHubError`，定义在 `makerhub/library/errors.py`。
- 禁止新增 JSON blob 形式的运行状态；flags 用 `models` 表列，不用 settings/JSON。
- 已有文件不得原地改写：写盘一律经阶段 04 的 `atomic_write_stream()`（临时文件 `.<name>.tmp-<uuid>` + `fsync` + `os.replace`）。
- 日志与 API 响应不得含明文 Token、签名 URL 查询串；日志经 `log_event()`（内部 `redact()`）。Bambu 签名链接只在响应体返回给发起者，不写日志。
- 存储 UTC `timestamptz`，对外展示日期按 `Asia/Shanghai`。
- 任何文件下载路径必须限制在模型目录内（v0 `docs/modules/model_catalog.md`「修改时不能破坏」）；源端删除只是标记，不删本地文件；本地模型不展示评论板块；Bambu Studio 链接必须过期签名（TTL 600 秒）。
- UI 遵循 `AGENTS.md` 与 `docs/UI_DESIGN_SYSTEM.md`：深色紧凑工作台、light/dark/auto、6/8px 圆角、绿色强调、无渐变/玻璃拟态/emoji 图标；按钮必须有 disabled/loading/failure 状态。
- Commit 信息中文，`类型: 描述`。
- 运行命令：后端 `.venv-v1/bin/pytest makerhub -q`；前端 `npm --prefix webui test`；构建 `npm --prefix webui run build`。

## 本阶段决定

- **搜索选 `pg_trgm` + `LIKE`，不用全文检索**：标题大量是中文，Postgres 内置全文分词（`simple`/`english`）不切中文，`to_tsvector` 对「龙 摆件」类查询几乎不可用；trigram 子串匹配语义与 v0（`query in title/author/tags`）一致。实现：`models.search_text`（触发器维护的 `lower(title || ' ' || author_name || ' ' || tags)`）+ `GIN (search_text gin_trgm_ops)` 索引。CJK 或 <3 字符的词索引可能退化为扫描，但结果正确；万级模型量下可接受。
- **模型 key**：v1 主键为整数 `models.id`；为兼容 v0 链接与 Token 客户端，路由参数 `{key:path}` 同时接受 `"<id>"`、v0 短 key（如 `mwcn123`）、v0 `model_dir`（如 `local/abc`）。后两者由阶段 09 迁移写入 `models.legacy_short_key` / `models.legacy_dir`，本阶段只建列与解析，**不在代码里按站点前缀拆解**。
- **模型的 `source`**：主来源（`model_sources` 中 `id` 最小的一条）的 `site`；无来源记录即 `"local"`。筛选与 `source_counts` 都按此口径。
- **`/archive/{path}`**：保留 v0 前缀与 `models_read` 权限，但内容寻址改为新数据根下的相对路径（`makerworld/<site>/<id>/images/x.jpg`）；图片 URL 一律由后端生成。

### v0 中 `models_read` Token 可访问的路径（来自 `app/core/api_permissions.py`）

| v0 路径（GET） | v1 归属 |
|---|---|
| `/archive/*` | 本阶段 Task 6 |
| `/api/models` | 本阶段 Task 2 |
| `/api/models/flags` | 本阶段 Task 5 |
| `/api/models/*`（含 `tags`、`{model_dir}`、`{model_dir}/comments`、`{model_dir}/download-all`） | 本阶段 Task 3/4/6/7；新增 `authors`、`files/{id}`、`attachments/{id}` 同样走 `models_read` |
| `/api/models/light` | 本阶段 Task 2（别名，返回同 `/api/models`） |
| `/api/dashboard`、`/api/tasks`、`/api/events/*` | 阶段 03/05 |
| `/api/source-library`、`/api/source-library/*`、`/api/subscriptions`、`/api/remote-refresh` | 阶段 07 |

v0 中 `/api/models/flags/*`（POST）、`/api/models/delete`、附件上传/删除、`bambu-studio-link` 为 session-only，v1 保持 session-only（`require_user()`）。

### 阶段 04 前置表结构（本计划消费的列名）

本计划按下表引用阶段 04 的 ORM（`makerhub/library/models.py`）。Task 1 Step 1 先核对；若阶段 04 实际列名不同，以阶段 04 为准，在本阶段所有 Task 中同名替换并在 Task 1 commit 信息中注明。

| 表 / ORM 类 | 列 |
|---|---|
| `models` / `Model` | `id`, `title`, `author_name`, `author_url`, `author_avatar_rel`(null), `description_html`, `tags text[]`, `dir_rel`(相对数据根的模型目录，如 `makerworld/cn/123`), `created_at`, `updated_at` |
| `model_sources` / `ModelSource` | `id`, `model_id`, `site`, `source_model_id`, `url`, `stats jsonb`（键 `downloads`/`likes`/`prints`/`favorites`/`views`/`comments`）, `published_at`, `source_deleted_at`(null), `raw_source_payload jsonb` |
| `model_files` / `ModelFile` | `id`, `model_id`, `kind`（`3mf`/`stl`/`step`/`obj`/…）, `instance_id`, `name`, `rel_path`（相对模型目录）, `size`, `sha256`, `state` |
| `model_images` / `ModelImage` | `id`, `model_id`, `kind`（`cover`/`gallery`/`instance`/`comment`）, `rel_path`, `remote_url`, `position` |
| `model_attachments` / `ModelAttachment` | `id`, `model_id`, `name`, `category`, `rel_path`, `size`, `created_at` |
| `comments` / `Comment` | `id`, `model_id`, `source_comment_id`, `parent_id`, `author jsonb`, `content`, `images jsonb`, `likes`, `commented_at` |

## Review Focus

- **搜索词含 `%`、`_`、`\`、单个中文字符、前后空格或多个空格**：按字面子串匹配、多词 AND，不报错、不退化成返回全部（Task 2 `test_search_escapes_like_wildcards`、`test_search_single_cjk_char`）。
- **下载路径含 `..`、绝对路径、反斜杠、`%2e%2e` 解码后的穿越、或模型目录内符号链接指向目录外**：返回 `path_forbidden`，不读出文件（Task 6 `test_resolve_model_path_rejects_*`、`test_archive_route_rejects_traversal`）。
- **数据库记录 `present` 但 NAS 上文件已被手工删除**：单文件下载返回 404 `file_missing`，详情页照常打开，download-all 跳过该文件而非 500（Task 6 `test_download_file_missing_on_disk`、Task 7 `test_zip_skips_missing_files`）。
- **软删除的模型**：默认列表、`source_counts`、标签/作者 facets 全部不计入；详情仍可打开并可恢复；重复删除/恢复幂等（Task 3 `test_facets_exclude_deleted`、Task 5 `test_soft_delete_idempotent`）。
- **v0 旧链接与旧 Token 客户端**：`/api/models/mwcn123`、`/api/models/local/abc` 与数字 id 解析到同一模型；未知 key 返回 404 `model_not_found` 而非 500；无 `models_read` 的 Token 被拒（Task 1 `test_resolve_model_key_variants`、Task 4 `test_detail_route_legacy_dir_with_slash`、Task 2 `test_models_route_permissions`）。

---

## 文件结构

| 文件 | 职责 |
|---|---|
| `makerhub/alembic/versions/0601_library_catalog.py` | flags/legacy/origin 列、`search_text` 触发器、trgm 索引 |
| `makerhub/library/models.py`（Modify） | ORM 增加上述列映射 |
| `makerhub/library/errors.py` | 本阶段错误类 |
| `makerhub/library/keys.py` | `resolve_model_key()` |
| `makerhub/library/catalog.py` | 列表查询、facets、卡片序列化、`asset_url()` |
| `makerhub/library/detail.py` | 详情、实例、评论分页、描述 HTML 清洗 |
| `makerhub/library/flags.py` | 收藏/已打印/软删除 |
| `makerhub/library/files.py` | 路径守卫、单文件解析 |
| `makerhub/library/downloads.py` | download-all zip、Bambu 签名链接 |
| `makerhub/library/attachments.py` | 手动附件上传/删除 |
| `makerhub/library/api.py` | 全部路由，导出 `router` |
| `makerhub/tests/library/conftest.py` | `library_root`、`make_model` 夹具 |
| `webui/src/api/library.js` | 前端 API 函数 |
| `webui/src/components/library/*.vue` | `ModelCard`、`ModelFilterBar`、`ModelGallery`、`ModelFileList`、`ModelAttachments`、`ModelComments` |
| `webui/src/pages/ModelsPage.vue`、`ModelDetailPage.vue` | 页面 |
| `docs/modules/library.md` | v1 模块说明 |

---

### Task 1: 目录列补齐、搜索索引与模型 key 解析

**Files:**
- Create: `makerhub/alembic/versions/0601_library_catalog.py`
- Modify: `makerhub/library/models.py`
- Create: `makerhub/library/errors.py`
- Create: `makerhub/library/keys.py`
- Create: `makerhub/tests/library/conftest.py`
- Test: `makerhub/tests/library/test_keys.py`、`makerhub/tests/library/test_catalog_schema.py`

**Interfaces:**
- Consumes: `Base`、`session_scope()`（A）；`LibraryPaths`、`Model` 等 ORM（F）；`override_settings(library_dir=...)`（A）；阶段 01 conftest 的 `db_session` 夹具（每测试回滚的 `Session`）。
- Produces:
  - ORM 新列：`Model.favorite: bool = False`、`Model.printed: bool = False`、`Model.deleted_at: datetime | None`、`Model.legacy_dir: str | None`（unique）、`Model.legacy_short_key: str | None`（unique）、`Model.search_text: str`（只读，触发器维护）；`ModelAttachment.origin: Literal["source","manual"] = "source"`。
  - `makerhub/library/errors.py`：
    ```python
    class ModelNotFound(MakerHubError): code = "model_not_found"; http_status = 404
    class FileNotFound(MakerHubError): code = "file_not_found"; http_status = 404
    class FileMissing(MakerHubError): code = "file_missing"; http_status = 404      # detail: {"state"}
    class PathForbidden(MakerHubError): code = "path_forbidden"; http_status = 403
    class InvalidFlag(MakerHubError): code = "invalid_flag"; http_status = 400
    class AttachmentTooLarge(MakerHubError): code = "attachment_too_large"; http_status = 413
    class AttachmentNotManual(MakerHubError): code = "attachment_not_manual"; http_status = 400
    class BambuRequires3mf(MakerHubError): code = "bambu_requires_3mf"; http_status = 400
    class LinkExpired(MakerHubError): code = "link_expired"; http_status = 403
    class LinkInvalid(MakerHubError): code = "link_invalid"; http_status = 403
    class NothingToDownload(MakerHubError): code = "nothing_to_download"; http_status = 404
    ```
  - `def resolve_model_key(session: Session, key: str) -> Model`（`keys.py`；不过滤软删除）
  - 夹具 `library_root(tmp_path) -> Path`（`override_settings(library_dir=tmp_path)`）与 `make_model(**kw) -> Model`，签名：
    ```python
    def make_model(*, title="Model", author_name="Author", tags=(), site: SiteKey | None = "cn",
                   source_model_id: str | None = None, stats: dict | None = None,
                   published_at=None, created_at=None, files: Sequence[dict] = (),
                   images: Sequence[dict] = (), attachments: Sequence[dict] = (),
                   comments: Sequence[dict] = (), raw: dict | None = None,
                   legacy_dir=None, legacy_short_key=None, favorite=False, printed=False,
                   deleted=False, source_deleted=False) -> Model
    # files/images/attachments 项: {"kind"/"category", "name", "rel_path", "content": bytes | None, "state", "instance_id"}
    # content 非 None 时写入 library_root/dir_rel/rel_path；site=None 生成 local/<uuid> 模型（无 model_sources）
    ```

- [ ] **Step 1: 核对阶段 04 表结构与 pg_trgm 可用性**

Run: `.venv-v1/bin/python -c "from makerhub.library.models import Model, ModelSource, ModelFile, ModelImage, ModelAttachment, Comment; print([c.name for c in Model.__table__.columns])"`
Expected: 输出包含「阶段 04 前置表结构」表中 `models` 的全部列。其余五类同样核对。

同时确认 ORM 关系属性存在：`Model.sources`、`Model.files`、`Model.images`、`Model.attachments`、`Model.comments`（本计划测试直接使用）。缺少的关系在本任务 Step 5 补到 `makerhub/library/models.py`。

- [ ] **Step 2: 写失败测试**

```python
# makerhub/tests/library/test_catalog_schema.py
from sqlalchemy import text

def test_search_text_trigger_fills_lowercase(db_session, make_model):
    m = make_model(title="Benchy 船", author_name="Alice", tags=["Boat", "PLA"])
    db_session.flush(); db_session.refresh(m)
    assert m.search_text == "benchy 船 alice boat pla"

def test_search_text_follows_title_update(db_session, make_model):
    m = make_model(title="Old")
    m.title = "New Name"; db_session.flush(); db_session.refresh(m)
    assert m.search_text.startswith("new name ")

def test_trgm_index_exists(db_session):
    names = db_session.execute(text(
        "select indexname from pg_indexes where tablename='models'")).scalars().all()
    assert "ix_models_search_text_trgm" in names

def test_pg_trgm_extension_installed(db_session):
    # 若 upgrade 时报 extension "pg_trgm" is not available：停止并上报主控（pgserver 缺 contrib）
    assert db_session.execute(text("select 1 from pg_extension where extname='pg_trgm'")).scalar() == 1

def test_flag_defaults(db_session, make_model):
    m = make_model()
    assert (m.favorite, m.printed, m.deleted_at) == (False, False, None)
```

```python
# makerhub/tests/library/test_keys.py
import pytest
from makerhub.library.keys import resolve_model_key
from makerhub.library.errors import ModelNotFound

def test_resolve_model_key_variants(db_session, make_model):
    m = make_model(legacy_dir="local/abc", legacy_short_key="mwcn123")
    assert resolve_model_key(db_session, str(m.id)).id == m.id
    assert resolve_model_key(db_session, "mwcn123").id == m.id
    assert resolve_model_key(db_session, "/local/abc/").id == m.id

def test_resolve_model_key_includes_soft_deleted(db_session, make_model):
    m = make_model(deleted=True)
    assert resolve_model_key(db_session, str(m.id)).id == m.id

@pytest.mark.parametrize("bad", ["", "   ", "999999999", "../etc", "mwcn"])
def test_resolve_model_key_unknown(db_session, bad):
    with pytest.raises(ModelNotFound) as exc:
        resolve_model_key(db_session, bad)
    assert exc.value.code == "model_not_found" and exc.value.http_status == 404
```

- [ ] **Step 3: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_catalog_schema.py makerhub/tests/library/test_keys.py -v`
Expected: FAIL（`ImportError: makerhub.library.keys` / 夹具 `make_model` 不存在）

- [ ] **Step 4: 写 Alembic revision `0601_library_catalog`**

`down_revision` 取 `.venv-v1/bin/alembic -c makerhub/alembic.ini heads` 的当前 head。`upgrade()` 依次：
1. `CREATE EXTENSION IF NOT EXISTS pg_trgm`；
2. 对 `favorite bool not null default false`、`printed bool not null default false`、`deleted_at timestamptz null`、`legacy_dir text null unique`、`legacy_short_key text null unique`、`search_text text not null default ''` 以及 `model_attachments.origin text not null default 'source'`：用 `sa.inspect(op.get_bind()).get_columns()` 判断，仅添加阶段 04 未建的列（幂等）；
3. 触发器（`array_to_string` 非 IMMUTABLE，不能用生成列，所以用触发器）：

```sql
CREATE OR REPLACE FUNCTION models_search_text_fn() RETURNS trigger AS $$
BEGIN
  NEW.search_text := lower(coalesce(NEW.title,'') || ' ' || coalesce(NEW.author_name,'')
                     || ' ' || coalesce(array_to_string(NEW.tags, ' '), ''));
  RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER models_search_text_trg BEFORE INSERT OR UPDATE OF title, author_name, tags
  ON models FOR EACH ROW EXECUTE FUNCTION models_search_text_fn();
UPDATE models SET title = title;   -- 回填已有行
CREATE INDEX ix_models_search_text_trgm ON models USING gin (search_text gin_trgm_ops);
CREATE INDEX ix_models_deleted_created ON models (deleted_at, created_at DESC, id DESC);
```

`downgrade()` 删除索引、触发器、函数与本 revision 添加的列。

- [ ] **Step 5: ORM 映射与错误类、夹具、`resolve_model_key`**

`Model.search_text` 用 `mapped_column(server_default="", ...)` 并在 `__mapper_args__` 中 `eager_defaults=True` 或测试中 `refresh`；不在 Python 中赋值。
`resolve_model_key`：`key.strip().strip("/")`；空串 → `ModelNotFound`；全数字且 ≤ 2^63-1 → 按 `id`；否则依次按 `legacy_short_key`、`legacy_dir` 等值查找；都无 → `ModelNotFound(detail={"key": key[:200]})`。

- [ ] **Step 6: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_catalog_schema.py makerhub/tests/library/test_keys.py -v`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add makerhub/alembic/versions/0601_library_catalog.py makerhub/library/models.py makerhub/library/errors.py makerhub/library/keys.py makerhub/tests/library/conftest.py makerhub/tests/library/test_catalog_schema.py makerhub/tests/library/test_keys.py
git commit -m "feat: 模型库补齐 flags/兼容 key 列与 trigram 搜索索引"
```

---

### Task 2: 列表查询（搜索/筛选/排序/分页）与 `GET /api/models`

**Files:**
- Create: `makerhub/library/catalog.py`
- Create: `makerhub/library/api.py`
- Modify: `makerhub/core/app.py`（若 `create_app()` 尚未挂载 `makerhub.library.api.router`）
- Test: `makerhub/tests/library/test_catalog_list.py`、`makerhub/tests/library/test_api_list.py`

**Interfaces:**
- Consumes: Task 1 ORM 列与 `make_model`；`get_site(key).label`（B）；`require_permission("models_read")`（A）；阶段 01 夹具 `app_client`（已登录 session 的 `TestClient`）、`anon_client`、`token_headers(permissions: list[str]) -> dict`。
- Produces（`catalog.py`）：
  ```python
  SortKey = Literal["collectDate", "publishDate", "downloads", "likes", "prints"]
  SourceFilter = Literal["all", "cn", "global", "local"]
  DeletedMode = Literal["exclude", "only", "include"]
  @dataclass(frozen=True)
  class ModelQuery:
      q: str = ""; source: SourceFilter = "all"; tag: str = ""; author: str = ""
      favorite: bool | None = None; printed: bool | None = None
      missing_3mf: bool = False; source_deleted: bool = False
      deleted: DeletedMode = "exclude"; model_ids: tuple[int, ...] | None = None
      sort: SortKey = "collectDate"; page: int = 1; page_size: int = 8
  @dataclass
  class ModelPage:
      items: list[dict]; filtered_total: int; total: int; page: int; page_size: int
      has_more: bool; source_counts: dict[str, int]       # 键 all/cn/global/local
  def list_models(session: Session, query: ModelQuery) -> ModelPage: ...
  def query_from_params(*, q="", source="all", tag="", author="", sort="collectDate", page=1,
                        page_size=8, limit=0, favorite=None, printed=None, missing_3mf=False,
                        source_deleted=False, deleted="exclude") -> ModelQuery: ...
  def asset_url(model: Model, rel_path: str | None) -> str | None: ...   # "/archive/" + quote(f"{dir_rel}/{rel_path}")
  def serialize_model_card(model: Model, primary: ModelSource | None, missing_3mf_count: int,
                           cover_rel: str | None) -> dict: ...
  ```
  卡片 JSON 键（固定）：`id:int`、`key:str(id)`、`model_dir:str`（`legacy_dir` 或 `str(id)`，v0 兼容）、`detail_path:"/models/<id>"`、`title`、`source`、`source_label`（`get_site().label`；local 为 `"本地模型"`）、`source_model_id`、`origin_url`、`author:{name,url,avatar_url}`、`cover_url`（无封面为 `null`）、`tags`、`stats:{downloads,likes,prints}`、`collected_at`（ISO UTC）、`collect_date`、`published_at`、`publish_date`（`Asia/Shanghai` 的 `YYYY-MM-DD`，无则 `""`）、`flags:{favorite,printed,deleted,source_deleted}`、`local_flags:{favorite,printed,deleted}`（v0 兼容）、`missing_3mf_count:int`。
- Produces（`api.py`）：`router = APIRouter()`；`GET /api/models` 与别名 `GET /api/models/light`，query 参数即 `query_from_params` 的参数，响应 `{"items","count","filtered_total","total","page","page_size","has_more","source_counts","filters":{"q","source","tag","author","sort"}}`。

规则（测试据此写）：
- `q`：截断 200 字符；`strip().lower().split()` 取前 8 个词，每个词按 `\`→`\\`、`%`→`\%`、`_`→`\_` 转义后 `search_text LIKE '%'||term||'%' ESCAPE '\'`，多词 AND。
- `tag`：大小写不敏感等值匹配 `tags` 任一元素。v0 特殊值映射（`query_from_params` 内）：`__favorite__`→`favorite=True`，`__printed__`→`printed=True`，`__source_deleted__`→`source_deleted=True`，`__local_deleted__`→`deleted="only"`，映射后 `tag=""`。
- `author`：`lower(author_name) = lower(:author)`。
- `missing_3mf=True`：存在 `kind='3mf'` 且 `state in ('missing','verification_required')` 的 `model_files`。
- `source_deleted=True`：任一 `model_sources.source_deleted_at is not null`。
- 排序：`collectDate`=`created_at desc, id desc`；`publishDate`=主来源 `published_at desc nulls last, id desc`；`downloads/likes/prints`=主来源 `(stats->>'<k>')::bigint desc nulls last, id desc`。
- 分页：`page ≥ 1`，`1 ≤ page_size ≤ 120`；`limit > 0`（≤ 2000）时等价 `page=1, page_size=limit`；超出范围页返回空 `items`、`has_more=False`。
- `total` 与 `source_counts` 只统计未软删除模型，与其余筛选无关；`filtered_total` 为当前筛选结果数。
- 列表查询不得 N+1：主来源、封面、缺失 3MF 计数用子查询/lateral 一次取回。

- [ ] **Step 1: 写失败测试（服务层）**

```python
# makerhub/tests/library/test_catalog_list.py
from makerhub.library.catalog import ModelQuery, list_models, query_from_params
from makerhub.sites.profiles import get_site   # 以阶段 02 实际导出位置为准

def ids(page): return [i["id"] for i in page.items]

def test_default_hides_deleted_and_sorts_by_collect(db_session, make_model):
    a = make_model(title="A"); b = make_model(title="B"); make_model(title="C", deleted=True)
    page = list_models(db_session, ModelQuery())
    assert ids(page) == [b.id, a.id] and page.total == 2 and page.filtered_total == 2

def test_search_matches_title_author_tag_multiword(db_session, make_model):
    m = make_model(title="Dragon 摆件", author_name="Bob", tags=["Toy"])
    make_model(title="Dragon Other")
    assert ids(list_models(db_session, ModelQuery(q="  dragon   TOY "))) == [m.id]
    assert ids(list_models(db_session, ModelQuery(q="bob"))) == [m.id]

def test_search_escapes_like_wildcards(db_session, make_model):
    m = make_model(title="100% infill")
    make_model(title="100 percent")
    assert ids(list_models(db_session, ModelQuery(q="100%"))) == [m.id]
    assert ids(list_models(db_session, ModelQuery(q="_"))) == []
    assert ids(list_models(db_session, ModelQuery(q="\\"))) == []

def test_search_single_cjk_char(db_session, make_model):
    m = make_model(title="小龙"); make_model(title="猫")
    assert ids(list_models(db_session, ModelQuery(q="龙"))) == [m.id]

def test_filters_source_tag_author_flags(db_session, make_model):
    cn = make_model(site="cn", tags=["PLA"], author_name="Ann", favorite=True)
    gl = make_model(site="global", printed=True)
    lo = make_model(site=None)
    assert ids(list_models(db_session, ModelQuery(source="local"))) == [lo.id]
    assert ids(list_models(db_session, ModelQuery(source="global"))) == [gl.id]
    assert ids(list_models(db_session, ModelQuery(tag="pla"))) == [cn.id]
    assert ids(list_models(db_session, ModelQuery(author="ANN"))) == [cn.id]
    assert ids(list_models(db_session, ModelQuery(favorite=True))) == [cn.id]
    assert ids(list_models(db_session, ModelQuery(printed=True))) == [gl.id]
    assert list_models(db_session, ModelQuery()).source_counts == {"all": 3, "cn": 1, "global": 1, "local": 1}

def test_filter_missing_3mf_and_source_deleted(db_session, make_model):
    miss = make_model(files=[{"kind": "3mf", "name": "a.3mf", "rel_path": "files/a.3mf", "state": "missing"}])
    make_model(files=[{"kind": "3mf", "name": "b.3mf", "rel_path": "files/b.3mf", "state": "present"}])
    gone = make_model(source_deleted=True)
    assert ids(list_models(db_session, ModelQuery(missing_3mf=True))) == [miss.id]
    assert ids(list_models(db_session, ModelQuery(source_deleted=True))) == [gone.id]

def test_deleted_only_mode(db_session, make_model):
    make_model(); d = make_model(deleted=True)
    assert ids(list_models(db_session, ModelQuery(deleted="only"))) == [d.id]

def test_sort_by_downloads_nulls_last(db_session, make_model):
    lo = make_model(stats={"downloads": 5}); hi = make_model(stats={"downloads": 50}); none = make_model(site=None)
    assert ids(list_models(db_session, ModelQuery(sort="downloads"))) == [hi.id, lo.id, none.id]

def test_pagination_and_out_of_range(db_session, make_model):
    for i in range(5): make_model(title=f"M{i}")
    p2 = list_models(db_session, ModelQuery(page=2, page_size=2))
    assert len(p2.items) == 2 and p2.has_more is True and p2.filtered_total == 5
    p9 = list_models(db_session, ModelQuery(page=9, page_size=2))
    assert p9.items == [] and p9.has_more is False

def test_v0_special_tags_and_limit(db_session):
    q = query_from_params(tag="__local_deleted__", limit=50, page=3)
    assert (q.deleted, q.tag, q.page, q.page_size) == ("only", "", 1, 50)
    assert query_from_params(tag="__favorite__").favorite is True

def test_card_shape(db_session, make_model):
    m = make_model(site="cn", source_model_id="123", legacy_dir="MW_123_x",
                   images=[{"kind": "cover", "rel_path": "images/c.jpg"}])
    card = list_models(db_session, ModelQuery()).items[0]
    assert card["model_dir"] == "MW_123_x" and card["detail_path"] == f"/models/{m.id}"
    assert card["cover_url"] == f"/archive/{m.dir_rel}/images/c.jpg"
    assert card["source"] == "cn" and card["source_label"] == get_site("cn").label
    assert card["local_flags"] == {"favorite": False, "printed": False, "deleted": False}
```

- [ ] **Step 2: 写失败测试（API 与权限）**

```python
# makerhub/tests/library/test_api_list.py
def test_models_route_permissions(app_client, anon_client, token_headers, make_model):
    make_model()
    assert app_client.get("/api/models").status_code == 200
    assert anon_client.get("/api/models").status_code == 401
    assert anon_client.get("/api/models", headers=token_headers(["models_read"])).status_code == 200
    assert anon_client.get("/api/models", headers=token_headers(["archive_write"])).status_code == 403

def test_models_route_payload_keys(app_client, make_model):
    make_model(tags=["pla"])
    body = app_client.get("/api/models", params={"tag": "PLA", "page_size": 120}).json()
    assert set(body) >= {"items", "count", "filtered_total", "total", "page", "page_size",
                         "has_more", "source_counts", "filters"}
    assert body["count"] == 1 and body["filters"]["tag"] == "PLA"

def test_models_light_alias(app_client, make_model):
    make_model()
    assert app_client.get("/api/models/light").json()["count"] == 1

def test_models_route_rejects_bad_params(app_client):
    assert app_client.get("/api/models", params={"page_size": 500}).status_code == 422
    assert app_client.get("/api/models", params={"sort": "evil"}).status_code == 422
```

- [ ] **Step 3: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_catalog_list.py makerhub/tests/library/test_api_list.py -v`
Expected: FAIL（`ModuleNotFoundError: makerhub.library.catalog`）

- [ ] **Step 4: 实现 `catalog.py` 中上述签名与 `api.py` 路由；在 `create_app()` 挂载 `library.api.router`**

`list_models` 用 SQLAlchemy Core：基础 `select(Model)` + lateral 主来源子查询（`order by model_sources.id limit 1`）+ 封面子查询（`kind='cover'` 优先，否则 `gallery` 中 `position` 最小）+ 缺失 3MF 计数子查询；`count(*) over()` 或单独 count 得 `filtered_total`。`source_counts` 一条 `GROUP BY coalesce(primary.site, 'local')` 查询。日期格式化用 `zoneinfo.ZoneInfo("Asia/Shanghai")`。路由参数用 FastAPI `Query` 约束（`page_size le=120`、`limit le=2000`、`q max_length=200`、`sort`/`source`/`deleted` 用 `Literal`）。

- [ ] **Step 5: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_catalog_list.py makerhub/tests/library/test_api_list.py -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add makerhub/library/catalog.py makerhub/library/api.py makerhub/core/app.py makerhub/tests/library/test_catalog_list.py makerhub/tests/library/test_api_list.py
git commit -m "feat: 模型库列表搜索筛选分页与 /api/models"
```

---

### Task 3: 标签与作者 facets

**Files:**
- Modify: `makerhub/library/catalog.py`、`makerhub/library/api.py`
- Test: `makerhub/tests/library/test_facets.py`

**Interfaces:**
- Consumes: Task 2 `router`、`make_model`。
- Produces:
  ```python
  def list_tags(session: Session, q: str = "", limit: int = 50) -> dict: ...     # {"items": [str 小写], "has_more": bool}，按出现次数降序、同次数按字母
  def list_authors(session: Session, q: str = "", limit: int = 20) -> dict: ...  # {"items": [{"name": str, "count": int}], "has_more": bool}
  ```
  路由：`GET /api/models/tags?q=&limit=`（`limit 1..100`，v0 兼容响应形状）、`GET /api/models/authors?q=&limit=`（`limit 1..100`），均 `models_read`，**声明在 `/api/models/{key:path}` 之前**。`q` 同 Task 2 规则转义，子串匹配。只统计未软删除模型。

- [ ] **Step 1: 写失败测试**

```python
from makerhub.library.catalog import list_tags, list_authors

def test_tags_ranked_lowercase_and_filtered(db_session, make_model):
    make_model(tags=["PLA", "Toy"]); make_model(tags=["pla"]); make_model(tags=["Tool"])
    assert list_tags(db_session)["items"][:1] == ["pla"]
    assert list_tags(db_session, q="to")["items"] == ["tool", "toy"]

def test_tags_limit_has_more(db_session, make_model):
    make_model(tags=["a1", "a2", "a3"])
    r = list_tags(db_session, limit=2)
    assert len(r["items"]) == 2 and r["has_more"] is True

def test_facets_exclude_deleted(db_session, make_model):
    make_model(tags=["gone"], author_name="Ghost", deleted=True)
    assert list_tags(db_session, q="gone")["items"] == []
    assert list_authors(db_session, q="ghost")["items"] == []

def test_authors_counts(db_session, make_model):
    make_model(author_name="Ann"); make_model(author_name="Ann"); make_model(author_name="Bob")
    assert list_authors(db_session)["items"][0] == {"name": "Ann", "count": 2}

def test_facet_routes(app_client, anon_client, token_headers, make_model):
    make_model(tags=["pla"])
    assert app_client.get("/api/models/tags").json()["items"] == ["pla"]
    assert anon_client.get("/api/models/authors", headers=token_headers(["models_read"])).status_code == 200
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_facets.py -v`
Expected: FAIL（`ImportError: cannot import name 'list_tags'`）

- [ ] **Step 3: 实现 `list_tags`、`list_authors` 与两个路由**（`unnest(tags)` + `GROUP BY lower(t)`，取 `limit+1` 行判断 `has_more`）

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_facets.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/library/catalog.py makerhub/library/api.py makerhub/tests/library/test_facets.py
git commit -m "feat: 模型库标签与作者 facets 接口"
```

---

### Task 4: 模型详情与评论分页

**Files:**
- Create: `makerhub/library/detail.py`
- Modify: `makerhub/library/api.py`
- Test: `makerhub/tests/library/test_detail.py`、`makerhub/tests/library/test_api_detail.py`

**Interfaces:**
- Consumes: `resolve_model_key`（Task 1）；`asset_url`、`serialize_model_card`（Task 2）。
- Produces（`detail.py`）：
  ```python
  DETAIL_COMMENTS_PAGE_SIZE = 20
  def get_model_detail(session: Session, model: Model) -> dict: ...
  def list_comments(session: Session, model: Model, offset: int = 0, limit: int = 20) -> dict: ...
  # {"items","offset","limit","next_offset": int | None,"total"}；items 为顶层评论，每项含 "replies": [...]（按 commented_at 升序）
  def sanitize_description_html(model: Model, html: str) -> str: ...
  def normalize_instances(model: Model, primary: ModelSource | None, files: list[ModelFile]) -> list[dict]: ...
  ```
  详情 JSON = 卡片全部键 + `gallery:[{id,url,remote_url,kind}]`（按 `position`）、`description_html`（已清洗）、`sources:[{site,site_label,source_model_id,url,published_at,source_deleted:bool,stats}]`、`instances:[{instance_id,title,plates:int,print_time_s:int,filaments:[{type,color,weight_g}],file:{id,name,size,state}|None}]`、`files:[{id,kind,name,size,state,instance_id,download_url}]`、`attachments:[{id,name,category,category_label,size,origin,download_url}]`、`comments_total:int`、`show_comments:bool`（无来源的本地模型为 `False`）。`download_url` 为 `/api/models/<id>/files/<file_id>`、`/api/models/<id>/attachments/<att_id>`。
  路由：`GET /api/models/{key:path}/comments?offset=&limit=`（`limit 1..100`）、`GET /api/models/{key:path}`（声明在所有 `/api/models/...` 路由的最后），均 `models_read`。

实现来源：
- `sanitize_description_html`：从 v0 `app/services/catalog.py` 的 `_sanitize_summary_html`、`_is_safe_summary_url`、`_rewrite_summary_html`、`_can_rewrite_summary_local_ref` 复制并清理：去掉 `meta.json`/`ARCHIVE_DIR` 依赖，本地相对引用改写为 `asset_url(model, ref)`；保留其白名单策略。
- `normalize_instances`：从 v0 `_normalize_instances`、`_normalize_profile_details`、`_normalize_profile_filaments`、`_prediction_time_seconds` 复制并清理，输入改为 `primary.raw_source_payload.get("instances", [])`，3MF 文件按 `instance_id` 关联 `files`。
- 评论线程从 v0 `_thread_normalized_comments` 的思路简化：v1 已有 `parent_id`，直接两层（顶层 + replies）。

- [ ] **Step 1: 写失败测试（服务层）**

```python
from makerhub.library.detail import get_model_detail, list_comments, sanitize_description_html

def test_detail_contains_files_attachments_gallery(db_session, make_model):
    m = make_model(files=[{"kind": "3mf", "name": "a.3mf", "rel_path": "files/a.3mf", "instance_id": "9", "state": "present"}],
                   attachments=[{"category": "guide", "name": "说明.pdf", "rel_path": "attachments/说明.pdf"}],
                   images=[{"kind": "gallery", "rel_path": "images/2.jpg", "position": 2},
                           {"kind": "gallery", "rel_path": "images/1.jpg", "position": 1}],
                   raw={"instances": [{"id": 9, "title": "0.4 喷嘴", "plateCount": 2, "prediction": 3600}]})
    d = get_model_detail(db_session, m)
    assert [g["url"].rsplit("/", 1)[-1] for g in d["gallery"]] == ["1.jpg", "2.jpg"]
    assert d["files"][0]["download_url"] == f"/api/models/{m.id}/files/{d['files'][0]['id']}"
    assert d["attachments"][0]["category_label"] == "组装指南"
    inst = d["instances"][0]
    assert (inst["title"], inst["plates"], inst["print_time_s"], inst["file"]["name"]) == ("0.4 喷嘴", 2, 3600, "a.3mf")

def test_local_model_hides_comments(db_session, make_model):
    assert get_model_detail(db_session, make_model(site=None))["show_comments"] is False

def test_sanitize_description_strips_script_and_js(db_session, make_model):
    m = make_model()
    out = sanitize_description_html(m, '<p onclick="x()">hi</p><script>bad()</script>'
                                       '<a href="javascript:alert(1)">l</a><img src="images/d.png">')
    assert "script" not in out and "onclick" not in out and "javascript:" not in out
    assert f'src="/archive/{m.dir_rel}/images/d.png"' in out

def test_comments_paging_with_replies(db_session, make_model):
    m = make_model(comments=[{"source_comment_id": str(i), "content": f"c{i}"} for i in range(25)]
                            + [{"source_comment_id": "r1", "parent": "0", "content": "reply"}])
    p1 = list_comments(db_session, m, offset=0, limit=20)
    assert len(p1["items"]) == 20 and p1["next_offset"] == 20 and p1["total"] == 25
    p2 = list_comments(db_session, m, offset=20, limit=20)
    assert len(p2["items"]) == 5 and p2["next_offset"] is None
    first = next(c for c in p1["items"] + p2["items"] if c["content"] == "c0")
    assert [r["content"] for r in first["replies"]] == ["reply"]
```

（`make_model` 的 `comments` 项用 `parent` 指向同模型另一条的 `source_comment_id`，夹具负责写成 `parent_id`。）

- [ ] **Step 2: 写失败测试（路由）**

```python
def test_detail_route_by_id_and_404(app_client, make_model):
    m = make_model(title="X")
    assert app_client.get(f"/api/models/{m.id}").json()["title"] == "X"
    r = app_client.get("/api/models/999999999")
    assert r.status_code == 404 and r.json()["code"] == "model_not_found"

def test_detail_route_legacy_dir_with_slash(app_client, make_model):
    m = make_model(legacy_dir="local/abc")
    assert app_client.get("/api/models/local/abc").json()["id"] == m.id

def test_static_routes_not_shadowed(app_client, make_model):
    make_model(tags=["t"])
    assert app_client.get("/api/models/tags").json()["items"] == ["t"]
    assert "count" in app_client.get("/api/models/light").json()

def test_comments_route(app_client, make_model):
    m = make_model(comments=[{"source_comment_id": "1", "content": "hi"}])
    body = app_client.get(f"/api/models/{m.id}/comments", params={"limit": 5}).json()
    assert body["items"][0]["content"] == "hi" and body["limit"] == 5
```

- [ ] **Step 3: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_detail.py makerhub/tests/library/test_api_detail.py -v`
Expected: FAIL（`ModuleNotFoundError: makerhub.library.detail`）

- [ ] **Step 4: 实现 `detail.py` 四个函数与两个路由**（附件分类标签表 `ATTACHMENT_CATEGORIES` 定义在 Task 8 的 `attachments.py`；本任务先在 `attachments.py` 中只建该常量：`{"assembly": "组装图", "guide": "组装指南", "manual": "使用手册", "bom": "BOM 清单", "other": "附件文件"}`，未知分类显示 `"附件文件"`）

- [ ] **Step 5: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_detail.py makerhub/tests/library/test_api_detail.py -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add makerhub/library/detail.py makerhub/library/attachments.py makerhub/library/api.py makerhub/tests/library/test_detail.py makerhub/tests/library/test_api_detail.py
git commit -m "feat: 模型详情、实例与评论分页接口"
```

---

### Task 5: flags（收藏/已打印/软删除）

**Files:**
- Create: `makerhub/library/flags.py`
- Modify: `makerhub/library/api.py`（flags 路由声明在 `/api/models/{key:path}` 之前）
- Test: `makerhub/tests/library/test_flags.py`

**Interfaces:**
- Consumes: `resolve_model_key`；`publish(session, topic, payload)`（E）；`log_event`（A）；`require_user()`、`require_permission("models_read")`（A）。
- Produces（`flags.py`）：
  ```python
  FlagName = Literal["favorite", "printed", "deleted"]
  def set_flag(session: Session, model_ids: Sequence[int], flag: FlagName, value: bool) -> int: ...  # 返回实际变化的行数
  def flags_snapshot(session: Session) -> dict[str, list[str]]: ...   # {"favorites","printed","deleted"}: [str(id)]，v0 兼容形状
  ```
  `deleted=True` 写 `deleted_at=now()`（已删除的保持原时间）；`False` 写 `None`。变化行数 > 0 时 `publish(session, "library.models", {"ids": [...], "change": flag})` 并 `log_event("library", "info", "model flag updated", flag=flag, value=value, count=n)`。软删除不删除任何文件、不改 `model_files`。
  路由：
  - `GET /api/models/flags`（`models_read`）→ `flags_snapshot`
  - `POST /api/models/flags/{flag}`（session）body `{"model_dir": str, "value": bool}`（`model_dir` 接受任意模型 key）→ `{"success": true, "model_dir", "<flag>": value, "flags": flags_snapshot}`；`flag` 不在 `FlagName` → `InvalidFlag`
  - `POST /api/models/delete`（session）body `{"model_dirs": [str]}` → `{"success","soft_deleted":[key],"skipped":[{"model_dir","code"}],"soft_deleted_count","skipped_count"}`；未知 key 进 `skipped`（`code="model_not_found"`），不整体失败

- [ ] **Step 1: 写失败测试**

```python
from makerhub.library.flags import set_flag, flags_snapshot

def test_set_favorite_and_snapshot(db_session, make_model):
    a = make_model(); b = make_model()
    assert set_flag(db_session, [a.id, b.id], "favorite", True) == 2
    assert set(flags_snapshot(db_session)["favorites"]) == {str(a.id), str(b.id)}

def test_soft_delete_idempotent(db_session, make_model):
    m = make_model()
    assert set_flag(db_session, [m.id], "deleted", True) == 1
    first = m.deleted_at
    assert set_flag(db_session, [m.id], "deleted", True) == 0
    db_session.refresh(m); assert m.deleted_at == first
    assert set_flag(db_session, [m.id], "deleted", False) == 1 and m.deleted_at is None

def test_soft_delete_keeps_files(db_session, make_model, library_root):
    m = make_model(files=[{"kind": "3mf", "name": "a.3mf", "rel_path": "files/a.3mf", "content": b"x"}])
    set_flag(db_session, [m.id], "deleted", True)
    assert (library_root / m.dir_rel / "files/a.3mf").read_bytes() == b"x"

def test_flag_publishes_event(db_session, make_model, monkeypatch):
    seen = []
    monkeypatch.setattr("makerhub.library.flags.publish", lambda s, t, p: seen.append((t, p)))
    m = make_model(); set_flag(db_session, [m.id], "printed", True)
    assert seen == [("library.models", {"ids": [m.id], "change": "printed"})]

def test_flag_routes(app_client, anon_client, token_headers, make_model):
    m = make_model(legacy_short_key="mwg7")
    r = app_client.post("/api/models/flags/favorite", json={"model_dir": "mwg7", "value": True})
    assert r.json()["favorite"] is True and str(m.id) in r.json()["flags"]["favorites"]
    assert app_client.post("/api/models/flags/evil", json={"model_dir": "mwg7", "value": True}).json()["code"] == "invalid_flag"
    hdr = token_headers(["models_read"])
    assert anon_client.get("/api/models/flags", headers=hdr).status_code == 200
    assert anon_client.post("/api/models/flags/favorite", headers=hdr, json={"model_dir": "mwg7", "value": False}).status_code in (401, 403)

def test_batch_delete_skips_unknown(app_client, make_model):
    m = make_model()
    body = app_client.post("/api/models/delete", json={"model_dirs": [str(m.id), "nope"]}).json()
    assert body["soft_deleted"] == [str(m.id)] and body["skipped"] == [{"model_dir": "nope", "code": "model_not_found"}]
    assert app_client.get("/api/models").json()["total"] == 0
    assert app_client.get(f"/api/models/{m.id}").json()["flags"]["deleted"] is True
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_flags.py -v`
Expected: FAIL（`ModuleNotFoundError: makerhub.library.flags`）

- [ ] **Step 3: 实现 `set_flag`、`flags_snapshot` 与三个路由**（`set_flag` 用一条 `UPDATE ... WHERE id = ANY(:ids) AND <列> IS DISTINCT FROM :new RETURNING id`）

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_flags.py makerhub/tests/library/test_api_detail.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/library/flags.py makerhub/library/api.py makerhub/tests/library/test_flags.py
git commit -m "feat: 模型收藏/已打印/软删除 flags 接口"
```

---

### Task 6: 路径守卫、单文件下载与 `/archive` 兼容路由

**Files:**
- Create: `makerhub/library/files.py`
- Modify: `makerhub/library/api.py`
- Test: `makerhub/tests/library/test_files.py`、`makerhub/tests/library/test_api_files.py`

**Interfaces:**
- Consumes: `LibraryPaths`（F）、`get_settings().library_dir`（A）、`resolve_model_key`。
- Produces（`files.py`）：
  ```python
  ARCHIVE_TOP_DIRS = ("makerworld", "local")
  def model_root(model: Model) -> Path: ...                         # (library_dir / dir_rel).resolve()
  def resolve_model_path(model: Model, rel_path: str) -> Path: ...   # 抛 PathForbidden / FileMissing
  def resolve_archive_path(rel: str) -> Path: ...                    # /archive 用；抛 PathForbidden / FileMissing
  def get_model_file(session: Session, model: Model, file_id: int) -> tuple[ModelFile, Path]: ...       # 抛 FileNotFound / FileMissing(detail={"state"})
  def get_model_attachment(session: Session, model: Model, attachment_id: int) -> tuple[ModelAttachment, Path]: ...
  ```
  路由（均 `models_read`，`FileResponse(path, filename=<记录中的 name>)`，`content_disposition_type="attachment"`）：
  - `GET /api/models/{key:path}/files/{file_id}`
  - `GET /api/models/{key:path}/attachments/{attachment_id}`
  - `GET /archive/{path:path}`（`content_disposition_type="inline"`，图片可直接显示）

路径守卫算法（安全关键，按此实现）：

```python
def resolve_model_path(model, rel_path):
    p = PurePosixPath(rel_path)
    if (not rel_path or "\\" in rel_path or "\x00" in rel_path or p.is_absolute()
            or any(part in ("..", "") for part in p.parts)):
        raise PathForbidden(detail={"reason": "illegal_path"})
    root = model_root(model)
    resolved = (root / p).resolve(strict=False)       # 解析符号链接
    if not resolved.is_relative_to(root):
        raise PathForbidden(detail={"reason": "outside_model_dir"})
    if not resolved.is_file():
        raise FileMissing(detail={"state": "missing_on_disk"})
    return resolved
```

`resolve_archive_path`：同样的非法字符/`..` 检查；第一段必须在 `ARCHIVE_TOP_DIRS`；任一段以 `.` 开头（临时文件 `.<name>.tmp-*`、隐藏文件）→ `PathForbidden`；`resolve()` 后必须 `is_relative_to(library_dir.resolve())`。`get_model_file`：记录不存在或不属于该模型 → `FileNotFound`；`state != "present"` → `FileMissing(detail={"state": state})`；否则 `resolve_model_path`。

- [ ] **Step 1: 写失败测试（守卫）**

```python
import os, pytest
from makerhub.library.files import resolve_model_path, resolve_archive_path, get_model_file
from makerhub.library.errors import PathForbidden, FileMissing, FileNotFound

@pytest.mark.parametrize("bad", ["../x", "files/../../x", "/etc/passwd", "files\\a", "", "files//a", "a\x00b"])
def test_resolve_model_path_rejects_illegal(db_session, make_model, bad):
    with pytest.raises(PathForbidden):
        resolve_model_path(make_model(), bad)

def test_resolve_model_path_rejects_symlink_escape(db_session, make_model, library_root, tmp_path_factory):
    m = make_model(files=[{"kind": "stl", "name": "a.stl", "rel_path": "files/a.stl", "content": b"x"}])
    outside = tmp_path_factory.mktemp("outside") / "secret.txt"; outside.write_text("s")
    os.symlink(outside, library_root / m.dir_rel / "files" / "link.txt")
    with pytest.raises(PathForbidden):
        resolve_model_path(m, "files/link.txt")

def test_resolve_model_path_ok_and_missing(db_session, make_model, library_root):
    m = make_model(files=[{"kind": "stl", "name": "中 文.stl", "rel_path": "files/中 文.stl", "content": b"x"}])
    assert resolve_model_path(m, "files/中 文.stl").read_bytes() == b"x"
    with pytest.raises(FileMissing):
        resolve_model_path(m, "files/none.stl")

def test_get_model_file_state_and_ownership(db_session, make_model):
    a = make_model(files=[{"kind": "3mf", "name": "a.3mf", "rel_path": "files/a.3mf", "state": "verification_required"}])
    b = make_model()
    fid = a.files[0].id
    with pytest.raises(FileMissing) as exc: get_model_file(db_session, a, fid)
    assert exc.value.detail["state"] == "verification_required"
    with pytest.raises(FileNotFound): get_model_file(db_session, b, fid)

@pytest.mark.parametrize("bad", ["inbox/x.zip", "makerworld/../../etc/passwd", "makerworld/cn/1/files/.a.3mf.tmp-1", ".env"])
def test_resolve_archive_path_rejects(library_root, bad):
    with pytest.raises(PathForbidden):
        resolve_archive_path(bad)
```

- [ ] **Step 2: 写失败测试（路由）**

```python
def test_download_file_route(app_client, make_model):
    m = make_model(files=[{"kind": "3mf", "name": "a b.3mf", "rel_path": "files/a b.3mf", "content": b"3mf"}])
    r = app_client.get(f"/api/models/{m.id}/files/{m.files[0].id}")
    assert r.status_code == 200 and r.content == b"3mf"
    assert "attachment" in r.headers["content-disposition"]

def test_download_file_missing_on_disk(app_client, make_model):
    m = make_model(files=[{"kind": "3mf", "name": "a.3mf", "rel_path": "files/a.3mf", "state": "present", "content": None}])
    r = app_client.get(f"/api/models/{m.id}/files/{m.files[0].id}")
    assert r.status_code == 404 and r.json()["code"] == "file_missing"
    assert app_client.get(f"/api/models/{m.id}").status_code == 200

def test_archive_route_serves_image_with_token(anon_client, token_headers, make_model):
    m = make_model(images=[{"kind": "cover", "rel_path": "images/c.jpg", "content": b"jpg"}])
    r = anon_client.get(f"/archive/{m.dir_rel}/images/c.jpg", headers=token_headers(["models_read"]))
    assert r.status_code == 200 and r.content == b"jpg"
    assert anon_client.get(f"/archive/{m.dir_rel}/images/c.jpg").status_code == 401

def test_archive_route_rejects_traversal(app_client):
    for path in ["/archive/makerworld/%2e%2e/%2e%2e/etc/passwd", "/archive/inbox/a.zip"]:
        assert app_client.get(path).status_code in (403, 404)
```

- [ ] **Step 3: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_files.py makerhub/tests/library/test_api_files.py -v`
Expected: FAIL（`ModuleNotFoundError: makerhub.library.files`）

- [ ] **Step 4: 实现 `files.py` 五个函数与三个路由**（路由在 `api.py` 中声明于 `/api/models/{key:path}` 之前）

- [ ] **Step 5: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_files.py makerhub/tests/library/test_api_files.py -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add makerhub/library/files.py makerhub/library/api.py makerhub/tests/library/test_files.py makerhub/tests/library/test_api_files.py
git commit -m "feat: 模型文件下载与 /archive 路由，路径限制在模型目录内"
```

---

### Task 7: 下载全部（zip）与 Bambu Studio 签名链接

**Files:**
- Create: `makerhub/library/downloads.py`
- Modify: `makerhub/library/api.py`
- Test: `makerhub/tests/library/test_downloads.py`

**Interfaces:**
- Consumes: `resolve_model_path`、`get_model_file`、`model_root`（Task 6）；`get_setting`/`set_setting`（A）；`safe_filename`（F）。
- Produces（`downloads.py`）：
  ```python
  BAMBU_LINK_TTL_S = 600
  BAMBU_SECRET_KEY = "library.bambu_link_secret"
  def build_model_zip(session: Session, model: Model, tmp_dir: Path) -> tuple[Path, str]: ...
  # 返回 (zip 路径, 下载名 f"{safe_filename(title)}_所有文件.zip")；成员：present 的 model_files → "files/<name>"，附件 → "attachments/<name>"；
  # 磁盘缺失（FileMissing）或越界（PathForbidden）的条目跳过；同名成员加 "-<id>" 后缀；ZIP_STORED；一个成员都没有 → NothingToDownload 并删除临时 zip
  def bambu_signature(session: Session, file_id: int, expires_at: int) -> str: ...   # HMAC-SHA256(secret, f"{file_id}\n{expires_at}") hexdigest；secret 首次用 secrets.token_urlsafe(32) 生成存入 settings
  def verify_bambu_link(session: Session, file_id: int, expires: int, sig: str, *, now: int | None = None) -> None: ...  # 过期 → LinkExpired；不匹配 → LinkInvalid（hmac.compare_digest）
  ```
  路由：
  - `GET /api/models/{key:path}/download-all`（`models_read`）：zip 写在 `library_dir / ".tmp"`（`mkdir(exist_ok=True)`），`FileResponse` + `BackgroundTask(path.unlink, missing_ok=True)`。
  - `POST /api/models/{key:path}/bambu-studio-link`（session）body `{"file_id": int}` → `{"url": 绝对 URL, "path", "expires_at", "file_name"}`；文件 `kind != "3mf"` → `BambuRequires3mf`。
  - `GET /api/public/bambu-studio/files/{file_id}/{file_name}?expires=&sig=`（公开，不鉴权，靠签名）：校验后 `FileResponse`；`file_name` 与记录不符 → `LinkInvalid`。

- [ ] **Step 1: 写失败测试**

```python
import zipfile, pytest
from makerhub.library.downloads import build_model_zip, bambu_signature, verify_bambu_link
from makerhub.library.errors import LinkExpired, LinkInvalid, NothingToDownload

def test_zip_contains_files_and_attachments(db_session, make_model, tmp_path):
    m = make_model(title="龙/摆件", files=[{"kind": "3mf", "name": "a.3mf", "rel_path": "files/a.3mf", "content": b"1"}],
                   attachments=[{"category": "bom", "name": "b.xlsx", "rel_path": "attachments/b.xlsx", "content": b"2"}])
    path, name = build_model_zip(db_session, m, tmp_path)
    assert "/" not in name and name.endswith("_所有文件.zip")
    assert sorted(zipfile.ZipFile(path).namelist()) == ["attachments/b.xlsx", "files/a.3mf"]

def test_zip_skips_missing_files(db_session, make_model, tmp_path):
    m = make_model(files=[{"kind": "3mf", "name": "a.3mf", "rel_path": "files/a.3mf", "content": b"1"},
                          {"kind": "stl", "name": "gone.stl", "rel_path": "files/gone.stl", "content": None}])
    path, _ = build_model_zip(db_session, m, tmp_path)
    assert zipfile.ZipFile(path).namelist() == ["files/a.3mf"]

def test_zip_nothing_to_download(db_session, make_model, tmp_path):
    with pytest.raises(NothingToDownload):
        build_model_zip(db_session, make_model(), tmp_path)
    assert list(tmp_path.iterdir()) == []

def test_bambu_signature_roundtrip(db_session):
    sig = bambu_signature(db_session, 5, 2_000)
    verify_bambu_link(db_session, 5, 2_000, sig, now=1_000)
    with pytest.raises(LinkExpired): verify_bambu_link(db_session, 5, 2_000, sig, now=2_001)
    with pytest.raises(LinkInvalid): verify_bambu_link(db_session, 6, 2_000, sig, now=1_000)

def test_bambu_routes(app_client, anon_client, make_model):
    m = make_model(files=[{"kind": "3mf", "name": "a.3mf", "rel_path": "files/a.3mf", "content": b"3"},
                          {"kind": "stl", "name": "s.stl", "rel_path": "files/s.stl", "content": b"s"}])
    f3, fs = m.files
    link = app_client.post(f"/api/models/{m.id}/bambu-studio-link", json={"file_id": f3.id}).json()
    assert link["file_name"] == "a.3mf" and link["path"].startswith(f"/api/public/bambu-studio/files/{f3.id}/a.3mf?")
    assert anon_client.get(link["path"]).content == b"3"
    assert anon_client.get(link["path"].replace("sig=", "sig=0")).status_code == 403
    assert app_client.post(f"/api/models/{m.id}/bambu-studio-link", json={"file_id": fs.id}).json()["code"] == "bambu_requires_3mf"

def test_download_all_route(app_client, make_model, library_root):
    m = make_model(files=[{"kind": "3mf", "name": "a.3mf", "rel_path": "files/a.3mf", "content": b"1"}])
    r = app_client.get(f"/api/models/{m.id}/download-all")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert list((library_root / ".tmp").glob("*.zip")) == []
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_downloads.py -v`
Expected: FAIL（`ModuleNotFoundError: makerhub.library.downloads`）

- [ ] **Step 3: 实现 `downloads.py` 与三个路由**（v0 参考：`app/api/config.py` 的 `_create_model_download_all_archive`、`_bambu_download_signature`、`_bambu_studio_download_secret`，改为按 DB 记录取文件、secret 存 `settings` 表）。确认公开路由前缀 `/api/public/` 在阶段 01 鉴权中已豁免；若未豁免，在本路由上不挂鉴权依赖即可，不改 core。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_downloads.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/library/downloads.py makerhub/library/api.py makerhub/tests/library/test_downloads.py
git commit -m "feat: 模型下载全部与 Bambu Studio 过期签名链接"
```

---

### Task 8: 手动附件上传与删除

**Files:**
- Modify: `makerhub/library/attachments.py`、`makerhub/library/api.py`
- Test: `makerhub/tests/library/test_attachments.py`

**Interfaces:**
- Consumes: `atomic_write_stream`、`safe_filename`（F）；`model_root`、`resolve_model_path`（Task 6）；`ATTACHMENT_CATEGORIES`（Task 4 建的常量）。
- Produces：
  ```python
  MAX_MANUAL_ATTACHMENT_BYTES = 128 * 1024 * 1024
  MANUAL_ATTACHMENT_DIR = "attachments/manual"
  def create_manual_attachment(session: Session, model: Model, *, filename: str, stream: BinaryIO,
                               name: str = "", category: str = "other") -> ModelAttachment: ...
  def delete_manual_attachment(session: Session, model: Model, attachment_id: int) -> None: ...
  ```
  - 落盘名 `safe_filename(filename)`（只取 basename）；目标已存在 → 在扩展名前加 `-<uuid4().hex[:8]>`（设计 §5.7「同名冲突加短 hash 后缀」），然后经 `atomic_write_stream(dest, chunks)` 写入，返回的 `(size, sha256)` 写入新行。
  - 超过 `MAX_MANUAL_ATTACHMENT_BYTES` → `AttachmentTooLarge`，不得残留任何临时文件或 DB 行。
  - `category` 不在 `ATTACHMENT_CATEGORIES` → 归为 `"other"`；`name` 为空时用原文件名。
  - 新行 `origin="manual"`；删除只允许 `origin == "manual"`，否则 `AttachmentNotManual`；删除行并 `unlink` 文件（文件已不存在不报错）。
  - 路由（session）：`POST /api/models/{key:path}/attachments`（multipart：`file`、`name`、`category`）→ 返回 Task 4 详情中的 attachment 项结构；`DELETE /api/models/{key:path}/attachments/{attachment_id}` → `{"success": true}`。

- [ ] **Step 1: 写失败测试**

```python
import io, pytest
from makerhub.library import attachments as att
from makerhub.library.models import ModelAttachment
from makerhub.library.errors import AttachmentTooLarge, AttachmentNotManual

def test_upload_and_conflict_suffix(db_session, make_model, library_root):
    m = make_model()
    a1 = att.create_manual_attachment(db_session, m, filename="说明 书.pdf", stream=io.BytesIO(b"one"), category="guide")
    a2 = att.create_manual_attachment(db_session, m, filename="说明 书.pdf", stream=io.BytesIO(b"two"))
    assert a1.rel_path != a2.rel_path and a2.rel_path.startswith("attachments/manual/")
    assert (library_root / m.dir_rel / a2.rel_path).read_bytes() == b"two"
    assert (a1.origin, a1.category, a2.category) == ("manual", "guide", "other")

def test_upload_too_large_leaves_nothing(db_session, make_model, library_root, monkeypatch):
    monkeypatch.setattr(att, "MAX_MANUAL_ATTACHMENT_BYTES", 4)
    m = make_model()
    with pytest.raises(AttachmentTooLarge):
        att.create_manual_attachment(db_session, m, filename="big.bin", stream=io.BytesIO(b"12345"))
    d = library_root / m.dir_rel / "attachments" / "manual"
    assert not d.exists() or list(d.iterdir()) == []
    assert db_session.query(ModelAttachment).filter_by(model_id=m.id).count() == 0

def test_upload_traversal_name_is_sanitized(db_session, make_model):
    a = att.create_manual_attachment(db_session, make_model(), filename="../../evil.sh", stream=io.BytesIO(b"x"))
    assert ".." not in a.rel_path and a.rel_path.startswith("attachments/manual/")

def test_delete_only_manual(db_session, make_model, library_root):
    m = make_model(attachments=[{"category": "bom", "name": "src.xlsx", "rel_path": "attachments/src.xlsx", "content": b"s"}])
    with pytest.raises(AttachmentNotManual):
        att.delete_manual_attachment(db_session, m, m.attachments[0].id)
    a = att.create_manual_attachment(db_session, m, filename="x.txt", stream=io.BytesIO(b"x"))
    att.delete_manual_attachment(db_session, m, a.id)
    assert not (library_root / m.dir_rel / a.rel_path).exists()

def test_attachment_routes_session_only(app_client, anon_client, token_headers, make_model):
    m = make_model()
    r = app_client.post(f"/api/models/{m.id}/attachments", files={"file": ("a.pdf", b"pdf")}, data={"category": "manual"})
    assert r.status_code == 200 and r.json()["category_label"] == "使用手册"
    assert anon_client.post(f"/api/models/{m.id}/attachments", headers=token_headers(["models_read"]),
                            files={"file": ("a.pdf", b"x")}).status_code in (401, 403)
    assert app_client.delete(f"/api/models/{m.id}/attachments/{r.json()['id']}").json() == {"success": True}
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_attachments.py -v`
Expected: FAIL（`AttributeError: module 'makerhub.library.attachments' has no attribute 'create_manual_attachment'`）

- [ ] **Step 3: 实现两个函数与两个路由**（v0 参考 `app/services/model_attachments.py` 的 `create_manual_attachment`、`delete_manual_attachment`、`_copy_upload_with_limit`；大小限制用包装 `stream` 的分块生成器在超限时抛 `AttachmentTooLarge`，外层 `try/finally` 删除临时文件）

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/library/test_attachments.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/library/attachments.py makerhub/library/api.py makerhub/tests/library/test_attachments.py
git commit -m "feat: 模型手动附件上传与删除"
```

---

### Task 9: 前端 API 模块、`ModelCard` 与 `ModelFilterBar`

**Files:**
- Create: `webui/src/api/library.js`
- Create: `webui/src/components/library/ModelCard.vue`
- Create: `webui/src/components/library/ModelFilterBar.vue`
- Test: `webui/src/api/library.test.js`、`webui/src/components/library/ModelCard.test.js`、`webui/src/components/library/ModelFilterBar.test.js`

**Interfaces:**
- Consumes: 阶段 01 的 `apiRequest(path, { method = "GET", body, form, signal })`（`webui/src/api/client.js`，失败抛带 `status`、`code`、`message` 的 `ApiError`）；后端 Task 2–8 路由。
- Produces（`library.js`，全部返回 Promise）：
  ```js
  export function encodeModelKey(key)            // String(key).split("/").map(encodeURIComponent).join("/")
  export function listModels(params)             // GET /api/models?<URLSearchParams，丢弃空串/null/false>
  export function getModel(key)                  // GET /api/models/<k>
  export function listComments(key, offset, limit) // GET /api/models/<k>/comments?offset=&limit=
  export function setFlag(key, flag, value)      // POST /api/models/flags/<flag> body {model_dir: String(key), value}
  export function softDelete(keys)               // POST /api/models/delete body {model_dirs: keys.map(String)}
  export function listTags(q, limit = 20)        // GET /api/models/tags?q=&limit=
  export function listAuthors(q, limit = 20)     // GET /api/models/authors?q=&limit=
  export function uploadAttachment(key, file, { name = "", category = "other" } = {})  // POST multipart /api/models/<k>/attachments
  export function deleteAttachment(key, id)      // DELETE /api/models/<k>/attachments/<id>
  export function createBambuLink(key, fileId)   // POST /api/models/<k>/bambu-studio-link body {file_id}
  export function downloadAllUrl(key)            // 同步返回 "/api/models/<k>/download-all"
  ```
- `ModelCard.vue`：props `model: Object (required，Task 2 卡片 JSON)`、`selectable: Boolean = false`、`selected: Boolean = false`、`busy: Boolean = false`；emits `toggle-flag(flag: "favorite"|"printed", value: boolean)`、`select(checked: boolean)`、`restore()`。渲染：封面 `<img :src="model.cover_url" loading="lazy">`，无封面渲染 `.model-card__placeholder`（标题首字）；标题 `RouterLink :to="model.detail_path"`；`model.source_label`；作者名；`stats` 三项；收藏/已打印按钮带 `aria-pressed` 与 `:disabled="busy"`；`missing_3mf_count > 0` 显示徽标 `缺 3MF`；`flags.source_deleted` 显示 `源端已删除`；`flags.deleted` 时只显示「恢复」按钮（emit `restore`）。
- `ModelFilterBar.vue`：props `modelValue: Object`（`{q, source, tag, author, status, sort}`，`status ∈ "" | "favorite" | "printed" | "missing_3mf" | "source_deleted" | "deleted"`）、`sourceCounts: Object = {}`；emits `update:modelValue(next)`、`reset()`。搜索框回车或失焦提交；来源下拉选项 `all/cn/global/local` 带计数；标签/作者输入用 `<datalist>`，输入 250ms 防抖后调用 `listTags` / `listAuthors`；排序下拉 `collectDate`（采集时间）/`publishDate`（发布时间）/`downloads`/`likes`/`prints`。并导出纯函数 `export function filtersToParams(filters)`（写在 `webui/src/api/library.js`）：`status` 映射为 `favorite=true` / `printed=true` / `missing_3mf=true` / `source_deleted=true` / `deleted=only`。

- [ ] **Step 1: 写失败测试**

```js
// webui/src/api/library.test.js
import { describe, it, expect, vi, beforeEach } from "vitest";
vi.mock("./client.js", () => ({ apiRequest: vi.fn(() => Promise.resolve({})) }));
import { apiRequest } from "./client.js";
import * as lib from "./library.js";

beforeEach(() => apiRequest.mockClear());

it("encodes legacy keys per segment", () => {
  expect(lib.encodeModelKey("local/a b")).toBe("local/a%20b");
  expect(lib.downloadAllUrl(12)).toBe("/api/models/12/download-all");
});
it("listModels drops empty params", async () => {
  await lib.listModels({ q: "龙", tag: "", favorite: null, page: 2 });
  expect(apiRequest).toHaveBeenCalledWith("/api/models?q=%E9%BE%99&page=2", expect.anything());
});
it("setFlag posts v0-compatible body", async () => {
  await lib.setFlag(7, "favorite", true);
  expect(apiRequest).toHaveBeenCalledWith("/api/models/flags/favorite",
    { method: "POST", body: { model_dir: "7", value: true } });
});
it("filtersToParams maps status", () => {
  expect(lib.filtersToParams({ q: "", status: "deleted", sort: "likes" })).toEqual({ deleted: "only", sort: "likes" });
  expect(lib.filtersToParams({ status: "missing_3mf" })).toEqual({ missing_3mf: true });
});
```

```js
// webui/src/components/library/ModelCard.test.js
import { mount, RouterLinkStub } from "@vue/test-utils";
import ModelCard from "./ModelCard.vue";
const base = { id: 1, detail_path: "/models/1", title: "Benchy", source_label: "MakerWorld 国内",
  author: { name: "Ann" }, cover_url: null, stats: { downloads: 3, likes: 2, prints: 1 },
  flags: { favorite: false, printed: true, deleted: false, source_deleted: true }, missing_3mf_count: 2 };
const opts = { global: { stubs: { RouterLink: RouterLinkStub } } };

it("renders placeholder, badges and link", () => {
  const w = mount(ModelCard, { props: { model: base }, ...opts });
  expect(w.find(".model-card__placeholder").exists()).toBe(true);
  expect(w.findComponent(RouterLinkStub).props("to")).toBe("/models/1");
  expect(w.text()).toContain("缺 3MF");
  expect(w.text()).toContain("源端已删除");
});
it("emits toggle-flag with inverted value", async () => {
  const w = mount(ModelCard, { props: { model: base }, ...opts });
  await w.find('[data-test="flag-printed"]').trigger("click");
  expect(w.emitted("toggle-flag")[0]).toEqual(["printed", false]);
});
it("deleted card only offers restore", async () => {
  const w = mount(ModelCard, { props: { model: { ...base, flags: { ...base.flags, deleted: true } } }, ...opts });
  expect(w.find('[data-test="flag-favorite"]').exists()).toBe(false);
  await w.find('[data-test="restore"]').trigger("click");
  expect(w.emitted("restore")).toHaveLength(1);
});
```

```js
// webui/src/components/library/ModelFilterBar.test.js
import { mount } from "@vue/test-utils";
import { vi } from "vitest";
vi.mock("../../api/library.js", async (orig) => ({ ...(await orig()), listTags: vi.fn(() => Promise.resolve({ items: ["pla"] })), listAuthors: vi.fn(() => Promise.resolve({ items: [] })) }));
import ModelFilterBar from "./ModelFilterBar.vue";
const value = { q: "", source: "all", tag: "", author: "", status: "", sort: "collectDate" };

it("emits update on enter in search", async () => {
  const w = mount(ModelFilterBar, { props: { modelValue: value, sourceCounts: { all: 3, cn: 2, global: 1, local: 0 } } });
  await w.find('input[aria-label="搜索模型"]').setValue("龙");
  await w.find('input[aria-label="搜索模型"]').trigger("keydown.enter");
  expect(w.emitted("update:modelValue")[0][0]).toMatchObject({ q: "龙" });
  expect(w.find('select[aria-label="来源筛选"]').text()).toContain("(2)");
});
it("reset emits reset", async () => {
  const w = mount(ModelFilterBar, { props: { modelValue: value } });
  await w.find('[data-test="reset"]').trigger("click");
  expect(w.emitted("reset")).toHaveLength(1);
});
```

- [ ] **Step 2: 运行确认失败**

Run: `npm --prefix webui test -- src/api/library.test.js src/components/library`
Expected: FAIL（无法解析 `./library.js` / `ModelCard.vue`）

- [ ] **Step 3: 实现 `library.js`、`ModelCard.vue`、`ModelFilterBar.vue`**（样式用设计系统 token：`--surface`、`--border`、`--brand`；卡片圆角 8px；图标沿用阶段 01 引入的图标库，无则复制 v0 `frontend/src/components/ModelCard.vue` 的内联 SVG）

- [ ] **Step 4: 运行确认通过**

Run: `npm --prefix webui test -- src/api/library.test.js src/components/library`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add webui/src/api/library.js webui/src/api/library.test.js webui/src/components/library/
git commit -m "feat: webui 模型库 API 模块、模型卡片与筛选栏"
```

---

### Task 10: 模型库页 `ModelsPage`

**Files:**
- Create: `webui/src/pages/ModelsPage.vue`
- Modify: `webui/src/router.js`（路由 `{ path: "/models", name: "models", component: ModelsPage }`；导航壳中「模型库」入口若阶段 01 未加则补上）
- Test: `webui/src/pages/ModelsPage.test.js`

**Interfaces:**
- Consumes: Task 9 全部导出；`useRoute`/`useRouter`。
- Produces: 页面行为（测试据此写）：
  - 挂载时从 `route.query` 读取 `{q, source, tag, author, status, sort}`（缺省 `source="all"`、`sort="collectDate"`），调用 `listModels({ ...filtersToParams(filters), page: 1, page_size: 48 })`。
  - 顶部 `app-page-toolbar`：标题「模型库」、统计「共 {total}」「筛选 {filtered_total}」、`ModelFilterBar`、「选择」切换按钮。
  - 筛选变化：`router.replace({ query })`（去掉空值）并重新从第 1 页加载；「加载更多」按钮仅在 `has_more` 时显示，点击加载下一页并追加。
  - 收藏/已打印：乐观更新卡片 `flags`，`setFlag` 失败则回滚并在 `.error-banner` 显示 `error.message`（附 `error.code`）。
  - 选择模式：卡片 `selectable`；「删除所选」按钮（选中数 0 时 disabled，请求中显示「删除中」）调用 `softDelete(ids)`，成功后从列表移除 `soft_deleted` 中的项并更新计数。
  - `status === "deleted"` 视图：卡片 `restore` → `setFlag(id, "deleted", false)` 后移除该卡片。
  - 加载失败显示 `.error-banner` 与「重试」按钮；空结果显示「没有匹配的模型」。

- [ ] **Step 1: 写失败测试**

```js
// webui/src/pages/ModelsPage.test.js
import { mount, flushPromises } from "@vue/test-utils";
import { createRouter, createMemoryHistory } from "vue-router";
import { vi, it, expect, beforeEach } from "vitest";
vi.mock("../api/library.js", async (orig) => ({ ...(await orig()),
  listModels: vi.fn(), setFlag: vi.fn(), softDelete: vi.fn(), listTags: vi.fn(() => Promise.resolve({ items: [] })),
  listAuthors: vi.fn(() => Promise.resolve({ items: [] })) }));
import * as lib from "../api/library.js";
import ModelsPage from "./ModelsPage.vue";
import ModelFilterBar from "../components/library/ModelFilterBar.vue";

const card = (id, extra = {}) => ({ id, detail_path: `/models/${id}`, title: `M${id}`, author: { name: "a" },
  stats: {}, flags: { favorite: false, printed: false, deleted: false, source_deleted: false }, missing_3mf_count: 0, ...extra });
const page = (items, more = false) => ({ items, count: items.length, filtered_total: 3, total: 3, has_more: more,
  source_counts: { all: 3, cn: 3, global: 0, local: 0 } });

async function mountAt(url) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: "/models", component: ModelsPage }, { path: "/models/:key(.*)", component: { template: "<div/>" } }] });
  router.push(url); await router.isReady();
  const w = mount(ModelsPage, { global: { plugins: [router] } }); await flushPromises();
  return { w, router };
}
beforeEach(() => vi.clearAllMocks());

it("loads with query filters", async () => {
  lib.listModels.mockResolvedValue(page([card(1)]));
  await mountAt("/models?q=龙&status=favorite");
  expect(lib.listModels).toHaveBeenCalledWith(expect.objectContaining({ q: "龙", favorite: true, page: 1, page_size: 48 }));
});
it("load more appends next page", async () => {
  lib.listModels.mockResolvedValueOnce(page([card(1), card(2)], true)).mockResolvedValueOnce(page([card(3)]));
  const { w } = await mountAt("/models");
  await w.find('[data-test="load-more"]').trigger("click"); await flushPromises();
  expect(lib.listModels.mock.calls[1][0].page).toBe(2);
  expect(w.findAll(".model-card")).toHaveLength(3);
  expect(w.find('[data-test="load-more"]').exists()).toBe(false);
});
it("reverts flag on failure and shows error", async () => {
  lib.listModels.mockResolvedValue(page([card(1)]));
  lib.setFlag.mockRejectedValue(Object.assign(new Error("模型不存在"), { code: "model_not_found" }));
  const { w } = await mountAt("/models");
  await w.find('[data-test="flag-favorite"]').trigger("click"); await flushPromises();
  expect(w.find('[data-test="flag-favorite"]').attributes("aria-pressed")).toBe("false");
  expect(w.find(".error-banner").text()).toContain("model_not_found");
});
it("bulk soft delete removes cards", async () => {
  lib.listModels.mockResolvedValue(page([card(1), card(2)]));
  lib.softDelete.mockResolvedValue({ soft_deleted: ["1"], skipped: [] });
  const { w } = await mountAt("/models");
  await w.find('[data-test="toggle-select"]').trigger("click");
  await w.findAll('[data-test="select"]')[0].setValue(true);
  await w.find('[data-test="delete-selected"]').trigger("click"); await flushPromises();
  expect(lib.softDelete).toHaveBeenCalledWith([1]);
  expect(w.findAll(".model-card")).toHaveLength(1);
});
it("filter change updates url", async () => {
  lib.listModels.mockResolvedValue(page([]));
  const { w, router } = await mountAt("/models");
  w.findComponent(ModelFilterBar).vm.$emit("update:modelValue", { q: "", source: "cn", tag: "", author: "", status: "", sort: "likes" });
  await flushPromises();
  expect(router.currentRoute.value.query).toEqual({ source: "cn", sort: "likes" });
  expect(w.text()).toContain("没有匹配的模型");
});
```

- [ ] **Step 2: 运行确认失败**

Run: `npm --prefix webui test -- src/pages/ModelsPage.test.js`
Expected: FAIL（无法解析 `./ModelsPage.vue`）

- [ ] **Step 3: 实现 `ModelsPage.vue` 与路由**（`source="all"`、`sort="collectDate"` 视为默认值不写入 URL；用 `AbortController` 取消上一个未完成的列表请求）

- [ ] **Step 4: 运行确认通过**

Run: `npm --prefix webui test -- src/pages/ModelsPage.test.js`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add webui/src/pages/ModelsPage.vue webui/src/pages/ModelsPage.test.js webui/src/router.js
git commit -m "feat: webui 模型库页（筛选、分页、flags、批量删除）"
```

---

### Task 11: 模型详情页 `ModelDetailPage`（主体、图库、文件列表）

**Files:**
- Create: `webui/src/pages/ModelDetailPage.vue`
- Create: `webui/src/components/library/ModelGallery.vue`
- Create: `webui/src/components/library/ModelFileList.vue`
- Modify: `webui/src/router.js`（`{ path: "/models/:key(.*)", name: "model-detail", component: ModelDetailPage }`，放在 `/models` 之后）
- Test: `webui/src/pages/ModelDetailPage.test.js`、`webui/src/components/library/ModelGallery.test.js`、`webui/src/components/library/ModelFileList.test.js`

**Interfaces:**
- Consumes: `getModel`、`setFlag`、`createBambuLink`、`downloadAllUrl`（Task 9）；Task 4 详情 JSON。
- Produces:
  - `ModelGallery.vue`：props `images: Array`（`[{id,url,remote_url,kind}]`）、`title: String`；无 emits。显示当前大图与缩略图条；左右按钮与键盘 `ArrowLeft/ArrowRight` 切换；`images` 为空显示 `.gallery__empty`。
  - `ModelFileList.vue`：props `files: Array`、`instances: Array`、`busyFileId: Number | null = null`；emits `open-bambu(fileId: number)`。按实例分组显示（实例标题、盘数、打印时长 `h:mm`、耗材），未关联实例的文件归入「其他文件」；`state === "present"` 显示下载链接 `<a :href="file.download_url" download>`；`missing` 显示「缺失」、`verification_required` 显示「需验证」且无下载链接；`kind === "3mf"` 且 present 时显示「Bambu Studio 打开」按钮。
  - `ModelDetailPage.vue`：读取 `route.params.key`（数组时 `join("/")`）调用 `getModel`；头部：标题、作者、来源链接（`sources[].url`，`target="_blank" rel="noopener noreferrer"`）、收藏/已打印按钮（乐观更新+失败回滚）、「下载全部」`<a :href="downloadAllUrl(detail.id)">`；`flags.deleted` 时顶部横幅「已在 MakerHub 删除」+「恢复」按钮；`v-html="detail.description_html"`（后端已清洗）；`open-bambu` → `createBambuLink(detail.id, fileId)` → `window.location.href = "bambustudioopen://" + encodeURIComponent(link.url + "&name=" + link.file_name)`（v0 `bambuStudioOpenHref` 同格式），失败在 `.error-banner` 显示；404 时显示「模型不存在」空状态并提供返回模型库链接。附件与评论区块占位挂载 Task 12 组件（本任务先渲染 `<section data-test="attachments-slot">` 与 `<section v-if="detail.show_comments" data-test="comments-slot">`）。

- [ ] **Step 1: 写失败测试**

```js
// webui/src/components/library/ModelFileList.test.js
import { mount } from "@vue/test-utils";
import ModelFileList from "./ModelFileList.vue";
const files = [
  { id: 1, kind: "3mf", name: "a.3mf", size: 10, state: "present", instance_id: "9", download_url: "/api/models/5/files/1" },
  { id: 2, kind: "3mf", name: "b.3mf", size: 0, state: "verification_required", instance_id: "8", download_url: "/api/models/5/files/2" },
  { id: 3, kind: "stl", name: "c.stl", size: 5, state: "present", instance_id: null, download_url: "/api/models/5/files/3" }];
const instances = [{ instance_id: "9", title: "0.4", plates: 2, print_time_s: 5400, filaments: [], file: { id: 1 } },
                   { instance_id: "8", title: "0.6", plates: 1, print_time_s: 60, filaments: [], file: { id: 2 } }];
it("groups by instance and gates download by state", () => {
  const w = mount(ModelFileList, { props: { files, instances } });
  expect(w.text()).toContain("1:30");
  expect(w.text()).toContain("其他文件");
  expect(w.find('a[href="/api/models/5/files/1"]').exists()).toBe(true);
  expect(w.find('a[href="/api/models/5/files/2"]').exists()).toBe(false);
  expect(w.text()).toContain("需验证");
});
it("emits open-bambu for present 3mf only", async () => {
  const w = mount(ModelFileList, { props: { files, instances } });
  const btns = w.findAll('[data-test="open-bambu"]');
  expect(btns).toHaveLength(1);
  await btns[0].trigger("click");
  expect(w.emitted("open-bambu")[0]).toEqual([1]);
});
```

```js
// webui/src/components/library/ModelGallery.test.js
import { mount } from "@vue/test-utils";
import ModelGallery from "./ModelGallery.vue";
it("switches image with arrow keys and handles empty", async () => {
  const w = mount(ModelGallery, { props: { title: "t", images: [{ id: 1, url: "/archive/a.jpg" }, { id: 2, url: "/archive/b.jpg" }] } });
  expect(w.find(".gallery__main img").attributes("src")).toBe("/archive/a.jpg");
  await w.find(".gallery").trigger("keydown", { key: "ArrowRight" });
  expect(w.find(".gallery__main img").attributes("src")).toBe("/archive/b.jpg");
  expect(mount(ModelGallery, { props: { title: "t", images: [] } }).find(".gallery__empty").exists()).toBe(true);
});
```

```js
// webui/src/pages/ModelDetailPage.test.js
import { mount, flushPromises } from "@vue/test-utils";
import { createRouter, createMemoryHistory } from "vue-router";
import { vi, it, expect } from "vitest";
vi.mock("../api/library.js", async (orig) => ({ ...(await orig()), getModel: vi.fn(), setFlag: vi.fn(), createBambuLink: vi.fn() }));
import * as lib from "../api/library.js";
import ModelDetailPage from "./ModelDetailPage.vue";
const detail = { id: 5, title: "Benchy", author: { name: "Ann" }, sources: [{ url: "https://x/1", site_label: "国内" }],
  flags: { favorite: false, printed: false, deleted: true, source_deleted: false }, gallery: [], files: [], instances: [],
  attachments: [], description_html: "<p>desc</p>", show_comments: false, comments_total: 0 };
async function mountAt(url) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: "/models/:key(.*)", component: ModelDetailPage }] });
  router.push(url); await router.isReady();
  const w = mount(ModelDetailPage, { global: { plugins: [router] } }); await flushPromises(); return w;
}
it("loads legacy key with slash and renders deleted banner", async () => {
  lib.getModel.mockResolvedValue(detail);
  const w = await mountAt("/models/local/abc");
  expect(lib.getModel).toHaveBeenCalledWith("local/abc");
  expect(w.text()).toContain("已在 MakerHub 删除");
  expect(w.find('a[href="/api/models/5/download-all"]').exists()).toBe(true);
  expect(w.find('[data-test="comments-slot"]').exists()).toBe(false);
  expect(w.html()).toContain("<p>desc</p>");
});
it("restore calls setFlag deleted=false", async () => {
  lib.getModel.mockResolvedValue(detail); lib.setFlag.mockResolvedValue({});
  const w = await mountAt("/models/5");
  await w.find('[data-test="restore"]').trigger("click"); await flushPromises();
  expect(lib.setFlag).toHaveBeenCalledWith(5, "deleted", false);
  expect(w.text()).not.toContain("已在 MakerHub 删除");
});
it("shows not found state", async () => {
  lib.getModel.mockRejectedValue(Object.assign(new Error("x"), { status: 404, code: "model_not_found" }));
  const w = await mountAt("/models/999");
  expect(w.text()).toContain("模型不存在");
});
```

- [ ] **Step 2: 运行确认失败**

Run: `npm --prefix webui test -- src/pages/ModelDetailPage.test.js src/components/library/ModelGallery.test.js src/components/library/ModelFileList.test.js`
Expected: FAIL（无法解析组件）

- [ ] **Step 3: 实现三个组件与路由**（文件列表按设计系统做紧凑列表，不做每项重边框小卡片；版面参考 v0 `frontend/src/pages/ModelDetailPage.vue` 的分区顺序：主图 → 模型详情 → 打印配置/文件 → 文件与说明 → 评论，但不复制其 3900 行实现）

- [ ] **Step 4: 运行确认通过**

Run: `npm --prefix webui test -- src/pages/ModelDetailPage.test.js src/components/library/ModelGallery.test.js src/components/library/ModelFileList.test.js`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add webui/src/pages/ModelDetailPage.vue webui/src/pages/ModelDetailPage.test.js webui/src/components/library/ModelGallery.vue webui/src/components/library/ModelGallery.test.js webui/src/components/library/ModelFileList.vue webui/src/components/library/ModelFileList.test.js webui/src/router.js
git commit -m "feat: webui 模型详情页、图库与文件列表"
```

---

### Task 12: 详情页附件区与评论区

**Files:**
- Create: `webui/src/components/library/ModelAttachments.vue`
- Create: `webui/src/components/library/ModelComments.vue`
- Modify: `webui/src/pages/ModelDetailPage.vue`（用两个组件替换 `attachments-slot` / `comments-slot` 占位，保留 `data-test` 属性在组件根元素上）
- Test: `webui/src/components/library/ModelAttachments.test.js`、`webui/src/components/library/ModelComments.test.js`

**Interfaces:**
- Consumes: `uploadAttachment`、`deleteAttachment`、`listComments`（Task 9）。
- Produces:
  - `ModelAttachments.vue`：props `modelKey: [String, Number]`、`attachments: Array`；emits `changed(nextAttachments: Array)`。按 `category_label` 分组列出，每项为 `<a :href="a.download_url" download>`；上传表单（文件选择、名称、分类下拉 `assembly/guide/manual/bom/other`），上传中按钮显示「上传中」并 disabled；只有 `origin === "manual"` 的项显示删除按钮；失败在组件内 `.error-banner` 显示 `message` + `code`（如 `attachment_too_large`）。
  - `ModelComments.vue`：props `modelKey: [String, Number]`、`total: Number`；无 emits。挂载时 `listComments(modelKey, 0, 20)`；`next_offset !== null` 时显示「加载更多评论」，用 `next_offset` 继续加载并追加；每条显示作者名、时间（`Asia/Shanghai`，`YYYY-MM-DD HH:mm`）、内容（纯文本插值，不用 `v-html`）、图片缩略图与 `replies` 缩进列表。

- [ ] **Step 1: 写失败测试**

```js
// webui/src/components/library/ModelAttachments.test.js
import { mount, flushPromises } from "@vue/test-utils";
import { vi, it, expect } from "vitest";
vi.mock("../../api/library.js", () => ({ uploadAttachment: vi.fn(), deleteAttachment: vi.fn() }));
import * as lib from "../../api/library.js";
import ModelAttachments from "./ModelAttachments.vue";
const items = [{ id: 1, name: "src.pdf", category_label: "组装指南", origin: "source", download_url: "/d/1" },
               { id: 2, name: "mine.pdf", category_label: "附件文件", origin: "manual", download_url: "/d/2" }];
it("only manual attachments are deletable", async () => {
  lib.deleteAttachment.mockResolvedValue({ success: true });
  const w = mount(ModelAttachments, { props: { modelKey: 5, attachments: items } });
  const del = w.findAll('[data-test="delete-attachment"]');
  expect(del).toHaveLength(1);
  await del[0].trigger("click"); await flushPromises();
  expect(lib.deleteAttachment).toHaveBeenCalledWith(5, 2);
  expect(w.emitted("changed")[0][0].map(a => a.id)).toEqual([1]);
});
it("upload error shows code", async () => {
  lib.uploadAttachment.mockRejectedValue(Object.assign(new Error("上传文件过大"), { code: "attachment_too_large" }));
  const w = mount(ModelAttachments, { props: { modelKey: 5, attachments: [] } });
  const input = w.find('input[type="file"]');
  Object.defineProperty(input.element, "files", { value: [new File(["x"], "a.pdf")] });
  await input.trigger("change");
  await w.find('[data-test="upload"]').trigger("click"); await flushPromises();
  expect(w.find(".error-banner").text()).toContain("attachment_too_large");
});
```

```js
// webui/src/components/library/ModelComments.test.js
import { mount, flushPromises } from "@vue/test-utils";
import { vi, it, expect } from "vitest";
vi.mock("../../api/library.js", () => ({ listComments: vi.fn() }));
import * as lib from "../../api/library.js";
import ModelComments from "./ModelComments.vue";
it("pages comments and renders replies as text", async () => {
  lib.listComments
    .mockResolvedValueOnce({ items: [{ id: 1, author: { name: "A" }, content: "<b>x</b>", commented_at: "2026-01-01T00:00:00Z",
                                       images: [], replies: [{ id: 2, author: { name: "B" }, content: "re", replies: [], images: [] }] }],
                             next_offset: 20, total: 21 })
    .mockResolvedValueOnce({ items: [{ id: 3, author: { name: "C" }, content: "last", images: [], replies: [] }], next_offset: null, total: 21 });
  const w = mount(ModelComments, { props: { modelKey: 5, total: 21 } }); await flushPromises();
  expect(lib.listComments).toHaveBeenCalledWith(5, 0, 20);
  expect(w.html()).toContain("&lt;b&gt;x&lt;/b&gt;");
  expect(w.text()).toContain("2026-01-01 08:00");
  expect(w.text()).toContain("re");
  await w.find('[data-test="more-comments"]').trigger("click"); await flushPromises();
  expect(lib.listComments).toHaveBeenLastCalledWith(5, 20, 20);
  expect(w.find('[data-test="more-comments"]').exists()).toBe(false);
});
```

- [ ] **Step 2: 运行确认失败**

Run: `npm --prefix webui test -- src/components/library/ModelAttachments.test.js src/components/library/ModelComments.test.js`
Expected: FAIL（无法解析组件）

- [ ] **Step 3: 实现两个组件并接入 `ModelDetailPage.vue`**（`changed` 事件回写 `detail.attachments`）

- [ ] **Step 4: 运行确认通过（含 Task 11 详情页测试）**

Run: `npm --prefix webui test -- src/components/library src/pages/ModelDetailPage.test.js`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add webui/src/components/library/ModelAttachments.vue webui/src/components/library/ModelAttachments.test.js webui/src/components/library/ModelComments.vue webui/src/components/library/ModelComments.test.js webui/src/pages/ModelDetailPage.vue
git commit -m "feat: webui 模型详情附件区与评论区"
```

---

### Task 13: 模块文档与阶段全量验证

**Files:**
- Create: `docs/modules/library.md`
- 无产品代码改动（仅修复本步骤暴露的问题）

**Interfaces:**
- Consumes: Task 1–12 全部产出。
- Produces: `docs/modules/library.md`，内容：职责/不负责（同 v0 `docs/modules/model_catalog.md` 结构）、本阶段全部 HTTP 路由表（方法、路径、权限 `models_read`/session/public）、对外 Python 接口（`ModelQuery`、`list_models`、`resolve_model_key`、`get_model_detail`、`set_flag`、`resolve_model_path`）、搜索选型说明（pg_trgm）、「修改时不能破坏」清单（路径守卫、软删除不删文件、本地模型无评论、Bambu 链接 TTL 600 秒）、测试命令。

- [ ] **Step 1: 写 `docs/modules/library.md`**

- [ ] **Step 2: 单文件行数检查**

Run: `find makerhub/library makerhub/tests/library webui/src/components/library webui/src/pages/ModelsPage.vue webui/src/pages/ModelDetailPage.vue webui/src/api/library.js -type f \( -name '*.py' -o -name '*.vue' -o -name '*.js' \) -exec wc -l {} + | awk '$1 > 800 && $2 != "total"'`
Expected: 无输出

- [ ] **Step 3: 禁止项扫描**

Run: `grep -rnE '== *"(cn|global)"|"(cn|global)" *==' makerhub/library webui/src/components/library webui/src/pages/Model*.vue`
Expected: 无输出

- [ ] **Step 4: 后端全部测试（含阶段 01–05）**

Run: `.venv-v1/bin/pytest makerhub -q`
Expected: 全部 PASS，0 failed / 0 error

- [ ] **Step 5: Alembic 往返**

Run: `.venv-v1/bin/alembic -c makerhub/alembic.ini downgrade -1 && .venv-v1/bin/alembic -c makerhub/alembic.ini upgrade head`（对测试库 DSN 执行）
Expected: 两条命令退出码 0

- [ ] **Step 6: 前端全部测试与构建**

Run: `npm --prefix webui test && npm --prefix webui run build`
Expected: vitest 全部 PASS；构建成功无报错

- [ ] **Step 7: Commit**

```bash
git add docs/modules/library.md
git commit -m "docs: 模型库模块说明并完成阶段 06 全量验证"
```

---

## Self-Review 记录

1. **Spec 覆盖**：设计 §2「模型库：列表/搜索/筛选、详情、附件、评论、flags、文件下载」→ Task 2/3/4/5/6/7/8；§5.7 同名加短 hash → Task 8；§5.8.1 Token 接口兼容 → 「v0 中 models_read 路径」表 + Task 2/5/6 权限测试；§5.9 模型库/详情页 → Task 9–12；§3 敏感信息 → Bambu 链接不入日志（Global Constraints）。源端删除标记的写入属于阶段 07（refresh），本阶段只读取与筛选。缺失 3MF 的扫描/重下由阶段 04 负责，本阶段只提供 `missing_3mf` 筛选与徽标。
2. **步骤扫描**：去掉了跨任务的临时断言（flags 路由只在 Task 5 测）；Task 8 同名冲突后缀改为确定的 `uuid4().hex[:8]`；路径守卫与搜索转义给出算法，其余只给签名。
3. **类型一致性**：`resolve_model_key`、`ModelQuery`、`list_models`、`asset_url`、`FileMissing.detail["state"]`、`filtersToParams`、`setFlag(key, flag, value)`、`softDelete(keys)` 在各任务中同名同参；前端 `softDelete` 收到 `[1]`（数字）后在 `library.js` 内 `map(String)`。
4. **Review Focus**：五项均已有对应测试名并落在所属任务。
5. **比例**：代码块以测试为主，服务实现仅给签名与关键算法（路径守卫、触发器 SQL）。
