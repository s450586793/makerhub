# MakerHub v1 阶段 07：订阅 / 来源库 / 源端刷新 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 交付订阅（作者 / 收藏夹 / 合集）CRUD、croniter 定时同步、关注作者 / 默认收藏夹 / 关注合集一键导入、来源库卡片与来源模型列表，以及按优先级与每站点速率限制运行的源端刷新（评论 / 附件 / 实例 / 源端删除标记），含对应 webui 页面。

**Architecture:** 配合总计划 00-master 执行（目录结构与跨阶段接口 A–F 以总计划为准）。`makerhub/subscriptions/` 负责订阅表、URL 识别、同步 handler（`sync_subscription`）、关注导入与 worker 内调度器；`makerhub/refresh/` 负责源端刷新候选挑选、`refresh_model` handler、评论/资源合并与源端删除二次确认。所有 MakerWorld 访问经阶段 04 的 `makerhub.archive.pipeline` 发现/抓取函数与 `makerhub.browser` 网关，错误保持类型化并交给阶段 03 的 `jobs.retry.decide` 处理；新模型一律以 `archive_model` job 交给归档模块，本阶段不下载任何文件。

**Tech Stack:** Python 3.12、FastAPI、SQLAlchemy 2.0 + Alembic、croniter、pytest + pgserver；Vue 3 + vue-router + vitest + @vue/test-utils。

**Spec:** [docs/superpowers/specs/2026-12-10-makerhub-v1-rewrite-design.md](../specs/2026-12-10-makerhub-v1-rewrite-design.md)（§2 订阅/来源库、源端刷新；§5.4 门禁；§5.6 jobs；§5.7 `subscriptions`、`model_sources` 源端删除状态）

## Global Constraints

- 继承总计划全部 Global Constraints（`v1` 分支、v0 代码只读、单文件 ≤ 800 行、禁止 `if site == "cn"/"global"`、类型化错误、无 JSON blob 运行状态、`redact()`、UTC 存储 / `Asia/Shanghai` 展示、中文 commit）。
- 订阅类型固定三种：`SubscriptionKind = Literal["author", "favorites", "collection"]`。
- 订阅默认值（来自 v0 `SubscriptionSettingsConfig`）：`cron="0 */6 * * *"`、`enabled=True`、`initialize_from_source=True`；存于 settings 键 `subscriptions.defaults`。
- 源端刷新默认值（来自 v0 `RemoteRefreshConfig` 与 `DEFAULT_REMOTE_REFRESH_BATCH_LIMIT`）：`enabled=True`、`cron="0 0 * * *"`、`batch_size=200`（上限 5000）；存于 settings 键 `refresh.config`，下次运行时间存 `refresh.next_run_at`（ISO8601 UTC 字符串）。
- cron 最小间隔 30 分钟（相邻两次触发间隔 < 1800 s 视为过于频繁，拒绝）。
- 收藏夹/合集/作者列表中缺失某模型**绝不**写 `model_sources` 源端删除状态；源端删除只来自 `refresh_model` 的二次确认 `NotFound`。
- 刷新不得改动 `model_files` 中已 `present` 的文件记录，不得重复下载 3MF。
- 同站点刷新请求速率 ≤ `max(1, SiteProfile.rate_limit_per_minute // 2)` 次/分钟（另一半留给归档）。
- 优先级：手动单模型刷新 `priority=5`、手动订阅同步 `priority=5`、定时订阅同步 `priority=0`、定时批量刷新 `priority=-10`。
- dedupe key 固定：`sync_subscription:{subscription_id}`、`import_follows:{site}`、`refresh_model:{model_source_id}`、`archive_model:{site}:{source_model_id}`。
- 后端测试命令 `.venv-v1/bin/pytest makerhub -q`；前端 `npm --prefix webui test`、`npm --prefix webui run build`。

## 本阶段对其他阶段的假定（执行前核对）

执行 Task 1 前先核对以下由阶段 01/03/04/06 产出的名字；名字不同则以已落地代码为准、在本计划对应处同步替换，并在 commit 信息中注明（同时已在 interface_changes 中上报总计划）：

| 来源阶段 | 假定的名字 | 用途 |
|---|---|---|
| 01 | `makerhub/tests/conftest.py` 夹具 `db_session`（每测试回滚的 `Session`）、`client`（已登录 `TestClient`） | 所有后端测试 |
| 01 | `webui/src/api/client.js` 导出 `apiRequest(path, {method, body, signal}) -> Promise<any>`，失败抛带 `.code` 的错误 | 前端 API |
| 03 | `makerhub/jobs/models.py` 的 `Job` ORM（字段同 §5.6 + `dedupe_key`、`result`）；worker 启动时导入的 handler 模块清单 | handler 注册、计数查询 |
| 04 | `makerhub.archive.pipeline.discover_source(gateway, site, url, *, max_pages=50) -> DiscoveredSource`；`fetch_source_model(gateway, site, source_model_id) -> SourceModel`；`archive_model` job target `{"url": str, "source_model_id": str}` | 同步与刷新 |
| 04 | `ModelSource` 列 `id, model_id, site, source_model_id, url`；`Comment` 列 `model_id, source_comment_id, payload(jsonb)`；`ModelImage.source_url`、`ModelAttachment.source_url`、`ModelFile.instance_id` | 来源库计数、刷新合并 |
| 06 | `makerhub.library.catalog.model_card(session, model) -> dict`；`Model.deleted_at`（软删除）；`webui/src/components/ModelCard.vue`（prop `model`） | 来源模型列表 |

`DiscoveredSource` 假定形状：

```python
@dataclass
class DiscoveredItem: source_model_id: str; url: str; position: int; favorited_at: datetime | None
@dataclass
class DiscoveredSource:
    items: list[DiscoveredItem]; expected_total: int | None; complete: bool
    title: str | None; owner: dict          # owner: {"name","handle","uid","avatar_url"}，可为空 dict
```

## Review Focus

- **收藏夹/合集扫描不完整或用户取消收藏**：`complete=False` 时不标任何 `removed_at`；即使完整扫描发现缺失，也只标订阅条目 `removed_at`，`model_sources.source_deleted_at` 保持 `None`（Task 3 `test_partial_scan_never_marks_removed`、`test_complete_scan_marks_removed_but_not_source_deleted`）。
- **同一来源换写法重复添加**（带 `/zh/`、`/en/`、`www.`、query、`#`、末尾 `/`、合集 slug 变化、作者 `@x` 与 `@x/upload`）：识别为同一 `source_key`，返回 409 `subscription_duplicate` 并带已存在 id（Task 2 `test_equivalent_urls_share_source_key`、`test_create_duplicate_rejected`）。
- **代理断流 / 网络抖动时的源端删除误判**：首次 `NotFound` 需用 `plain_get_html` 二次确认；确认请求抛 `ProxyError`/`NetworkError` 时不标删除并按原错误重试；已标删除的模型再次抓取成功时清除标记（Task 9 `test_not_found_confirm_network_error_does_not_mark_deleted`、`test_success_clears_source_deleted`）。
- **worker 停机多日后重启**：调度器对过期的 `next_run_at` 每个订阅只入队一次，`next_run_at` 从当前时间重新计算，不补跑积压（Task 5 `test_overdue_subscription_enqueued_once`）。
- **cron 写成 `* * * * *` 或乱码**：422 `invalid_cron`，`detail.reason` 分别为 `too_frequent` / `invalid`，不会每分钟刷 MakerWorld（Task 2 `test_cron_validation`）。

---

## 文件结构

| 文件 | 职责 |
|---|---|
| `makerhub/subscriptions/models.py` | 表 `subscriptions`、`subscription_items` |
| `makerhub/subscriptions/urls.py`（模块内新增） | URL → `SourceRef`（站点、类型、`source_key`、规范 URL） |
| `makerhub/subscriptions/service.py` | CRUD、cron 校验、默认值、错误类、`apply_discovery` |
| `makerhub/subscriptions/follows.py`（模块内新增） | 账号资料、关注作者、关注合集、默认收藏夹发现与导入 |
| `makerhub/subscriptions/handlers.py` | `sync_subscription` handler（`action` = `sync` / `import_follows`） |
| `makerhub/subscriptions/scheduler.py`（模块内新增） | worker 内调度线程与订阅 tick |
| `makerhub/subscriptions/source_library.py`（模块内新增） | 来源卡与来源模型列表查询 |
| `makerhub/subscriptions/api.py` | `/api/subscriptions*`、`/api/source-library*` |
| `makerhub/refresh/merge.py`（模块内新增） | 评论合并、资源差异（纯函数） |
| `makerhub/refresh/service.py` | 候选挑选、批量入队、配置、`SiteRateLimiter`、刷新 tick |
| `makerhub/refresh/handlers.py` | `refresh_model` handler、源端删除二次确认 |
| `makerhub/refresh/api.py` | `/api/source-refresh*` |
| `makerhub/alembic/versions/0701_subscriptions_refresh.py` | 本阶段迁移 |
| `webui/src/api/subscriptions.js`、`webui/src/api/refresh.js` | 前端 API 封装 |
| `webui/src/components/CronField.vue`、`SubscriptionFormDialog.vue`、`FollowImportPanel.vue`、`SourceCard.vue` | 组件 |
| `webui/src/pages/SubscriptionsManagePage.vue`、`SourceLibraryPage.vue`、`SourceModelsPage.vue`、`RefreshPage.vue` | 页面 |

---

### Task 1: 订阅表、条目表与 model_sources 刷新列

**Files:**
- Create: `makerhub/subscriptions/__init__.py`、`makerhub/subscriptions/models.py`
- Create: `makerhub/refresh/__init__.py`
- Create: `makerhub/alembic/versions/0701_subscriptions_refresh.py`
- Modify: `makerhub/library/models.py`（`ModelSource` 补缺失列，见 Step 3）
- Test: `makerhub/tests/subscriptions/test_models.py`

**Interfaces:**
- Consumes: `makerhub.core.db.Base`；`makerhub.library.models.ModelSource`
- Produces:
  - `class Subscription(Base)`，表 `subscriptions`：`id int pk`、`name text`、`kind text`（`author|favorites|collection`）、`site text`、`url text`、`source_key text`、`cron text`、`enabled bool`、`origin text`（`manual|follow_import`）、`initialize_from_source bool`、`owner_name text null`、`avatar_url text null`、`expected_total int null`、`next_run_at timestamptz null`、`last_run_at`、`last_success_at`（null）、`last_error_code text null`、`last_error_message text null`、`last_discovered_count int=0`、`last_new_count int=0`、`last_removed_count int=0`、`created_at`、`updated_at`；`UniqueConstraint(site, source_key)`；索引 `(enabled, next_run_at)`。
  - `class SubscriptionItem(Base)`，表 `subscription_items`：`id pk`、`subscription_id fk ondelete cascade`、`source_model_id text`、`url text`、`position int`、`favorited_at null`、`first_seen_at`、`last_seen_at`、`removed_at null`、`baseline bool=False`、`last_enqueued_at null`；`UniqueConstraint(subscription_id, source_model_id)`。
  - `Subscription.items: relationship(SubscriptionItem, cascade="all, delete-orphan")`
  - `ModelSource` 保证具备：`source_deleted_at timestamptz null`、`last_refreshed_at timestamptz null`、`refresh_error_code text null`。

- [ ] **Step 1: 写失败测试**

```python
from makerhub.subscriptions.models import Subscription, SubscriptionItem
from makerhub.library.models import ModelSource
import pytest
from sqlalchemy.exc import IntegrityError

def make_sub(**kw):
    base = dict(name="A", kind="author", site="cn", url="https://makerworld.com.cn/zh/@a/upload",
                source_key="author:a", cron="0 */6 * * *", enabled=True, origin="manual",
                initialize_from_source=True)
    base.update(kw); return Subscription(**base)

def test_unique_site_source_key(db_session):
    db_session.add(make_sub()); db_session.flush()
    db_session.add(make_sub(name="B")); 
    with pytest.raises(IntegrityError): db_session.flush()

def test_same_key_other_site_allowed(db_session):
    db_session.add_all([make_sub(), make_sub(site="global", url="https://makerworld.com/en/@a/upload")])
    db_session.flush()

def test_items_cascade_delete(db_session):
    sub = make_sub(); sub.items.append(SubscriptionItem(source_model_id="1", url="u", position=0))
    db_session.add(sub); db_session.flush()
    db_session.delete(sub); db_session.flush()
    assert db_session.query(SubscriptionItem).count() == 0

def test_model_source_has_refresh_columns():
    cols = ModelSource.__table__.c
    for name in ("source_deleted_at", "last_refreshed_at", "refresh_error_code"):
        assert name in cols
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/subscriptions/test_models.py -q`
Expected: FAIL（`ModuleNotFoundError: makerhub.subscriptions.models`）

- [ ] **Step 3: 实现**

按 Interfaces 定义两张表；`ModelSource` 中上述三列若阶段 04 已存在则不动，缺哪列补哪列。Alembic 迁移 `0701_subscriptions_refresh`（`down_revision` 指向当前 head）创建两表与索引，并只为缺失的 `model_sources` 列 `op.add_column`；`downgrade` 反向。确认 `makerhub/alembic/env.py` 导入了 `makerhub.subscriptions.models`（`target_metadata` 能看到新表）。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/subscriptions/test_models.py -q && .venv-v1/bin/alembic -c makerhub/alembic.ini upgrade head`
Expected: 4 passed；alembic 无报错（alembic.ini 路径以阶段 01 为准）

- [ ] **Step 5: Commit**

```bash
git add makerhub/subscriptions makerhub/refresh/__init__.py makerhub/library/models.py makerhub/alembic/versions/0701_subscriptions_refresh.py makerhub/tests/subscriptions/test_models.py
git commit -m "feat: 新增订阅与订阅条目表及来源刷新字段"
```

---

### Task 2: URL 识别、cron 校验与订阅 CRUD service

**Files:**
- Create: `makerhub/subscriptions/urls.py`、`makerhub/subscriptions/service.py`
- Test: `makerhub/tests/subscriptions/test_urls.py`、`makerhub/tests/subscriptions/test_service_crud.py`

**Interfaces:**
- Consumes: `all_sites()`、`SiteProfile.web_origin`（B）；`get_setting/set_setting`（A）；`MakerHubError`（A）；`enqueue`、`cancel`、`Job`（E）；Task 1 表
- Produces:
  - `urls.py`：`@dataclass(frozen=True) class SourceRef: site: SiteKey; kind: SubscriptionKind; source_key: str; url: str; handle: str | None; collection_id: str | None`；`def parse_source_url(url: str) -> SourceRef`（失败抛 `SubscriptionUrlUnsupported`）
  - `service.py` 错误类（均继承 `MakerHubError`）：`SubscriptionUrlUnsupported(code="subscription_url_unsupported", http_status=422)`、`SubscriptionDuplicate(code="subscription_duplicate", 409, detail={"existing_id": int})`、`InvalidCron(code="invalid_cron", 422, detail={"reason": "invalid"|"too_frequent"})`、`SubscriptionNotFound(code="subscription_not_found", 404)`
  - `def validate_cron(expr: str) -> str`（返回 strip 后表达式）
  - `def next_run_after(expr: str, base: datetime) -> datetime`（UTC，按 `Asia/Shanghai` 解释 cron）
  - `@dataclass class SubscriptionDefaults: cron: str = "0 */6 * * *"; enabled: bool = True; initialize_from_source: bool = True`
  - `def get_defaults(session) -> SubscriptionDefaults`；`def save_defaults(session, d: SubscriptionDefaults) -> SubscriptionDefaults`
  - `def create_subscription(session, *, url: str, name: str = "", cron: str | None = None, enabled: bool | None = None, initialize_from_source: bool | None = None, origin: str = "manual", owner_name: str | None = None, avatar_url: str | None = None, now: datetime | None = None) -> Subscription`
  - `def update_subscription(session, sub_id: int, *, name: str, cron: str, enabled: bool, url: str | None = None, now: datetime | None = None) -> Subscription`
  - `def delete_subscription(session, sub_id: int) -> None`（同时 `cancel` 该订阅 queued/blocked 的 `sync_subscription` job）
  - `def get_subscription(session, sub_id: int) -> Subscription`
  - `def list_subscriptions(session) -> list[Subscription]`（按 `created_at desc`）

- [ ] **Step 1: 写失败测试（URL）**

```python
import pytest
from makerhub.subscriptions.urls import parse_source_url
from makerhub.subscriptions.service import SubscriptionUrlUnsupported

@pytest.mark.parametrize("url,site,kind,key", [
    ("https://makerworld.com.cn/zh/@alice/upload", "cn", "author", "author:alice"),
    ("https://makerworld.com/en/@alice", "global", "author", "author:alice"),
    ("https://makerworld.com/en/@bob/collections/models", "global", "favorites", "favorites:bob"),
    ("https://makerworld.com.cn/zh/collections/12345-my-set", "cn", "collection", "collection:12345"),
])
def test_parse_source_url(url, site, kind, key):
    ref = parse_source_url(url)
    assert (ref.site, ref.kind, ref.source_key) == (site, kind, key)

def test_equivalent_urls_share_source_key():
    variants = ["https://makerworld.com.cn/zh/@alice/upload",
                "https://www.makerworld.com.cn/@alice/upload/?tab=new#x",
                "https://makerworld.com.cn/en/@alice"]
    assert {parse_source_url(u).source_key for u in variants} == {"author:alice"}
    assert parse_source_url("https://makerworld.com/collections/9-a").source_key == \
           parse_source_url("https://makerworld.com/en/collections/9-renamed/").source_key

@pytest.mark.parametrize("bad", ["https://example.com/@a/upload",
                                 "https://makerworld.com/en/models/123", "not a url", ""])
def test_unsupported(bad):
    with pytest.raises(SubscriptionUrlUnsupported): parse_source_url(bad)
```

- [ ] **Step 2: 写失败测试（CRUD 与 cron）**

```python
from datetime import datetime, timezone
import pytest
from makerhub.subscriptions import service as svc
from makerhub.jobs.queue import enqueue
from makerhub.jobs.models import Job

NOW = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)   # 北京时间 08:00

def test_create_uses_defaults_and_schedules(db_session):
    sub = svc.create_subscription(db_session, url="https://makerworld.com.cn/zh/@alice/upload", now=NOW)
    assert (sub.kind, sub.site, sub.cron, sub.enabled, sub.origin) == ("author", "cn", "0 */6 * * *", True, "manual")
    assert sub.name == "alice 作者订阅"
    assert sub.next_run_at == datetime(2026, 12, 10, 4, 0, tzinfo=timezone.utc)  # 北京 12:00

def test_create_duplicate_rejected(db_session):
    first = svc.create_subscription(db_session, url="https://makerworld.com.cn/zh/@alice/upload")
    with pytest.raises(svc.SubscriptionDuplicate) as e:
        svc.create_subscription(db_session, url="https://makerworld.com.cn/@alice")
    assert e.value.detail["existing_id"] == first.id

def test_cron_validation():
    assert svc.validate_cron(" 0 */6 * * * ") == "0 */6 * * *"
    with pytest.raises(svc.InvalidCron) as e1: svc.validate_cron("* * * * *")
    assert e1.value.detail["reason"] == "too_frequent"
    with pytest.raises(svc.InvalidCron) as e2: svc.validate_cron("every day")
    assert e2.value.detail["reason"] == "invalid"
    svc.validate_cron("*/30 * * * *")   # 恰好 30 分钟允许

def test_disable_clears_next_run(db_session):
    sub = svc.create_subscription(db_session, url="https://makerworld.com/en/@a/upload", now=NOW)
    sub = svc.update_subscription(db_session, sub.id, name="x", cron="0 3 * * *", enabled=False, now=NOW)
    assert sub.next_run_at is None and sub.name == "x"

def test_delete_cancels_queued_sync(db_session):
    sub = svc.create_subscription(db_session, url="https://makerworld.com/en/@a/upload")
    job = enqueue(db_session, "sync_subscription", target={"action": "sync", "subscription_id": sub.id},
                  site="global", dedupe_key=f"sync_subscription:{sub.id}")
    svc.delete_subscription(db_session, sub.id)
    assert db_session.get(Job, job.id).state == "cancelled"
    with pytest.raises(svc.SubscriptionNotFound): svc.get_subscription(db_session, sub.id)

def test_defaults_roundtrip(db_session):
    svc.save_defaults(db_session, svc.SubscriptionDefaults(cron="0 2 * * *", enabled=False, initialize_from_source=False))
    d = svc.get_defaults(db_session)
    assert (d.cron, d.enabled, d.initialize_from_source) == ("0 2 * * *", False, False)
```

- [ ] **Step 3: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/subscriptions/test_urls.py makerhub/tests/subscriptions/test_service_crud.py -q`
Expected: FAIL（`ModuleNotFoundError`）

- [ ] **Step 4: 实现 `urls.py` 与 `service.py`**

`parse_source_url`：`urlparse` 后去 query/fragment/末尾 `/`；host 去掉前缀 `www.` 后与 `urlparse(site.web_origin).hostname` 逐个比对 `all_sites()`（不得写站点分支）；路径去掉可选两字母语言段后按顺序匹配：`^/@([^/]+)/collections/models$` → favorites，`^/@([^/]+)(?:/upload)?$` → author，`^/collections/(\d+)(?:-[^/]*)?$` → collection（正则参考 v0 `app/services/task_state.py:68-70`）。`url` 字段输出规范形式 `f"{web_origin}/zh/@{handle}/upload"`、`.../zh/@{handle}/collections/models`、`.../zh/collections/{id}`（语言段两站都写 `zh`，与 v0 `default_favorites_source` 一致，避免站点分支）。

`validate_cron`：`croniter.is_valid` 否则 `invalid`；取从固定基准起连续 3 次触发，相邻差最小值 < 1800 s 则 `too_frequent`。默认名称：author → `f"{handle} 作者订阅"`、favorites → `f"{handle} 收藏夹订阅"`、collection → `f"合集 {id}"`（参考 v0 `_default_subscription_name`）。`enabled=False` 时 `next_run_at=None`，否则 `next_run_after(cron, now)`。重复检测先查 `(site, source_key)` 再插入，命中抛 `SubscriptionDuplicate`。

- [ ] **Step 5: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/subscriptions/test_urls.py makerhub/tests/subscriptions/test_service_crud.py -q`
Expected: 全部 PASS

- [ ] **Step 6: Commit**

```bash
git add makerhub/subscriptions/urls.py makerhub/subscriptions/service.py makerhub/tests/subscriptions/test_urls.py makerhub/tests/subscriptions/test_service_crud.py
git commit -m "feat: 订阅 URL 识别、cron 校验与增删改查服务"
```

---

### Task 3: 同步 handler（发现 → 差异 → 入队归档）

**Files:**
- Modify: `makerhub/subscriptions/service.py`（新增 `apply_discovery`、`SyncOutcome`、`record_sync_error`）
- Create: `makerhub/subscriptions/handlers.py`
- Modify: 阶段 03 worker 的 handler 模块导入清单，加入 `makerhub.subscriptions.handlers`
- Test: `makerhub/tests/subscriptions/test_sync.py`

**Interfaces:**
- Consumes: `discover_source`、`DiscoveredSource`（阶段 04 假定）；`handler`、`JobContext`、`enqueue`、`publish`（E）；`BrowserError`（C）；`ModelSource`（F）
- Produces:
  - `@dataclass class SyncOutcome: discovered: int; new: int; removed: int; enqueued: int; complete: bool`
  - `def apply_discovery(session, sub: Subscription, discovered: DiscoveredSource, *, now: datetime) -> SyncOutcome`
  - `def record_sync_error(session, sub_id: int, error: BrowserError, *, now: datetime) -> None`
  - `@handler("sync_subscription", requires=("browse",)) def sync_subscription_job(ctx: JobContext, job: Job) -> dict`：`job.target["action"] == "sync"` 时返回 `asdict(SyncOutcome)`；`"import_follows"` 分支在 Task 4 实现（本任务对其抛 `NotImplementedError`）
  - 事件：`publish(session, "subscriptions", {"subscription_id": int, "status": "synced"|"error"})`

- [ ] **Step 1: 写失败测试**

```python
from contextlib import nullcontext
from datetime import datetime, timezone, timedelta
import pytest
from makerhub.subscriptions import service as svc, handlers
from makerhub.subscriptions.models import SubscriptionItem
from makerhub.archive.pipeline import DiscoveredSource, DiscoveredItem
from makerhub.jobs.queue import enqueue, JobContext
from makerhub.jobs.models import Job
from makerhub.browser.errors import ProxyError
from makerhub.core.config import get_settings

NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)

def disc(ids, complete=True):
    return DiscoveredSource(items=[DiscoveredItem(i, f"https://makerworld.com/en/models/{i}", n, None)
                                   for n, i in enumerate(ids)],
                            expected_total=len(ids) if complete else len(ids) + 5,
                            complete=complete, title="T", owner={"name": "Bob", "avatar_url": "https://a/x.png"})

def archive_jobs(db):
    return db.query(Job).filter(Job.kind == "archive_model").all()

@pytest.fixture
def sub(db_session):
    return svc.create_subscription(db_session, url="https://makerworld.com/en/@bob/collections/models", now=NOW)

def test_first_sync_enqueues_unarchived(db_session, sub, make_model_source):
    make_model_source(site="global", source_model_id="2")       # 已归档
    out = svc.apply_discovery(db_session, sub, disc(["1", "2", "3"]), now=NOW)
    assert (out.discovered, out.new, out.enqueued) == (3, 3, 2)
    assert sorted(j.dedupe_key for j in archive_jobs(db_session)) == \
           ["archive_model:global:1", "archive_model:global:3"]
    assert sub.last_success_at == NOW and sub.owner_name == "Bob" and sub.expected_total == 3

def test_initialize_false_records_baseline_only(db_session):
    s = svc.create_subscription(db_session, url="https://makerworld.com/en/@c/upload",
                                initialize_from_source=False, now=NOW)
    out = svc.apply_discovery(db_session, s, disc(["1", "2"]), now=NOW)
    assert out.enqueued == 0 and all(i.baseline for i in s.items)
    out2 = svc.apply_discovery(db_session, s, disc(["1", "2", "9"]), now=NOW + timedelta(hours=6))
    assert out2.new == 1 and out2.enqueued == 1

def test_partial_scan_never_marks_removed(db_session, sub):
    svc.apply_discovery(db_session, sub, disc(["1", "2"]), now=NOW)
    out = svc.apply_discovery(db_session, sub, disc(["1"], complete=False), now=NOW + timedelta(hours=1))
    assert out.removed == 0 and all(i.removed_at is None for i in sub.items)

def test_complete_scan_marks_removed_but_not_source_deleted(db_session, sub, make_model_source):
    ms = make_model_source(site="global", source_model_id="2")
    svc.apply_discovery(db_session, sub, disc(["1", "2"]), now=NOW)
    out = svc.apply_discovery(db_session, sub, disc(["1"]), now=NOW + timedelta(hours=1))
    assert out.removed == 1
    assert ms.source_deleted_at is None

def test_missing_reenqueued_at_most_daily(db_session, sub):
    svc.apply_discovery(db_session, sub, disc(["1"]), now=NOW)
    db_session.query(Job).filter(Job.kind == "archive_model").update({"state": "failed"})
    assert svc.apply_discovery(db_session, sub, disc(["1"]), now=NOW + timedelta(hours=6)).enqueued == 0
    assert svc.apply_discovery(db_session, sub, disc(["1"]), now=NOW + timedelta(hours=25)).enqueued == 1

def test_handler_records_typed_error(db_session, sub, monkeypatch):
    def boom(*a, **k): raise ProxyError("proxy down")
    monkeypatch.setattr(handlers, "discover_source", boom)
    job = enqueue(db_session, "sync_subscription", target={"action": "sync", "subscription_id": sub.id}, site="global")
    ctx = JobContext(session_factory=lambda: nullcontext(db_session), gateway=object(), settings=get_settings())
    with pytest.raises(ProxyError): handlers.sync_subscription_job(ctx, job)
    db_session.refresh(sub)
    assert sub.last_error_code == "proxy_error"

def test_handler_deleted_subscription_is_noop(db_session, sub, monkeypatch):
    monkeypatch.setattr(handlers, "discover_source", lambda *a, **k: pytest.fail("should not discover"))
    job = enqueue(db_session, "sync_subscription", target={"action": "sync", "subscription_id": 999999}, site="global")
    ctx = JobContext(session_factory=lambda: nullcontext(db_session), gateway=object(), settings=get_settings())
    assert handlers.sync_subscription_job(ctx, job) == {"skipped": "subscription_not_found"}
```

`make_model_source(site, source_model_id, *, comments=(), instances=(), soft_deleted=False)` 夹具写在 `makerhub/tests/subscriptions/conftest.py`：用 `upsert_source_model(session, SourceModel(...最小字段...))` 建模型，`soft_deleted=True` 时置 `Model.deleted_at`，返回对应 `ModelSource`（`comments`/`instances` 的写入在 Task 9 扩展）（Task 7、9 复用，refresh 测试通过 `makerhub/tests/refresh/conftest.py` 中 `from makerhub.tests.subscriptions.conftest import make_model_source` 复用）。

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/subscriptions/test_sync.py -q`
Expected: FAIL（`AttributeError: apply_discovery` / 无 `handlers` 模块）

- [ ] **Step 3: 实现 `apply_discovery`、`record_sync_error` 与 handler**

`apply_discovery` 算法（签名与测试未完全决定，给出要点）：

```python
first_sync = sub.last_success_at is None
by_id = {i.source_model_id: i for i in sub.items}
seen, new = set(), 0
for d in discovered.items:
    item = by_id.get(d.source_model_id)
    if item is None:
        item = SubscriptionItem(source_model_id=d.source_model_id, first_seen_at=now,
                                baseline=first_sync and not sub.initialize_from_source)
        sub.items.append(item); new += 1
    item.url, item.position, item.favorited_at, item.last_seen_at, item.removed_at = d.url, d.position, d.favorited_at, now, None
    seen.add(d.source_model_id)
removed = 0
if discovered.complete:
    for sid, item in by_id.items():
        if sid not in seen and item.removed_at is None: item.removed_at = now; removed += 1
archived = {已存在 ModelSource(site=sub.site, source_model_id in seen) 的 id 集合}
for item in sub.items 中 seen 且 not baseline 且 id not in archived
        且 (last_enqueued_at is None or now - last_enqueued_at >= 24h):
    enqueue(session, "archive_model", target={"url": item.url, "source_model_id": item.source_model_id},
            site=sub.site, priority=0, parent_id=None,
            dedupe_key=f"archive_model:{sub.site}:{item.source_model_id}")
    item.last_enqueued_at = now
更新 sub 的 last_run_at/last_success_at=now、last_*_count、expected_total、owner_name/avatar_url（owner 非空时）、清空 last_error_*
```

handler：读 target → 在 `ctx.session_factory()` 中取订阅（不存在返回 `{"skipped": "subscription_not_found"}`）→ 在事务外调用 `discover_source(ctx.gateway, sub.site, sub.url)` → 新事务内 `apply_discovery` + `publish`。捕获 `BrowserError` 时另开事务 `record_sync_error`（`last_error_code=e.code`、`last_error_message=redact(e.message)`、`last_run_at=now`）后原样 `raise`，由 `jobs.retry.decide` 决定重试/阻塞。`ctx.progress(job.id, 10, "发现中")`、`(job.id, 90, "写入差异")`。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/subscriptions/test_sync.py -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/subscriptions/service.py makerhub/subscriptions/handlers.py makerhub/tests/subscriptions makerhub/jobs/worker.py
git commit -m "feat: 订阅同步 handler 与发现差异入队归档"
```

---

### Task 4: 关注作者 / 默认收藏夹 / 关注合集一键导入

**Files:**
- Create: `makerhub/subscriptions/follows.py`
- Modify: `makerhub/subscriptions/handlers.py`（实现 `import_follows` 分支）
- Test: `makerhub/tests/subscriptions/test_follows.py`、`makerhub/tests/subscriptions/fixtures/follows_*.json`

**Interfaces:**
- Consumes: `BrowserGateway.fetch_api`、`login_session_status`（C）；`get_site`（B）；Task 2 `create_subscription`、`SubscriptionDuplicate`
- Produces:
  - `FollowKind = Literal["authors", "favorites", "collections"]`
  - `@dataclass class FollowSource: kind: SubscriptionKind; url: str; title: str; handle: str | None; avatar_url: str | None`
  - `def account_profile(gateway, site: SiteKey) -> dict`（`{"uid","handle","name","avatar_url"}`，handle 为 `user_\d+` 合成值时置空）
  - `def discover_followed_authors(gateway, site: SiteKey, profile: dict) -> list[FollowSource]`
  - `def discover_followed_collections(gateway, site: SiteKey, profile: dict) -> list[FollowSource]`
  - `def default_favorites(site: SiteKey, profile: dict) -> FollowSource | None`
  - `@dataclass class ImportResult: created: int; existing: int; failed: list[dict]`
  - `def import_follows(session, gateway, site: SiteKey, kinds: list[FollowKind]) -> ImportResult`
  - handler：`target={"action": "import_follows", "site": SiteKey, "kinds": [...]}` 返回 `asdict(ImportResult)`；入队用 `dedupe_key=f"import_follows:{site}"`

- [ ] **Step 1: 写失败测试**

```python
import json, pathlib
from makerhub.subscriptions import follows
from makerhub.subscriptions.models import Subscription
from makerhub.subscriptions import service as svc

FIX = pathlib.Path(__file__).parent / "fixtures"

class StubGateway:
    def __init__(self, routes): self.routes, self.calls = routes, []
    def fetch_api(self, site, path, *, method="GET", json=None):
        self.calls.append(path)
        for prefix, payload in self.routes.items():
            if path.startswith(prefix): return payload
        from makerhub.browser.errors import NotFound; raise NotFound("no route")

def test_default_favorites_url():
    src = follows.default_favorites("global", {"handle": "bob", "name": "Bob", "avatar_url": ""})
    assert src.url == "https://makerworld.com/zh/@bob/collections/models"
    assert src.kind == "favorites" and src.title == "Bob的收藏夹"
    assert follows.default_favorites("cn", {"handle": "user_123"}) is None

def test_followed_authors_parsed():
    gw = StubGateway(json.loads((FIX / "follows_routes.json").read_text()))
    authors = follows.discover_followed_authors(gw, "cn", {"uid": "42", "handle": "me"})
    assert [a.handle for a in authors] == ["alice", "carol"]
    assert authors[0].url == "https://makerworld.com.cn/zh/@alice/upload"

def test_import_is_idempotent(db_session, monkeypatch):
    monkeypatch.setattr(follows, "account_profile", lambda gw, site: {"handle": "me", "name": "Me", "uid": "42"})
    monkeypatch.setattr(follows, "discover_followed_authors", lambda gw, site, p: [
        follows.FollowSource("author", "https://makerworld.com.cn/zh/@alice/upload", "Alice", "alice", None)])
    monkeypatch.setattr(follows, "discover_followed_collections", lambda gw, site, p: [])
    r1 = follows.import_follows(db_session, object(), "cn", ["authors", "favorites", "collections"])
    r2 = follows.import_follows(db_session, object(), "cn", ["authors", "favorites", "collections"])
    assert (r1.created, r1.existing) == (2, 0) and (r2.created, r2.existing) == (0, 2)
    subs = db_session.query(Subscription).all()
    assert {s.origin for s in subs} == {"follow_import"}
    assert {s.name for s in subs} == {"Alice 作者订阅", "Me的收藏夹"}
    assert all(s.cron == svc.get_defaults(db_session).cron for s in subs)
```

`fixtures/follows_routes.json`：键为路径前缀、值为录制/手写的 MW 响应，含两条关注作者（handle `alice`、`carol`，第三条 handle 为 `user_999` 应被跳过）。若能从 v0 `tests/` 找到真实关注接口响应样本，则清理（去掉 uid 外的个人数据）后使用。

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/subscriptions/test_follows.py -q`
Expected: FAIL（`ModuleNotFoundError: makerhub.subscriptions.follows`）

- [ ] **Step 3: 实现 `follows.py` 与 handler 分支**

从 v0 `app/services/makerworld_pipeline/discovery.py` 复制并清理：`discover_account_profile`（812–879，候选 service/path 清单）、`_extract_followed_author_nodes`、`_followed_author_path_candidates`、`_followed_author_param_candidates`、`discover_followed_authors`（1149–1280）、`_followed_collection_path_candidates`、`discover_followed_collections`（1325–1456）、`default_favorites_source`（1457–1471），以及 `app/services/makerworld_parsers/listing.py` 的 `extract_account_profile`。清理规则：去掉 `requests`/Cookie 拼装，所有请求改为 `gateway.fetch_api(site, path_with_query)`（query 用 `urlencode` 拼进 path）；去掉 `platform` 分支，URL 统一由 `get_site(site).web_origin` 拼 `/zh/@{handle}/...`；分页上限 50 页；遇到 `NotFound` 换下一个候选路径，其它 `BrowserError` 直接抛出。导入名称沿用 v0 `_subscription_import_name`：作者 `f"{title or handle} 作者订阅"`，收藏夹标题已含「的收藏夹」则原样，其余 `f"{title} 收藏夹订阅"`。`import_follows` 对每个来源调 `create_subscription(origin="follow_import", name=..., owner_name, avatar_url)`，`SubscriptionDuplicate` 计入 `existing`，`SubscriptionUrlUnsupported` 计入 `failed`（`{"url","code"}`）。文件 ≤ 800 行，超出把候选清单拆到 `follows_candidates.py`。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/subscriptions/test_follows.py makerhub/tests/subscriptions/test_sync.py -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/subscriptions/follows*.py makerhub/subscriptions/handlers.py makerhub/tests/subscriptions
git commit -m "feat: 关注作者、默认收藏夹与关注合集一键导入"
```

---

### Task 5: worker 内订阅调度器

**Files:**
- Create: `makerhub/subscriptions/scheduler.py`
- Modify: `makerhub/__main__.py`（`worker` 分支在 `run_worker` 前启动调度线程，`stop` 共用）
- Test: `makerhub/tests/subscriptions/test_scheduler.py`

**Interfaces:**
- Consumes: `enqueue`（E）；`session_scope`（A）；Task 2 `next_run_after`
- Produces:
  - `def run_due_subscriptions(session, now: datetime) -> int`（返回本次入队数）
  - `Tick = Callable[[Session, datetime], int]`
  - `def start_scheduler(stop: threading.Event, *, ticks: Sequence[Tick], interval_s: float = 30.0) -> threading.Thread`（daemon 线程；每轮对每个 tick 用独立 `session_scope()`，单个 tick 异常经 `log_event("scheduler", "error", ...)` 记录后继续）

- [ ] **Step 1: 写失败测试**

```python
from datetime import datetime, timezone, timedelta
import threading
from makerhub.subscriptions import service as svc
from makerhub.subscriptions.scheduler import run_due_subscriptions, start_scheduler
from makerhub.jobs.models import Job

NOW = datetime(2026, 12, 10, 4, 0, tzinfo=timezone.utc)

def test_due_enqueued_and_rescheduled(db_session):
    sub = svc.create_subscription(db_session, url="https://makerworld.com/en/@a/upload", now=NOW - timedelta(hours=6))
    assert run_due_subscriptions(db_session, NOW) == 1
    job = db_session.query(Job).one()
    assert job.kind == "sync_subscription" and job.target == {"action": "sync", "subscription_id": sub.id}
    assert job.priority == 0 and job.dedupe_key == f"sync_subscription:{sub.id}"
    assert sub.next_run_at == datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)

def test_overdue_subscription_enqueued_once(db_session):
    sub = svc.create_subscription(db_session, url="https://makerworld.com/en/@a/upload", now=NOW - timedelta(days=5))
    assert run_due_subscriptions(db_session, NOW) == 1
    assert run_due_subscriptions(db_session, NOW + timedelta(seconds=30)) == 0
    assert sub.next_run_at > NOW

def test_disabled_and_future_skipped(db_session):
    svc.create_subscription(db_session, url="https://makerworld.com/en/@a/upload", enabled=False, now=NOW)
    svc.create_subscription(db_session, url="https://makerworld.com/en/@b/upload", now=NOW)
    assert run_due_subscriptions(db_session, NOW) == 0

def test_scheduler_survives_tick_error():
    stop, calls = threading.Event(), []
    def bad(s, now): calls.append("bad"); raise RuntimeError("x")
    def good(s, now): calls.append("good"); stop.set(); return 0
    t = start_scheduler(stop, ticks=[bad, good], interval_s=0.01); t.join(2)
    assert calls[:2] == ["bad", "good"] and not t.is_alive()
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/subscriptions/test_scheduler.py -q`
Expected: FAIL（`ModuleNotFoundError`）

- [ ] **Step 3: 实现**

`run_due_subscriptions`：`SELECT ... WHERE enabled AND next_run_at <= now FOR UPDATE SKIP LOCKED`，逐个 `enqueue(..., priority=0, dedupe_key=...)` 后 `next_run_at = next_run_after(cron, now)`（从 now 计算，不补跑）。`__main__.py` worker 分支：`start_scheduler(stop, ticks=[run_due_subscriptions])`（Task 10 再追加刷新 tick）。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/subscriptions/test_scheduler.py -q`
Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/subscriptions/scheduler.py makerhub/__main__.py makerhub/tests/subscriptions/test_scheduler.py
git commit -m "feat: worker 内订阅定时调度"
```

---

### Task 6: 订阅 HTTP API

**Files:**
- Create: `makerhub/subscriptions/api.py`
- Modify: `makerhub/core/app.py`（`create_app()` 的 router 列表加入 `makerhub.subscriptions.api.router`）
- Test: `makerhub/tests/subscriptions/test_api.py`

**Interfaces:**
- Consumes: Task 2–4 service；`require_user`、`get_session`（A）；`enqueue`、`Job`（E）
- Produces（全部 `require_user`）：
  - `GET /api/subscriptions` → `{"items": [SubscriptionOut], "defaults": {"cron","enabled","initialize_from_source"}, "sites": [{"key","label"}]}`（`sites` 来自 `all_sites()`，前端不硬编码站点）
  - `POST /api/subscriptions` body `{url, name?, cron?, enabled?, initialize_from_source?}` → 201 `SubscriptionOut`
  - `PUT /api/subscriptions/{id}` body `{name, cron, enabled, url?}` → `SubscriptionOut`
  - `DELETE /api/subscriptions/{id}` → 204
  - `POST /api/subscriptions/{id}/sync` → 202 `{"job_id": int}`（priority 5）
  - `POST /api/subscriptions/import-follows` body `{site, kinds}` → 202 `{"job_id": int}`
  - `GET|PUT /api/subscriptions/settings` → defaults
  - `SubscriptionOut` = `{id, name, kind, site, url, cron, enabled, origin, initialize_from_source, owner_name, avatar_url, next_run_at, last_run_at, last_success_at, last_error: {code, message} | null, counts: {discovered, archived, missing, removed, expected_total}, running: bool, created_at}`（时间为 ISO8601 UTC；`running` = 存在 `queued|running|blocked` 的 `sync_subscription:{id}` job）
  - 错误体统一为 `MakerHubError.to_dict()`

- [ ] **Step 1: 写失败测试**

```python
def test_create_list_update_delete(client):
    r = client.post("/api/subscriptions", json={"url": "https://makerworld.com/en/@bob/upload"})
    assert r.status_code == 201 and r.json()["kind"] == "author"
    sid = r.json()["id"]
    items = client.get("/api/subscriptions").json()["items"]
    assert items[0]["counts"] == {"discovered": 0, "archived": 0, "missing": 0, "removed": 0, "expected_total": None}
    r = client.put(f"/api/subscriptions/{sid}", json={"name": "B", "cron": "0 3 * * *", "enabled": False})
    assert r.json()["next_run_at"] is None
    assert client.delete(f"/api/subscriptions/{sid}").status_code == 204

def test_error_codes(client):
    client.post("/api/subscriptions", json={"url": "https://makerworld.com/en/@bob/upload"})
    dup = client.post("/api/subscriptions", json={"url": "https://makerworld.com/@bob"})
    assert dup.status_code == 409 and dup.json()["code"] == "subscription_duplicate"
    bad = client.post("/api/subscriptions", json={"url": "https://example.com"})
    assert bad.status_code == 422 and bad.json()["code"] == "subscription_url_unsupported"
    cron = client.post("/api/subscriptions", json={"url": "https://makerworld.com/en/@z/upload", "cron": "* * * * *"})
    assert cron.json()["code"] == "invalid_cron"
    missing = client.put("/api/subscriptions/999999", json={"name": "x", "cron": "0 3 * * *", "enabled": True})
    assert missing.status_code == 404 and missing.json()["code"] == "subscription_not_found"

def test_list_includes_sites(client):
    sites = client.get("/api/subscriptions").json()["sites"]
    assert {s["key"] for s in sites} == {"cn", "global"} and all(s["label"] for s in sites)

def test_sync_and_import_enqueue(client):
    sid = client.post("/api/subscriptions", json={"url": "https://makerworld.com/en/@bob/upload"}).json()["id"]
    j1 = client.post(f"/api/subscriptions/{sid}/sync").json()["job_id"]
    j2 = client.post(f"/api/subscriptions/{sid}/sync").json()["job_id"]
    assert j1 == j2                                        # dedupe
    assert client.get("/api/subscriptions").json()["items"][0]["running"] is True
    r = client.post("/api/subscriptions/import-follows", json={"site": "cn", "kinds": ["authors"]})
    assert r.status_code == 202
    bad = client.post("/api/subscriptions/import-follows", json={"site": "mars", "kinds": ["authors"]})
    assert bad.status_code == 422

def test_requires_login(anon_client):
    assert anon_client.get("/api/subscriptions").status_code == 401
```

（`anon_client` 为阶段 01 未登录 `TestClient` 夹具；若名称不同按假定表处理。）

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/subscriptions/test_api.py -q`
Expected: FAIL（404 路由不存在）

- [ ] **Step 3: 实现 `api.py`**

pydantic 请求模型：`site: SiteKey`、`kinds: list[FollowKind]`（`min_length=1`）。`/settings` 路由声明在 `/{id}` 路由之前。`counts` 用一条聚合查询（`subscription_items` LEFT JOIN `model_sources` ON site+source_model_id）计算：discovered = `removed_at IS NULL`；archived = 其中有 ModelSource；missing = discovered − archived − baseline；removed = `removed_at IS NOT NULL`。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/subscriptions -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/subscriptions/api.py makerhub/core/app.py makerhub/tests/subscriptions/test_api.py
git commit -m "feat: 订阅管理与关注导入 HTTP API"
```

---

### Task 7: 来源库查询与 API

**Files:**
- Create: `makerhub/subscriptions/source_library.py`
- Modify: `makerhub/subscriptions/api.py`
- Test: `makerhub/tests/subscriptions/test_source_library.py`

**Interfaces:**
- Consumes: `model_card(session, model) -> dict`（阶段 06 假定）；Task 1 表；Task 6 counts 查询（抽为 `service.subscription_counts(session, sub_ids: list[int]) -> dict[int, dict]`）
- Produces:
  - `def source_cards(session, *, sort: Literal["recent", "models"] = "recent") -> list[dict]`：每卡 `{subscription_id, name, kind, site, avatar_url, owner_name, counts, previews: [str], last_success_at, last_error, enabled}`；`previews` 为前 4 个已归档条目（按 `position`）的 `model_card(...)["cover_url"]`
  - `def source_models(session, sub_id: int, *, page: int = 1, page_size: int = 48, state: Literal["all", "archived", "missing", "removed"] = "all") -> dict`：`{subscription: SubscriptionOut, total, page, page_size, items: [{position, source_model_id, url, archived: bool, removed: bool, baseline: bool, model: dict | None}]}`，按 `position` 升序，removed 条目排在最后
  - `GET /api/source-library?sort=recent|models` → `{"cards": [...]}`
  - `GET /api/source-library/sources/{sub_id}?page&page_size&state` → `source_models(...)`（`page_size` 1–200）

- [ ] **Step 1: 写失败测试**

```python
from datetime import datetime, timezone
from makerhub.subscriptions import service as svc
from makerhub.subscriptions.source_library import source_cards, source_models
from makerhub.archive.pipeline import DiscoveredSource, DiscoveredItem

NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)

def seed(db, make_model_source):
    sub = svc.create_subscription(db, url="https://makerworld.com/en/@bob/collections/models", now=NOW)
    items = [DiscoveredItem(str(i), f"u{i}", i, None) for i in range(1, 7)]
    svc.apply_discovery(db, sub, DiscoveredSource(items, 6, True, "T", {}), now=NOW)
    for i in ("1", "2", "3", "4", "5"): make_model_source(site="global", source_model_id=i)
    return sub

def test_card_counts_and_previews(db_session, make_model_source):
    seed(db_session, make_model_source)
    [card] = source_cards(db_session)
    assert card["counts"]["discovered"] == 6 and card["counts"]["archived"] == 5 and card["counts"]["missing"] == 1
    assert len(card["previews"]) == 4

def test_source_models_paging_and_state(db_session, make_model_source):
    sub = seed(db_session, make_model_source)
    page = source_models(db_session, sub.id, page=2, page_size=4)
    assert page["total"] == 6 and [i["source_model_id"] for i in page["items"]] == ["5", "6"]
    missing = source_models(db_session, sub.id, state="missing")
    assert [i["source_model_id"] for i in missing["items"]] == ["6"] and missing["items"][0]["model"] is None

def test_api_routes(client):
    assert client.get("/api/source-library").json() == {"cards": []}
    assert client.get("/api/source-library/sources/999999").json()["code"] == "subscription_not_found"
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/subscriptions/test_source_library.py -q`
Expected: FAIL（`ModuleNotFoundError`）

- [ ] **Step 3: 实现**

`sort="models"` 按 discovered 降序，`recent` 按 `last_success_at desc nulls last`。软删除模型（`Model.deleted_at` 非空）视为未归档但 `model` 字段仍返回卡片并带 `deleted` 标记由 `model_card` 决定。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/subscriptions -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/subscriptions/source_library.py makerhub/subscriptions/service.py makerhub/subscriptions/api.py makerhub/tests/subscriptions/test_source_library.py
git commit -m "feat: 来源库卡片与来源模型列表 API"
```

---

### Task 8: 刷新合并纯函数（评论 / 资源差异）

**Files:**
- Create: `makerhub/refresh/merge.py`
- Test: `makerhub/tests/refresh/test_merge.py`

**Interfaces:**
- Consumes: `SourceModel`（F，仅字段 `comments/images/attachments/instances`）
- Produces:
  - `def comment_key(c: dict) -> str`（取 `id`/`commentId`/`comment_id` 第一个非空，转 str；都没有返回 `""`）
  - `def merge_comments(existing: list[dict], fresh: list[dict]) -> tuple[list[dict], int]`（返回合并列表与新增条数；新增条数 = fresh 中 key 不在 existing 的顶层评论数；无 key 的评论丢弃）
  - `@dataclass(frozen=True) class AssetIndex: image_urls: frozenset[str]; attachment_urls: frozenset[str]; instance_ids: frozenset[str]`
  - `@dataclass(frozen=True) class AssetDiff: new_images: int; new_attachments: int; new_instance_ids: tuple[str, ...]`；属性 `needs_archive: bool`（任一非零）
  - `def diff_assets(index: AssetIndex, fresh: SourceModel) -> AssetDiff`

- [ ] **Step 1: 写失败测试**

```python
from makerhub.refresh.merge import merge_comments, diff_assets, AssetIndex

def test_merge_keeps_old_and_adds_new():
    old = [{"id": 1, "text": "a", "replies": [{"id": 11}]}, {"id": 2, "text": "b"}]
    new = [{"id": 2, "text": "b2"}, {"id": 3, "text": "c"}]
    merged, added = merge_comments(old, new)
    assert [c["id"] for c in merged] == ["2", "3", "1"]          # fresh 顺序在前，旧的保留在后
    assert merged[0]["text"] == "b2" and added == 1

def test_merge_replies_union_and_empty_fresh_value_not_overwrite():
    old = [{"id": 1, "text": "a", "replies": [{"id": 11}], "replyCount": 1}]
    new = [{"id": 1, "text": "", "replies": [{"id": 12}]}]
    [c], _ = merge_comments(old, new)
    assert c["text"] == "a" and {r["id"] for r in c["replies"]} == {"11", "12"} and c["replyCount"] == 2

def test_merge_never_regresses_count():
    old = [{"id": i} for i in range(10)]
    merged, _ = merge_comments(old, [])
    assert len(merged) == 10

def test_diff_assets(make_source_model):
    idx = AssetIndex(frozenset({"https://i/1.png"}), frozenset(), frozenset({"100"}))
    fresh = make_source_model(images=[{"url": "https://i/1.png"}, {"url": "https://i/2.png"}],
                              attachments=[{"url": "https://f/a.pdf"}], instances=[{"id": 100}, {"id": 101}])
    d = diff_assets(idx, fresh)
    assert (d.new_images, d.new_attachments, d.new_instance_ids, d.needs_archive) == (1, 1, ("101",), True)
```

（`make_source_model` 夹具在 `makerhub/tests/refresh/conftest.py`，用默认值构造 `SourceModel`。）

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/refresh/test_merge.py -q`
Expected: FAIL（`ModuleNotFoundError`）

- [ ] **Step 3: 实现**

从 v0 `app/services/remote_refresh.py` 复制并清理 `_comment_key`（448）、`_comment_reply_items`、`_merge_single_comment`（485）、`_merge_comments`（505）：去掉 `copy.deepcopy` 嵌套之外的冗余拷贝，`id` 统一转 str，`replyCount` 取 `max(len(replies), old, fresh)`。URL 比较前去掉 query 串（签名 URL 会变），参考 v0 `_normalized_asset_url`（800）。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/refresh/test_merge.py -q`
Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/refresh/merge.py makerhub/tests/refresh
git commit -m "feat: 源端刷新评论合并与资源差异计算"
```

---

### Task 9: refresh_model handler、源端删除二次确认与站点限速

**Files:**
- Create: `makerhub/refresh/service.py`（本任务只放 `SiteRateLimiter`、`refresh_rate_per_minute`、`asset_index`、`existing_comments`）
- Create: `makerhub/refresh/handlers.py`
- Modify: 阶段 03 worker 的 handler 模块导入清单，加入 `makerhub.refresh.handlers`
- Test: `makerhub/tests/refresh/test_handler.py`、`makerhub/tests/refresh/test_rate_limiter.py`

**Interfaces:**
- Consumes: `fetch_source_model`（阶段 04 假定）；`plain_get_html`（C）；`NotFound`、`BrowserError`（C）；`upsert_source_model`（F）；`handler`、`enqueue`、`publish`、`JobContext`（E）；`get_site`（B）；Task 8
- Produces（`handlers.py` 需 `from makerhub.refresh.service import RATE_LIMITER, existing_comments, asset_index, refresh_rate_per_minute`，测试通过 `handlers.` 名字空间打桩）:
  - `class SiteRateLimiter: def __init__(self, *, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep); def acquire(self, site: SiteKey, per_minute: int) -> float`（返回实际等待秒数；线程安全；滑动 60 s 窗口）
  - 模块级 `RATE_LIMITER = SiteRateLimiter()`
  - `def refresh_rate_per_minute(site: SiteKey) -> int`（`max(1, get_site(site).rate_limit_per_minute // 2)`）
  - `def asset_index(session, model_id: int) -> AssetIndex`；`def existing_comments(session, model_id: int) -> list[dict]`（`Comment.payload` 列表）
  - `@handler("refresh_model", requires=("browse",)) def refresh_model_job(ctx: JobContext, job: Job) -> dict`，target `{"model_source_id": int}`；返回 `{"status": "updated", "new_comments", "new_images", "new_attachments", "new_instances"}` | `{"status": "source_deleted"}` | `{"status": "not_found_unconfirmed"}` | `{"skipped": "model_source_not_found"}`
  - 事件：`publish(session, "refresh", {"model_id", "model_source_id", "status"})`

- [ ] **Step 1: 写失败测试（限速）**

```python
from makerhub.refresh.service import SiteRateLimiter

def test_limiter_spaces_calls_per_site():
    t = [0.0]; waits = []
    lim = SiteRateLimiter(clock=lambda: t[0], sleep=lambda s: (waits.append(s), t.__setitem__(0, t[0] + s)))
    for _ in range(3): lim.acquire("cn", 2)
    assert lim.acquire("global", 2) == 0            # 站点互不影响
    assert waits == [60.0]                           # 第 3 次 cn 需等窗口滑出
```

- [ ] **Step 2: 写失败测试（handler）**

```python
from contextlib import nullcontext
from datetime import datetime, timezone
import pytest
from makerhub.refresh import handlers
from makerhub.jobs.queue import enqueue, JobContext
from makerhub.jobs.models import Job
from makerhub.library.models import ModelFile
from makerhub.browser.errors import NotFound, NetworkError, ProxyError
from makerhub.core.config import get_settings

@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(handlers.RATE_LIMITER, "acquire", lambda site, per_minute: 0.0)

def run(db, ms):
    job = enqueue(db, "refresh_model", target={"model_source_id": ms.id}, site=ms.site)
    ctx = JobContext(session_factory=lambda: nullcontext(db), gateway=object(), settings=get_settings())
    return handlers.refresh_model_job(ctx, job)

def test_updates_comments_and_enqueues_archive_for_new_instance(db_session, make_model_source, make_source_model, monkeypatch):
    ms = make_model_source(site="cn", source_model_id="7", comments=[{"id": 1}], instances=[{"id": 100}])
    fresh = make_source_model(site="cn", source_model_id="7", comments=[{"id": 2}], instances=[{"id": 100}, {"id": 101}])
    monkeypatch.setattr(handlers, "fetch_source_model", lambda gw, site, sid: fresh)
    files_before = [(f.id, f.sha256, f.state) for f in db_session.query(ModelFile).all()]
    out = run(db_session, ms)
    assert out["status"] == "updated" and out["new_comments"] == 1 and out["new_instances"] == 1
    assert len(handlers.existing_comments(db_session, ms.model_id)) == 2
    assert [(f.id, f.sha256, f.state) for f in db_session.query(ModelFile).all()] == files_before
    arch = db_session.query(Job).filter(Job.kind == "archive_model").one()
    assert arch.dedupe_key == "archive_model:cn:7"
    assert ms.last_refreshed_at is not None and ms.refresh_error_code is None

def test_confirmed_not_found_marks_deleted(db_session, make_model_source, monkeypatch):
    ms = make_model_source(site="cn", source_model_id="8")
    monkeypatch.setattr(handlers, "fetch_source_model", lambda *a: (_ for _ in ()).throw(NotFound("gone")))
    monkeypatch.setattr(handlers, "plain_get_html", lambda *a: (_ for _ in ()).throw(NotFound("gone")))
    assert run(db_session, ms) == {"status": "source_deleted"}
    assert ms.source_deleted_at is not None

def test_not_found_confirm_network_error_does_not_mark_deleted(db_session, make_model_source, monkeypatch):
    ms = make_model_source(site="cn", source_model_id="9")
    monkeypatch.setattr(handlers, "fetch_source_model", lambda *a: (_ for _ in ()).throw(NotFound("gone")))
    monkeypatch.setattr(handlers, "plain_get_html", lambda *a: (_ for _ in ()).throw(NetworkError("reset")))
    with pytest.raises(NetworkError): run(db_session, ms)
    assert ms.source_deleted_at is None and ms.refresh_error_code == "network_error"

def test_not_found_but_page_alive_is_unconfirmed(db_session, make_model_source, monkeypatch):
    ms = make_model_source(site="cn", source_model_id="10")
    monkeypatch.setattr(handlers, "fetch_source_model", lambda *a: (_ for _ in ()).throw(NotFound("api")))
    monkeypatch.setattr(handlers, "plain_get_html", lambda *a: object())
    assert run(db_session, ms) == {"status": "not_found_unconfirmed"}
    assert ms.source_deleted_at is None and ms.refresh_error_code == "not_found_unconfirmed"

def test_proxy_error_propagates_and_recorded(db_session, make_model_source, monkeypatch):
    ms = make_model_source(site="global", source_model_id="11")
    monkeypatch.setattr(handlers, "fetch_source_model", lambda *a: (_ for _ in ()).throw(ProxyError("down")))
    with pytest.raises(ProxyError): run(db_session, ms)
    assert ms.refresh_error_code == "proxy_error" and ms.source_deleted_at is None

def test_success_clears_source_deleted(db_session, make_model_source, make_source_model, monkeypatch):
    ms = make_model_source(site="cn", source_model_id="12")
    ms.source_deleted_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(handlers, "fetch_source_model", lambda *a: make_source_model(site="cn", source_model_id="12"))
    assert run(db_session, ms)["status"] == "updated" and ms.source_deleted_at is None
```

（`make_model_source` 需支持 `comments=`、`instances=` 关键字并为每个 instance 写一条 `present` 的 `ModelFile`，在 Task 3 的 conftest 中扩展。）

- [ ] **Step 3: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/refresh/test_handler.py makerhub/tests/refresh/test_rate_limiter.py -q`
Expected: FAIL（`ModuleNotFoundError`）

- [ ] **Step 4: 实现**

handler 流程（错误分支由测试固定，顺序如下）：

```python
ms = session.get(ModelSource, target["model_source_id"]) or return {"skipped": "model_source_not_found"}
RATE_LIMITER.acquire(ms.site, refresh_rate_per_minute(ms.site))
try:
    fresh = fetch_source_model(ctx.gateway, ms.site, ms.source_model_id)
except NotFound:
    try:
        plain_get_html(ms.site, ms.url)            # 二次确认（再占一次限速配额）
    except NotFound:
        ms.source_deleted_at = now; ms.last_refreshed_at = now; ms.refresh_error_code = None
        publish(...); return {"status": "source_deleted"}
    except BrowserError as e:
        记录 ms.refresh_error_code = e.code（独立事务）; raise
    ms.refresh_error_code = "not_found_unconfirmed"; ms.last_refreshed_at = now
    return {"status": "not_found_unconfirmed"}
except BrowserError as e:
    记录 ms.refresh_error_code = e.code（独立事务）; raise
diff = diff_assets(asset_index(session, ms.model_id), fresh)
fresh.comments, added = merge_comments(existing_comments(session, ms.model_id), fresh.comments)
upsert_source_model(session, fresh)
ms.source_deleted_at = None; ms.last_refreshed_at = now; ms.refresh_error_code = None
if diff.needs_archive: enqueue(session, "archive_model", target={"url": ms.url, "source_model_id": ms.source_model_id},
                               site=ms.site, priority=0, dedupe_key=f"archive_model:{ms.site}:{ms.source_model_id}")
publish(...); return {...计数}
```

`SiteRateLimiter` 用 `dict[site, deque[float]]` + `threading.Lock`，窗口内已有 `per_minute` 次时 sleep 到最早一次 +60 s（锁外 sleep，醒后重试）。`existing_comments`/`asset_index` 只读 ORM，不改 `model_files`。

- [ ] **Step 5: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/refresh -q`
Expected: 全部 PASS

- [ ] **Step 6: Commit**

```bash
git add makerhub/refresh/service.py makerhub/refresh/handlers.py makerhub/tests/refresh makerhub/tests/subscriptions/conftest.py makerhub/jobs/worker.py
git commit -m "feat: 源端刷新 handler、删除二次确认与站点限速"
```

---

### Task 10: 刷新候选、批量入队、调度 tick 与刷新 API

**Files:**
- Modify: `makerhub/refresh/service.py`
- Create: `makerhub/refresh/api.py`
- Modify: `makerhub/core/app.py`（加入 `makerhub.refresh.api.router`）、`makerhub/__main__.py`（`ticks` 追加 `run_refresh_tick`）
- Test: `makerhub/tests/refresh/test_service.py`、`makerhub/tests/refresh/test_api.py`

**Interfaces:**
- Consumes: Task 5 `Tick` 约定；Task 2 `validate_cron`、`next_run_after`；`enqueue`、`Job`（E）；`get_setting/set_setting`（A）
- Produces:
  - `@dataclass class RefreshConfig: enabled: bool = True; cron: str = "0 0 * * *"; batch_size: int = 200`
  - `def get_refresh_config(session) -> RefreshConfig`；`def save_refresh_config(session, cfg: RefreshConfig, *, now: datetime) -> RefreshConfig`（校验 cron；`1 <= batch_size <= 5000` 否则 `MakerHubError(code="invalid_batch_size", 422)`；重算 `refresh.next_run_at`，disabled 时删为 None）
  - `def pick_refresh_candidates(session, limit: int) -> list[ModelSource]`：`source_deleted_at IS NULL`、所属 `Model.deleted_at IS NULL`、无活跃 `refresh_model:{id}` job；排序 `last_refreshed_at ASC NULLS FIRST, id ASC`
  - `def enqueue_refresh_batch(session, *, limit: int, priority: int = -10) -> int`
  - `def enqueue_model_refresh(session, model_id: int) -> list[int]`（该模型全部 `ModelSource`，含已标删除的，priority 5，返回 job id）
  - `def run_refresh_tick(session, now: datetime) -> int`（enabled 且 `refresh.next_run_at <= now` 时 `enqueue_refresh_batch(limit=batch_size)` 并从 now 重算下次时间；首次无 `next_run_at` 时只写入下次时间不入队）
  - API（`require_user`）：
    - `GET /api/source-refresh` → `{"config": {...}, "next_run_at": str|None, "counts": {"queued", "running", "blocked", "failed_24h", "deleted_total"}, "recent": [{job_id, model_id, title, site, state, result, last_error_code, updated_at}]}`（recent 取最近 50 个 `refresh_model` job）
    - `PUT /api/source-refresh/config` body `RefreshConfig` → `{"config", "next_run_at"}`
    - `POST /api/source-refresh/run` → 202 `{"enqueued": int}`（用 `batch_size`，priority -10）
    - `POST /api/source-refresh/models/{model_id}` → 202 `{"job_ids": [int]}`；模型无 MakerWorld 来源 → 404 `refresh_no_source`

- [ ] **Step 1: 写失败测试（service）**

```python
from datetime import datetime, timezone, timedelta
from makerhub.refresh import service as rs
from makerhub.jobs.models import Job

NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)

def test_candidates_order_and_exclusions(db_session, make_model_source):
    a = make_model_source(site="cn", source_model_id="1"); a.last_refreshed_at = NOW
    b = make_model_source(site="cn", source_model_id="2")                      # 从未刷新，优先
    c = make_model_source(site="cn", source_model_id="3"); c.source_deleted_at = NOW
    d = make_model_source(site="cn", source_model_id="4", soft_deleted=True)
    assert [m.id for m in rs.pick_refresh_candidates(db_session, 10)] == [b.id, a.id]

def test_batch_dedupes_and_priority(db_session, make_model_source):
    for i in range(3): make_model_source(site="global", source_model_id=str(i))
    assert rs.enqueue_refresh_batch(db_session, limit=2) == 2
    assert rs.enqueue_refresh_batch(db_session, limit=10) == 1
    assert {j.priority for j in db_session.query(Job).filter(Job.kind == "refresh_model")} == {-10}

def test_tick_first_run_only_schedules(db_session, make_model_source):
    make_model_source(site="cn", source_model_id="1")
    assert rs.run_refresh_tick(db_session, NOW) == 0
    assert rs.run_refresh_tick(db_session, NOW + timedelta(days=1, minutes=1)) == 1

def test_config_validation(db_session):
    import pytest
    from makerhub.core.errors import MakerHubError
    with pytest.raises(MakerHubError) as e:
        rs.save_refresh_config(db_session, rs.RefreshConfig(batch_size=0), now=NOW)
    assert e.value.code == "invalid_batch_size"
    cfg = rs.save_refresh_config(db_session, rs.RefreshConfig(enabled=False), now=NOW)
    assert rs.get_refresh_config(db_session).enabled is False
```

- [ ] **Step 2: 写失败测试（API）**

```python
def test_source_refresh_api(client, make_model_source):
    ms = make_model_source(site="cn", source_model_id="1")
    body = client.get("/api/source-refresh").json()
    assert body["config"] == {"enabled": True, "cron": "0 0 * * *", "batch_size": 200}
    assert client.post("/api/source-refresh/run").json() == {"enqueued": 1}
    r = client.post(f"/api/source-refresh/models/{ms.model_id}")
    assert r.status_code == 202 and len(r.json()["job_ids"]) == 1
    assert client.get("/api/source-refresh").json()["counts"]["queued"] == 1     # 同一 dedupe_key
    bad = client.put("/api/source-refresh/config", json={"enabled": True, "cron": "* * * * *", "batch_size": 200})
    assert bad.status_code == 422 and bad.json()["code"] == "invalid_cron"
```

- [ ] **Step 3: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/refresh/test_service.py makerhub/tests/refresh/test_api.py -q`
Expected: FAIL（`AttributeError` / 404）

- [ ] **Step 4: 实现**

注意：手动单模型刷新与批量刷新共用 `refresh_model:{id}` dedupe key，若已有 queued 的批量 job 则 `enqueue` 返回已有 job（优先级不提升，接受）。`run_refresh_tick` 与 `run_due_subscriptions` 同样从 now 重算、不补跑。

- [ ] **Step 5: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/refresh -q`
Expected: 全部 PASS

- [ ] **Step 6: Commit**

```bash
git add makerhub/refresh makerhub/core/app.py makerhub/__main__.py makerhub/tests/refresh
git commit -m "feat: 源端刷新候选、定时批量入队与刷新 API"
```

---

### Task 11: 前端订阅管理页（含表单、cron、关注导入）

**Files:**
- Create: `webui/src/api/subscriptions.js`
- Create: `webui/src/components/CronField.vue`、`webui/src/components/SubscriptionFormDialog.vue`、`webui/src/components/FollowImportPanel.vue`
- Create: `webui/src/pages/SubscriptionsManagePage.vue`
- Modify: `webui/src/router.js`（`/subscriptions/manage`）
- Test: `webui/src/components/CronField.spec.js`、`webui/src/pages/SubscriptionsManagePage.spec.js`

**Interfaces:**
- Consumes: Task 6 API；`apiRequest`（阶段 01 假定）；`subscribeEvents`（阶段 03 SSE 客户端，topic `subscriptions`）
- Produces:
  - `api/subscriptions.js`：`listSubscriptions()`、`createSubscription(body)`、`updateSubscription(id, body)`、`deleteSubscription(id)`、`syncSubscription(id)`、`importFollows(site, kinds)`、`getSubscriptionDefaults()`、`saveSubscriptionDefaults(body)`、`listSourceCards(sort)`、`listSourceModels(id, {page, pageSize, state})`（路径与方法同 Task 6/7）
  - `CronField.vue`：props `modelValue: string`；emits `update:modelValue`；预设 `[{label:"每 6 小时", value:"0 */6 * * *"}, {label:"每天 03:00", value:"0 3 * * *"}, {label:"每周一 03:00", value:"0 3 * * 1"}]` + 自定义输入
  - `SubscriptionFormDialog.vue`：props `open: boolean`、`subscription: object | null`（null = 新建）、`defaults: object`；emits `saved(subscription)`、`close`；提交错误显示 `error.code` 对应文案（`subscription_duplicate` → 「该来源已订阅」，`subscription_url_unsupported` → 「不支持的链接，请粘贴作者主页、收藏夹或合集链接」，`invalid_cron` → 「cron 无效或间隔小于 30 分钟」）
  - `FollowImportPanel.vue`：props `sites: Array<{key,label}>`；emits `imported(jobId)`；每站点三项复选（关注作者 / 默认收藏夹 / 关注合集）+ 导入按钮
  - `SubscriptionsManagePage.vue`：表格列 名称 / 类型 / 站点 / cron / 状态（running 或 last_error.message）/ 已归档/发现 / 下次运行 / 操作（同步、编辑、启停、删除，删除需二次确认）

- [ ] **Step 1: 写失败测试**

```js
// CronField.spec.js
import { mount } from "@vue/test-utils";
import CronField from "./CronField.vue";
test("选择预设 emit cron", async () => {
  const w = mount(CronField, { props: { modelValue: "0 */6 * * *" } });
  await w.get("select").setValue("0 3 * * *");
  expect(w.emitted("update:modelValue")[0]).toEqual(["0 3 * * *"]);
});

// SubscriptionsManagePage.spec.js
import { mount, flushPromises } from "@vue/test-utils";
import { vi } from "vitest";
vi.mock("../api/client.js", () => ({ apiRequest: vi.fn() }));
import { apiRequest } from "../api/client.js";
import Page from "./SubscriptionsManagePage.vue";
const SITES = [{ key: "cn", label: "国内站" }, { key: "global", label: "国际站" }];
const sub = { id: 1, name: "Bob 作者订阅", kind: "author", site: "global", cron: "0 */6 * * *", enabled: true,
  running: false, last_error: { code: "proxy_error", message: "代理连接失败" },
  counts: { discovered: 6, archived: 5, missing: 1, removed: 0, expected_total: 6 }, next_run_at: null };
beforeEach(() => apiRequest.mockReset());
test("列表显示类型化错误并可手动同步", async () => {
  apiRequest.mockResolvedValueOnce({ items: [sub], defaults: { cron: "0 */6 * * *", enabled: true, initialize_from_source: true }, sites: SITES });
  const w = mount(Page, { global: { stubs: ["RouterLink"] } });
  await flushPromises();
  expect(w.text()).toContain("代理连接失败");
  expect(w.text()).toContain("5/6");
  apiRequest.mockResolvedValueOnce({ job_id: 9 });
  await w.get("[data-test=sync-1]").trigger("click");
  expect(apiRequest).toHaveBeenLastCalledWith("/api/subscriptions/1/sync", { method: "POST" });
});
test("重复订阅显示中文提示", async () => {
  apiRequest.mockResolvedValueOnce({ items: [], defaults: {}, sites: SITES });
  const w = mount(Page, { global: { stubs: ["RouterLink"] } }); await flushPromises();
  await w.get("[data-test=new-subscription]").trigger("click");
  await w.get("[data-test=url-input]").setValue("https://makerworld.com/@bob");
  apiRequest.mockRejectedValueOnce(Object.assign(new Error("dup"), { code: "subscription_duplicate" }));
  await w.get("[data-test=submit]").trigger("submit"); await flushPromises();
  expect(w.text()).toContain("该来源已订阅");
});
test("关注导入调用接口", async () => {
  apiRequest.mockResolvedValueOnce({ items: [], defaults: {}, sites: SITES });
  const w = mount(Page, { global: { stubs: ["RouterLink"] } }); await flushPromises();
  apiRequest.mockResolvedValueOnce({ job_id: 3 });
  await w.get("[data-test=import-cn]").trigger("click");
  expect(apiRequest).toHaveBeenLastCalledWith("/api/subscriptions/import-follows",
    { method: "POST", body: { site: "cn", kinds: ["authors", "favorites", "collections"] } });
});
```

- [ ] **Step 2: 运行确认失败**

Run: `npm --prefix webui test -- CronField SubscriptionsManagePage`
Expected: FAIL（组件文件不存在）

- [ ] **Step 3: 实现组件与页面**

布局参考 v0 `frontend/src/pages/SubscriptionsManagePage.vue` 与 `frontend/src/components/CronField.vue`，样式只用 `docs/UI_DESIGN_SYSTEM.md` 已有 token（紧凑表格、6/8px 圆角、无渐变/emoji）。页面挂载时 `subscribeEvents(["subscriptions"], reload)`，卸载时取消订阅。站点列表取 `GET /api/subscriptions` 响应的 `sites` 传给 `FollowImportPanel`（按钮 `data-test=import-{key}`）；时间按 `Asia/Shanghai` 展示。

- [ ] **Step 4: 运行确认通过**

Run: `npm --prefix webui test -- CronField SubscriptionsManagePage && npm --prefix webui run build`
Expected: 测试 PASS；构建成功

- [ ] **Step 5: Commit**

```bash
git add webui/src/api/subscriptions.js webui/src/components/CronField* webui/src/components/SubscriptionFormDialog.vue webui/src/components/FollowImportPanel.vue webui/src/pages/SubscriptionsManagePage* webui/src/router.js
git commit -m "feat: 前端订阅管理页与关注导入"
```

---

### Task 12: 前端来源库页与来源模型页

**Files:**
- Create: `webui/src/components/SourceCard.vue`、`webui/src/pages/SourceLibraryPage.vue`、`webui/src/pages/SourceModelsPage.vue`
- Modify: `webui/src/router.js`（`/subscriptions` → `SourceLibraryPage`，`/subscriptions/sources/:id` → `SourceModelsPage`）、导航壳加入「订阅」入口
- Test: `webui/src/components/SourceCard.spec.js`、`webui/src/pages/SourceModelsPage.spec.js`

**Interfaces:**
- Consumes: Task 11 `listSourceCards`、`listSourceModels`、`syncSubscription`；阶段 06 `ModelCard.vue`（prop `model`）
- Produces:
  - `SourceCard.vue`：props `card: object`（Task 7 卡片结构）；emits `open(subscriptionId)`、`sync(subscriptionId)`；显示名称、站点标签、类型（作者/收藏夹/合集）、`archived/discovered`、最多 4 张预览、`last_error.message`
  - `SourceLibraryPage.vue`：排序切换 `recent|models`，网格渲染 `SourceCard`，顶部链接「订阅管理」→ `/subscriptions/manage`
  - `SourceModelsPage.vue`：路由参数 `id`；筛选 `all|archived|missing|removed`；分页 48；已归档条目渲染 `ModelCard`，未归档条目渲染占位行（源链接 + 「等待归档」），removed 条目标「已从来源移除」（**不是**源端删除）

- [ ] **Step 1: 写失败测试**

```js
// SourceCard.spec.js
import { mount } from "@vue/test-utils";
import SourceCard from "./SourceCard.vue";
const card = { subscription_id: 4, name: "Bob的收藏夹", kind: "favorites", site: "global",
  counts: { discovered: 6, archived: 5, missing: 1, removed: 0, expected_total: 6 },
  previews: ["/a.jpg", "/b.jpg", "/c.jpg", "/d.jpg"], last_error: null, enabled: true };
test("渲染计数与预览并 emit open", async () => {
  const w = mount(SourceCard, { props: { card } });
  expect(w.text()).toContain("收藏夹"); expect(w.text()).toContain("5/6");
  expect(w.findAll("img")).toHaveLength(4);
  await w.trigger("click");
  expect(w.emitted("open")[0]).toEqual([4]);
});

// SourceModelsPage.spec.js
import { mount, flushPromises } from "@vue/test-utils";
import { vi } from "vitest";
vi.mock("../api/client.js", () => ({ apiRequest: vi.fn() }));
vi.mock("vue-router", () => ({ useRoute: () => ({ params: { id: "4" } }) }));
import { apiRequest } from "../api/client.js";
import Page from "./SourceModelsPage.vue";
test("按状态筛选请求接口且移除条目不显示为源端删除", async () => {
  apiRequest.mockResolvedValue({ subscription: { id: 4, name: "Bob" }, total: 1, page: 1, page_size: 48,
    items: [{ position: 0, source_model_id: "6", url: "https://makerworld.com/en/models/6", archived: false, removed: true, baseline: false, model: null }] });
  const w = mount(Page, { global: { stubs: ["ModelCard", "RouterLink"] } }); await flushPromises();
  expect(apiRequest).toHaveBeenCalledWith("/api/source-library/sources/4?page=1&page_size=48&state=all", expect.anything());
  expect(w.text()).toContain("已从来源移除"); expect(w.text()).not.toContain("源端删除");
  await w.get("[data-test=state-missing]").trigger("click");
  expect(apiRequest).toHaveBeenLastCalledWith("/api/source-library/sources/4?page=1&page_size=48&state=missing", expect.anything());
});
```

- [ ] **Step 2: 运行确认失败**

Run: `npm --prefix webui test -- SourceCard SourceModelsPage`
Expected: FAIL（组件不存在）

- [ ] **Step 3: 实现**

布局参考 v0 `frontend/src/pages/SubscriptionsPage.vue` 与 `frontend/src/components/SourceLibraryCard.vue`；`listSourceModels` 第二参数传 `{ signal }`（对应断言中的 `expect.anything()`）。页面订阅 SSE topic `subscriptions` 刷新卡片。

- [ ] **Step 4: 运行确认通过**

Run: `npm --prefix webui test -- SourceCard SourceModelsPage && npm --prefix webui run build`
Expected: PASS；构建成功

- [ ] **Step 5: Commit**

```bash
git add webui/src/components/SourceCard* webui/src/pages/SourceLibraryPage.vue webui/src/pages/SourceModelsPage* webui/src/router.js webui/src/components
git commit -m "feat: 前端来源库与来源模型列表页"
```

---

### Task 13: 前端源端刷新页与模型详情「刷新源端」入口

**Files:**
- Create: `webui/src/api/refresh.js`、`webui/src/pages/RefreshPage.vue`
- Modify: `webui/src/router.js`（`/refresh`）、导航壳加入「源端刷新」；阶段 06 模型详情页操作区加按钮「刷新源端」
- Test: `webui/src/pages/RefreshPage.spec.js`

**Interfaces:**
- Consumes: Task 10 API；Task 11 `CronField.vue`；SSE topic `refresh`
- Produces:
  - `api/refresh.js`：`getRefreshOverview()` → `GET /api/source-refresh`；`saveRefreshConfig(cfg)` → `PUT /api/source-refresh/config`；`runRefresh()` → `POST /api/source-refresh/run`；`refreshModel(modelId)` → `POST /api/source-refresh/models/{modelId}`
  - `RefreshPage.vue`：配置区（启用开关、`CronField`、批量数量 1–5000）、统计卡（排队/运行/阻塞/24h 失败/源端已删除）、「立即刷新一批」按钮、最近任务表（标题、站点、状态、结果摘要或 `last_error_code` 文案、更新时间）

- [ ] **Step 1: 写失败测试**

```js
import { mount, flushPromises } from "@vue/test-utils";
import { vi } from "vitest";
vi.mock("../api/client.js", () => ({ apiRequest: vi.fn() }));
import { apiRequest } from "../api/client.js";
import Page from "./RefreshPage.vue";
const overview = { config: { enabled: true, cron: "0 0 * * *", batch_size: 200 }, next_run_at: "2026-12-10T16:00:00Z",
  counts: { queued: 3, running: 1, blocked: 2, failed_24h: 0, deleted_total: 7 },
  recent: [{ job_id: 1, model_id: 5, title: "Benchy", site: "cn", state: "succeeded",
             result: { status: "source_deleted" }, last_error_code: null, updated_at: "2026-12-10T00:00:00Z" }] };
beforeEach(() => apiRequest.mockReset());
test("显示统计、源端删除结果与下次运行（上海时区）", async () => {
  apiRequest.mockResolvedValueOnce(overview);
  const w = mount(Page, { global: { stubs: ["RouterLink"] } }); await flushPromises();
  expect(w.get("[data-test=count-blocked]").text()).toContain("2");
  expect(w.text()).toContain("源端已删除"); expect(w.text()).toContain("12-11 00:00");
});
test("保存配置与立即刷新", async () => {
  apiRequest.mockResolvedValueOnce(overview);
  const w = mount(Page, { global: { stubs: ["RouterLink"] } }); await flushPromises();
  apiRequest.mockResolvedValueOnce({ enqueued: 200 });
  await w.get("[data-test=run-now]").trigger("click");
  expect(apiRequest).toHaveBeenLastCalledWith("/api/source-refresh/run", { method: "POST" });
  await w.get("[data-test=batch-size]").setValue("500");
  apiRequest.mockResolvedValueOnce({ config: { ...overview.config, batch_size: 500 }, next_run_at: null });
  await w.get("[data-test=save-config]").trigger("click");
  expect(apiRequest).toHaveBeenLastCalledWith("/api/source-refresh/config",
    { method: "PUT", body: { enabled: true, cron: "0 0 * * *", batch_size: 500 } });
});
```

- [ ] **Step 2: 运行确认失败**

Run: `npm --prefix webui test -- RefreshPage`
Expected: FAIL（组件不存在）

- [ ] **Step 3: 实现**

结果文案映射：`updated` → 「已更新（+N 评论 / +N 附件 / +N 实例）」，`source_deleted` → 「源端已删除」，`not_found_unconfirmed` → 「源端返回 404，未确认，下轮重查」；错误码沿用阶段 03 任务页的类型化错误文案组件（无则直接显示 `last_error_code`）。布局参考 v0 `frontend/src/pages/RemoteRefreshPage.vue`，去掉 batch manifest / 慢模型统计等 v0 专有区块。模型详情按钮调用 `refreshModel(id)` 后 toast「已加入刷新队列」。

- [ ] **Step 4: 运行确认通过**

Run: `npm --prefix webui test -- RefreshPage && npm --prefix webui run build`
Expected: PASS；构建成功

- [ ] **Step 5: Commit**

```bash
git add webui/src/api/refresh.js webui/src/pages/RefreshPage* webui/src/router.js webui/src/pages webui/src/components
git commit -m "feat: 前端源端刷新页与模型详情刷新入口"
```

---

### Task 14: 阶段验收：全量测试、行数与禁用分支检查

**Files:**
- Modify: 无新增功能文件；仅修复本步骤发现的问题

**Interfaces:**
- Consumes: 本阶段全部产出与阶段 01–06 测试
- Produces: 阶段 07 完成状态

- [ ] **Step 1: 后端全量测试（含之前阶段）**

Run: `.venv-v1/bin/pytest makerhub -q`
Expected: 全部 PASS，0 failed / 0 error

- [ ] **Step 2: 前端全量测试与构建**

Run: `npm --prefix webui test && npm --prefix webui run build`
Expected: 全部 PASS；构建成功

- [ ] **Step 3: 迁移可升降级**

Run: `.venv-v1/bin/alembic -c makerhub/alembic.ini downgrade -1 && .venv-v1/bin/alembic -c makerhub/alembic.ini upgrade head`
Expected: 无报错

- [ ] **Step 4: 约束检查**

Run: `find makerhub/subscriptions makerhub/refresh makerhub/tests/subscriptions makerhub/tests/refresh webui/src -name '*.py' -o -name '*.vue' -o -name '*.js' | xargs wc -l | awk '$1>800 && $2!="总计" && $2!="total"'`
Expected: 无输出

Run: `grep -rnE "== ?['\"](cn|global)['\"]" makerhub/subscriptions makerhub/refresh`
Expected: 无输出（测试目录不在范围内）

Run: `grep -rniE "cookie|token" makerhub/subscriptions makerhub/refresh --include=*.py | grep -i log_event`
Expected: 无输出

- [ ] **Step 5: Commit（仅当前几步有修复）**

```bash
git add -A makerhub webui
git commit -m "test: 阶段 07 订阅与源端刷新验收修复"
```

---

## Self-Review 记录

1. **Spec 覆盖**：订阅 CRUD（Task 2、6）；定时同步（Task 3、5）；关注作者/默认收藏夹/关注合集导入（Task 4、6、11）；来源卡/来源库（Task 7、12）；源端刷新评论/附件/实例（Task 8、9）、源端删除状态写 `model_sources`（Task 9）；优先级与每站点限速（Global Constraints + Task 9、10）；门禁熔断依赖 `requires=("browse",)` 交给阶段 03（Task 3、9）；类型化错误展示（Task 3 记录、Task 6 输出、Task 11/13 展示）；SSE（Task 3/9 publish，Task 11–13 订阅）；不写 `meta.json`、无 JSON blob 状态（全部关系表 + settings 键值）。无遗漏。
2. **步骤扫描**：已删除「处理边界」类空话；每个代码步骤给出签名与决定性数值（30 分钟、200/5000、priority、dedupe key、半速率）；仅为 `apply_discovery` 与 `refresh_model_job` 给出算法要点。
3. **类型一致性**：`SubscriptionKind`、`FollowKind`、`SourceRef`、`SyncOutcome`、`AssetIndex/AssetDiff`、`RefreshConfig`、dedupe key 字符串、`archive_model` target 在 Task 3/9/10 一致；`make_model_source` 夹具在 Task 3 定义、Task 9 扩展、Task 7/10 复用。
4. **Review Focus**：五项均已在对应任务加测试（Task 2、3、5、9）。
5. **比例**：代码块以测试断言为主，实现只给签名与要点。
