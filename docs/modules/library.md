# 模型库 / 详情 / 附件（v1）

## 职责

- 维护 v1 模型库核心表结构（`models`、`model_sources`、`model_files`、`model_images`、`model_attachments`、`comments`）及磁盘归档目录结构。
- 提供模型列表、搜索（`pg_trgm`）、多维筛选（来源、标签、作者、收藏、已打印、缺失 3MF、源端删除、本地软删除）、排序与分页查询。
- 标准化模型详情输出：主图、图集、打印配置（`instances`）、3MF/STL/STEP/OBJ 模型文件、附件、评论分页、摘要 HTML 清洗。
- 处理模型 flags：收藏（`favorite`）、已打印（`printed`）、本地软删除（`deleted`）及批量软删除。
- 提供单文件下载、手动附件上传/删除、全量打包 ZIP 下载（`download-all`）、Bambu Studio 临时签名下载链接（TTL 600 秒）及 `/archive/{asset_path}` 静态资源受控访问。
- 为前端 `ModelsPage.vue`、`ModelDetailPage.vue` 与 `components/library/` 提供 API 与数据结构支撑。

## 不负责

- 不执行 MakerWorld 抓取与远端资源下载（归属于抓取/归档/刷新模块）。
- 不负责缺失 3MF 的扫描与重下任务，本阶段仅提供 `missing_3mf` 筛选与展示标记。
- 不负责写入 `source_deleted` 源端删除标记（归属于阶段 07 刷新模块），本阶段仅读取与筛选。
- 不处理上传 zip/rar 的本地导入解压整理过程。
- 不把大文件二进制写入数据库。

## 对外契约

### HTTP API

所有 `/api/models/*` 与 `/archive/*` 路由均定义于 `makerhub/library/api.py`：

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| `GET` | `/api/models/tags` | `models_read` | 按使用次数返回去重小写标签列表 |
| `GET` | `/api/models/authors` | `models_read` | 返回未软删除模型的作者及数量 |
| `GET` | `/api/models/flags` | `models_read` | 返回收藏、已打印、软删除模型键快照 |
| `POST` | `/api/models/flags/{flag}` | `session`（`require_user`） | 设置单个模型的 `favorite`/`printed`/`deleted` |
| `POST` | `/api/models/delete` | `session`（`require_user`） | 批量软删除模型（跳过未知键） |
| `GET` | `/api/models` | `models_read` | 模型列表（搜索、筛选、排序、分页） |
| `GET` | `/api/models/light` | `models_read` | 同 `/api/models`（兼容轻量列表入口） |
| `GET` | `/api/models/{key:path}/comments` | `models_read` | 分页获取模型顶级评论及回复 |
| `GET` | `/api/models/{key:path}/files/{file_id}` | `models_read` | 下载单个模型文件（attachment） |
| `GET` | `/api/models/{key:path}/attachments/{attachment_id}` | `models_read` | 下载单个附件（attachment） |
| `POST` | `/api/models/{key:path}/attachments` | `session`（`require_user`） | 上传手动附件 |
| `DELETE` | `/api/models/{key:path}/attachments/{attachment_id}` | `session`（`require_user`） | 删除手动上传的附件 |
| `GET` | `/api/models/{key:path}/download-all` | `models_read` | 打包模型现存文件与附件为 ZIP 下载 |
| `POST` | `/api/models/{key:path}/bambu-studio-link` | `session`（`require_user`） | 生成 3MF 文件的 Bambu Studio 临时签名链接 |
| `GET` | `/api/models/{key:path}` | `models_read` | 获取模型完整详情（支持规范 ID 或历史 key） |
| `GET` | `/api/public/bambu-studio/files/{file_id}/{file_name}` | `public`（HMAC 签名校验） | 免登录校验 `expires` 与 `sig` 后提供 3MF 下载 |
| `GET` | `/archive/{asset_path:path}` | `models_read` | 内联返回归档目录内图片等静态资源 |

> 注：`models_read` 允许持有 `models_read` 权限的 API Token 或已登录会话访问；`require_user` 要求已登录用户会话。

### 对外 Python 接口

- `makerhub.library.catalog.ModelQuery`：不可变查询参数数据类（`q`、`source`、`tag`、`author`、`favorite`、`printed`、`missing_3mf`、`source_deleted`、`deleted`、`model_ids`、`sort`、`page`、`page_size`）。
- `makerhub.library.catalog.list_models(session: Session, query: ModelQuery) -> ModelPage`：执行搜索、筛选、排序与分页，返回卡片列表及统计计数。
- `makerhub.library.keys.resolve_model_key(session: Session, key: str) -> Model`：将数字 ID 或历史 `dir_rel` / `model_key` 解析为 `Model` 记录，不存在时抛出 `ModelNotFound`。
- `makerhub.library.detail.get_model_detail(session: Session, model: Model) -> dict[str, Any]`：聚合模型详情、文件、附件、图集、打印配置、清洗后的描述 HTML 与来源元数据。
- `makerhub.library.flags.set_flag(session: Session, model_ids: Sequence[int], flag: FlagName, value: bool) -> int`：单条 SQL 批量更新 `favorite`、`printed` 或 `deleted`（设置 `deleted_at`），返回受影响行数。
- `makerhub.library.files.resolve_model_path(model: Model, rel_path: str) -> Path`：校验相对路径并限制在模型根目录内，拦截越权与缺失文件。

## 搜索选型说明（pg_trgm）

- 迁移 `0601_library_catalog.py` 在 PostgreSQL 可用时启用 `pg_trgm` 扩展，并在 `models.search_text` 上创建 GIN 索引 `ix_models_search_text_trgm`（`USING gin (search_text gin_trgm_ops)`）。
- `search_text` 由数据库触发器/维护逻辑汇总模型标题、作者、标签等检索文本，适配中英文混合子串匹配与低延迟 `ILIKE` 查询。
- 查询词在 `catalog.py` 中经 `_escape_like` 对 `%`、`\_`、`\` 转义后再构造 `ILIKE`，避免用户输入通配符导致全表扫或误匹配。

## 数据和目录

- PostgreSQL 核心表：`models`、`model_sources`、`model_files`、`model_images`、`model_attachments`、`comments`（见 `makerhub/library/models.py` 与 `0006_library.py`、`0601_library_catalog.py`）。
- 磁盘存储（受 `get_settings().library_dir` 与 `LibraryPaths` 管理）：
  - `<library_dir>/<dir_rel>/files/`
  - `<library_dir>/<dir_rel>/images/`
  - `<library_dir>/<dir_rel>/attachments/`
  - `<library_dir>/.tmp/`（ZIP 打包临时文件，下载完成后由后台任务清理）

## 修改时不能破坏

- **路径守卫**：所有文件下载与 `/archive/{asset_path:path}` 必须经过 `resolve_model_path` / `resolve_archive_path`（校验相对路径、禁止 `..` 与隐藏/临时目录、校验 `is_relative_to`），严禁路径穿越或访问 `ARCHIVE_TOP_DIRS` 之外的目录。
- **软删除不删文件**：`deleted` flag 与 `POST /api/models/delete` 仅更新数据库 `deleted_at` 时间戳，绝不删除磁盘上的模型文件与目录。
- **本地模型无评论**：`local` 来源模型不展示评论板块，详情与前端均不得为其渲染源端评论入口。
- **Bambu 链接 TTL 600 秒**：`BAMBU_LINK_TTL_S = 600`，`POST /api/models/{key:path}/bambu-studio-link` 仅允许 3MF 文件（`THREE_MF_KINDS`）生成 HMAC 签名链接，公网端点 `/api/public/bambu-studio/files/{file_id}/{file_name}` 必须校验 `expires` 与 `sig`，且签名链接不得写入日志。

## 常用测试命令

```bash
# 后端全量测试（含阶段 01–06）
.venv-v1/bin/pytest makerhub -q

# Alembic 迁移往返验证
.venv-v1/bin/alembic -c makerhub/alembic.ini downgrade -1 && .venv-v1/bin/alembic -c makerhub/alembic.ini upgrade head

# 前端单测与生产构建
npm --prefix webui test && npm --prefix webui run build
```

## 上下文入口

修改本模块前建议先阅读：

- `makerhub/library/api.py`
- `makerhub/library/catalog.py`
- `makerhub/library/detail.py`
- `makerhub/library/files.py`
- `makerhub/library/flags.py`
- `makerhub/library/downloads.py`
- `webui/src/api/library.js`
- `webui/src/pages/ModelsPage.vue`
- `webui/src/pages/ModelDetailPage.vue`
