# MakerHub v1.0 重写 — 总计划（Master Plan）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> 本文件是总计划：锁定目录结构、跨阶段接口与阶段顺序。每个阶段有独立的详细计划 `2026-12-10-makerhub-v1-NN-<phase>.md`，执行某阶段时同时读本文件、该阶段计划和设计文档。

**Goal:** 在 `v1` 分支上从零重写 MakerHub，交付 `v1.0.0`：功能覆盖设计文档 §2 范围，附带 v0 → v1 一次性迁移与清理脚本。

**Architecture:** 新后端包 `makerhub/`（模块化单体，按业务分包：core / sites / browser / accounts / jobs / library / archive / verification / subscriptions / refresh / local_import / sharing / migration），新前端 `webui/`（Vue 3 + Vite）。Postgres 是唯一结构化数据源，关系表 + `SKIP LOCKED` 队列 + `LISTEN/NOTIFY` 推 SSE。所有 MakerWorld 交互经 `makerhub.browser` 网关，错误全程类型化；站点差异只存在于 `SiteProfile`。旧 `app/`、`frontend/` 在阶段 10 删除前保持原样不动。

**Tech Stack:** Python 3.12、FastAPI、SQLAlchemy 2.0（ORM）+ Alembic、psycopg 3、pydantic 2、httpx、BeautifulSoup4、croniter、Pillow；Node 20 `.mjs`（CloakBrowser 桥接、Three.js 封面渲染）；Vue 3 + Vite + vue-router + vitest + @vue/test-utils；测试 pytest + `pgserver`（嵌入式 Postgres 16，无需 Docker）。

**Spec:** [docs/superpowers/specs/2026-12-10-makerhub-v1-rewrite-design.md](../specs/2026-12-10-makerhub-v1-rewrite-design.md)

## Global Constraints

- 分支：所有工作在 `v1` 分支；不推送 GitHub，除非用户明确要求。
- 旧代码：`app/`、`frontend/`、`tests/`（v0）在阶段 10 之前**只读**，可复制其中代码到新位置，不得修改。
- 单文件 ≤ 800 行（含测试文件），超出必须拆分。
- 业务代码禁止出现 `if site == "cn"` / `== "global"` 类分支；站点差异只能写在 `makerhub/sites/profiles.py`。
- 禁止任何自动解验证码/自动点击人机验证逻辑（GeeTest 识别、Turnstile 自动点选、captcha vision、OpenCV 依赖）。
- 禁止把错误兜底成笼统消息；所有对外错误带 `code`（见 §接口 C、D）。
- 禁止新增 JSON blob 形式的运行状态表；状态用关系表。
- 已有文件不得原地改写：先写同目录临时文件 `.<name>.tmp-<uuid>`，`fsync` 后 `os.replace`。
- 日志与 API 响应不得包含明文 Cookie、Token、分享码、签名 URL 查询串、公网地址；统一经 `makerhub.core.redact.redact()`。
- 时区：存储 UTC `timestamptz`，展示按 `Asia/Shanghai`。
- UI 遵循 `AGENTS.md` 与 `docs/UI_DESIGN_SYSTEM.md`：深色紧凑工作台，light/dark/auto，6/8px 圆角，无渐变/玻璃拟态/emoji 图标。
- Commit 信息用中文，格式 `类型: 描述`（feat/fix/refactor/docs/test/chore）。
- 外部兼容路径保持不变（阶段 8 负责）：`POST /api/archive`、`/api/mobile-import*`、`/api/public/shares/*`、`/api/public/share-access/*`、`/api/sharing/*`，以及 API Token 权限名 `mobile_import`、`archive_write`、`models_read`。
- 运行命令：后端测试 `.venv-v1/bin/pytest makerhub -q`；前端测试 `npm --prefix webui test`；前端构建 `npm --prefix webui run build`。

## 目录结构（锁定）

```text
makerhub/
  __main__.py              # python -m makerhub {app|worker|migrate ...}
  core/      config.py db.py errors.py redact.py logs.py auth.py users.py settings_store.py app.py api.py
  sites/     profiles.py service.py
  browser/   errors.py client.py gateway.py http.py node/*.mjs
  accounts/  models.py gates.py service.py probes.py api.py
  jobs/      models.py queue.py worker.py retry.py events.py api.py
  library/   models.py storage.py repository.py catalog.py api.py
  archive/   parsers/ pipeline.py handlers.py three_mf.py quota.py api.py
  verification/ sessions.py api.py
  subscriptions/ models.py service.py handlers.py api.py
  refresh/   service.py handlers.py api.py
  local_import/ inbox.py organizer.py preview.py edit.py handlers.py api.py node/*.mjs
  sharing/   models.py service.py mobile.py api.py
  migration/ scan.py copy.py legacy_db.py report.py cleanup.py
  alembic/   env.py versions/
  tests/     conftest.py <module>/test_*.py
webui/       package.json vite.config.js src/{main.js,router.js,api/,components/,pages/,stores/,styles/}
scripts/migrate_from_v0.py   # 薄壳，调用 makerhub.migration
docker/      entrypoint-v1.sh
Dockerfile.v1  compose.v1.yaml  requirements-v1.txt  requirements-v1-dev.txt
docs/MIGRATION.md
```

阶段 10 时：`Dockerfile.v1` → `Dockerfile`、`compose.v1.yaml` → `compose.yaml`、`requirements-v1*.txt` → `requirements*.txt`，删除 `app/`、`frontend/`、`tests/`（v0）、`docker/entrypoint.sh`。

## 跨阶段接口（锁定）

各阶段计划必须使用以下名字和签名；需要新增接口时只能在本模块内部新增，跨模块调用只能用这里列出的。

### A. core（阶段 1）

```python
# makerhub/core/config.py
class Settings(BaseModel):
    database_url: str                 # env MAKERHUB_DATABASE_URL
    library_dir: Path                 # env MAKERHUB_LIBRARY_DIR, 默认 /app/library
    config_dir: Path                  # env MAKERHUB_CONFIG_DIR, 默认 /app/config
    cloakbrowser_url: str             # env MAKERHUB_CLOAKBROWSER_URL
    cloakbrowser_token: str           # env MAKERHUB_CLOAKBROWSER_AUTH_TOKEN
    cloakbrowser_public_url: str      # env MAKERHUB_CLOAKBROWSER_PUBLIC_URL, 可为空
    cloakbrowser_timeout: float = 30  # env MAKERHUB_CLOAKBROWSER_TIMEOUT
    worker_concurrency: int = 4       # env MAKERHUB_WORKER_CONCURRENCY
    trusted_proxies: list[str] = []   # env MAKERHUB_TRUSTED_PROXIES (逗号分隔)
    role: Literal["app", "worker"]    # env MAKERHUB_PROCESS_ROLE
def get_settings() -> Settings: ...          # lru_cache；测试用 override_settings()
def override_settings(**kw) -> ContextManager[Settings]: ...

# makerhub/core/db.py
class Base(DeclarativeBase): ...             # 所有表继承
def get_engine() -> Engine: ...
def session_scope() -> ContextManager[Session]: ...   # commit/rollback
def get_session() -> Iterator[Session]: ...           # FastAPI 依赖

# makerhub/core/errors.py
class MakerHubError(Exception):
    code: str; message: str; detail: dict; http_status: int = 400
    def to_dict(self) -> dict: ...           # {"code","message","detail"}，detail 已 redact

# makerhub/core/redact.py
def redact(value: Any) -> Any: ...           # 递归处理 str/dict/list

# makerhub/core/logs.py   表 logs(id, ts, level, scope, message, fields jsonb)
def log_event(scope: str, level: Literal["debug","info","warning","error"], message: str, **fields) -> None: ...

# makerhub/core/auth.py
Permission = Literal["mobile_import", "archive_write", "models_read"]
def require_user() -> Depends: ...                         # 网页 session
def require_permission(p: Permission) -> Depends: ...      # session 或带该权限的 API Token

# makerhub/core/settings_store.py   表 settings(key text pk, value jsonb, updated_at)
def get_setting(session, key: str, default: Any = None) -> Any: ...
def set_setting(session, key: str, value: Any) -> None: ...

# makerhub/core/app.py
def create_app() -> FastAPI: ...             # 挂载各模块 router（每个模块 api.py 导出 `router`）

# makerhub/core/deploy_guard.py（阶段 10 补齐，entrypoint-v1.sh 调用 `python -m makerhub check-deploy`）
class DeploymentMismatch(MakerHubError): code = "deployment_mismatch"
def assert_v1_deployment(*, library_dir: Path, engine: Engine, in_container: bool | None = None) -> None: ...
```

### B. sites（阶段 2）

```python
SiteKey = Literal["cn", "global"]
@dataclass(frozen=True)
class SiteProfile:
    key: SiteKey; label: str
    web_origin: str; api_origin: str; same_origin_api_prefix: str
    auth_probe_paths: tuple[str, ...]
    cloak_profile_name: str
    rate_limit_per_minute: int; three_mf_daily_quota: int; three_mf_min_interval_s: int
def get_site(key: SiteKey) -> SiteProfile: ...
def all_sites() -> tuple[SiteProfile, ...]: ...
def site_proxy(session, key: SiteKey) -> str | None: ...       # settings 表 "proxy.<key>"，空串视为 None
def same_origin_api_url(site: SiteProfile, path: str) -> str: ...
```

### C. browser（阶段 2）

```python
# makerhub/browser/errors.py —— code 值固定
class BrowserError(MakerHubError): code = "browser_error"
class ProxyError(BrowserError): code = "proxy_error"
class NetworkError(BrowserError): code = "network_error"
class BrowserUnavailable(BrowserError): code = "browser_unavailable"
class AuthExpired(BrowserError): code = "auth_expired"
class VerificationRequired(BrowserError): code = "verification_required"   # detail: {"site","gate_kind"}
class CloudflareChallenge(BrowserError): code = "cloudflare_challenge"
class NotFound(BrowserError): code = "not_found"
class RateLimited(BrowserError): code = "rate_limited"                     # detail: {"retry_after_s"}
class ParseError(BrowserError): code = "parse_error"
def error_from_payload(payload: dict) -> BrowserError: ...   # Node 返回 {"ok":false,"code":..,"detail":..}

# makerhub/browser/gateway.py
@dataclass
class PageResult: status: int; url: str; html: str
@dataclass
class ThreeMfAuthorization: url: str; expires_at: datetime | None
@dataclass
class SessionStatus: logged_in: bool; user_id: str | None; display_name: str | None
class BrowserGateway:
    def ensure_profile(self, site: SiteKey) -> None: ...     # 应用 site_proxy；None 时主动清除 profile 代理
    def fetch_page(self, site: SiteKey, url: str, *, timeout: float | None = None) -> PageResult: ...
    def fetch_api(self, site: SiteKey, path: str, *, method: str = "GET", json: Any = None) -> Any: ...
    def authorize_3mf(self, site: SiteKey, model_id: str, instance_id: str) -> ThreeMfAuthorization: ...
    def get_challenge(self, site: SiteKey, model_id: str, instance_id: str) -> dict: ...   # MW 官方验证码配置
    def submit_challenge(self, site: SiteKey, model_id: str, instance_id: str, proof: dict) -> ThreeMfAuthorization: ...
    def login_session_status(self, site: SiteKey) -> SessionStatus: ...
    def viewer_url(self, site: SiteKey) -> str | None: ...   # CloakBrowser 公开地址中该 profile 的窗口
def get_gateway() -> BrowserGateway: ...                    # 测试可替换为 FakeGateway

# makerhub/browser/http.py —— 普通 HTTP 优先通道，抛同一套错误
def plain_get_json(site: SiteKey, path: str) -> Any: ...
def plain_get_html(site: SiteKey, url: str) -> PageResult: ...
```

### D. accounts / 门禁（阶段 2）

```python
GateKind = Literal["browse", "three_mf"]
class GateState(StrEnum):
    unknown="unknown"; ok="ok"; verification_required="verification_required"
    cloudflare_challenge="cloudflare_challenge"; auth_expired="auth_expired"
    rate_limited="rate_limited"; rechecking="rechecking"
# 表 account_gates(site, kind, state, reason_code, detail jsonb, retry_at, updated_at)  PK(site, kind)
def gate_key(site: SiteKey, kind: GateKind) -> str: ...        # f"{site}:{kind}"
def get_gate(session, site, kind) -> AccountGate: ...
def is_open(session, site, kind) -> bool: ...                  # state == ok 或 unknown
def trip_gate(session, site, kind, error: BrowserError) -> AccountGate: ...
def mark_rechecking(session, site, kind) -> AccountGate: ...
def mark_ok(session, site, kind) -> AccountGate: ...           # 同事务调用 jobs.unblock(gate_key)
def recheck(site, kind) -> AccountGate: ...                    # 真实探测并更新状态
```

### E. jobs / 事件（阶段 3）

```python
JobKind = Literal["archive_model","discover_batch","download_3mf","sync_subscription",
                  "refresh_model","organize_local","render_preview"]
class JobState(StrEnum): queued="queued"; running="running"; succeeded="succeeded"
                         failed="failed"; blocked="blocked"; cancelled="cancelled"
# 表 jobs：设计文档 §5.6 字段 + dedupe_key + locked_by/heartbeat_at/started_at/finished_at/progress_percent/progress_message/result(jsonb)
# HANDLER_MODULES: tuple[str, ...]（阶段 04–08 追加各自 handlers 模块路径）
def enqueue(session, kind: JobKind, *, target: dict, site: SiteKey | None = None,
            priority: int = 0, parent_id: int | None = None, dedupe_key: str | None = None,
            max_attempts: int = 5) -> Job: ...              # dedupe 命中时返回已有 job
@dataclass
class JobContext:
    session_factory: Callable[[], ContextManager[Session]]
    gateway: BrowserGateway
    settings: Settings
    def progress(self, job_id: int, percent: float, message: str) -> None: ...
def handler(kind: JobKind, *, requires: tuple[GateKind, ...] = ()) -> Callable: ...   # 注册装饰器
# handler 签名: def fn(ctx: JobContext, job: Job) -> dict | None   返回值写入 job.result
def unblock(session, gate_key: str) -> int: ...      # blocked_by == gate_key 的 job 改回 queued
def cancel(session, job_id: int) -> None: ...
def run_worker(concurrency: int, *, stop: threading.Event) -> None: ...
# 重试决策（retry.py）
def decide(error: Exception, attempts: int, max_attempts: int) -> Decision: ...
# Decision(action: Literal["retry","fail","block"], delay_s: float, gate: GateKind | None)
class Deferred(MakerHubError): ...   # (until: datetime, *, code, message, detail) -> state=queued, next_run_at=until, attempts 不变, 不调用 decide/trip_gate
# events.py
def publish(session, topic: str, payload: dict, *, job_id: int | None = None) -> int: ...   # 写 job_events + pg_notify('makerhub_events')，返回事件 id
# SSE: GET /api/events  (text/event-stream, event=topic, data=json)
```

### F. library（阶段 4 建表与存储，阶段 6 做目录 API）

```python
# 表：models, model_sources, model_files, model_images, model_attachments, comments（设计文档 §5.7）
# model_files.state: Literal["present","missing","verification_required"]
class LibraryPaths:
    def __init__(self, root: Path): ...
    def makerworld_dir(self, site: SiteKey, source_model_id: str) -> Path: ...
    def local_dir(self, model_uuid: str) -> Path: ...
    def inbox_dir(self) -> Path: ...
def atomic_write_stream(dest: Path, chunks: Iterable[bytes]) -> tuple[int, str]: ...   # 返回 (size, sha256)
def safe_filename(name: str) -> str: ...
@dataclass
class SourceModel:      # 解析器输出 / 迁移输入的统一结构
    site: SiteKey; source_model_id: str; url: str; title: str; author: dict
    description_html: str; tags: list[str]; stats: dict; published_at: datetime | None
    images: list[dict]; instances: list[dict]; attachments: list[dict]; comments: list[dict]
    raw: dict
def upsert_source_model(session, src: SourceModel) -> Model: ...
def add_file(session, model: Model, *, kind: str, rel_path: str, size: int, sha256: str,
             instance_id: str | None = None, state: str = "present") -> ModelFile: ...
# 阶段 04/07 对外：makerhub/archive/discovery.py:discover_source(gateway, site, url, *, max_pages=50) / makerhub/refresh/handlers.py:fetch_source_model(gateway, site, source_model_id)
# 阶段 06 library.catalog 对外：model_card(session, model) -> dict；webui 组件 ModelCard.vue(prop: model)
```

## 阶段与顺序

| # | 计划文件 | 交付物（可独立测试） | 依赖 |
|---|---|---|---|
| 01 | `…-01-foundation.md` | 包骨架、Settings、DB + Alembic、日志/脱敏、登录/会话/API Token、settings 表、app/worker 入口、健康接口、`Dockerfile.v1`、`compose.v1.yaml`、CI 产出 `:v1-beta`；webui 骨架（登录、导航壳、主题、设置页基础、日志页） | — |
| 02 | `…-02-sites-browser-accounts.md` | SiteProfile、CloakBrowser 客户端与 Node 脚本移植、类型化错误、普通 HTTP 通道、账号门禁状态机、账号探测、线上账号/代理设置 API 与页面 | 01 |
| 03 | `…-03-jobs-events.md` | jobs 表、队列、worker 主循环、重试/熔断、unblock、job_events + SSE、任务页（列表/取消/重试） | 01, 02 |
| 04 | `…-04-archive.md` | 解析器移植、library 表与存储、归档/批量发现/3MF 下载 handler、3MF 节奏与额度、缺失 3MF 视图、`POST /api/archive`（兼容） | 02, 03 |
| 05 | `…-05-verification.md` | 3MF 验证码会话服务与 API、Cloudflare/登录过期的 CloakBrowser 嵌入卡、首页「需要你处理」区、任务页内嵌卡片 | 02, 03, 04 |
| 06 | `…-06-library.md` | 模型库列表/搜索/筛选/标签、详情（图片/文件/附件/评论）、flags、下载、软删除、模型库与详情页面 | 04 |
| 07 | `…-07-subscriptions-refresh.md` | 订阅 CRUD/定时同步/关注导入、来源库、源端刷新 handler 与页面 | 03, 04, 06 |
| 08 | `…-08-local-sharing.md` | inbox 监听、整理/去重、本地模型编辑与合并、Three.js 封面、分享码（兼容 v0 协议）、iOS 快捷指令上传（兼容路径） | 03, 06 |
| 09 | `…-09-migration.md` | `scripts/migrate_from_v0.py`（dry-run / migrate / cleanup）、校验、报告、`docs/MIGRATION.md`、README「从 v0.x 升级」 | 04, 06, 07, 08 |
| 10 | `…-10-cutover.md` | 删除 v0 代码、改名 Dockerfile/compose/requirements、版本 `1.0.0`、CHANGELOG、README、全分支评审 | 全部 |

执行规则：严格按序号执行；每阶段完成时全部测试通过并提交，再开始下一阶段。阶段内出现与本文件接口冲突时，修改本文件对应接口并在 commit 中说明，不得私自偏离。

## Review Focus

- **CloakBrowser 慢或代理断流**：期望得到 `proxy_error` / `network_error`，门禁不因此进入 `auth_expired`，job 退避重试；绝不显示「服务不可用」，除非容器/CDP 真的连不上（阶段 2、3 测试覆盖）。
- **验证进行中 worker 重启**：blocked 的 job 重启后仍是 blocked，验证完成后 `unblock` 恢复，不重复消耗 3MF 额度（阶段 3、5）。
- **迁移中途断电/重跑**：重跑跳过已校验项，半写入的临时文件被清理，最终 sha256 全部一致；cleanup 在任何一项失败时拒绝执行（阶段 9）。
- **文件名含中文、空格、`/`、超长或与已有文件同名**：落盘名合法、不覆盖、不越出模型目录（阶段 4、8）。
- **旧 iOS 快捷指令与旧分享码**：不改快捷指令即可上传；v0 实例生成的分享码能被 v1 接收（阶段 8）。
