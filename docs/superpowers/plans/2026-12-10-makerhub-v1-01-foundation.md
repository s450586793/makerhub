# MakerHub v1 阶段 01 — Foundation 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 `v1` 分支搭好 MakerHub v1 的地基：`makerhub/` 包骨架、配置、Postgres + Alembic、日志与脱敏、登录/会话/API Token、settings 表、app/worker 入口与健康接口、`Dockerfile.v1` + `compose.v1.yaml` + CI 产出 `:v1-beta`，以及 `webui/` 骨架（登录、导航壳、主题、设置页基础段、日志页）。

**Architecture:** 配合总计划 `2026-12-10-makerhub-v1-00-master.md` 执行：本阶段实现总计划「跨阶段接口 A. core」的全部名字与签名，目录严格按总计划「目录结构（锁定）」。后端是 FastAPI 模块化单体，表全部继承 `makerhub.core.db.Base`、由 Alembic 迁移管理；鉴权用路由依赖（`require_user()` / `require_permission()`），并用一条「路由鉴权审计」测试兜住后续阶段新增的路由。前端 `webui/` 是全新 Vite + Vue 3 工程，样式 token 从 v0 复制，页面与导航用注册表（`NAV_ITEMS`、`SETTINGS_SECTIONS`）让后续阶段只追加不改壳。

**Tech Stack:** Python 3.12、FastAPI、SQLAlchemy 2.0、Alembic、psycopg 3、pydantic 2、uvicorn、pytest + `pgserver`（嵌入式 Postgres 16）+ PyYAML；Node 20、Vue 3、vue-router 4、Vite 6、vitest + @vue/test-utils + jsdom；Docker、GitHub Actions。

**Spec:** [docs/superpowers/specs/2026-12-10-makerhub-v1-rewrite-design.md](../specs/2026-12-10-makerhub-v1-rewrite-design.md)

## Global Constraints

- 继承总计划 Global Constraints 全部条目（分支 `v1`、v0 代码只读、单文件 ≤ 800 行、无站点分支、无自动解验证码、错误带 `code`、无 JSON blob 运行状态、原子写、`redact()`、UTC 存储/`Asia/Shanghai` 展示、UI 设计系统、中文 commit）。
- 所有命令在仓库根目录 `/home/jarvis/projects/3D 打印/MakerHub` 执行（路径含空格，脚本中务必加引号）。
- Python 虚拟环境固定为 `.venv-v1`（`python3.12 -m venv .venv-v1`），后端测试命令 `.venv-v1/bin/pytest makerhub -q`。
- 前端测试 `npm --prefix webui test`（= `vitest run`），构建 `npm --prefix webui run build`。
- 部署形态：`app` / `worker` / `postgres` / `cloakbrowser` 四容器，镜像 `ghcr.io/s450586793/makerhub`，`restart: unless-stopped`；v1 分支产出 `:v1-beta`；DSN 库名 `makerhub_v1`；新数据根 `/app/library`。
- 敏感信息（Cookie、Token、分享码、签名 URL、公网地址）不得写入明文日志或 API 错误详情。
- `settings` 表只存用户配置（主题、代理等），不得存运行期状态（队列、进度、锁）。
- API Token 哈希必须与 v0 一致：`sha256(raw_token.encode("utf-8")).hexdigest()`；密码哈希格式与 v0 一致：`pbkdf2_sha256$<iterations>$<salt>$<hex>`（阶段 9 迁移直接复制哈希，旧 iOS 快捷指令 Token 无需重发）。
- 不推送 GitHub、不打 tag；CI workflow 文件本阶段只写不触发。

## Review Focus

- **老 NAS 的 postgres 数据目录里只有 `makerhub` 库、没有 `makerhub_v1`**：`python -m makerhub app` 应自动建库并迁移到 head；worker 在 schema 未就绪时等待而不是崩溃重启循环（Task 2 `test_ensure_database_creates_missing_database`，Task 9 `test_worker_waits_for_schema_then_times_out`）。
- **iOS 快捷指令用 `X-Token` / `X-Mobile-Import-Token` / `Authorization: Bearer` 发送 v0 生成的 `mht_` Token**：三种头都能识别，哈希与 v0 一致（Task 6 `test_extract_token_header_variants`、`test_hash_matches_v0_format`）。
- **日志字段或错误 detail 中混入 Cookie 头、签名下载 URL、代理 URL 里的账号密码、Bearer 串**：写库前被脱敏；API 错误响应同样脱敏（Task 3 redact 用例，Task 4 `test_log_event_redacts_before_insert`，Task 7 `test_error_handler_redacts_detail`）。
- **经 NAS 反向代理以 HTTPS 访问、或跨站页面伪造 POST**：带会话 Cookie 的写请求 Origin 不匹配时返回 `403 csrf_origin_mismatch`；HTTPS 下会话 Cookie 带 `Secure`；`*` 或 `/0` 的 `MAKERHUB_TRUSTED_PROXIES` 被拒绝信任（Task 7 `test_csrf_rejects_cross_origin_session_write`，Task 8 `test_login_cookie_secure_on_https`，Task 9 `test_uvicorn_options_rejects_wildcard_proxies`）。
- **暴力尝试登录**：15 分钟内 5 次失败后锁定 5 分钟，锁定期间即使密码正确也返回 `429 login_rate_limited` 和 `retry_after_s`（Task 5 `test_login_throttle_locks_after_five_failures`，Task 8 `test_login_rate_limited_even_with_correct_password`）。

---

## 文件地图（本阶段新建/修改）

```text
.gitignore / .dockerignore                     # 修改：追加 v1 产物忽略项
requirements-v1.txt  requirements-v1-dev.txt
makerhub/__init__.py  makerhub/__main__.py  makerhub/pytest.ini  makerhub/alembic.ini
makerhub/core/__init__.py config.py db.py errors.py redact.py logs.py settings_store.py users.py auth.py app.py api.py
makerhub/alembic/env.py  script.py.mako  versions/0001_core_settings_logs.py  versions/0002_core_auth.py
makerhub/tests/__init__.py  conftest.py  test_code_rules.py
makerhub/tests/core/__init__.py  test_config.py test_db.py test_errors_redact.py test_settings_store.py test_logs.py
                                 test_users.py test_auth_tokens.py test_app.py test_api_auth.py test_api_system.py
                                 test_route_auth_audit.py test_main.py
makerhub/tests/deploy/__init__.py  test_deploy_files.py
Dockerfile.v1  compose.v1.yaml  docker/entrypoint-v1.sh  .github/workflows/docker-v1.yml
webui/package.json  package-lock.json  vite.config.js  index.html
webui/src/main.js App.vue router.js navigation.js
webui/src/api/client.js auth.js system.js
webui/src/stores/session.js theme.js
webui/src/utils/time.js
webui/src/styles/tokens.css base.css shell.css forms.css
webui/src/components/AppShell.vue UserMenu.vue ThemeSegment.vue PageToolbar.vue
webui/src/pages/LoginPage.vue HomePage.vue SettingsPage.vue LogsPage.vue
webui/src/pages/settings/sections.js ThemeSection.vue PasswordSection.vue TokensSection.vue
webui/src/**/*.test.js
```

后端每个模块的表与其服务放在同一文件（总计划锁定 `core/` 下没有 `models.py`）：`logs` 表在 `logs.py`，`settings` 表在 `settings_store.py`，`users` / `user_sessions` / `login_failures` 在 `users.py`，`api_tokens` 在 `auth.py`。

---

### Task 1: 包骨架、依赖、`Settings` 与代码规则守卫

**Files:**
- Create: `requirements-v1.txt`, `requirements-v1-dev.txt`, `makerhub/__init__.py`, `makerhub/core/__init__.py`, `makerhub/core/config.py`, `makerhub/core/errors.py`（本任务只放 `MakerHubError` 与 `ConfigError`，Task 3 补全）, `makerhub/pytest.ini`, `makerhub/tests/__init__.py`, `makerhub/tests/core/__init__.py`
- Modify: `.gitignore`（追加 `.venv-v1/`、`webui/node_modules/`、`webui/dist/`）, `.dockerignore`（追加 `.venv-v1`、`webui/dist`、`makerhub/tests`）
- Test: `makerhub/tests/core/test_config.py`, `makerhub/tests/test_code_rules.py`

**Interfaces:**
- Consumes: 无
- Produces:
  - `makerhub.core.config.Settings(BaseModel)`：字段与总计划 A 一致；默认值 `library_dir=Path("/app/library")`、`config_dir=Path("/app/config")`、`cloakbrowser_url="http://cloakbrowser:8080"`、`cloakbrowser_token=""`、`cloakbrowser_public_url=""`、`cloakbrowser_timeout=30.0`、`worker_concurrency=4`、`trusted_proxies=[]`、`role="app"`；`database_url` 无默认（必填）。
  - `Settings.from_env(environ: Mapping[str, str]) -> Settings`（classmethod；env 名见总计划 A）
  - `get_settings() -> Settings`（`functools.lru_cache`，读 `os.environ`）
  - `override_settings(**kw) -> ContextManager[Settings]`（基于当前 settings `model_copy(update=kw)`，退出时恢复）
  - `app_version() -> str`：env `MAKERHUB_APP_VERSION` → 仓库根 `VERSION` 文件 → `"0.0.0-dev"`
  - `makerhub.core.errors.MakerHubError(Exception)`：`__init__(self, message: str | None = None, *, detail: dict | None = None, code: str | None = None, http_status: int | None = None)`；类属性 `code="makerhub_error"`、`message="操作失败。"`、`http_status=400`；`to_dict() -> dict`（本任务先不 redact，Task 3 接上）
  - `makerhub.core.errors.ConfigError(MakerHubError)`：`code="config_invalid"`、`http_status=500`，`detail={"env": <变量名>}`

- [ ] **Step 1: 建虚拟环境与依赖文件**

`requirements-v1.txt`（运行期）：`fastapi`、`starlette`、`uvicorn`、`pydantic`、`python-multipart`、`psycopg[binary]`、`psycopg_pool` 复制 v0 `requirements.txt` 中的 `==` 版本；新增 `SQLAlchemy`、`alembic`、`httpx`，用 `pip install` 解析出的版本写成 `==`（SQLAlchemy 必须是 `2.0.x`）。不得包含 `opencv-python-headless`。BeautifulSoup4、croniter、Pillow 等由使用它们的后续阶段加入。

`requirements-v1-dev.txt`：首行 `-r requirements-v1.txt`，再加 `pytest`、`pgserver`、`PyYAML`，同样 `==` 固定。

Run: `python3.12 -m venv .venv-v1 && .venv-v1/bin/pip install -r requirements-v1-dev.txt`
Expected: 安装成功，`.venv-v1/bin/python -c "import fastapi, sqlalchemy, alembic, pgserver, yaml; print(sqlalchemy.__version__)"` 输出 `2.0.x`。

`makerhub/pytest.ini`：

```ini
[pytest]
testpaths = tests
pythonpath = ..
```

（`pytest makerhub` 的 rootdir 落在 `makerhub/`，不会收集 v0 的 `tests/`。）

- [ ] **Step 2: 写失败测试 `test_config.py`**

```python
import pytest
from pathlib import Path
from makerhub.core.config import Settings, get_settings, override_settings, app_version
from makerhub.core.errors import ConfigError

BASE = {"MAKERHUB_DATABASE_URL": "postgresql://u:p@db:5432/makerhub_v1"}

def test_from_env_defaults():
    s = Settings.from_env(BASE)
    assert s.database_url == BASE["MAKERHUB_DATABASE_URL"]
    assert s.library_dir == Path("/app/library")
    assert s.config_dir == Path("/app/config")
    assert s.cloakbrowser_url == "http://cloakbrowser:8080"
    assert s.cloakbrowser_timeout == 30
    assert s.worker_concurrency == 4
    assert s.trusted_proxies == []
    assert s.role == "app"

def test_from_env_parses_all_fields():
    s = Settings.from_env({**BASE,
        "MAKERHUB_LIBRARY_DIR": "/data/lib", "MAKERHUB_CONFIG_DIR": "/data/cfg",
        "MAKERHUB_CLOAKBROWSER_AUTH_TOKEN": "tok", "MAKERHUB_CLOAKBROWSER_PUBLIC_URL": "https://nas:9050",
        "MAKERHUB_CLOAKBROWSER_TIMEOUT": "12.5", "MAKERHUB_WORKER_CONCURRENCY": "2",
        "MAKERHUB_TRUSTED_PROXIES": " 10.0.0.0/8, 172.16.0.1 ,", "MAKERHUB_PROCESS_ROLE": "Worker"})
    assert s.library_dir == Path("/data/lib") and s.config_dir == Path("/data/cfg")
    assert s.cloakbrowser_token == "tok" and s.cloakbrowser_public_url == "https://nas:9050"
    assert s.cloakbrowser_timeout == 12.5 and s.worker_concurrency == 2
    assert s.trusted_proxies == ["10.0.0.0/8", "172.16.0.1"]
    assert s.role == "worker"

def test_missing_database_url_raises_config_error():
    with pytest.raises(ConfigError) as exc:
        Settings.from_env({})
    assert exc.value.code == "config_invalid"
    assert exc.value.detail == {"env": "MAKERHUB_DATABASE_URL"}

@pytest.mark.parametrize("env,value", [
    ("MAKERHUB_WORKER_CONCURRENCY", "0"), ("MAKERHUB_WORKER_CONCURRENCY", "abc"),
    ("MAKERHUB_CLOAKBROWSER_TIMEOUT", "-1"), ("MAKERHUB_PROCESS_ROLE", "legacy")])
def test_invalid_values_name_the_env(env, value):
    with pytest.raises(ConfigError) as exc:
        Settings.from_env({**BASE, env: value})
    assert exc.value.detail == {"env": env}

def test_override_settings_restores(monkeypatch):
    monkeypatch.setenv("MAKERHUB_DATABASE_URL", "postgresql://a/b")
    get_settings.cache_clear()
    with override_settings(worker_concurrency=9) as s:
        assert s.worker_concurrency == 9
        assert get_settings().worker_concurrency == 9
    assert get_settings().worker_concurrency == 4
    get_settings.cache_clear()

def test_app_version_env_wins(monkeypatch):
    monkeypatch.setenv("MAKERHUB_APP_VERSION", "v1-beta+abc123")
    assert app_version() == "v1-beta+abc123"
```

- [ ] **Step 3: 写失败测试 `test_code_rules.py`（全阶段守卫）**

这些规则由总计划 Global Constraints 固定，后续阶段每次跑测试都会检查：

```python
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIRS = [ROOT / "makerhub", ROOT / "webui" / "src"]
SUFFIXES = {".py", ".mjs", ".js", ".vue", ".css"}

def _files():
    for base in SOURCE_DIRS:
        if base.exists():
            for p in base.rglob("*"):
                if p.suffix in SUFFIXES and "node_modules" not in p.parts and "dist" not in p.parts:
                    yield p

def test_no_file_over_800_lines():
    too_long = [str(p.relative_to(ROOT)) for p in _files()
                if len(p.read_text(encoding="utf-8").splitlines()) > 800]
    assert too_long == []

SITE_BRANCH = re.compile(r"""(==|!=)\s*["'](cn|global)["']|["'](cn|global)["']\s*(==|!=)""")

def test_no_site_branches_outside_profiles():
    allowed = {ROOT / "makerhub" / "sites" / "profiles.py"}
    offenders = [str(p.relative_to(ROOT)) for p in _files()
                 if p not in allowed and "tests" not in p.parts and SITE_BRANCH.search(p.read_text(encoding="utf-8"))]
    assert offenders == []

FORBIDDEN = re.compile(r"\bcv2\b|opencv|captcha_vision|solve_click_challenge")

def test_no_captcha_automation():
    offenders = [str(p.relative_to(ROOT)) for p in _files()
                 if "tests" not in p.parts and FORBIDDEN.search(p.read_text(encoding="utf-8"))]
    assert offenders == []
    reqs = (ROOT / "requirements-v1.txt").read_text(encoding="utf-8").lower()
    assert "opencv" not in reqs
```

- [ ] **Step 4: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/core/test_config.py makerhub/tests/test_code_rules.py -q`
Expected: `test_config.py` FAIL（`ModuleNotFoundError: makerhub.core.config`）；`test_code_rules.py` 在包不存在时可能已 PASS，属正常。

- [ ] **Step 5: 实现 `config.py` 与 `errors.py` 的 `MakerHubError` / `ConfigError`**

`from_env` 逐个读取 env：空串视为未设置走默认；`MAKERHUB_PROCESS_ROLE` 小写后必须是 `app|worker`；`worker_concurrency` 必须是 ≥1 的整数；`cloakbrowser_timeout` 必须是 >0 的浮点；`trusted_proxies` 逗号拆分、去空白、去空项。任一非法抛 `ConfigError(f"环境变量 {name} 无效", detail={"env": name})`。`get_settings()` 内部调用 `Settings.from_env(os.environ)`。`override_settings` 用模块级变量 `_override: Settings | None` 实现，`get_settings()` 先看 `_override`。

- [ ] **Step 6: 运行看通过**

Run: `.venv-v1/bin/pytest makerhub/tests/core/test_config.py makerhub/tests/test_code_rules.py -q`
Expected: 全部 PASS。

- [ ] **Step 7: Commit**

```bash
git add requirements-v1.txt requirements-v1-dev.txt .gitignore .dockerignore makerhub/
git commit -m "feat: 搭建 v1 后端包骨架与配置加载"
```

---

### Task 2: 数据库层、Alembic 骨架与 pgserver 测试夹具

**Files:**
- Create: `makerhub/core/db.py`, `makerhub/alembic.ini`, `makerhub/alembic/env.py`, `makerhub/alembic/script.py.mako`, `makerhub/alembic/versions/.gitkeep`, `makerhub/tests/conftest.py`
- Test: `makerhub/tests/core/test_db.py`

**Interfaces:**
- Consumes: `get_settings()`, `override_settings()`, `ConfigError`（Task 1）
- Produces（总计划 A 之外的为 core 内部新增）:
  - `Base(DeclarativeBase)`，`metadata = MetaData(naming_convention={"ix": "ix_%(column_0_label)s", "uq": "uq_%(table_name)s_%(column_0_name)s", "ck": "ck_%(table_name)s_%(constraint_name)s", "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s", "pk": "pk_%(table_name)s"})`
  - `normalize_database_url(url: str) -> str`：`postgres://`、`postgresql://` → `postgresql+psycopg://`，已是 `postgresql+psycopg://` 原样返回，保留 query（pgserver 的 `?host=` socket 参数），其他 scheme 抛 `ConfigError(detail={"env": "MAKERHUB_DATABASE_URL"})`
  - `get_engine() -> Engine`：按规范化 URL 缓存（dict + `threading.Lock`），`pool_pre_ping=True`
  - `session_scope() -> ContextManager[Session]`：正常退出 commit，异常 rollback 后重抛，最后 close
  - `get_session() -> Iterator[Session]`：FastAPI 依赖；正常结束 commit，异常 rollback
  - `use_session_factory(factory: Callable[[], Session]) -> ContextManager[None]`：临时替换 `session_scope`/`get_session` 使用的工厂（测试用）
  - `utcnow() -> datetime`（tz-aware UTC）
  - `MODEL_MODULES: tuple[str, ...]`（本任务为空 `()`，后续任务/阶段追加自己的模块路径）与 `import_all_models() -> None`
  - `ensure_database(url: str) -> bool`：库不存在则在同实例 `postgres` 库上 `CREATE DATABASE`（AUTOCOMMIT，标识符加引号），返回是否新建
  - `run_migrations(url: str | None = None) -> None`：程序化 `alembic upgrade head`，`script_location` 指向 `makerhub/alembic`
  - `schema_is_current(engine: Engine | None = None) -> bool`：数据库当前 revision 集合 == 脚本 heads
- conftest 夹具（后续所有阶段复用）：`pg_url`（session）、`migrated_db`（session，返回 Engine）、`test_settings`（autouse）、`db_session`（function）

- [ ] **Step 1: 写 conftest（夹具逻辑不由签名决定，按此实现）**

```python
# makerhub/tests/conftest.py
import os
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from makerhub.core import db
from makerhub.core.config import override_settings

@pytest.fixture(scope="session")
def pg_url(tmp_path_factory):
    """MAKERHUB_TEST_DATABASE_URL 优先（该库会被清空 public schema）；否则启动嵌入式 Postgres。"""
    url = os.environ.get("MAKERHUB_TEST_DATABASE_URL")
    if url:
        yield url
        return
    import pgserver
    server = pgserver.get_server(tmp_path_factory.mktemp("pgdata"), cleanup_mode="stop")
    server.psql("CREATE DATABASE makerhub_test;")
    yield server.get_uri("makerhub_test")

@pytest.fixture(scope="session")
def migrated_db(pg_url):
    engine = create_engine(db.normalize_database_url(pg_url))
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    db.run_migrations(pg_url)
    yield engine
    engine.dispose()

@pytest.fixture(autouse=True)
def test_settings(pg_url, tmp_path):
    with override_settings(database_url=pg_url, library_dir=tmp_path / "library",
                           config_dir=tmp_path / "config", role="app") as settings:
        yield settings

@pytest.fixture
def db_session(migrated_db):
    """每测试一个外层事务；代码里的 session_scope()/get_session() 都走同一连接的 SAVEPOINT，测试结束整体回滚。"""
    conn = migrated_db.connect()
    trans = conn.begin()
    def factory():
        return Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
    with db.use_session_factory(factory):
        session = factory()
        yield session
        session.close()
    trans.rollback()
    conn.close()
```

- [ ] **Step 2: 写失败测试 `test_db.py`**

```python
import uuid
import pytest
from sqlalchemy import text, create_engine
from sqlalchemy.engine import make_url
from makerhub.core import db
from makerhub.core.errors import ConfigError

@pytest.mark.parametrize("raw,expected", [
    ("postgresql://u:p@h:5432/makerhub_v1", "postgresql+psycopg://u:p@h:5432/makerhub_v1"),
    ("postgres://u:p@h/x", "postgresql+psycopg://u:p@h/x"),
    ("postgresql+psycopg://u@h/x", "postgresql+psycopg://u@h/x"),
    ("postgresql://postgres:@/makerhub_test?host=/tmp/pg", "postgresql+psycopg://postgres:@/makerhub_test?host=/tmp/pg"),
])
def test_normalize_database_url(raw, expected):
    assert db.normalize_database_url(raw) == expected

def test_normalize_rejects_sqlite():
    with pytest.raises(ConfigError):
        db.normalize_database_url("sqlite:///x.db")

def test_session_scope_shares_test_connection(db_session):
    db_session.execute(text("CREATE TABLE iso_probe (v int)"))
    with db.session_scope() as s:
        s.execute(text("INSERT INTO iso_probe VALUES (1)"))
    assert db_session.execute(text("SELECT count(*) FROM iso_probe")).scalar() == 1

def test_session_scope_rolls_back_on_error(db_session):
    db_session.execute(text("CREATE TABLE iso_probe2 (v int)"))
    with pytest.raises(RuntimeError):
        with db.session_scope() as s:
            s.execute(text("INSERT INTO iso_probe2 VALUES (1)"))
            raise RuntimeError("boom")
    assert db_session.execute(text("SELECT count(*) FROM iso_probe2")).scalar() == 0

def test_previous_test_tables_rolled_back(db_session):
    assert db_session.execute(text("SELECT to_regclass('iso_probe')")).scalar() is None

def test_utcnow_is_aware():
    assert db.utcnow().tzinfo is not None and db.utcnow().utcoffset().total_seconds() == 0

def test_ensure_database_creates_missing_database(pg_url):
    name = f"mh_probe_{uuid.uuid4().hex[:8]}"
    url = make_url(db.normalize_database_url(pg_url)).set(database=name).render_as_string(hide_password=False)
    try:
        assert db.ensure_database(url) is True
        assert db.ensure_database(url) is False
    finally:
        admin = create_engine(make_url(url).set(database="postgres"), isolation_level="AUTOCOMMIT")
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
        admin.dispose()

def test_migrations_idempotent_and_current(pg_url, migrated_db):
    db.run_migrations(pg_url)
    assert db.schema_is_current(migrated_db) is True

def test_models_match_migrations(migrated_db):
    """全阶段守卫：ORM 定义与 Alembic 迁移不得漂移。"""
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext
    db.import_all_models()
    with migrated_db.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), db.Base.metadata)
    assert diff == []
```

- [ ] **Step 3: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/core/test_db.py -q`
Expected: FAIL（`ImportError: cannot import name 'db'`）。

- [ ] **Step 4: 实现 `db.py`、`alembic.ini`、`alembic/env.py`、`script.py.mako`**

`alembic.ini` 只含 `[alembic]` 段：`script_location = %(here)s/alembic`、`file_template = %%(rev)s_%%(slug)s`，加最小 logging 段。`env.py`：URL 取 `config.get_main_option("sqlalchemy.url")`，为空时用 `normalize_database_url(get_settings().database_url)`；`target_metadata = Base.metadata`，在此之前调用 `import_all_models()`；只实现 online 模式，`compare_type=True`。`run_migrations` 构造 `alembic.config.Config(<makerhub/alembic.ini 绝对路径>)` 并 `set_main_option("sqlalchemy.url", normalize_database_url(url or get_settings().database_url))` 后 `command.upgrade(cfg, "head")`。revision id 约定：显式 `--rev-id 000N_<module>_<topic>`，便于后续阶段按序号接续。

开发者生成迁移命令（写进 `db.py` 模块 docstring）：`.venv-v1/bin/alembic -c makerhub/alembic.ini revision --autogenerate --rev-id 0003_xxx -m "..."`（需要 `MAKERHUB_DATABASE_URL` 指向一个已迁移到 head 的库）。

- [ ] **Step 5: 运行看通过**

Run: `.venv-v1/bin/pytest makerhub/tests/core/test_db.py -q`
Expected: 全部 PASS（首次启动 pgserver 约数秒）。再跑 `MAKERHUB_TEST_DATABASE_URL=<任一可用测试库> .venv-v1/bin/pytest makerhub/tests/core/test_db.py -q` 可选验证覆盖路径。

- [ ] **Step 6: Commit**

```bash
git add makerhub/core/db.py makerhub/alembic.ini makerhub/alembic makerhub/tests/conftest.py makerhub/tests/core/test_db.py
git commit -m "feat: 添加 v1 数据库层、Alembic 骨架与嵌入式 Postgres 测试夹具"
```

---

### Task 3: 错误体系与脱敏 `redact()`

**Files:**
- Modify: `makerhub/core/errors.py`
- Create: `makerhub/core/redact.py`
- Test: `makerhub/tests/core/test_errors_redact.py`

**Interfaces:**
- Consumes: `MakerHubError`（Task 1）
- Produces:
  - `redact(value: Any) -> Any`（总计划 A）：递归处理 `dict`/`list`/`tuple`/`set`（后三者返回 `list`）/`str`/`Path`（转 `str` 后按字符串处理）；其他标量原样；不修改入参。
  - `SENSITIVE_KEY_PARTS: tuple[str, ...] = ("cookie", "token", "password", "passwd", "secret", "authorization", "bearer", "base_url", "public_url", "share_code", "access_code", "manifest_url", "share_url", "session")`：dict 键（小写、去 `_-.` 后）包含任一片段 → 值替换为 `"***"`（复制 v0 `business_logs._is_sensitive_key` 的比较方式）。
  - 字符串规则（按此顺序）：`Bearer <x>` → `Bearer ***`；`Cookie:`/`Set-Cookie:` 后到行尾 → `Cookie: ***`；URL 中 `scheme://user:pass@` → `scheme://***@`；`http(s)://…?<query>` 的 query（含 fragment）→ `?***`；`mht_[A-Za-z0-9_-]{16,}` → `mht_***`；`ipaddress.ip_address(x).is_global` 为真的 IPv4 → `[public-ip]`。
  - `MakerHubError.to_dict()` 改为 `{"code", "message", "detail": redact(detail)}`。
  - core 内部错误子类（`code` / `http_status` / 默认 `message`）：`AuthRequired("auth_required", 401, "请先登录。")`、`PermissionDenied("permission_denied", 403, "没有权限执行此操作。")`、`CsrfOriginMismatch("csrf_origin_mismatch", 403, "请求来源校验失败。")`、`InvalidCredentials("invalid_credentials", 401, "用户名或密码错误。")`、`LoginRateLimited("login_rate_limited", 429, "登录失败次数过多，请稍后再试。")`、`ValidationFailed("validation_failed", 422, "输入不合法。")`、`ResourceNotFound("resource_not_found", 404, "资源不存在。")`、`DatabaseUnavailable("database_unavailable", 503, "数据库不可用。")`。

- [ ] **Step 1: 写失败测试**

```python
from pathlib import Path
from makerhub.core.redact import redact
from makerhub.core.errors import MakerHubError, LoginRateLimited, ResourceNotFound

def test_redacts_sensitive_keys_recursively():
    src = {"cookie": "a=b", "nested": {"apiToken": "x", "Share-Code": "y", "ok": 1},
           "items": [{"password": "p"}], "session_id": "s", "count": 3}
    out = redact(src)
    assert out == {"cookie": "***", "nested": {"apiToken": "***", "Share-Code": "***", "ok": 1},
                   "items": [{"password": "***"}], "session_id": "***", "count": 3}
    assert src["cookie"] == "a=b"  # 不修改入参

def test_redacts_strings():
    assert redact("Authorization: Bearer abc.def") == "Authorization: Bearer ***"
    assert redact("Cookie: token=1; uid=2") == "Cookie: ***"
    assert redact("proxy http://bob:pw@10.0.0.2:7890 down") == "proxy http://***@10.0.0.2:7890 down"
    assert redact("GET https://cdn.example.com/a.3mf?Signature=x&Expires=1#f done") == \
        "GET https://cdn.example.com/a.3mf?*** done"
    assert redact("token mht_abcdefghijklmnopqrstuvwx used") == "token mht_*** used"
    assert redact("from 8.8.8.8 and 192.168.1.5") == "from [public-ip] and 192.168.1.5"

def test_redact_types():
    assert redact(("a", Path("/x?y"))) == ["a", "/x?y"]
    assert redact(None) is None and redact(5) == 5 and redact(True) is True

def test_error_to_dict_redacts_detail():
    err = MakerHubError("失败", detail={"url": "https://a.com/f?sig=1", "cookie": "c"}, code="x_fail")
    assert err.to_dict() == {"code": "x_fail", "message": "失败",
                             "detail": {"url": "https://a.com/f?***", "cookie": "***"}}
    assert err.http_status == 400

def test_subclass_defaults():
    e = LoginRateLimited(detail={"retry_after_s": 30})
    assert (e.code, e.http_status, e.message) == ("login_rate_limited", 429, "登录失败次数过多，请稍后再试。")
    assert ResourceNotFound().http_status == 404
    assert str(ResourceNotFound("模型不存在")) == "模型不存在"
```

- [ ] **Step 2: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/core/test_errors_redact.py -q`
Expected: FAIL（`ModuleNotFoundError: makerhub.core.redact`）。

- [ ] **Step 3: 实现 `redact.py` 与 `errors.py` 子类**

正则预编译为模块常量；IPv4 用 `\b(?:\d{1,3}\.){3}\d{1,3}\b` 找候选，再用 `ipaddress` 判断（非法地址如 `999.1.1.1` 保持原样）。`MakerHubError.__init__` 未传参时用类属性，`str(err) == err.message`。

- [ ] **Step 4: 运行看通过**

Run: `.venv-v1/bin/pytest makerhub/tests/core/test_errors_redact.py -q`
Expected: PASS。

- [ ] **Step 5: Commit**

```bash
git add makerhub/core/errors.py makerhub/core/redact.py makerhub/tests/core/test_errors_redact.py
git commit -m "feat: 添加类型化错误基类与统一脱敏"
```

---

### Task 4: `settings` 表与业务日志 `logs` 表

**Files:**
- Create: `makerhub/core/settings_store.py`, `makerhub/core/logs.py`, `makerhub/alembic/versions/0001_core_settings_logs.py`
- Modify: `makerhub/core/db.py`（`MODEL_MODULES` 追加 `"makerhub.core.settings_store"`, `"makerhub.core.logs"`）
- Test: `makerhub/tests/core/test_settings_store.py`, `makerhub/tests/core/test_logs.py`

**Interfaces:**
- Consumes: `Base`, `session_scope()`, `utcnow()`（Task 2）；`redact()`（Task 3）
- Produces:
  - 表 `settings(key text pk, value jsonb not null, updated_at timestamptz not null default now())`，ORM 类 `SettingRow`
  - `get_setting(session, key: str, default: Any = None) -> Any`、`set_setting(session, key: str, value: Any) -> None`（总计划 A）。`set_setting` 用 `INSERT … ON CONFLICT (key) DO UPDATE`；key 必须匹配 `^[a-z0-9_]+(\.[a-z0-9_-]+)*$` 且 ≤128 字符，否则 `ValidationFailed(detail={"field": "key"})`；value 不可 JSON 序列化抛 `TypeError`。
  - 表 `logs(id bigserial pk, ts timestamptz not null default now(), level text not null, scope text not null, message text not null, fields jsonb not null default '{}')`，索引 `ix_logs_ts`（ts）、`ix_logs_scope_ts`（scope, ts）；ORM 类 `LogRow`
  - `log_event(scope: str, level: Literal["debug","info","warning","error"], message: str, **fields) -> None`（总计划 A）：用**独立** `session_scope()` 写入（调用方事务回滚不影响日志）；写前 `message = redact(message)[:2000]`、`fields = redact(fields)`，字段中超过 2000 字符的字符串截断为 `前2000字符 + "...<truncated>"`；同时转发到标准库 `logging.getLogger(f"makerhub.{scope}")`；非法 level 抛 `ValueError`；数据库写入失败时只打标准库 `logging` 错误、**不抛出**。
  - `LEVEL_ORDER = {"debug": 10, "info": 20, "warning": 30, "error": 40}`
  - `@dataclass LogEntry: id: int; ts: datetime; level: str; scope: str; message: str; fields: dict`
  - `@dataclass LogPage: items: list[LogEntry]; next_before_id: int | None`
  - `query_logs(session, *, min_level: str | None = None, scope: str | None = None, q: str | None = None, since: datetime | None = None, before_id: int | None = None, limit: int = 100) -> LogPage`：按 `id desc`；`q` 对 message 做 `ILIKE`（转义 `%`、`_`、`\`）；`limit` 夹在 1..500；多取一条判断 `next_before_id`（= 本页最后一条 id，无更多则 `None`）
  - `list_scopes(session) -> list[str]`（去重升序）
  - `prune_logs(session, *, older_than: timedelta = timedelta(days=30)) -> int`（返回删除条数）

- [ ] **Step 1: 写失败测试 `test_settings_store.py`**

```python
import pytest
from makerhub.core.settings_store import get_setting, set_setting
from makerhub.core.errors import ValidationFailed

def test_get_default_when_missing(db_session):
    assert get_setting(db_session, "ui.theme", "auto") == "auto"

def test_set_then_get_roundtrip_and_overwrite(db_session):
    set_setting(db_session, "proxy.cn", "http://10.0.0.2:7890")
    set_setting(db_session, "proxy.cn", "")
    set_setting(db_session, "ui.prefs", {"dense": True, "cols": [1, 2]})
    assert get_setting(db_session, "proxy.cn") == ""
    assert get_setting(db_session, "ui.prefs") == {"dense": True, "cols": [1, 2]}

@pytest.mark.parametrize("key", ["", "UI.Theme", "a..b", "x" * 129, "a b"])
def test_invalid_keys(db_session, key):
    with pytest.raises(ValidationFailed):
        set_setting(db_session, key, 1)

def test_non_json_value(db_session):
    with pytest.raises(TypeError):
        set_setting(db_session, "ui.bad", object())
```

- [ ] **Step 2: 写失败测试 `test_logs.py`**

```python
from datetime import timedelta
import pytest
from sqlalchemy import select, update
from makerhub.core import logs
from makerhub.core.db import session_scope, utcnow

def _rows(s):
    return s.execute(select(logs.LogRow).order_by(logs.LogRow.id)).scalars().all()

def test_log_event_redacts_before_insert(db_session):
    logs.log_event("auth", "warning", "login from 8.8.8.8",
                   cookie="sid=1", url="https://x.com/a?sig=2", long="z" * 3000)
    row = _rows(db_session)[-1]
    assert (row.scope, row.level, row.message) == ("auth", "warning", "login from [public-ip]")
    assert row.fields["cookie"] == "***"
    assert row.fields["url"] == "https://x.com/a?***"
    assert row.fields["long"].endswith("...<truncated>") and len(row.fields["long"]) == 2000 + len("...<truncated>")

def test_log_event_survives_caller_rollback(db_session):
    with pytest.raises(RuntimeError):
        with session_scope():
            logs.log_event("x", "info", "kept")
            raise RuntimeError
    assert any(r.message == "kept" for r in _rows(db_session))

def test_log_event_invalid_level():
    with pytest.raises(ValueError):
        logs.log_event("x", "fatal", "m")

def test_log_event_never_raises_when_db_down(monkeypatch, caplog):
    def broken():
        raise RuntimeError("db down")
    monkeypatch.setattr(logs, "session_scope", broken)
    logs.log_event("x", "info", "m")  # 不抛
    assert "db down" in caplog.text

def test_query_filters_and_pagination(db_session):
    for i in range(5):
        logs.log_event("jobs", "info", f"job {i}")
    logs.log_event("auth", "error", "100% failed_x")
    page = logs.query_logs(db_session, scope="jobs", limit=2)
    assert [e.message for e in page.items] == ["job 4", "job 3"]
    page2 = logs.query_logs(db_session, scope="jobs", limit=2, before_id=page.next_before_id)
    assert [e.message for e in page2.items] == ["job 2", "job 1"]
    assert logs.query_logs(db_session, min_level="warning").items[0].message == "100% failed_x"
    assert [e.message for e in logs.query_logs(db_session, q="100%").items] == ["100% failed_x"]
    assert logs.query_logs(db_session, q="0%_").items == []
    assert logs.list_scopes(db_session) == ["auth", "jobs"]
    assert logs.query_logs(db_session, scope="jobs", limit=10).next_before_id is None

def test_prune_logs(db_session):
    logs.log_event("x", "info", "old")
    logs.log_event("x", "info", "new")
    db_session.execute(update(logs.LogRow).where(logs.LogRow.message == "old")
                       .values(ts=utcnow() - timedelta(days=31)))
    assert logs.prune_logs(db_session) == 1
    assert [r.message for r in _rows(db_session)] == ["new"]
```

- [ ] **Step 3: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/core/test_settings_store.py makerhub/tests/core/test_logs.py -q`
Expected: FAIL（模块不存在）。

- [ ] **Step 4: 实现两张表的 ORM、服务函数，并写迁移 `0001_core_settings_logs`**

先写 ORM，再用 autogenerate 生成迁移并人工检查（`--rev-id 0001_core_settings_logs`，`down_revision=None`）。`jsonb` 用 `sqlalchemy.dialects.postgresql.JSONB`，时间列 `DateTime(timezone=True)`。`log_event` 中引用模块级名字 `session_scope`（便于上面的 monkeypatch 测试）。

- [ ] **Step 5: 运行看通过（含漂移守卫）**

Run: `.venv-v1/bin/pytest makerhub/tests/core -q`
Expected: 全部 PASS，包括 `test_models_match_migrations`。

- [ ] **Step 6: Commit**

```bash
git add makerhub/core/settings_store.py makerhub/core/logs.py makerhub/core/db.py makerhub/alembic/versions/0001_core_settings_logs.py makerhub/tests/core/test_settings_store.py makerhub/tests/core/test_logs.py
git commit -m "feat: 添加 settings 表与脱敏业务日志"
```

---

### Task 5: 用户、密码、管理员引导、会话与登录限流（`users.py`）

**Files:**
- Create: `makerhub/core/users.py`, `makerhub/alembic/versions/0002_core_auth.py`（本任务建 `users` / `user_sessions` / `login_failures`；Task 6 用独立迁移 `0003_core_api_tokens`）
- Modify: `makerhub/core/db.py`（`MODEL_MODULES` 追加 `"makerhub.core.users"`）, `makerhub/tests/conftest.py`（autouse 夹具 `fast_password_hashing`：`monkeypatch.setattr(users, "PBKDF2_ITERATIONS", 1000)`）
- Test: `makerhub/tests/core/test_users.py`

**Interfaces:**
- Consumes: `Base`, `utcnow()`（Task 2）；`InvalidCredentials`, `ValidationFailed`（Task 3）
- Produces（core 内部；跨模块只通过 `auth.py` 的依赖使用）:
  - 表 `users(id serial pk, username text unique not null, display_name text not null default '', password_hash text not null, password_changed_at timestamptz null, created_at timestamptz not null default now())`，ORM `User`
  - 表 `user_sessions(id_hash text pk, user_id int fk users.id on delete cascade, created_at, last_seen_at, expires_at timestamptz not null)`，ORM `UserSession`；只存 `sha256(raw)`，原文只在 Cookie 中
  - 表 `login_failures(key text pk, failures int not null, window_started_at timestamptz not null, locked_until timestamptz null)`
  - 常量：`PBKDF2_ITERATIONS = 390000`、`MIN_PASSWORD_LENGTH = 12`、`SESSION_TTL = timedelta(days=14)`、`SESSION_TOUCH_INTERVAL = timedelta(seconds=60)`、`LOGIN_FAILURE_LIMIT = 5`、`LOGIN_FAILURE_WINDOW = timedelta(minutes=15)`、`LOGIN_LOCK = timedelta(minutes=5)`、`BOOTSTRAP_FILENAME = "admin-bootstrap-password"`
  - `hash_password(password: str, salt: str | None = None) -> str`、`verify_password(password: str, stored_hash: str) -> bool`：从 v0 `app/core/security.py` 复制 `hash_password` / `verify_password` 并清理（格式不变）
  - `@dataclass(frozen=True) BootstrapResult: created: bool; rotated: bool; source: Literal["existing","environment","generated"]; bootstrap_path: Path`
  - `ensure_admin(session, *, config_dir: Path, env_password: str | None) -> BootstrapResult`：无用户 → 建 `username="admin"`；已有用户但密码仍是 `"admin"` → 轮换。新密码优先 `env_password`（长度 ≥12），否则 `secrets.token_urlsafe(24)` 写入 `config_dir/admin-bootstrap-password`（0600，原子写，从 v0 `app/services/auth.py::_write_bootstrap_password` 复制清理；文件已存在则复用其中内容）。来源为 environment 时删除旧 bootstrap 文件。轮换时清空该用户全部会话。
  - `authenticate(session, username: str, password: str) -> User | None`（用户名大小写不敏感）
  - `create_session(session, user: User) -> str`（返回原文，`secrets.token_urlsafe(32)`）
  - `resolve_session(session, raw: str) -> User | None`：不存在/过期 → `None`（过期行删除）；距 `last_seen_at` 超过 60s 才写回 `last_seen_at` 并把 `expires_at` 顺延到 `now + 14d`
  - `delete_session(session, raw: str) -> None`
  - `change_password(session, user: User, current: str, new: str, *, config_dir: Path) -> None`：当前密码错 → `InvalidCredentials`；新密码 <12 → `ValidationFailed(detail={"field": "new_password", "reason": "too_short", "min_length": 12})`；成功后删除该用户全部会话并删除 bootstrap 文件
  - `login_retry_after(session, key: str, *, now: datetime | None = None) -> int`（0 表示允许，否则剩余锁定秒数，向上取整）
  - `record_login_failure(session, key: str, *, now: datetime | None = None) -> None`：窗口外重置计数；达到第 5 次时设置 `locked_until = now + 5min`；用 `INSERT … ON CONFLICT` 保证并发安全
  - `clear_login_failures(session, key: str) -> None`

- [ ] **Step 1: 写失败测试**

```python
import os, stat
from datetime import timedelta
import pytest
from makerhub.core import users
from makerhub.core.db import utcnow
from makerhub.core.errors import InvalidCredentials, ValidationFailed

def test_hash_format_and_verify():
    h = users.hash_password("correct horse battery", salt="abc")
    assert h.startswith("pbkdf2_sha256$1000$abc$")
    assert users.verify_password("correct horse battery", h)
    assert not users.verify_password("wrong", h)
    assert not users.verify_password("x", "md5$1$a$b")

def test_ensure_admin_generated_writes_0600_file(db_session, tmp_path):
    r = users.ensure_admin(db_session, config_dir=tmp_path, env_password=None)
    assert (r.created, r.source) == (True, "generated")
    pw = r.bootstrap_path.read_text().strip()
    assert len(pw) >= 12 and stat.S_IMODE(os.stat(r.bootstrap_path).st_mode) == 0o600
    assert users.authenticate(db_session, "ADMIN", pw) is not None
    again = users.ensure_admin(db_session, config_dir=tmp_path, env_password=None)
    assert (again.created, again.rotated, again.source) == (False, False, "existing")

def test_ensure_admin_env_password_and_short_env_ignored(db_session, tmp_path):
    r = users.ensure_admin(db_session, config_dir=tmp_path, env_password="short")
    assert r.source == "generated"
    db_session.query(users.User).delete()
    r2 = users.ensure_admin(db_session, config_dir=tmp_path, env_password="env-password-123")
    assert r2.source == "environment" and not r2.bootstrap_path.exists()
    assert users.authenticate(db_session, "admin", "env-password-123")

def test_ensure_admin_rotates_default_admin_password(db_session, tmp_path):
    db_session.add(users.User(username="admin", password_hash=users.hash_password("admin")))
    db_session.flush()
    r = users.ensure_admin(db_session, config_dir=tmp_path, env_password="env-password-123")
    assert r.rotated is True
    assert users.authenticate(db_session, "admin", "admin") is None

def test_session_lifecycle_and_expiry(db_session, tmp_path):
    users.ensure_admin(db_session, config_dir=tmp_path, env_password="env-password-123")
    user = users.authenticate(db_session, "admin", "env-password-123")
    raw = users.create_session(db_session, user)
    assert users.resolve_session(db_session, raw).id == user.id
    assert db_session.get(users.UserSession, raw) is None  # 只存哈希
    row = db_session.query(users.UserSession).one()
    row.expires_at = utcnow() - timedelta(seconds=1)
    db_session.flush()
    assert users.resolve_session(db_session, raw) is None
    assert db_session.query(users.UserSession).count() == 0

def test_change_password_rules(db_session, tmp_path):
    r = users.ensure_admin(db_session, config_dir=tmp_path, env_password=None)
    pw = r.bootstrap_path.read_text().strip()
    user = users.authenticate(db_session, "admin", pw)
    users.create_session(db_session, user)
    with pytest.raises(InvalidCredentials):
        users.change_password(db_session, user, "nope", "new-password-123", config_dir=tmp_path)
    with pytest.raises(ValidationFailed) as exc:
        users.change_password(db_session, user, pw, "short", config_dir=tmp_path)
    assert exc.value.detail["min_length"] == 12
    users.change_password(db_session, user, pw, "new-password-123", config_dir=tmp_path)
    assert db_session.query(users.UserSession).count() == 0
    assert not r.bootstrap_path.exists()

def test_login_throttle_locks_after_five_failures(db_session):
    t0 = utcnow()
    for i in range(4):
        users.record_login_failure(db_session, "1.2.3.4|admin", now=t0 + timedelta(seconds=i))
    assert users.login_retry_after(db_session, "1.2.3.4|admin", now=t0 + timedelta(seconds=5)) == 0
    users.record_login_failure(db_session, "1.2.3.4|admin", now=t0 + timedelta(seconds=5))
    assert users.login_retry_after(db_session, "1.2.3.4|admin", now=t0 + timedelta(seconds=5)) == 300
    assert users.login_retry_after(db_session, "1.2.3.4|admin", now=t0 + timedelta(seconds=306)) == 0
    users.clear_login_failures(db_session, "1.2.3.4|admin")
    assert users.login_retry_after(db_session, "1.2.3.4|admin", now=t0) == 0

def test_login_failure_window_resets(db_session):
    t0 = utcnow()
    for i in range(4):
        users.record_login_failure(db_session, "k", now=t0)
    users.record_login_failure(db_session, "k", now=t0 + timedelta(minutes=16))
    assert users.login_retry_after(db_session, "k", now=t0 + timedelta(minutes=16)) == 0
```

- [ ] **Step 2: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/core/test_users.py -q`
Expected: FAIL（`ModuleNotFoundError: makerhub.core.users`）。

- [ ] **Step 3: 实现 `users.py`，autogenerate 迁移 `--rev-id 0002_core_auth`（`down_revision="0001_core_settings_logs"`），在 conftest 加 `fast_password_hashing`**

`hash_password` 必须在调用时读取模块属性 `PBKDF2_ITERATIONS`（不要在函数默认参数里绑定），否则 monkeypatch 不生效。

- [ ] **Step 4: 运行看通过**

Run: `.venv-v1/bin/pytest makerhub/tests/core -q`
Expected: 全部 PASS（含漂移守卫）。

- [ ] **Step 5: Commit**

```bash
git add makerhub/core/users.py makerhub/core/db.py makerhub/alembic/versions/0002_core_auth.py makerhub/tests/conftest.py makerhub/tests/core/test_users.py
git commit -m "feat: 添加用户、会话、管理员引导与登录限流"
```

---

### Task 6: API Token 与鉴权依赖（`auth.py`）

**Files:**
- Create: `makerhub/core/auth.py`, `makerhub/alembic/versions/0003_core_api_tokens.py`
- Modify: `makerhub/core/db.py`（`MODEL_MODULES` 追加 `"makerhub.core.auth"`）
- Test: `makerhub/tests/core/test_auth_tokens.py`

**Interfaces:**
- Consumes: `users.resolve_session`, `users.User`（Task 5）；`get_session()`, `utcnow()`（Task 2）；`AuthRequired`, `PermissionDenied`, `ResourceNotFound`（Task 3）
- Produces:
  - `Permission = Literal["mobile_import", "archive_write", "models_read"]`（总计划 A）；`PERMISSION_LABELS: dict[str, str] = {"archive_write": "提交归档任务", "mobile_import": "移动端/本地导入", "models_read": "查看模型库"}`
  - 表 `api_tokens(id serial pk, name text not null, token_prefix text not null, token_hash text unique not null, permissions text[] not null, created_at, expires_at null, last_used_at null, revoked_at null)`，ORM `ApiToken`
  - `SESSION_COOKIE_NAME = "makerhub_session"`
  - `hash_api_token(raw: str) -> str`（与 v0 相同：sha256 hex）
  - `normalize_permissions(values: Iterable[str] | None) -> list[Permission]`：去重保序、小写、`"api"`/`"all"`/`"*"` → `"archive_write"`、未知值丢弃、结果为空时 `["archive_write"]`（与 v0 `normalize_token_permissions` 同语义，供阶段 9 迁移复用）
  - `token_status(token: ApiToken, now: datetime | None = None) -> Literal["active", "revoked", "expired"]`
  - `create_api_token(session, *, name: str, permissions: Sequence[Permission], expires_days: int | None) -> tuple[str, ApiToken]`：原文 `"mht_" + secrets.token_urlsafe(24)`；`token_prefix` = 原文前 8 字符；`expires_days` 为 `None` 或 `0` 表示永久
  - `list_api_tokens(session) -> list[ApiToken]`（`created_at desc`）
  - `revoke_api_token(session, token_id: int) -> None`（不存在 → `ResourceNotFound`）
  - `validate_api_token(session, raw: str, permission: Permission) -> ApiToken | None`：按哈希查找；非 active 或缺权限 → `None`；`last_used_at` 距今 >60s 才更新
  - `extract_api_token(request: Request) -> str`：依次 `Authorization: Bearer`、`X-API-Token`、`X-Mobile-Import-Token`、`X-Token`
  - `@dataclass(frozen=True) Identity: kind: Literal["session", "token"]; username: str; user_id: int | None; token_id: int | None; permissions: frozenset[str]`（session 身份的 `permissions` 为全部三项）
  - `require_user() -> Depends`（总计划 A）：只认会话 Cookie；返回 `Identity`；失败抛 `AuthRequired`
  - `require_permission(p: Permission) -> Depends`（总计划 A）：会话或带 `p` 的 Token；无任何凭证 → `AuthRequired`；有 Token 但无效/缺权限 → `PermissionDenied`
  - `optional_identity() -> Depends`：返回 `Identity | None`，供 `/api/auth/me` 等公开接口使用
  - `csrf_origin_ok(request: Request) -> bool`：从 v0 `app/main.py::_request_origin/_origin_from_header/_csrf_origin_is_valid` 复制清理（Origin 优先，退回 Referer，均缺失则 False）
  - `AUTH_DEPENDENCY_MARKERS: frozenset[Callable]`：`require_user`/`require_permission` 内部实际放进 `Depends()` 的可调用对象集合（Task 8 路由审计用）

- [ ] **Step 1: 写失败测试**

```python
import hashlib
from datetime import timedelta
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request
from makerhub.core import auth, users
from makerhub.core.db import get_session, utcnow
from makerhub.core.errors import MakerHubError

def test_hash_matches_v0_format():
    assert auth.hash_api_token("mht_abc") == hashlib.sha256(b"mht_abc").hexdigest()

def test_normalize_permissions():
    assert auth.normalize_permissions(["Models_Read", "all", "share_manage", "models_read"]) == ["models_read", "archive_write"]
    assert auth.normalize_permissions([]) == ["archive_write"]

def test_create_validate_revoke(db_session):
    raw, tok = auth.create_api_token(db_session, name="ios", permissions=["mobile_import"], expires_days=None)
    assert raw.startswith("mht_") and tok.token_prefix == raw[:8] and tok.token_hash != raw
    assert auth.validate_api_token(db_session, raw, "mobile_import").id == tok.id
    assert auth.validate_api_token(db_session, raw, "archive_write") is None
    auth.revoke_api_token(db_session, tok.id)
    assert auth.token_status(tok) == "revoked"
    assert auth.validate_api_token(db_session, raw, "mobile_import") is None
    with pytest.raises(MakerHubError) as exc:
        auth.revoke_api_token(db_session, 999999)
    assert exc.value.code == "resource_not_found"

def test_expired_token(db_session):
    raw, tok = auth.create_api_token(db_session, name="t", permissions=["models_read"], expires_days=1)
    tok.expires_at = utcnow() - timedelta(seconds=1)
    db_session.flush()
    assert auth.token_status(tok) == "expired"
    assert auth.validate_api_token(db_session, raw, "models_read") is None

@pytest.mark.parametrize("headers", [
    {"Authorization": "Bearer mht_x"}, {"X-API-Token": "mht_x"},
    {"X-Mobile-Import-Token": "mht_x"}, {"X-Token": "mht_x"}])
def test_extract_token_header_variants(headers):
    scope = {"type": "http", "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]}
    assert auth.extract_api_token(Request(scope)) == "mht_x"

def _app():
    app = FastAPI()
    @app.exception_handler(MakerHubError)
    async def h(request, exc):
        from fastapi.responses import JSONResponse
        return JSONResponse({"error": exc.to_dict()}, status_code=exc.http_status)
    @app.get("/u")
    def u(identity: auth.Identity = auth.require_user()):
        return {"kind": identity.kind}
    @app.get("/p")
    def p(identity: auth.Identity = auth.require_permission("archive_write")):
        return {"kind": identity.kind}
    return app

def test_dependencies(db_session, tmp_path):
    users.ensure_admin(db_session, config_dir=tmp_path, env_password="env-password-123")
    sid = users.create_session(db_session, users.authenticate(db_session, "admin", "env-password-123"))
    raw, _ = auth.create_api_token(db_session, name="t", permissions=["archive_write"], expires_days=None)
    weak, _ = auth.create_api_token(db_session, name="w", permissions=["models_read"], expires_days=None)
    c = TestClient(_app())
    assert c.get("/u").json()["error"]["code"] == "auth_required"
    assert c.get("/u", headers={"X-Token": raw}).status_code == 401  # Token 不能当会话用
    assert c.get("/u", cookies={auth.SESSION_COOKIE_NAME: sid}).json() == {"kind": "session"}
    assert c.get("/p", headers={"X-Token": raw}).json() == {"kind": "token"}
    assert c.get("/p", headers={"X-Token": weak}).json()["error"]["code"] == "permission_denied"
    assert c.get("/p").status_code == 401

def test_csrf_origin_ok():
    def req(headers):
        return Request({"type": "http", "scheme": "https", "server": ("nas", 443), "path": "/",
                        "headers": [(k.encode(), v.encode()) for k, v in headers.items()]})
    assert auth.csrf_origin_ok(req({"host": "nas.local", "origin": "https://nas.local"}))
    assert not auth.csrf_origin_ok(req({"host": "nas.local", "origin": "https://evil.com"}))
    assert auth.csrf_origin_ok(req({"host": "nas.local", "referer": "https://nas.local/settings"}))
    assert not auth.csrf_origin_ok(req({"host": "nas.local"}))
```

- [ ] **Step 2: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/core/test_auth_tokens.py -q`
Expected: FAIL（`ModuleNotFoundError: makerhub.core.auth`）。

- [ ] **Step 3: 实现 `auth.py`，autogenerate 迁移 `--rev-id 0003_core_api_tokens`（`down_revision="0002_core_auth"`）**

依赖内部函数签名用 `request: Request, session: Session = Depends(get_session)`，这样测试里的 `use_session_factory` 自动生效。`permissions` 列用 `ARRAY(Text)`。

- [ ] **Step 4: 运行看通过**

Run: `.venv-v1/bin/pytest makerhub/tests/core -q`
Expected: 全部 PASS。

- [ ] **Step 5: Commit**

```bash
git add makerhub/core/auth.py makerhub/core/db.py makerhub/alembic/versions/0003_core_api_tokens.py makerhub/tests/core/test_auth_tokens.py
git commit -m "feat: 添加 API Token 与会话/权限鉴权依赖"
```

---

### Task 7: 应用工厂 `create_app()`、错误响应、CSRF、健康接口与 SPA 托管

**Files:**
- Create: `makerhub/core/app.py`
- Modify: `makerhub/tests/conftest.py`（新增 `admin_password`、`client`、`auth_client` 夹具，见 Step 1）
- Test: `makerhub/tests/core/test_app.py`

**Interfaces:**
- Consumes: `get_settings()`, `app_version()`（Task 1）；`session_scope()`, `get_engine()`, `schema_is_current()`（Task 2）；`MakerHubError`, `CsrfOriginMismatch`, `DatabaseUnavailable`（Task 3）；`log_event`, `prune_logs`（Task 4）；`users.ensure_admin`（Task 5）；`auth.csrf_origin_ok`, `auth.extract_api_token`, `auth.SESSION_COOKIE_NAME`（Task 6）
- Produces:
  - `create_app() -> FastAPI`（总计划 A）：`title="MakerHub"`、`version=app_version()`；按 `ROUTER_MODULES` 顺序 `importlib.import_module(m).router` 并 `include_router`
  - `ROUTER_MODULES: tuple[str, ...] = ("makerhub.core.api",)`（后续阶段追加 `"makerhub.<module>.api"`）；本任务先建一个只含健康接口的内部 router，Task 8 再加入 `makerhub.core.api`
  - 错误响应统一形状：`{"error": {"code", "message", "detail"}}`。处理器：`MakerHubError` → `exc.http_status`；`RequestValidationError` → 422 `validation_error`（detail 为 `{"errors": [...]}` 且经 `redact`）；`StarletteHTTPException` → 原状态码，code `f"http_{status}"`；其他异常 → 500 `internal_error`，并 `log_event("app", "error", "未处理异常", exc_type=类型名, path=路径)`
  - 中间件：对 `POST/PUT/PATCH/DELETE` 的 `/api/` 请求，若带会话 Cookie 且 `extract_api_token()` 为空且 `csrf_origin_ok()` 为假 → 403 `csrf_origin_mismatch`（`/api/public/` 除外）；缓存头（从 v0 `app/main.py::_apply_cache_headers` 精简）：`/assets/` → `public, max-age=31536000, immutable`，`/api/` 与 SPA HTML → `no-store`
  - lifespan：`role == "app"` 时 `session_scope()` 内调用 `ensure_admin(config_dir=settings.config_dir, env_password=os.environ.get("MAKERHUB_ADMIN_PASSWORD"))`（`generated` 时 `log_event("auth","warning","已生成管理员初始密码", path=<文件路径>)`）和 `prune_logs`
  - 健康接口（公开）：`GET /api/health/live` → `{"status": "ok"}`；`GET /api/public/health/ready` → 200 `{"ready": true, "role", "version", "database": {"ready": true, "schema_current": true}}`，数据库不可达或 schema 非 head → 503 同形状 `ready: false`（保持 v0 compose 健康检查路径）；`GET /api/public/makerhub/ping` → `{"makerhub": true, "app_version"}`（v0 分享协议探测）
  - SPA：`webui_dist_dir() -> Path`（env `MAKERHUB_WEBUI_DIST`，默认仓库根 `webui/dist`）；目录存在时挂载 `/assets` 静态文件，其余非 `/api` GET 返回 `index.html`；`/api/*` 未知路径必须返回 JSON 404，绝不返回 HTML
  - `uvicorn_options(settings: Settings) -> dict`（Task 9 使用，本任务一并实现）：`trusted_proxies` 非空且无一项含 `*`、无 `/0` 前缀 → `{"proxy_headers": True, "forwarded_allow_ips": ",".join(...)}`，否则 `{"proxy_headers": False, "forwarded_allow_ips": None}`（等价于 v0 `docker/entrypoint.sh` 的校验）

- [ ] **Step 1: 在 conftest 增加 API 夹具（后续阶段复用）**

```python
ADMIN_PASSWORD = "correct-horse-battery"

@pytest.fixture
def admin_password(db_session, test_settings):
    from makerhub.core import users
    users.ensure_admin(db_session, config_dir=test_settings.config_dir, env_password=ADMIN_PASSWORD)
    return ADMIN_PASSWORD

@pytest.fixture
def client(db_session, test_settings, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from makerhub.core.app import create_app
    monkeypatch.setenv("MAKERHUB_WEBUI_DIST", str(tmp_path / "no-dist"))
    with TestClient(create_app(), base_url="http://testserver", headers={"Origin": "http://testserver"}) as c:
        yield c

@pytest.fixture
def auth_client(client, admin_password):
    r = client.post("/api/auth/login", json={"username": "admin", "password": admin_password})
    assert r.status_code == 200
    return client
```

（`auth_client` 依赖 Task 8 的登录接口，本任务不使用。）

- [ ] **Step 2: 写失败测试 `test_app.py`**

```python
from fastapi import APIRouter
from makerhub.core import app as app_module
from makerhub.core.config import override_settings
from makerhub.core.errors import MakerHubError

def test_health_endpoints(client):
    assert client.get("/api/health/live").json() == {"status": "ok"}
    r = client.get("/api/public/health/ready")
    assert r.status_code == 200
    body = r.json()
    assert body["ready"] is True and body["database"] == {"ready": True, "schema_current": True}
    assert body["role"] == "app" and body["version"]
    assert client.get("/api/public/makerhub/ping").json()["makerhub"] is True

def test_ready_returns_503_when_schema_stale(client, monkeypatch):
    monkeypatch.setattr(app_module, "schema_is_current", lambda engine=None: False)
    r = client.get("/api/public/health/ready")
    assert r.status_code == 503 and r.json()["ready"] is False

def test_unknown_api_path_is_json_404(client):
    r = client.get("/api/nope")
    assert r.status_code == 404 and r.json()["error"]["code"] == "http_404"
    assert r.headers["cache-control"].startswith("no-store")

def test_error_handler_redacts_detail(client):
    router = APIRouter()
    @router.get("/api/_boom")
    def boom():
        raise MakerHubError("坏了", code="x_bad", detail={"cookie": "c", "u": "https://a.com/x?sig=1"})
    client.app.include_router(router)
    r = client.get("/api/_boom")
    assert r.status_code == 400
    assert r.json() == {"error": {"code": "x_bad", "message": "坏了",
                                  "detail": {"cookie": "***", "u": "https://a.com/x?***"}}}

def test_unhandled_exception_is_internal_error(client):
    router = APIRouter()
    @router.get("/api/_crash")
    def crash():
        raise KeyError("secret")
    client.app.include_router(router)
    from fastapi.testclient import TestClient
    r = TestClient(client.app, raise_server_exceptions=False).get("/api/_crash")
    assert r.status_code == 500 and r.json()["error"]["code"] == "internal_error"

def test_csrf_rejects_cross_origin_session_write(client):
    client.cookies.set("makerhub_session", "anything")
    r = client.post("/api/health/live", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_origin_mismatch"
    r2 = client.post("/api/health/live", headers={"Origin": "https://evil.example", "X-Token": "mht_x"})
    assert r2.status_code != 403

def test_lifespan_bootstraps_admin(client, test_settings):
    assert (test_settings.config_dir / "admin-bootstrap-password").exists()

def test_spa_fallback(db_session, tmp_path, monkeypatch):
    dist = tmp_path / "dist"; (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>spa</html>"); (dist / "assets" / "a.js").write_text("x")
    monkeypatch.setenv("MAKERHUB_WEBUI_DIST", str(dist))
    from fastapi.testclient import TestClient
    with TestClient(app_module.create_app()) as c:
        assert "spa" in c.get("/settings").text
        assert c.get("/assets/a.js").headers["cache-control"].endswith("immutable")
        assert c.get("/api/nope").headers["content-type"].startswith("application/json")

def test_uvicorn_options(test_settings):
    with override_settings(trusted_proxies=["10.0.0.0/8", "172.16.0.1"]) as s:
        assert app_module.uvicorn_options(s) == {"proxy_headers": True, "forwarded_allow_ips": "10.0.0.0/8,172.16.0.1"}
    for bad in (["*"], ["0.0.0.0/0"], []):
        with override_settings(trusted_proxies=bad) as s:
            assert app_module.uvicorn_options(s) == {"proxy_headers": False, "forwarded_allow_ips": None}
```

注意：`POST /api/health/live` 未注册 POST，会得到 405；第二个断言只要求「不是 CSRF 的 403」。

- [ ] **Step 3: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/core/test_app.py -q`
Expected: FAIL（`ModuleNotFoundError: makerhub.core.app`）。

- [ ] **Step 4: 实现 `app.py`**

`ROUTER_MODULES` 在本任务暂为 `()`，健康接口放在 `app.py` 内部的 `_health_router`（始终挂载）。在 `app.py` 顶部 `from makerhub.core.db import schema_is_current`，保证 monkeypatch 生效。SPA catch-all 路由必须最后注册。

- [ ] **Step 5: 运行看通过**

Run: `.venv-v1/bin/pytest makerhub/tests/core -q`
Expected: 全部 PASS。

- [ ] **Step 6: Commit**

```bash
git add makerhub/core/app.py makerhub/tests/conftest.py makerhub/tests/core/test_app.py
git commit -m "feat: 添加 v1 应用工厂、统一错误响应、CSRF 与健康接口"
```

---

### Task 8: core 业务接口（登录/会话/密码/Token/日志/UI 设置）与路由鉴权审计

**Files:**
- Create: `makerhub/core/api.py`
- Modify: `makerhub/core/app.py`（`ROUTER_MODULES = ("makerhub.core.api",)`）
- Test: `makerhub/tests/core/test_api_auth.py`, `makerhub/tests/core/test_api_system.py`, `makerhub/tests/core/test_route_auth_audit.py`

**Interfaces:**
- Consumes: Task 4 `query_logs`/`list_scopes`/`log_event`/`get_setting`/`set_setting`；Task 5 `authenticate`/`create_session`/`delete_session`/`change_password`/`login_retry_after`/`record_login_failure`/`clear_login_failures`；Task 6 全部；Task 7 `create_app`
- Produces（`makerhub.core.api.router`；HTTP 契约供 webui 使用）:
  - `POST /api/auth/login` body `{"username": str, "password": str}`（公开）→ 200 `{"username", "display_name"}` + `Set-Cookie: makerhub_session=<raw>; HttpOnly; SameSite=Lax; Path=/; Max-Age=1209600`，请求 scheme 为 `https` 时加 `Secure`。限流键 `f"{client_ip}|{username.lower()}"`；锁定中 → 429 `login_rate_limited`（`detail.retry_after_s`），即使密码正确；密码错 → 记失败、401 `invalid_credentials`。成功/失败/限流都 `log_event("auth", ...)`（不记录密码）。
  - `POST /api/auth/logout`（公开）→ `{"ok": true}`，删除会话行与 Cookie
  - `GET /api/auth/me`（公开）→ `{"authenticated": bool, "kind": "session"|"token"|"", "username", "display_name", "version"}`
  - `POST /api/auth/password`（`require_user`）body `{"current_password", "new_password"}` → `{"ok": true}` 并删除 Cookie
  - `GET /api/auth/tokens`（`require_user`）→ `{"items": [TokenView]}`；`TokenView = {"id", "name", "token_prefix", "permissions", "created_at", "expires_at", "last_used_at", "status"}`（绝不含 `token_hash`）
  - `POST /api/auth/tokens`（`require_user`）body `{"name": str(1..64), "permissions": list[Permission](≥1), "expires_days": int | None (0..3650)}` → 201 `{"token": <原文，仅此一次>, "item": TokenView}`；未知权限 → 422
  - `DELETE /api/auth/tokens/{token_id}`（`require_user`）→ `{"ok": true}`
  - `GET /api/auth/permissions`（`require_user`）→ `{"items": [{"key", "label"}]}`（顺序 `archive_write`, `mobile_import`, `models_read`）
  - `GET /api/logs`（`require_user`）query `level, scope, q, since(ISO datetime), before_id, limit` → `{"items": [{"id", "ts", "level", "scope", "message", "fields"}], "next_before_id", "scopes"}`
  - `GET /api/settings/ui`（`require_user`）→ `{"theme": "light"|"dark"|"auto"}`（setting key `ui.theme`，默认 `auto`）；`PUT /api/settings/ui` body `{"theme": ...}` → 同形状
  - `PUBLIC_API_PATHS: frozenset[str] = {"/api/auth/login", "/api/auth/logout", "/api/auth/me", "/api/health/live", "/api/public/health/ready", "/api/public/makerhub/ping"}`（放在 `app.py`；`/api/public/` 前缀整体视为公开，供阶段 8 分享接口）

- [ ] **Step 1: 写失败测试 `test_api_auth.py`**

```python
def test_login_success_sets_cookie(client, admin_password):
    r = client.post("/api/auth/login", json={"username": "admin", "password": admin_password})
    assert r.status_code == 200 and r.json()["username"] == "admin"
    cookie = r.headers["set-cookie"]
    assert "makerhub_session=" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie.replace("Lax", "lax")
    assert "Secure" not in cookie
    me = client.get("/api/auth/me").json()
    assert me["authenticated"] is True and me["kind"] == "session" and me["version"]

def test_login_cookie_secure_on_https(db_session, admin_password, test_settings, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from makerhub.core.app import create_app
    monkeypatch.setenv("MAKERHUB_WEBUI_DIST", str(tmp_path / "none"))
    with TestClient(create_app(), base_url="https://nas.local", headers={"Origin": "https://nas.local"}) as c:
        r = c.post("/api/auth/login", json={"username": "admin", "password": admin_password})
        assert "Secure" in r.headers["set-cookie"]

def test_login_wrong_password(client, admin_password):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "nope"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_credentials"

def test_login_rate_limited_even_with_correct_password(client, admin_password):
    for _ in range(5):
        client.post("/api/auth/login", json={"username": "admin", "password": "nope"})
    r = client.post("/api/auth/login", json={"username": "admin", "password": admin_password})
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "login_rate_limited"
    assert 0 < r.json()["error"]["detail"]["retry_after_s"] <= 300

def test_logout(auth_client):
    assert auth_client.post("/api/auth/logout").json() == {"ok": True}
    assert auth_client.get("/api/auth/me").json()["authenticated"] is False

def test_change_password_logs_out(auth_client, admin_password):
    r = auth_client.post("/api/auth/password", json={"current_password": admin_password, "new_password": "brand-new-pass-1"})
    assert r.json() == {"ok": True}
    assert auth_client.get("/api/auth/me").json()["authenticated"] is False
    bad = auth_client.post("/api/auth/login", json={"username": "admin", "password": "brand-new-pass-1"})
    assert bad.status_code == 200

def test_password_too_short(auth_client, admin_password):
    r = auth_client.post("/api/auth/password", json={"current_password": admin_password, "new_password": "short"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_failed"

def test_token_crud(auth_client):
    r = auth_client.post("/api/auth/tokens", json={"name": "ios", "permissions": ["mobile_import"], "expires_days": None})
    assert r.status_code == 201
    raw, item = r.json()["token"], r.json()["item"]
    assert raw.startswith("mht_") and item["status"] == "active" and "token_hash" not in item
    listed = auth_client.get("/api/auth/tokens").json()["items"]
    assert [t["id"] for t in listed] == [item["id"]] and "token" not in listed[0]
    assert auth_client.delete(f"/api/auth/tokens/{item['id']}").json() == {"ok": True}
    assert auth_client.get("/api/auth/tokens").json()["items"][0]["status"] == "revoked"
    assert auth_client.delete("/api/auth/tokens/999999").status_code == 404

def test_token_unknown_permission_rejected(auth_client):
    r = auth_client.post("/api/auth/tokens", json={"name": "x", "permissions": ["system_manage"]})
    assert r.status_code == 422

def test_token_cannot_manage_tokens(client, auth_client):
    raw = auth_client.post("/api/auth/tokens", json={"name": "x", "permissions": ["archive_write"]}).json()["token"]
    auth_client.post("/api/auth/logout")
    assert client.get("/api/auth/tokens", headers={"Authorization": f"Bearer {raw}"}).status_code == 401
```

- [ ] **Step 2: 写失败测试 `test_api_system.py`**

```python
from makerhub.core.logs import log_event

def test_logs_endpoint(auth_client):
    log_event("jobs", "info", "a"); log_event("jobs", "error", "b"); log_event("auth", "info", "c")
    body = auth_client.get("/api/logs", params={"scope": "jobs", "limit": 1}).json()
    assert [i["message"] for i in body["items"]] == ["b"]
    assert body["next_before_id"] is not None and "jobs" in body["scopes"]
    assert [i["message"] for i in auth_client.get("/api/logs", params={"level": "error"}).json()["items"]] == ["b"]

def test_logs_requires_login(client):
    assert client.get("/api/logs").status_code == 401

def test_ui_settings_roundtrip(auth_client):
    assert auth_client.get("/api/settings/ui").json() == {"theme": "auto"}
    assert auth_client.put("/api/settings/ui", json={"theme": "dark"}).json() == {"theme": "dark"}
    assert auth_client.get("/api/settings/ui").json() == {"theme": "dark"}
    assert auth_client.put("/api/settings/ui", json={"theme": "neon"}).status_code == 422

def test_permissions_catalog(auth_client):
    assert [p["key"] for p in auth_client.get("/api/auth/permissions").json()["items"]] == \
        ["archive_write", "mobile_import", "models_read"]
```

- [ ] **Step 3: 写失败测试 `test_route_auth_audit.py`（全阶段守卫）**

```python
from fastapi.routing import APIRoute
from makerhub.core.app import create_app, PUBLIC_API_PATHS
from makerhub.core.auth import AUTH_DEPENDENCY_MARKERS

def _calls(dependant):
    yield dependant.call
    for d in dependant.dependencies:
        yield from _calls(d)

def test_every_private_api_route_has_auth_dependency(test_settings):
    unprotected = []
    for route in create_app().routes:
        if not isinstance(route, APIRoute) or not route.path.startswith("/api/"):
            continue
        if route.path in PUBLIC_API_PATHS or route.path.startswith("/api/public/"):
            continue
        if not any(c in AUTH_DEPENDENCY_MARKERS for c in _calls(route.dependant)):
            unprotected.append(f"{sorted(route.methods)} {route.path}")
    assert unprotected == []
```

- [ ] **Step 4: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/core/test_api_auth.py makerhub/tests/core/test_api_system.py makerhub/tests/core/test_route_auth_audit.py -q`
Expected: FAIL（登录接口 404 / `ImportError: PUBLIC_API_PATHS`）。

- [ ] **Step 5: 实现 `core/api.py`，把 `"makerhub.core.api"` 加进 `ROUTER_MODULES`，在 `app.py` 定义 `PUBLIC_API_PATHS`**

请求体用 pydantic 模型（`LoginRequest`、`PasswordChangeRequest`、`TokenCreateRequest`、`UiSettings`），定义在 `core/api.py` 内部。`client_ip` 取 `request.client.host`（反代头由 uvicorn 按 `uvicorn_options` 处理）。时间字段序列化为 ISO 8601（UTC，带 `+00:00`）。

- [ ] **Step 6: 运行看通过**

Run: `.venv-v1/bin/pytest makerhub -q`
Expected: 全部 PASS。

- [ ] **Step 7: Commit**

```bash
git add makerhub/core/api.py makerhub/core/app.py makerhub/tests/core/test_api_auth.py makerhub/tests/core/test_api_system.py makerhub/tests/core/test_route_auth_audit.py
git commit -m "feat: 添加登录、Token、日志与 UI 设置接口及路由鉴权审计"
```

---

### Task 9: 进程入口 `python -m makerhub {app|worker|migrate-db|healthcheck}`

**Files:**
- Create: `makerhub/__main__.py`
- Test: `makerhub/tests/core/test_main.py`

**Interfaces:**
- Consumes: `get_settings()`（Task 1）；`ensure_database`, `run_migrations`, `schema_is_current`, `get_engine`（Task 2）；`log_event`（Task 4）；`uvicorn_options`（Task 7）
- Produces:
  - `main(argv: list[str] | None = None) -> int`
  - `app`：`ensure_database(url)` → `run_migrations(url)` → `uvicorn.run("makerhub.core.app:create_app", factory=True, host="0.0.0.0", port=8000, workers=1, **uvicorn_options(settings))`
  - `worker`：`wait_for_schema(timeout_s=120.0, interval_s=2.0) -> bool`（schema 未达 head 时轮询；超时返回 False，`main` 返回 1）；就绪后调用 `run_worker_placeholder(stop: threading.Event) -> None`（阶段 1 占位：`log_event("worker", "info", "worker 已启动")` 后 `stop.wait()`；阶段 3 用 `makerhub.jobs.worker.run_worker(settings.worker_concurrency, stop=stop)` 替换这一行调用）；注册 `SIGTERM`/`SIGINT` → `stop.set()`
  - `migrate-db`：`ensure_database` + `run_migrations`，返回 0
  - `healthcheck`：数据库可连且 `schema_is_current()` → 0，否则 1（任何异常都返回 1，不抛）
  - 子命令 `migrate` 留给阶段 9 添加，本阶段不注册

- [ ] **Step 1: 写失败测试**

```python
import threading
import pytest
import makerhub.__main__ as entry
from makerhub.core.config import override_settings

def test_migrate_db_is_idempotent(migrated_db):
    assert entry.main(["migrate-db"]) == 0

def test_healthcheck_ok(migrated_db):
    assert entry.main(["healthcheck"]) == 0

def test_healthcheck_fails_on_bad_database():
    with override_settings(database_url="postgresql://nobody:x@127.0.0.1:1/none"):
        assert entry.main(["healthcheck"]) == 1

def test_app_runs_migrations_then_uvicorn(monkeypatch):
    calls = []
    monkeypatch.setattr(entry, "ensure_database", lambda url: calls.append("ensure") or False)
    monkeypatch.setattr(entry, "run_migrations", lambda url=None: calls.append("migrate"))
    monkeypatch.setattr(entry.uvicorn, "run", lambda target, **kw: calls.append(("run", target, kw["factory"], kw["port"])))
    assert entry.main(["app"]) == 0
    assert calls == ["ensure", "migrate", ("run", "makerhub.core.app:create_app", True, 8000)]

def test_worker_waits_for_schema_then_times_out(monkeypatch):
    monkeypatch.setattr(entry, "schema_is_current", lambda engine=None: False)
    assert entry.wait_for_schema(timeout_s=0.05, interval_s=0.01) is False

def test_worker_starts_placeholder_when_schema_ready(monkeypatch, migrated_db):
    started = threading.Event()
    def fake_placeholder(stop):
        started.set()
    monkeypatch.setattr(entry, "run_worker_placeholder", fake_placeholder)
    assert entry.main(["worker"]) == 0
    assert started.is_set()

def test_unknown_command_exits_nonzero():
    with pytest.raises(SystemExit) as exc:
        entry.main(["bogus"])
    assert exc.value.code == 2
```

- [ ] **Step 2: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/core/test_main.py -q`
Expected: FAIL（`ModuleNotFoundError` 或 `AttributeError: main`）。

- [ ] **Step 3: 实现 `__main__.py`**

用 `argparse` 子命令；模块顶层 `import uvicorn` 并 `from makerhub.core.db import ensure_database, run_migrations, schema_is_current`，便于 monkeypatch。文件末尾 `if __name__ == "__main__": raise SystemExit(main())`。

- [ ] **Step 4: 运行看通过**

Run: `.venv-v1/bin/pytest makerhub -q`
Expected: 全部 PASS。

- [ ] **Step 5: 本机冒烟（可选，不入 CI）**

Run: `MAKERHUB_DATABASE_URL=<可用库> .venv-v1/bin/python -m makerhub healthcheck; echo $?`
Expected: 迁移前输出 `1`，执行 `python -m makerhub migrate-db` 后输出 `0`。

- [ ] **Step 6: Commit**

```bash
git add makerhub/__main__.py makerhub/tests/core/test_main.py
git commit -m "feat: 添加 v1 进程入口（app/worker/migrate-db/healthcheck）"
```

---

### Task 10: `Dockerfile.v1`、`compose.v1.yaml`、`entrypoint-v1.sh` 与 `:v1-beta` CI

**Files:**
- Create: `Dockerfile.v1`, `docker/entrypoint-v1.sh`（可执行）, `compose.v1.yaml`, `.github/workflows/docker-v1.yml`, `makerhub/tests/deploy/__init__.py`
- Test: `makerhub/tests/deploy/test_deploy_files.py`

**Interfaces:**
- Consumes: Task 9 的子命令；Task 7 的 `/api/public/health/ready`；Task 11 的 `webui` 构建命令（Dockerfile 需要 `webui/package-lock.json`，因此本任务的 `docker build` 冒烟放在 Task 14）
- Produces（部署契约，阶段 9/10 修改）:
  - 镜像：stage 1 `node:20-slim` 中 `npm ci && npm run build`（工作目录 `/webui`）；stage 2 `python:3.12-slim`，安装 `nodejs`、`curl`（后续阶段按需追加系统包），`pip install -r requirements-v1.txt`，复制 `makerhub/`、`VERSION`、`docker/entrypoint-v1.sh`、`/webui/dist` → `/app/webui/dist`；`ENV MAKERHUB_LIBRARY_DIR=/app/library MAKERHUB_CONFIG_DIR=/app/config MAKERHUB_WEBUI_DIST=/app/webui/dist PYTHONUNBUFFERED=1`；`ARG MAKERHUB_APP_VERSION` → `ENV`；`EXPOSE 8000`；`ENTRYPOINT ["/app/docker/entrypoint-v1.sh"]`；`CMD ["app"]`
  - `entrypoint-v1.sh`：`$1` 为 `app|worker|migrate-db|healthcheck` 时 `export MAKERHUB_PROCESS_ROLE="${MAKERHUB_PROCESS_ROLE:-<app 或 worker>}"`（`migrate-db`/`healthcheck` 不改 role）后 `exec python -m makerhub "$@"`；无参数时等同 `app`；其他参数 `exec "$@"`
  - `compose.v1.yaml`：服务 `makerhub-app`、`makerhub-worker`、`makerhub-postgres`、`cloakbrowser`，全部 `restart: unless-stopped`；app/worker 镜像 `ghcr.io/s450586793/makerhub:v1-beta`，`command: ["app"]` / `["worker"]`；`MAKERHUB_DATABASE_URL: postgresql://makerhub:${MAKERHUB_POSTGRES_PASSWORD:?…}@makerhub-postgres:5432/makerhub_v1`；卷 `${MAKERHUB_LIBRARY_PATH:-./data/library}:/app/library`、`${MAKERHUB_CONFIG_PATH:-./data/config-v1}:/app/config`，worker 另挂 `${MAKERHUB_V0_ARCHIVE_PATH:-./data/archive}:/app/data:ro`（迁移用，cleanup 后移除）；app 端口 `9042:8000`；app 健康检查请求 `http://127.0.0.1:8000/api/public/health/ready`，worker 健康检查 `["CMD", "python", "-m", "makerhub", "healthcheck"]`；postgres `postgres:16-alpine`、`POSTGRES_DB: makerhub_v1`（老实例已有数据目录时该值被忽略，由 `ensure_database` 建库）；cloakbrowser 照抄 v0 `compose.yaml` 的镜像 digest、端口、卷、tmpfs。保留 v0 的 `x-logging` 锚点、`TZ: Asia/Shanghai`、`MAKERHUB_CLOAKBROWSER_*`、`MAKERHUB_TRUSTED_PROXIES`、`MAKERHUB_WORKER_CONCURRENCY`；**删除** `MAKERHUB_AUTO_VERIFY_3MF`、`MAKERHUB_AUTO_VERIFY_CHALLENGES`、`MAKERHUB_BACKGROUND_TASKS`、docker.sock 注释。
  - `.github/workflows/docker-v1.yml`：`on: push: branches: [v1]` + `workflow_dispatch`；`permissions: contents: read, packages: write`；job `verify`（ubuntu-latest，postgres:16-alpine service，Python 3.12 安装 `requirements-v1-dev.txt`，`MAKERHUB_TEST_DATABASE_URL` 指向 service 跑 `pytest makerhub -q`；Node 20 `npm ci`/`npm test`/`npm run build` in `webui`；`docker compose -f compose.v1.yaml config --quiet`）；job `publish`（`needs: verify`，login `ghcr.io`，`docker/build-push-action@v6` 以 `file: Dockerfile.v1` 推送 `ghcr.io/s450586793/makerhub:v1-beta` 与 `ghcr.io/s450586793/makerhub:v1-beta-${{ github.sha }}`，`build-args: MAKERHUB_APP_VERSION=v1-beta+${{ github.sha }}`）。

- [ ] **Step 1: 写失败测试**

```python
import subprocess
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[3]

def _compose():
    return yaml.safe_load((ROOT / "compose.v1.yaml").read_text(encoding="utf-8"))

def test_compose_four_services_and_restart():
    services = _compose()["services"]
    assert set(services) == {"makerhub-app", "makerhub-worker", "makerhub-postgres", "cloakbrowser"}
    assert all(s["restart"] == "unless-stopped" for s in services.values())

def test_compose_app_worker_contract():
    s = _compose()["services"]
    for name, cmd in (("makerhub-app", ["app"]), ("makerhub-worker", ["worker"])):
        svc = s[name]
        assert svc["image"] == "ghcr.io/s450586793/makerhub:v1-beta"
        assert svc["command"] == cmd
        assert svc["environment"]["MAKERHUB_DATABASE_URL"].endswith("@makerhub-postgres:5432/makerhub_v1")
        assert any(v.endswith(":/app/library") for v in svc["volumes"])
        assert not any(k.startswith("MAKERHUB_AUTO_VERIFY") for k in svc["environment"])
    assert "9042:8000" in s["makerhub-app"]["ports"]
    assert any(v.endswith(":/app/data:ro") for v in s["makerhub-worker"]["volumes"])
    assert s["makerhub-worker"]["healthcheck"]["test"] == ["CMD", "python", "-m", "makerhub", "healthcheck"]
    assert "/api/public/health/ready" in " ".join(s["makerhub-app"]["healthcheck"]["test"])

def test_dockerfile_v1():
    text = (ROOT / "Dockerfile.v1").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim" in text and "FROM node:20-slim" in text
    assert "requirements-v1.txt" in text and "entrypoint-v1.sh" in text
    assert "opencv" not in text.lower() and "COPY app " not in text

def test_entrypoint_passthrough_and_dispatch(tmp_path):
    script = ROOT / "docker" / "entrypoint-v1.sh"
    out = subprocess.run(["sh", str(script), "echo", "hi"], capture_output=True, text=True)
    assert out.stdout.strip() == "hi"
    assert 'exec python -m makerhub "$@"' in script.read_text(encoding="utf-8")

def test_workflow_publishes_v1_beta():
    wf = yaml.safe_load((ROOT / ".github/workflows/docker-v1.yml").read_text(encoding="utf-8"))
    on = wf.get("on", wf.get(True))  # PyYAML 会把 on 解析成 True
    assert on["push"]["branches"] == ["v1"]
    text = (ROOT / ".github/workflows/docker-v1.yml").read_text(encoding="utf-8")
    assert "file: Dockerfile.v1" in text
    assert "ghcr.io/s450586793/makerhub:v1-beta" in text
    assert "pytest makerhub -q" in text and "compose.v1.yaml config --quiet" in text
    assert wf["jobs"]["publish"]["needs"] == "verify"
```

- [ ] **Step 2: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/deploy -q`
Expected: FAIL（`FileNotFoundError: compose.v1.yaml`）。

- [ ] **Step 3: 编写四个部署文件**

`entrypoint-v1.sh` 以 `#!/bin/sh` + `set -e` 开头，`chmod +x`（`git update-index --chmod=+x docker/entrypoint-v1.sh`）。workflow 的 GHCR 登录与 build-push 步骤参考 v0 `.github/workflows/docker.yml` 的 `release` job 写法，去掉 tag/release 相关步骤。

- [ ] **Step 4: 运行看通过**

Run: `.venv-v1/bin/pytest makerhub/tests/deploy -q && MAKERHUB_POSTGRES_PASSWORD=x MAKERHUB_CLOAKBROWSER_AUTH_TOKEN=y docker compose -f compose.v1.yaml config --quiet`
Expected: pytest PASS；若本机有 docker，compose 校验无输出、退出码 0（无 docker 时跳过此命令并在任务报告中注明）。

- [ ] **Step 5: Commit**

```bash
git add Dockerfile.v1 docker/entrypoint-v1.sh compose.v1.yaml .github/workflows/docker-v1.yml makerhub/tests/deploy
git commit -m "chore: 添加 v1 镜像、compose 与 v1-beta 构建流水线"
```

---

### Task 11: webui 工程骨架、API 客户端、会话与主题 store、样式 token

**Files:**
- Create: `webui/package.json`, `webui/package-lock.json`（`npm install` 生成）, `webui/vite.config.js`, `webui/index.html`, `webui/src/main.js`, `webui/src/App.vue`, `webui/src/api/client.js`, `webui/src/api/auth.js`, `webui/src/api/system.js`, `webui/src/stores/session.js`, `webui/src/stores/theme.js`, `webui/src/utils/time.js`, `webui/src/styles/tokens.css`, `webui/src/styles/base.css`
- Test: `webui/src/api/client.test.js`, `webui/src/stores/theme.test.js`, `webui/src/utils/time.test.js`

**Interfaces:**
- Consumes: Task 8 HTTP 契约（错误形状 `{"error": {code, message, detail}}`）
- Produces:
  - `package.json`：`"name": "makerhub-webui"`、`"type": "module"`、scripts `dev: vite`、`build: vite build`、`test: vitest run`；dependencies `vue`、`vue-router`、`@lucide/vue`（版本照抄 v0 `frontend/package.json`）；devDependencies `vite`、`@vitejs/plugin-vue`（照抄 v0）、`vitest`、`@vue/test-utils`、`jsdom`
  - `vite.config.js`：`plugins: [vue()]`；`server.proxy: {"/api": "http://127.0.0.1:8000"}`；`test: {environment: "jsdom", include: ["src/**/*.test.js"]}`
  - `api/client.js`：`class ApiError extends Error { status; code; detail }`；`apiRequest(path, { method = "GET", body, headers, signal, redirectOn401 = true } = {}) -> Promise<any>`：对象 body 自动 JSON 编码并设 `Content-Type: application/json`；总是 `Accept: application/json`、`credentials: "same-origin"`；204 → `null`；非 2xx 且 JSON 含 `error` → `ApiError(status, error.code, error.message, error.detail)`；非 JSON 响应 → `ApiError(status, "unexpected_response", "接口返回了非 JSON 响应")`；`fetch` 拒绝 → `ApiError(0, "network_error", "无法连接到 MakerHub 服务")`；401 且 `redirectOn401` 且当前不在 `/login` → `window.location.assign("/login?next=" + encodeURIComponent(当前 path+search))` 后仍抛错
  - `api/auth.js`：`login(username, password)`、`logout()`、`fetchMe()`（`redirectOn401: false`）、`changePassword(currentPassword, newPassword)`、`listTokens()`、`createToken({ name, permissions, expires_days })`、`revokeToken(id)`、`listPermissions()`，路径与 Task 8 一致
  - `api/system.js`：`fetchLogs({ level, scope, q, since, before_id, limit })`（空值不进 query）、`getUiSettings()`、`saveUiSettings({ theme })`
  - `stores/session.js`：`sessionState = reactive({ loaded, authenticated, username, displayName, version })`、`loadSession(force = false) -> Promise<sessionState>`（已加载且非 force 直接返回）、`clearSession()`
  - `stores/theme.js`：从 v0 `frontend/src/lib/theme.js` 复制 `normalizeThemePreference`、`resolveTheme`、`getStoredThemePreference`、`applyTheme`、`startThemeObserver`（`STORAGE_KEY = "makerhub.theme_preference"` 不变）；新增 `syncThemeFromServer() -> Promise<string>`（`getUiSettings()` 成功则 `applyTheme(theme)`，失败保持本地值）
  - `utils/time.js`：`formatDateTime(iso) -> string`，`Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", hour12: false, year/month/day/hour/minute/second: "2-digit"/"numeric" })`，空值返回 `""`
  - 样式：`tokens.css` 从 v0 `app/static/css/app.css` 复制 `:root` 与深色主题（`[data-theme="dark"]`）的颜色/间距/圆角 token；`base.css` 写 `body`、按钮（`.btn`、`.btn--primary`、`.btn--danger`）、输入框、`.surface`、表格的基础样式，全部引用 token、无硬编码颜色；每个 CSS 文件 ≤ 800 行
  - `main.js`：`applyTheme(getStoredThemePreference())`、`startThemeObserver()`、`createApp(App).use(router).mount("#app")`（router 来自 Task 12；本任务先挂空 `App.vue`）

- [ ] **Step 1: 初始化工程并安装依赖**

Run: `npm --prefix webui install`
Expected: 生成 `webui/package-lock.json` 与 `webui/node_modules/`（已在 `.gitignore`）。

- [ ] **Step 2: 写失败测试 `client.test.js`**

```js
import { describe, it, expect, vi, beforeEach } from "vitest";
import { apiRequest, ApiError } from "./client.js";

const json = (status, body) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

describe("apiRequest", () => {
  beforeEach(() => { vi.restoreAllMocks(); window.history.replaceState({}, "", "/settings?tab=1"); });

  it("编码 JSON body 并返回数据", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(json(200, { ok: true }));
    await expect(apiRequest("/api/x", { method: "POST", body: { a: 1 } })).resolves.toEqual({ ok: true });
    const [, init] = fetchMock.mock.calls[0];
    expect(init.body).toBe('{"a":1}');
    expect(init.headers.get("Content-Type")).toBe("application/json");
    expect(init.headers.get("Accept")).toBe("application/json");
  });

  it("把后端错误转成 ApiError", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(json(429, { error: { code: "login_rate_limited", message: "稍后再试", detail: { retry_after_s: 30 } } }));
    const err = await apiRequest("/api/auth/login", { method: "POST", body: {}, redirectOn401: false }).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect([err.status, err.code, err.message, err.detail.retry_after_s]).toEqual([429, "login_rate_limited", "稍后再试", 30]);
  });

  it("HTML 响应报 unexpected_response", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("<html>502</html>", { status: 502, headers: { "Content-Type": "text/html" } }));
    const err = await apiRequest("/api/x").catch((e) => e);
    expect([err.status, err.code]).toEqual([502, "unexpected_response"]);
  });

  it("网络失败报 network_error", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("Failed to fetch"));
    const err = await apiRequest("/api/x").catch((e) => e);
    expect([err.status, err.code]).toEqual([0, "network_error"]);
  });

  it("401 跳转登录并带 next", async () => {
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, pathname: "/settings", search: "?tab=1", assign });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(json(401, { error: { code: "auth_required", message: "请先登录。", detail: {} } }));
    await apiRequest("/api/logs").catch(() => {});
    expect(assign).toHaveBeenCalledWith("/login?next=%2Fsettings%3Ftab%3D1");
  });

  it("204 返回 null", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, { status: 204 }));
    await expect(apiRequest("/api/x", { method: "DELETE" })).resolves.toBeNull();
  });
});
```

- [ ] **Step 3: 写失败测试 `theme.test.js` 与 `time.test.js`**

```js
// theme.test.js
import { it, expect } from "vitest";
import { normalizeThemePreference, resolveTheme, applyTheme } from "./theme.js";

it("规范化与解析主题", () => {
  expect(normalizeThemePreference("neon")).toBe("auto");
  expect(resolveTheme("dark")).toBe("dark");
  expect(resolveTheme("light")).toBe("light");
});

it("applyTheme 写 dataset 与 localStorage", () => {
  expect(applyTheme("dark")).toEqual({ preference: "dark", resolved: "dark" });
  expect(document.documentElement.dataset.theme).toBe("dark");
  expect(document.documentElement.dataset.themePreference).toBe("dark");
  expect(localStorage.getItem("makerhub.theme_preference")).toBe("dark");
});
```

```js
// time.test.js
import { it, expect } from "vitest";
import { formatDateTime } from "./time.js";

it("按 Asia/Shanghai 展示 UTC 时间", () => {
  expect(formatDateTime("2026-12-09T16:30:05+00:00")).toBe("2026/12/10 00:30:05");
  expect(formatDateTime("")).toBe("");
});
```

（`jsdom` 下 `matchMedia` 不存在，`resolveTheme("auto")` 应回落 `light`；如 `Intl` 输出分隔符与预期不同，以 `zh-CN` 实际格式为准调整实现使其输出 `YYYY/MM/DD HH:mm:ss`。）

- [ ] **Step 4: 运行看失败**

Run: `npm --prefix webui test`
Expected: FAIL（模块不存在）。

- [ ] **Step 5: 实现上述文件**

- [ ] **Step 6: 运行看通过**

Run: `npm --prefix webui test && npm --prefix webui run build`
Expected: vitest 全部 PASS；构建生成 `webui/dist/index.html`。

- [ ] **Step 7: Commit**

```bash
git add webui/package.json webui/package-lock.json webui/vite.config.js webui/index.html webui/src
git commit -m "feat: 搭建 v1 webui 工程、API 客户端与主题"
```

---

### Task 12: 登录页、导航壳、路由守卫

**Files:**
- Create: `webui/src/router.js`, `webui/src/navigation.js`, `webui/src/components/AppShell.vue`, `webui/src/components/UserMenu.vue`, `webui/src/components/ThemeSegment.vue`, `webui/src/components/PageToolbar.vue`, `webui/src/pages/LoginPage.vue`, `webui/src/pages/HomePage.vue`, `webui/src/styles/shell.css`
- Modify: `webui/src/main.js`（`use(router)`）, `webui/src/App.vue`（`<RouterView />`）
- Test: `webui/src/router.test.js`, `webui/src/pages/LoginPage.test.js`, `webui/src/components/shell.test.js`

**Interfaces:**
- Consumes: `api/auth.js`（`login`、`logout`、`fetchMe`）、`stores/session.js`、`stores/theme.js`（Task 11）
- Produces:
  - `navigation.js`：`export const NAV_ITEMS = [{ name: "home", label: "首页", icon: "House", to: "/" }, { name: "settings", label: "设置", icon: "Settings", to: "/settings" }, { name: "logs", label: "日志", icon: "ScrollText", to: "/logs" }]`（后续阶段按顺序插入：模型库、订阅库、本地库、源端刷新、任务）
  - `router.js`：`export const routes`（`/login` → `LoginPage` `meta: { public: true, title: "登录 | makerhub" }`；`/` → `AppShell`，children `""`→`HomePage`、`settings`→`SettingsPage`、`logs`→`LogsPage`，页面组件懒加载；Task 13 前 `SettingsPage`/`LogsPage` 先指向 `HomePage` 占位）；`export function safeNext(value) -> string`（必须以 `/` 开头且不以 `//` 开头，否则 `"/"`）；`export function createAppRouter(history = createWebHistory()) -> Router`（安装守卫：`await loadSession()`；公开页且已登录 → `safeNext(to.query.next)`；私有页未登录 → `{ path: "/login", query: { next: to.fullPath } }`；`afterEach` 设置 `document.title`）；`export default createAppRouter()`
  - `ThemeSegment.vue`：props `modelValue: "light"|"dark"|"auto"`；emits `update:modelValue`；三个 `<button>`（文案「浅色」「深色」「自动」，`aria-pressed` 反映选中）
  - `UserMenu.vue`：props `username: string`、`displayName: string`、`version: string`；emits `logout`；圆形头像按钮（首字母）点击展开菜单，菜单含用户名、`ThemeSegment`（改动时 `applyTheme` + `saveUiSettings`）、版本号、「退出登录」按钮
  - `PageToolbar.vue`：props `title: string`；默认 slot 放统计/操作；class `app-page-toolbar`（高度 82–84px、标题 22px，按 `docs/UI_DESIGN_SYSTEM.md`）
  - `AppShell.vue`：无 props；左侧固定导航渲染 `NAV_ITEMS`（`RouterLink` + lucide 图标 + 品牌名 `makerhub`），右上 `UserMenu`（数据来自 `sessionState`），`onLogout`：`await logout(); clearSession(); router.push("/login")`；挂载时调用一次 `syncThemeFromServer()`
  - `LoginPage.vue`：用户名（默认 `admin`）+ 密码表单；提交调用 `login()`，成功后 `await loadSession(true)` 并 `router.replace(safeNext(route.query.next))`；失败显示 `err.message`，`code === "login_rate_limited"` 时显示 `登录失败次数过多，请 ${detail.retry_after_s} 秒后再试。`；提交中禁用按钮
  - `HomePage.vue`：`PageToolbar title="首页"` + 空状态文本「暂无待处理事项」（阶段 5 替换为「需要你处理」区）

- [ ] **Step 1: 写失败测试 `router.test.js`**

```js
import { describe, it, expect, vi, beforeEach } from "vitest";
import { createMemoryHistory } from "vue-router";

vi.mock("./api/auth.js", () => ({ fetchMe: vi.fn() }));
import { fetchMe } from "./api/auth.js";
import { createAppRouter, safeNext } from "./router.js";
import { clearSession } from "./stores/session.js";

describe("safeNext", () => {
  it.each([["/logs", "/logs"], ["//evil.com", "/"], ["https://evil.com", "/"], [undefined, "/"]])("%s → %s", (v, e) => {
    expect(safeNext(v)).toBe(e);
  });
});

describe("守卫", () => {
  beforeEach(() => { clearSession(); });
  it("未登录访问私有页跳登录并带 next", async () => {
    fetchMe.mockResolvedValue({ authenticated: false });
    const router = createAppRouter(createMemoryHistory());
    await router.push("/logs");
    expect(router.currentRoute.value.path).toBe("/login");
    expect(router.currentRoute.value.query.next).toBe("/logs");
  });
  it("已登录访问登录页跳到 next", async () => {
    fetchMe.mockResolvedValue({ authenticated: true, username: "admin", display_name: "", version: "v1" });
    const router = createAppRouter(createMemoryHistory());
    await router.push("/login?next=/settings");
    expect(router.currentRoute.value.path).toBe("/settings");
  });
});
```

- [ ] **Step 2: 写失败测试 `LoginPage.test.js`**

```js
import { it, expect, vi } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { createRouter, createMemoryHistory } from "vue-router";

vi.mock("../api/auth.js", () => ({ login: vi.fn(), fetchMe: vi.fn() }));
import { login, fetchMe } from "../api/auth.js";
import { ApiError } from "../api/client.js";
import LoginPage from "./LoginPage.vue";

async function setup(path = "/login?next=/logs") {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: "/login", component: LoginPage }, { path: "/:p(.*)*", component: { template: "<div/>" } }] });
  await router.push(path);
  const wrapper = mount(LoginPage, { global: { plugins: [router] } });
  return { wrapper, router };
}

it("登录成功跳转到 next", async () => {
  login.mockResolvedValue({ username: "admin" });
  fetchMe.mockResolvedValue({ authenticated: true, username: "admin" });
  const { wrapper, router } = await setup();
  await wrapper.find('input[type="password"]').setValue("correct-horse-battery");
  await wrapper.find("form").trigger("submit");
  await flushPromises();
  expect(login).toHaveBeenCalledWith("admin", "correct-horse-battery");
  expect(router.currentRoute.value.path).toBe("/logs");
});

it("限流时显示剩余秒数", async () => {
  login.mockRejectedValue(new ApiError({ status: 429, code: "login_rate_limited", message: "x", detail: { retry_after_s: 42 } }));
  const { wrapper } = await setup();
  await wrapper.find('input[type="password"]').setValue("x");
  await wrapper.find("form").trigger("submit");
  await flushPromises();
  expect(wrapper.text()).toContain("请 42 秒后再试");
});
```

（`ApiError` 构造签名统一为 `new ApiError({ status, code, message, detail })`，Task 11 实现时按此。）

- [ ] **Step 3: 写失败测试 `shell.test.js`**

```js
import { it, expect, vi } from "vitest";
import { mount } from "@vue/test-utils";
import { createRouter, createMemoryHistory } from "vue-router";
vi.mock("../api/auth.js", () => ({ logout: vi.fn().mockResolvedValue({ ok: true }), fetchMe: vi.fn() }));
vi.mock("../api/system.js", () => ({ getUiSettings: vi.fn().mockResolvedValue({ theme: "auto" }), saveUiSettings: vi.fn() }));
import ThemeSegment from "./ThemeSegment.vue";
import UserMenu from "./UserMenu.vue";
import AppShell from "./AppShell.vue";
import { NAV_ITEMS } from "../navigation.js";

it("ThemeSegment 发出 update:modelValue 且 aria-pressed 正确", async () => {
  const w = mount(ThemeSegment, { props: { modelValue: "auto" } });
  expect(w.findAll("button").map((b) => b.attributes("aria-pressed"))).toEqual(["false", "false", "true"]);
  await w.findAll("button")[1].trigger("click");
  expect(w.emitted("update:modelValue")[0]).toEqual(["dark"]);
});

it("UserMenu 点击退出发出 logout", async () => {
  const w = mount(UserMenu, { props: { username: "admin", displayName: "", version: "v1-beta" } });
  await w.find("button.user-menu__avatar").trigger("click");
  expect(w.text()).toContain("v1-beta");
  await w.find("button.user-menu__logout").trigger("click");
  expect(w.emitted("logout")).toHaveLength(1);
});

it("AppShell 渲染全部导航项", async () => {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: "/:p(.*)*", component: { template: "<div/>" } }] });
  await router.push("/");
  const w = mount(AppShell, { global: { plugins: [router] } });
  for (const item of NAV_ITEMS) expect(w.text()).toContain(item.label);
});
```

- [ ] **Step 4: 运行看失败**

Run: `npm --prefix webui test`
Expected: 新测试 FAIL（组件不存在）。

- [ ] **Step 5: 实现组件、路由与 `shell.css`**

布局与 class 命名参考 v0 `frontend/src/layouts/AppShell.vue`、`frontend/src/components/UserMenu.vue`、`ThemeSegment.vue`、`frontend/src/pages/LoginPage.vue`，样式只用 Task 11 的 token；禁止渐变、玻璃拟态、emoji 图标。

- [ ] **Step 6: 运行看通过**

Run: `npm --prefix webui test && npm --prefix webui run build`
Expected: 全部 PASS，构建成功。

- [ ] **Step 7: Commit**

```bash
git add webui/src
git commit -m "feat: 添加 webui 登录页、导航壳与路由守卫"
```

---

### Task 13: 设置页基础段（主题、修改密码、访问凭证）与日志页

**Files:**
- Create: `webui/src/pages/SettingsPage.vue`, `webui/src/pages/settings/sections.js`, `webui/src/pages/settings/ThemeSection.vue`, `webui/src/pages/settings/PasswordSection.vue`, `webui/src/pages/settings/TokensSection.vue`, `webui/src/pages/LogsPage.vue`, `webui/src/styles/forms.css`
- Modify: `webui/src/router.js`（`settings`、`logs` 指向真实页面）
- Test: `webui/src/pages/settings/sections.test.js`, `webui/src/pages/LogsPage.test.js`

**Interfaces:**
- Consumes: `api/auth.js`（`changePassword`、`listTokens`、`createToken`、`revokeToken`、`listPermissions`）、`api/system.js`（`fetchLogs`、`getUiSettings`、`saveUiSettings`）、`stores/session.js`、`stores/theme.js`、`utils/time.js`（Task 11）；`PageToolbar`、`ThemeSegment`（Task 12）
- Produces:
  - `sections.js`：`export const SETTINGS_SECTIONS = [{ id: "theme", title: "整体显示模式", component: ThemeSection }, { id: "password", title: "修改登录密码", component: PasswordSection }, { id: "tokens", title: "访问凭证管理", component: TokensSection }]`（阶段 2 在前面插入「平台账号」「HTTP 代理」，阶段 8 插入分享相关段）
  - `SettingsPage.vue`：`PageToolbar title="设置"`，按 `SETTINGS_SECTIONS` 顺序渲染 `<section :id="s.id"><h2>{{ s.title }}</h2><component :is="s.component" /></section>`
  - `ThemeSection.vue`：挂载时 `getUiSettings()`；`ThemeSegment` 改动 → `applyTheme(v)` + `saveUiSettings({ theme: v })`；保存失败显示 `err.message`
  - `PasswordSection.vue`：三个密码框（当前/新/确认）；前端校验：新密码 <12 → 「新密码至少 12 位。」，两次不一致 → 「两次输入的新密码不一致。」，均不调用接口；成功 → `clearSession()` 后 `router.push("/login")`；接口错误显示 `err.message`
  - `TokensSection.vue`：挂载时 `listTokens()` + `listPermissions()`；表格列：名称、前缀、权限（label）、状态（active/revoked/expired → 有效/已撤销/已过期）、创建时间、最后使用、操作；「生成 Token」打开内联表单：名称（必填）、权限复选（默认勾选 `archive_write`，至少选一项）、有效期下拉（永久 `null` / 30 / 90 / 365 天）；创建成功后**只在此处**显示原文 Token 和「复制」按钮（`navigator.clipboard.writeText`），关闭后不可再查看；撤销需 `window.confirm("撤销后使用该 Token 的快捷指令将失效，确定撤销？")`
  - `LogsPage.vue`：`PageToolbar title="日志"` 内放筛选：关键词输入（回车或 400ms 防抖）、级别下拉（全部/info 及以上/warning 及以上/error）、模块下拉（选项来自响应 `scopes`）、时间范围（1 小时/24 小时/7 天/全部 → `since = new Date(Date.now() - ms).toISOString()`）；表格列：时间（`formatDateTime`）、级别徽标、模块、消息；点击行展开 `fields` 的格式化 JSON；底部「加载更多」用 `before_id = next_before_id` 追加，`next_before_id` 为 `null` 时隐藏；筛选变化时重置列表；请求失败显示 `err.message`（不吞错）

- [ ] **Step 1: 写失败测试 `sections.test.js`**

```js
import { it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { createRouter, createMemoryHistory } from "vue-router";

vi.mock("../../api/auth.js", () => ({
  changePassword: vi.fn().mockResolvedValue({ ok: true }),
  listTokens: vi.fn().mockResolvedValue({ items: [] }),
  listPermissions: vi.fn().mockResolvedValue({ items: [
    { key: "archive_write", label: "提交归档任务" }, { key: "mobile_import", label: "移动端/本地导入" },
    { key: "models_read", label: "查看模型库" }] }),
  createToken: vi.fn().mockResolvedValue({ token: "mht_secretvalue123456", item: { id: 1, name: "ios", token_prefix: "mht_secr", permissions: ["mobile_import"], status: "active", created_at: "2026-12-09T16:00:00+00:00", expires_at: null, last_used_at: null } }),
  revokeToken: vi.fn().mockResolvedValue({ ok: true }),
}));
vi.mock("../../api/system.js", () => ({ getUiSettings: vi.fn().mockResolvedValue({ theme: "dark" }), saveUiSettings: vi.fn().mockResolvedValue({ theme: "light" }) }));
import * as authApi from "../../api/auth.js";
import * as systemApi from "../../api/system.js";
import SettingsPage from "../SettingsPage.vue";
import PasswordSection from "./PasswordSection.vue";
import TokensSection from "./TokensSection.vue";
import ThemeSection from "./ThemeSection.vue";
import { SETTINGS_SECTIONS } from "./sections.js";

const router = () => createRouter({ history: createMemoryHistory(), routes: [{ path: "/:p(.*)*", component: { template: "<div/>" } }] });

beforeEach(() => vi.clearAllMocks());

it("设置页按注册表顺序渲染分段", async () => {
  const w = mount(SettingsPage, { global: { plugins: [router()] } });
  await flushPromises();
  expect(w.findAll("section h2").map((h) => h.text())).toEqual(SETTINGS_SECTIONS.map((s) => s.title));
});

it("主题切换保存到服务端", async () => {
  const w = mount(ThemeSection);
  await flushPromises();
  await w.findAll("button")[0].trigger("click");
  expect(systemApi.saveUiSettings).toHaveBeenCalledWith({ theme: "light" });
  expect(document.documentElement.dataset.theme).toBe("light");
});

it("密码过短或不一致时不调用接口，成功后跳登录", async () => {
  const r = router(); await r.push("/settings");
  const w = mount(PasswordSection, { global: { plugins: [r] } });
  const [cur, next, confirm] = w.findAll('input[type="password"]');
  await cur.setValue("old-password-123"); await next.setValue("short"); await confirm.setValue("short");
  await w.find("form").trigger("submit");
  expect(w.text()).toContain("新密码至少 12 位。");
  await next.setValue("new-password-123"); await confirm.setValue("new-password-124");
  await w.find("form").trigger("submit");
  expect(w.text()).toContain("两次输入的新密码不一致。");
  expect(authApi.changePassword).not.toHaveBeenCalled();
  await confirm.setValue("new-password-123");
  await w.find("form").trigger("submit"); await flushPromises();
  expect(authApi.changePassword).toHaveBeenCalledWith("old-password-123", "new-password-123");
  expect(r.currentRoute.value.path).toBe("/login");
});

it("创建 Token 后只显示一次原文，撤销需确认", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const w = mount(TokensSection);
  await flushPromises();
  await w.find("button.tokens__create").trigger("click");
  await w.find('input[name="token-name"]').setValue("ios");
  await w.find('input[value="mobile_import"]').setValue(true);
  await w.find("form.tokens__form").trigger("submit"); await flushPromises();
  expect(authApi.createToken).toHaveBeenCalledWith({ name: "ios", permissions: ["archive_write", "mobile_import"], expires_days: null });
  expect(w.text()).toContain("mht_secretvalue123456");
  await w.find("button.tokens__dismiss").trigger("click");
  expect(w.text()).not.toContain("mht_secretvalue123456");
  await w.find("button.tokens__revoke").trigger("click"); await flushPromises();
  expect(window.confirm).toHaveBeenCalled();
  expect(authApi.revokeToken).toHaveBeenCalledWith(1);
});
```

- [ ] **Step 2: 写失败测试 `LogsPage.test.js`**

```js
import { it, expect, vi, beforeEach } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
vi.mock("../api/system.js", () => ({ fetchLogs: vi.fn() }));
import { fetchLogs } from "../api/system.js";
import { ApiError } from "../api/client.js";
import LogsPage from "./LogsPage.vue";

const item = (id, msg) => ({ id, ts: "2026-12-09T16:30:05+00:00", level: "info", scope: "auth", message: msg, fields: { k: id } });

beforeEach(() => vi.clearAllMocks());

it("加载、展开字段、加载更多", async () => {
  fetchLogs.mockResolvedValueOnce({ items: [item(3, "c"), item(2, "b")], next_before_id: 2, scopes: ["auth", "jobs"] })
           .mockResolvedValueOnce({ items: [item(1, "a")], next_before_id: null, scopes: ["auth", "jobs"] });
  const w = mount(LogsPage);
  await flushPromises();
  expect(w.text()).toContain("2026/12/10 00:30:05");
  expect(w.findAll("tbody tr.logs__row")).toHaveLength(2);
  await w.find("tbody tr.logs__row").trigger("click");
  expect(w.text()).toContain('"k": 3');
  await w.find("button.logs__more").trigger("click"); await flushPromises();
  expect(fetchLogs.mock.calls[1][0].before_id).toBe(2);
  expect(w.findAll("tbody tr.logs__row")).toHaveLength(3);
  expect(w.find("button.logs__more").exists()).toBe(false);
});

it("筛选变化重置列表并传参", async () => {
  fetchLogs.mockResolvedValue({ items: [], next_before_id: null, scopes: ["auth"] });
  const w = mount(LogsPage);
  await flushPromises();
  await w.find('select[aria-label="日志级别"]').setValue("warning"); await flushPromises();
  const last = fetchLogs.mock.calls.at(-1)[0];
  expect(last.level).toBe("warning");
  expect(last.before_id).toBeUndefined();
});

it("失败时显示错误原因", async () => {
  fetchLogs.mockRejectedValue(new ApiError({ status: 0, code: "network_error", message: "无法连接到 MakerHub 服务", detail: {} }));
  const w = mount(LogsPage);
  await flushPromises();
  expect(w.text()).toContain("无法连接到 MakerHub 服务");
});
```

- [ ] **Step 3: 运行看失败**

Run: `npm --prefix webui test`
Expected: 新测试 FAIL（组件不存在）。

- [ ] **Step 4: 实现页面与 `forms.css`**

视觉参考 v0 `frontend/src/pages/SettingsPage.vue` 的「整体显示模式」「修改登录密码」「访问凭证管理」三段和 `frontend/src/pages/LogsPage.vue` 的工具栏筛选与表格；只复制结构和文案，不复制 v0 的 `/api/config/*` 调用。每个 `.vue` 文件 ≤ 800 行（`test_code_rules.py` 会检查）。

- [ ] **Step 5: 运行看通过**

Run: `npm --prefix webui test && npm --prefix webui run build`
Expected: 全部 PASS，构建成功。

- [ ] **Step 6: Commit**

```bash
git add webui/src
git commit -m "feat: 添加设置页基础段与日志页"
```

---

### Task 14: 阶段 01 全量验证

**Files:**
- 无新文件（只在发现问题时修复对应任务的文件，并以 `fix:` commit）

**Interfaces:**
- Consumes: Task 1–13 全部产出
- Produces: 阶段 02 可依赖的、全部测试通过的 foundation

- [ ] **Step 1: 后端全量测试（本阶段即全部既有阶段）**

Run: `.venv-v1/bin/pytest makerhub -q`
Expected: 全部 PASS，0 failed / 0 error；包含守卫 `test_code_rules.py`、`test_models_match_migrations`、`test_route_auth_audit.py`。

- [ ] **Step 2: 前端测试与构建**

Run: `npm --prefix webui test && npm --prefix webui run build`
Expected: vitest 全部 PASS；`webui/dist/index.html` 生成。

- [ ] **Step 3: 确认 v0 代码未被改动**

Run: `git diff --stat 25e3ec3 -- app frontend tests docker/entrypoint.sh Dockerfile compose.yaml requirements.txt .github/workflows/docker.yml`
Expected: 无输出。

- [ ] **Step 4: 部署文件校验与镜像冒烟（需本机 docker；无 docker 则在报告中注明跳过）**

Run:
```bash
MAKERHUB_POSTGRES_PASSWORD=x MAKERHUB_CLOAKBROWSER_AUTH_TOKEN=y docker compose -f compose.v1.yaml config --quiet
docker build -f Dockerfile.v1 -t makerhub:v1-verify --build-arg MAKERHUB_APP_VERSION=v1-verify .
docker run --rm makerhub:v1-verify python -c "import makerhub.core.app as a; app = a.create_app(); assert app.version == 'v1-verify'; import pathlib; assert pathlib.Path('/app/webui/dist/index.html').exists()"
```
Expected: 三条命令退出码均为 0。注意 `create_app()` 不触发 lifespan，因此无需数据库；若因缺 `MAKERHUB_DATABASE_URL` 报 `config_invalid`，在 `docker run` 加 `-e MAKERHUB_DATABASE_URL=postgresql://x@127.0.0.1/x` 重试。

- [ ] **Step 5: 本地端到端冒烟（可选）**

Run: `MAKERHUB_DATABASE_URL=<可用库> MAKERHUB_CONFIG_DIR=/tmp/mh-config MAKERHUB_WEBUI_DIST=webui/dist .venv-v1/bin/python -m makerhub app`，浏览器打开 `http://127.0.0.1:8000/`，用 `/tmp/mh-config/admin-bootstrap-password` 中的密码登录，切换主题、创建并撤销一个 Token、在日志页看到 `auth` 登录记录。
Expected: 全部操作成功，深色/浅色模式均可读。

- [ ] **Step 6: Commit（仅当前面步骤产生修复时）**

```bash
git add -A makerhub webui
git commit -m "fix: 修复阶段 01 全量验证发现的问题"
```

---

## Self-Review 记录

1. **Spec 覆盖**：总计划阶段 01 交付物逐项对应——包骨架/Settings（T1）、DB + Alembic（T2）、日志/脱敏（T3、T4）、登录/会话/API Token（T5、T6、T8）、settings 表（T4、T8）、app/worker 入口（T9）、健康接口（T7）、`Dockerfile.v1`/`compose.v1.yaml`/CI `:v1-beta`（T10）、webui 骨架登录/导航壳/主题/设置页基础/日志页（T11–T13）。设计文档 §3 敏感信息不入日志（T3/T4/T7）、§5.1 单文件 ≤800 行（T1 守卫）、反目标「站点分支」「自动解验证码」（T1 守卫）、§5.10 DSN `makerhub_v1` 与 `/app/library` 卷（T10）、§5.8.1 外部兼容中 Token 头与哈希（T6）均有测试。
2. **步骤扫描**：已去掉「处理边界情况」类无决定的句子；函数体只给了 conftest 夹具与代码规则测试（算法不由签名决定），其余只给签名、取值与断言。
3. **类型一致性**：`ApiError` 构造统一为对象参数 `{status, code, message, detail}`（T11 定义、T12/T13 使用）；`login_retry_after` 名称在 T5 与 T8 一致；`uvicorn_options` 在 T7 实现、T9 使用；迁移 revision 链 `0001_core_settings_logs → 0002_core_auth → 0003_core_api_tokens`（T4/T5/T6）。
4. **Review Focus**：五项均已在对应任务加入具名测试。
5. **比例**：代码块以测试断言为主，实现只给签名与关键取值。

## 执行交接

计划保存于 `docs/superpowers/plans/2026-12-10-makerhub-v1-01-foundation.md`，由主控与其余阶段计划一并审阅后执行；推荐 Subagent-driven，因为 T2–T8 的接口逐层依赖（db → logs/users → auth → app → api），每个任务后由独立评审把关能避免错误向后续 9 个阶段扩散。
