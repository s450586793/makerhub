# MakerHub v1 阶段 03：任务队列与事件（jobs-events）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 交付 Postgres 关系表任务队列（`SKIP LOCKED` 领取、按错误类型重试/熔断/阻塞、`unblock` 恢复、崩溃回收）、线程池 worker、`job_events` + `LISTEN/NOTIFY` 驱动的 SSE，以及任务页（列表/筛选/取消/重试/详情）。

**Architecture:** 配合总计划 `2026-12-10-makerhub-v1-00-master.md` 执行，本阶段对外产出接口 E，消费接口 A（core）、B（sites）、C（browser 错误）、D（accounts 门禁）。所有状态迁移都是 `queue.py` 里的条件 `UPDATE`（`WHERE state=... AND locked_by=...`），状态迁移和 `events.publish()` 在同一事务；worker 只负责领取 → 门禁预检 → 调 handler → 按 `retry.decide()` 落库。SSE 进程内只有一个 `LISTEN makerhub_events` 线程，事件本体始终从 `job_events` 表读取，所以断线重连靠 `Last-Event-ID` 补发，不会丢事件。

**Tech Stack:** Python 3.12、FastAPI（`StreamingResponse`）、SQLAlchemy 2.0 + Alembic、psycopg 3（`LISTEN`/`pg_notify`）、`concurrent.futures.ThreadPoolExecutor`；Vue 3 + vitest + @vue/test-utils；测试 pytest + `pgserver`。

**Spec:** [docs/superpowers/specs/2026-12-10-makerhub-v1-rewrite-design.md](../specs/2026-12-10-makerhub-v1-rewrite-design.md)（§5.4 门禁熔断、§5.6 任务队列、§5.9 前端）

## Global Constraints

- 所有工作在 `v1` 分支；`app/`、`frontend/`、`tests/`（v0）只读，只能从中复制代码。
- 单文件 ≤ 800 行（含测试文件）。
- 业务代码禁止 `if site == "cn"` / `== "global"`；站点合法性只能用 `all_sites()` 判断，站点名称只能来自 `get_site(key).label`。
- 禁止任何自动解验证码/自动点击人机验证逻辑。
- 禁止把错误兜底成笼统消息；所有对外错误带 `code`（`MakerHubError.to_dict()` → `{"code","message","detail"}`）。
- 禁止新增 JSON blob 形式的运行状态表；job 状态全部是 `jobs` 表的列。
- 日志、API 响应、SSE、`job_events.payload` 不得含明文 Cookie、Token、分享码、签名 URL 查询串、公网地址；统一经 `makerhub.core.redact.redact()`。
- 时间存 UTC `timestamptz`，前端按 `Asia/Shanghai` 展示。
- `state` 取值固定：`queued → running → succeeded | failed | blocked | cancelled`；`blocked` 必带 `blocked_by`（门禁 key `f"{site}:{kind}"` 或额度 key）。
- 出队必须 `SELECT ... FOR UPDATE SKIP LOCKED`；`NetworkError`/`RateLimited` 退避重试，`NotFound` 直接终止，`VerificationRequired` 转 `blocked` 并熔断门禁。
- kinds 固定：`archive_model`、`discover_batch`、`download_3mf`、`sync_subscription`、`refresh_model`、`organize_local`、`render_preview`。
- UI 遵循 `AGENTS.md` 与 `docs/UI_DESIGN_SYSTEM.md`：深色紧凑工作台，light/dark/auto，6/8px 圆角，无渐变/玻璃拟态/emoji 图标。
- Commit 用中文 `类型: 描述`；本阶段命令：后端 `.venv-v1/bin/pytest makerhub -q`，前端 `npm --prefix webui test`、`npm --prefix webui run build`。

## Review Focus

- **同一模型被重复提交**（用户连点、订阅同步与手动归档同时入队）：同一 `dedupe_key` 在活跃状态只存在一条 job，并发入队也只产生一条 → Task 3 `test_enqueue_concurrent_same_dedupe_key_creates_one`。
- **用户在 job 运行中点取消**：运行结果被丢弃，job 不会被写回 `succeeded`；handler 下一次汇报进度时被中止 → Task 7 `test_cancel_during_run_discards_result`、`test_progress_raises_job_cancelled_after_cancel`。
- **门禁恢复与阻塞的竞态**（`mark_ok` 的 `unblock` 先提交，另一 worker 的 `block_job` 后提交）：job 不得永久卡在 blocked，维护循环 30s 内复检门禁并放回队列 → Task 5 `test_sweep_blocked_requeues_when_gate_open`。
- **错误详情里带签名 URL / Cookie**：任务列表 API、SSE、`job_events` 中都看不到敏感串 → Task 2 `test_publish_redacts_payload`、Task 3 `test_job_to_dict_redacts_signed_url`。
- **SSE 断线重连**（NAS 网络抖动、浏览器休眠）：带 `Last-Event-ID` 重连后补发断线期间的事件，不丢、不重放更早的 → Task 9 `test_stream_resumes_after_last_id`。

---

## 文件结构

| 文件 | 职责 |
|---|---|
| `makerhub/jobs/__init__.py` | 重新导出接口 E：`JobKind, JobState, Job, enqueue, unblock, cancel, handler, JobContext, run_worker, decide, Decision, publish` |
| `makerhub/jobs/models.py` | `Job`、`JobEvent` ORM，`JOB_KINDS`、`ACTIVE_STATES` 常量 |
| `makerhub/alembic/versions/0003_jobs_events.py` | 建 `jobs`、`job_events` 表与索引 |
| `makerhub/jobs/events.py` | `publish`、`events_after`、`latest_event_id`、`prune_events`、`format_sse`、`EventHub`、`sse_stream` |
| `makerhub/jobs/queue.py` | 入队/取消/重试、领取、终结、心跳、回收、`unblock`、`sweep_blocked`、`job_to_dict`、模块错误类 |
| `makerhub/jobs/retry.py` | `Decision`、`decide`、`backoff_s` |
| `makerhub/jobs/worker.py` | `handler` 注册、`JobContext`、`JobCancelled`、`execute_claimed`、`run_once`、`run_worker`、`HANDLER_MODULES` |
| `makerhub/jobs/api.py` | `router`：`/api/jobs*`、`/api/events` |
| `makerhub/tests/jobs/conftest.py` + `test_*.py` | 本阶段后端测试 |
| `webui/src/api/jobs.js`、`webui/src/stores/events.js` | 任务 API 封装、共享 EventSource |
| `webui/src/components/jobs/*` | `JobStateBadge.vue`、`JobErrorReason.vue`、`JobTable.vue`、`JobDetailPanel.vue`、`errorReasons.js`、`format.js` |
| `webui/src/pages/TasksPage.vue` | 任务页 |

**前置假设（来自阶段 01/02，执行前核对）：**
- 阶段 01 根 `makerhub/tests/conftest.py` 在 session 级启动 `pgserver`、设置 `MAKERHUB_DATABASE_URL` 并 `alembic upgrade head`，因此测试中 `session_scope()` 直连测试库、真实提交。
- 阶段 01 提供未登录 `TestClient` 夹具与已登录夹具；本计划记为 `client` / `auth_client`，名称不同时在 `makerhub/tests/jobs/conftest.py` 中做别名夹具。
- 阶段 01 `makerhub/__main__.py` 暴露 `main(argv: list[str] | None = None) -> int`，含 `worker` 子命令占位。
- 阶段 02 的错误类构造方式为 `ErrorCls(message: str, detail: dict | None = None)`；不同则只改测试里的构造写法。
- 阶段 01 `webui/src/api/` 有统一请求封装（下文记为 `request(method, path, body?)`，非 2xx 时抛出带 `.code`、`.message` 的错误）；名称不同按实际导出调用，测试只断言 `fetch` 的 URL/method 与错误 `.code`。

---

### Task 1: `jobs` / `job_events` 表与 Alembic 迁移

**Files:**
- Create: `makerhub/jobs/__init__.py`（本任务先只导出 `JobKind, JobState, Job, JobEvent`）
- Create: `makerhub/jobs/models.py`
- Create: `makerhub/alembic/versions/0003_jobs_events.py`
- Create: `makerhub/tests/jobs/__init__.py`、`makerhub/tests/jobs/conftest.py`
- Test: `makerhub/tests/jobs/test_models.py`

**Interfaces:**
- Consumes: `makerhub.core.db.Base`、`get_engine()`、`session_scope()`
- Produces:
  ```python
  JobKind = Literal["archive_model","discover_batch","download_3mf","sync_subscription",
                    "refresh_model","organize_local","render_preview"]
  JOB_KINDS: tuple[str, ...] = get_args(JobKind)
  class JobState(StrEnum): queued; running; succeeded; failed; blocked; cancelled
  ACTIVE_STATES: tuple[str, ...] = ("queued", "running", "blocked")
  TERMINAL_STATES: tuple[str, ...] = ("succeeded", "failed", "cancelled")
  class Job(Base):  # __tablename__ = "jobs"
      id: int; kind: str; site: str | None; target: dict; state: str; priority: int
      attempts: int; max_attempts: int; next_run_at: datetime; blocked_by: str | None
      last_error_code: str | None; last_error_detail: dict | None; parent_id: int | None
      dedupe_key: str | None; locked_by: str | None; heartbeat_at: datetime | None
      started_at: datetime | None; finished_at: datetime | None
      progress_percent: float | None; progress_message: str | None; result: dict | None
      created_at: datetime; updated_at: datetime
  class JobEvent(Base):  # __tablename__ = "job_events"
      id: int; ts: datetime; topic: str; job_id: int | None; payload: dict
  ```
  conftest 夹具：`clean_db`（autouse，`TRUNCATE jobs, job_events, account_gates RESTART IDENTITY CASCADE`）、`ctx`（见 Task 7）、`isolated_registry`（见 Task 7）。

列约定：`id` bigint identity；`target` jsonb not null default `{}`；`state` 默认 `queued`；`priority` 默认 0；`attempts` 默认 0；`max_attempts` 默认 5；`next_run_at`/`created_at`/`updated_at` 默认 `now()`；`parent_id` FK `jobs.id ON DELETE SET NULL`；`job_events.job_id` FK `jobs.id ON DELETE CASCADE`。CHECK：`ck_jobs_state`（6 个状态）、`ck_jobs_kind`（7 个 kind）。`site` 不加 CHECK（站点合法性在 `enqueue` 用 `all_sites()` 校验）。索引：
- `ix_jobs_claim`：`(priority DESC, next_run_at, id) WHERE state = 'queued'`
- `ix_jobs_blocked_by`：`(blocked_by) WHERE state = 'blocked'`
- `ix_jobs_running_heartbeat`：`(heartbeat_at) WHERE state = 'running'`
- `ix_jobs_parent_id`：`(parent_id)`
- `uq_jobs_dedupe_active`：UNIQUE `(dedupe_key) WHERE dedupe_key IS NOT NULL AND state IN ('queued','running','blocked')`
- `ix_job_events_job_id`：`(job_id, id)`；`ix_job_events_ts`：`(ts)`

- [ ] **Step 1: 写失败测试 `makerhub/tests/jobs/test_models.py`**

```python
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
import pytest
from makerhub.core.db import get_engine, session_scope
from makerhub.jobs.models import Job, JOB_KINDS, JobState

def test_job_kinds_match_master():
    assert JOB_KINDS == ("archive_model", "discover_batch", "download_3mf", "sync_subscription",
                         "refresh_model", "organize_local", "render_preview")
    assert [s.value for s in JobState] == ["queued", "running", "succeeded", "failed", "blocked", "cancelled"]

def test_jobs_tables_columns_and_indexes_exist():
    insp = inspect(get_engine())
    assert {"jobs", "job_events"} <= set(insp.get_table_names())
    cols = {c["name"] for c in insp.get_columns("jobs")}
    assert {"id", "kind", "site", "target", "state", "priority", "attempts", "max_attempts",
            "next_run_at", "blocked_by", "last_error_code", "last_error_detail", "parent_id",
            "created_at", "updated_at", "dedupe_key", "locked_by", "heartbeat_at",
            "started_at", "finished_at", "progress_percent", "progress_message", "result"} <= cols
    idx = {i["name"] for i in insp.get_indexes("jobs")}
    assert {"ix_jobs_claim", "ix_jobs_blocked_by", "ix_jobs_running_heartbeat",
            "ix_jobs_parent_id", "uq_jobs_dedupe_active"} <= idx
    assert {"ix_job_events_job_id", "ix_job_events_ts"} <= {i["name"] for i in insp.get_indexes("job_events")}

def test_defaults_applied():
    with session_scope() as s:
        job = Job(kind="archive_model", target={"url": "u"})
        s.add(job); s.flush(); s.refresh(job)
        assert (job.state, job.priority, job.attempts, job.max_attempts) == ("queued", 0, 0, 5)
        assert job.next_run_at is not None and job.next_run_at.tzinfo is not None

@pytest.mark.parametrize("field,value", [("state", "paused"), ("kind", "self_update")])
def test_check_constraints_reject_unknown_values(field, value):
    with pytest.raises(IntegrityError):
        with session_scope() as s:
            s.add(Job(**{"kind": "archive_model", "target": {}, field: value}))
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_models.py -q`
Expected: FAIL，`ModuleNotFoundError: makerhub.jobs.models`

- [ ] **Step 3: 实现 `models.py`、迁移 `0003_jobs_events.py`（`revision = "0003_jobs_events"`，`down_revision` 取 `alembic heads` 当前值即阶段 02 最后一个 revision）、`conftest.py` 的 `clean_db` 夹具**

ORM 的 `__table_args__` 与迁移中的约束/索引名必须与上文完全一致；`server_default` 用 `text("now()")` 等，保证非 ORM 插入也有默认值。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_models.py -q`
Expected: PASS（5 passed）

- [ ] **Step 5: Commit**

```bash
git add makerhub/jobs/__init__.py makerhub/jobs/models.py makerhub/alembic/versions/0003_jobs_events.py makerhub/tests/jobs/
git commit -m "feat: 新增 jobs 与 job_events 表及迁移"
```

---

### Task 2: 事件写入与读取（`publish` / `events_after` / `prune_events` / `format_sse`）

**Files:**
- Create: `makerhub/jobs/events.py`
- Test: `makerhub/tests/jobs/test_events.py`

**Interfaces:**
- Consumes: `JobEvent`（Task 1）、`redact()`、`get_settings().database_url`
- Produces:
  ```python
  NOTIFY_CHANNEL = "makerhub_events"
  TOPIC_JOB_CREATED = "job.created"; TOPIC_JOB_UPDATED = "job.updated"; TOPIC_JOB_PROGRESS = "job.progress"
  EVENT_RETENTION_DAYS = 7
  def publish(session, topic: str, payload: dict, *, job_id: int | None = None) -> int: ...
      # 插入 job_events(payload=redact(payload))，同事务 SELECT pg_notify('makerhub_events', '{"id":<id>,"topic":<topic>}')；返回事件 id
  def events_after(session, last_id: int, *, prefixes: Sequence[str] = (), limit: int = 100) -> list[JobEvent]: ...
      # id > last_id，topic 以任一前缀开头（空=全部），按 id 升序
  def latest_event_id(session) -> int: ...          # 无事件返回 0
  def prune_events(session, *, keep_days: int = EVENT_RETENTION_DAYS) -> int: ...
  def format_sse(event_id: int, topic: str, payload: dict) -> str: ...
  def psycopg_dsn(database_url: str) -> str: ...    # 去掉 SQLAlchemy 的 "+psycopg" 驱动后缀
  ```

- [ ] **Step 1: 写失败测试**

```python
import json, psycopg
from sqlalchemy import text
from makerhub.core.config import get_settings
from makerhub.core.db import session_scope
from makerhub.jobs.events import (publish, events_after, latest_event_id, prune_events,
                                  format_sse, psycopg_dsn)

def test_publish_writes_row_and_notifies_after_commit():
    with psycopg.connect(psycopg_dsn(get_settings().database_url), autocommit=True) as conn:
        conn.execute("LISTEN makerhub_events")
        with session_scope() as s:
            eid = publish(s, "job.updated", {"id": 1, "state": "queued"})
        notes = list(conn.notifies(timeout=5, stop_after=1))
    assert json.loads(notes[0].payload) == {"id": eid, "topic": "job.updated"}
    with session_scope() as s:
        assert [e.id for e in events_after(s, 0)] == [eid]

def test_publish_redacts_payload():
    with session_scope() as s:
        publish(s, "job.updated", {"last_error": {"message": "GET https://cdn.example.com/a.3mf?Signature=SECRET123"}})
    with session_scope() as s:
        assert "SECRET123" not in json.dumps(events_after(s, 0)[0].payload)

def test_events_after_filters_prefix_and_orders():
    with session_scope() as s:
        a = publish(s, "job.created", {}); publish(s, "gate.updated", {}); c = publish(s, "job.updated", {})
    with session_scope() as s:
        assert [e.id for e in events_after(s, 0, prefixes=("job.",))] == [a, c]
        assert [e.id for e in events_after(s, a, prefixes=("job.",))] == [c]
        assert latest_event_id(s) == c

def test_latest_event_id_empty_is_zero():
    with session_scope() as s:
        assert latest_event_id(s) == 0

def test_prune_events_removes_older_than_keep_days():
    with session_scope() as s:
        old = publish(s, "job.updated", {}); new = publish(s, "job.updated", {})
        s.execute(text("UPDATE job_events SET ts = now() - interval '8 days' WHERE id = :i"), {"i": old})
    with session_scope() as s:
        assert prune_events(s, keep_days=7) == 1
        assert [e.id for e in events_after(s, 0)] == [new]

def test_format_sse():
    assert format_sse(7, "job.updated", {"id": 1, "title": "模型"}) == \
        'id: 7\nevent: job.updated\ndata: {"id": 1, "title": "模型"}\n\n'

def test_psycopg_dsn():
    assert psycopg_dsn("postgresql+psycopg://u:p@h:5432/db") == "postgresql://u:p@h:5432/db"
    assert psycopg_dsn("postgresql://u@h/db") == "postgresql://u@h/db"
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_events.py -q`
Expected: FAIL，`ImportError: cannot import name 'publish'`

- [ ] **Step 3: 实现上述函数于 `makerhub/jobs/events.py`**

`format_sse` 用 `json.dumps(payload, ensure_ascii=False, default=str)`（`datetime` 转 ISO 字符串由调用方在 `job_to_dict` 中完成，`default=str` 只兜底）。`pg_notify` 用 `session.execute(text("SELECT pg_notify(:c, :p)"), ...)`，通知在事务提交时才投递。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_events.py -q`
Expected: PASS（7 passed）

- [ ] **Step 5: Commit**

```bash
git add makerhub/jobs/events.py makerhub/tests/jobs/test_events.py
git commit -m "feat: 新增 job_events 事件写入、NOTIFY 与 SSE 格式化"
```

---

### Task 3: 入队、去重、取消、手动重试与序列化

**Files:**
- Create: `makerhub/jobs/queue.py`（本任务部分）
- Modify: `makerhub/jobs/__init__.py`（导出 `enqueue, cancel`）
- Test: `makerhub/tests/jobs/test_queue_enqueue.py`

**Interfaces:**
- Consumes: `Job`、`publish`、`TOPIC_JOB_CREATED/UPDATED`（Task 2）、`all_sites()`、`get_site()`（B）、`MakerHubError`、`redact()`
- Produces:
  ```python
  class JobNotFound(MakerHubError): code = "job_not_found"; http_status = 404
  class JobStateConflict(MakerHubError): code = "job_state_conflict"; http_status = 409
  def enqueue(session, kind: JobKind, *, target: dict, site: SiteKey | None = None,
              priority: int = 0, parent_id: int | None = None, dedupe_key: str | None = None,
              max_attempts: int = 5) -> Job: ...
  def cancel(session, job_id: int) -> None: ...
  def retry_job(session, job_id: int) -> Job: ...
  def get_job(session, job_id: int) -> Job: ...          # 不存在抛 JobNotFound
  def job_to_dict(job: Job) -> dict: ...
  def error_payload(error: Exception) -> tuple[str, dict]: ...   # (code, {"code","message","detail"}) 已 redact
  ```

行为约定：
- `enqueue`：`kind` 不在 `JOB_KINDS` → `ValueError`；`site` 非 None 且不在 `{p.key for p in all_sites()}` → `ValueError`。有 `dedupe_key` 时用 `insert(Job).on_conflict_do_nothing(index_elements=["dedupe_key"], index_where=<与 uq_jobs_dedupe_active 相同条件>).returning(Job.id)`；未插入则查活跃状态的同 key job 返回（不发事件）。新建时 `publish(TOPIC_JOB_CREATED, job_to_dict(job), job_id=job.id)`。
- `cancel`：`queued/blocked/running` → `cancelled`，`finished_at=now()`；并用递归 CTE 把所有后代中 `queued/blocked` 的 job 一起取消；已是 `cancelled` → 无操作；`succeeded/failed` → `JobStateConflict`。每个被改的 job 发 `job.updated`。
- `retry_job`：仅 `failed/cancelled` → `queued`，`attempts=0`、`next_run_at=now()`、清空 `blocked_by/last_error_*/locked_by/finished_at/progress_*`；其他状态 → `JobStateConflict`。
- `error_payload`：`MakerHubError` → `(e.code, redact(e.to_dict()))`；其他异常 → `("internal_error", redact({"code": "internal_error", "message": f"{type(e).__name__}: {str(e)[:500]}", "detail": {}}))`。
- `job_to_dict`：返回 Task 1 全部列（时间为 ISO 8601 UTC 字符串，`target`/`result`/`last_error_detail` 经 `redact`），另加 `site_label`（`get_site(site).label`，无站点为 `None`）。键名：`last_error_detail` 在字典中输出为 `last_error`。

- [ ] **Step 1: 写失败测试**

```python
import json, threading
import pytest
from sqlalchemy import select, func, update
from makerhub.core.db import session_scope
from makerhub.jobs.models import Job, JobEvent
from makerhub.jobs.queue import (enqueue, cancel, retry_job, job_to_dict, JobStateConflict, JobNotFound)

def test_enqueue_creates_queued_job_and_publishes_created():
    with session_scope() as s:
        job = enqueue(s, "archive_model", target={"url": "https://makerworld.com.cn/zh/models/1"}, site="cn")
        jid = job.id
    with session_scope() as s:
        assert s.get(Job, jid).state == "queued"
        ev = s.scalars(select(JobEvent)).one()
        assert (ev.topic, ev.job_id, ev.payload["id"]) == ("job.created", jid, jid)

def test_enqueue_rejects_unknown_kind_and_site():
    with session_scope() as s:
        with pytest.raises(ValueError): enqueue(s, "self_update", target={})
        with pytest.raises(ValueError): enqueue(s, "archive_model", target={}, site="jp")

def test_enqueue_dedupe_returns_existing_active_job():
    with session_scope() as s:
        a = enqueue(s, "archive_model", target={}, site="cn", dedupe_key="archive:cn:1")
        b = enqueue(s, "archive_model", target={}, site="cn", dedupe_key="archive:cn:1")
        assert a.id == b.id
        assert s.scalar(select(func.count()).select_from(JobEvent)) == 1

def test_enqueue_dedupe_allows_new_after_terminal():
    with session_scope() as s:
        a = enqueue(s, "archive_model", target={}, dedupe_key="k")
        s.execute(update(Job).where(Job.id == a.id).values(state="succeeded"))
        assert enqueue(s, "archive_model", target={}, dedupe_key="k").id != a.id

def test_enqueue_concurrent_same_dedupe_key_creates_one():
    barrier, ids = threading.Barrier(8), []
    def worker():
        barrier.wait()
        with session_scope() as s:
            ids.append(enqueue(s, "archive_model", target={}, dedupe_key="race").id)
    ts = [threading.Thread(target=worker) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len(set(ids)) == 1
    with session_scope() as s:
        assert s.scalar(select(func.count()).select_from(Job)) == 1

def test_cancel_cascades_to_children_and_is_idempotent():
    with session_scope() as s:
        p = enqueue(s, "discover_batch", target={})
        c1 = enqueue(s, "archive_model", target={}, parent_id=p.id)
        c2 = enqueue(s, "archive_model", target={}, parent_id=c1.id)
        cancel(s, p.id); cancel(s, p.id)
        assert {s.get(Job, i).state for i in (p.id, c1.id, c2.id)} == {"cancelled"}

def test_cancel_terminal_conflict_and_missing():
    with session_scope() as s:
        j = enqueue(s, "archive_model", target={})
        s.execute(update(Job).where(Job.id == j.id).values(state="succeeded"))
        with pytest.raises(JobStateConflict): cancel(s, j.id)
        with pytest.raises(JobNotFound): cancel(s, 999999)

def test_retry_job_resets_failed_job():
    with session_scope() as s:
        j = enqueue(s, "archive_model", target={})
        s.execute(update(Job).where(Job.id == j.id).values(state="failed", attempts=5, last_error_code="not_found"))
        r = retry_job(s, j.id)
        assert (r.state, r.attempts, r.last_error_code) == ("queued", 0, None)
        with pytest.raises(JobStateConflict): retry_job(s, j.id)

def test_job_to_dict_redacts_signed_url():
    with session_scope() as s:
        j = enqueue(s, "download_3mf", target={"url": "https://cdn.example.com/a.3mf?Signature=SECRET123"}, site="cn")
        j.last_error_detail = {"code": "network_error", "message": "x?Signature=SECRET123", "detail": {}}
        d = job_to_dict(j)
    assert "SECRET123" not in json.dumps(d)
    assert d["site_label"] and d["state"] == "queued" and "last_error" in d
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_queue_enqueue.py -q`
Expected: FAIL，`ModuleNotFoundError: makerhub.jobs.queue`

- [ ] **Step 3: 实现上述签名于 `makerhub/jobs/queue.py`**

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_queue_enqueue.py -q`
Expected: PASS（9 passed）

- [ ] **Step 5: Commit**

```bash
git add makerhub/jobs/queue.py makerhub/jobs/__init__.py makerhub/tests/jobs/test_queue_enqueue.py
git commit -m "feat: 任务入队去重、取消级联与手动重试"
```

---

### Task 4: 领取（SKIP LOCKED）、终结与心跳

**Files:**
- Modify: `makerhub/jobs/queue.py`
- Test: `makerhub/tests/jobs/test_queue_claim.py`

**Interfaces:**
- Consumes: Task 3 的 `error_payload`、`job_to_dict`；`publish`
- Produces:
  ```python
  def claim(session, worker_id: str, kinds: Sequence[str], *, limit: int = 1) -> list[Job]: ...
  def complete_job(session, job_id: int, worker_id: str, result: dict | None) -> bool: ...
  def fail_job(session, job_id: int, worker_id: str, error: Exception) -> bool: ...
  def reschedule_job(session, job_id: int, worker_id: str, error: Exception, delay_s: float) -> bool: ...
  def block_job(session, job_id: int, worker_id: str, blocked_by: str, error: Exception | None) -> bool: ...
  def heartbeat(session, worker_id: str, job_ids: Sequence[int]) -> int: ...
  ```
  终结函数全部是 `UPDATE ... WHERE id=:id AND state='running' AND locked_by=:worker`，命中 0 行返回 `False`（job 已被取消或回收），命中则发 `job.updated` 并返回 `True`。

领取 SQL（算法固定，照写）：

```sql
WITH picked AS (
  SELECT id FROM jobs
  WHERE state = 'queued' AND next_run_at <= now() AND kind = ANY(:kinds)
  ORDER BY priority DESC, next_run_at, id
  LIMIT :limit
  FOR UPDATE SKIP LOCKED)
UPDATE jobs SET state = 'running', attempts = attempts + 1, locked_by = :worker,
       heartbeat_at = now(), started_at = now(), finished_at = NULL, blocked_by = NULL,
       updated_at = now()
FROM picked WHERE jobs.id = picked.id
RETURNING jobs.*
```

各终结的列变化：
- `complete_job`：`succeeded`、`result`、`finished_at=now()`、`progress_percent=100`、`locked_by=NULL`。
- `fail_job`：`failed`、`last_error_code/last_error_detail=error_payload(error)`、`finished_at=now()`、`locked_by=NULL`。
- `reschedule_job`：`queued`、`next_run_at=now() + delay_s 秒`、写错误、`locked_by=NULL`。
- `block_job`：`blocked`、`blocked_by`、`attempts=attempts-1`（阻塞不消耗尝试次数）、`error` 非 None 时写错误、`locked_by=NULL`。
- `heartbeat`：仅更新 `state='running' AND locked_by=:worker AND id = ANY(:ids)` 的 `heartbeat_at=now()`，返回行数。

- [ ] **Step 1: 写失败测试**

```python
import threading
from datetime import datetime, timedelta, timezone
from sqlalchemy import update, select, func
from makerhub.core.db import session_scope
from makerhub.browser.errors import NetworkError, VerificationRequired
from makerhub.jobs.models import Job, JobEvent
from makerhub.jobs.queue import (enqueue, cancel, claim, complete_job, fail_job, reschedule_job,
                                 block_job, heartbeat)

def _enq(n=1, **kw):
    kind = kw.pop("kind", "archive_model")
    with session_scope() as s:
        return [enqueue(s, kind, target={"i": i}, **kw).id for i in range(n)]

def test_claim_marks_running_increments_attempts_sets_lock():
    [jid] = _enq()
    with session_scope() as s:
        [job] = claim(s, "w1", ["archive_model"])
        assert (job.id, job.state, job.attempts, job.locked_by) == (jid, "running", 1, "w1")
        assert job.heartbeat_at is not None and job.started_at is not None

def test_claim_order_priority_then_next_run_and_filters():
    low, = _enq(); high, = _enq(priority=10); other, = _enq(kind="refresh_model")
    future, = _enq()
    with session_scope() as s:
        s.execute(update(Job).where(Job.id == future).values(next_run_at=func.now() + timedelta(hours=1)))
    with session_scope() as s:
        assert [j.id for j in claim(s, "w", ["archive_model"], limit=10)] == [high, low]

def test_two_concurrent_claimers_never_share_jobs():
    all_ids = set(_enq(40)); got = {"a": [], "b": []}; barrier = threading.Barrier(2)
    def run(name):
        barrier.wait()
        while True:
            with session_scope() as s:
                batch = claim(s, name, ["archive_model"], limit=3)
            if not batch: return
            got[name] += [j.id for j in batch]
    ts = [threading.Thread(target=run, args=(n,)) for n in got]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert set(got["a"]).isdisjoint(got["b"])
    assert set(got["a"]) | set(got["b"]) == all_ids

def test_complete_job_sets_succeeded_and_publishes():
    [jid] = _enq()
    with session_scope() as s: claim(s, "w1", ["archive_model"])
    with session_scope() as s:
        assert complete_job(s, jid, "w1", {"model_id": 9}) is True
    with session_scope() as s:
        j = s.get(Job, jid)
        assert (j.state, j.result, j.locked_by) == ("succeeded", {"model_id": 9}, None)
        assert s.scalars(select(JobEvent.topic).order_by(JobEvent.id.desc())).first() == "job.updated"

def test_finalize_returns_false_when_not_owner_or_cancelled():
    [jid] = _enq()
    with session_scope() as s: claim(s, "w1", ["archive_model"])
    with session_scope() as s:
        assert complete_job(s, jid, "w2", None) is False
        cancel(s, jid)
        assert complete_job(s, jid, "w1", {"x": 1}) is False
        assert s.get(Job, jid).state == "cancelled"

def test_reschedule_sets_queued_next_run_and_error():
    [jid] = _enq()
    with session_scope() as s: claim(s, "w1", ["archive_model"])
    with session_scope() as s:
        reschedule_job(s, jid, "w1", NetworkError("timeout"), 60)
    with session_scope() as s:
        j = s.get(Job, jid)
        assert (j.state, j.last_error_code, j.attempts) == ("queued", "network_error", 1)
        assert j.next_run_at > datetime.now(timezone.utc) + timedelta(seconds=50)

def test_block_job_sets_blocked_by_and_refunds_attempt():
    [jid] = _enq(site="cn")
    with session_scope() as s: claim(s, "w1", ["archive_model"])
    err = VerificationRequired("需要验证", detail={"site": "cn", "gate_kind": "three_mf"})
    with session_scope() as s:
        assert block_job(s, jid, "w1", "cn:three_mf", err) is True
    with session_scope() as s:
        j = s.get(Job, jid)
        assert (j.state, j.blocked_by, j.attempts, j.last_error_code) == ("blocked", "cn:three_mf", 0, "verification_required")

def test_fail_job_records_error():
    [jid] = _enq()
    with session_scope() as s: claim(s, "w1", ["archive_model"])
    with session_scope() as s: fail_job(s, jid, "w1", RuntimeError("boom"))
    with session_scope() as s:
        j = s.get(Job, jid)
        assert (j.state, j.last_error_code) == ("failed", "internal_error")
        assert "RuntimeError: boom" in j.last_error_detail["message"] and j.finished_at

def test_heartbeat_updates_only_own_running():
    a, b = _enq(2)
    with session_scope() as s:
        claim(s, "w1", ["archive_model"]); claim(s, "w2", ["archive_model"])
        s.execute(update(Job).values(heartbeat_at=func.now() - timedelta(minutes=10)))
    with session_scope() as s:
        assert heartbeat(s, "w1", [a, b]) == 1
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_queue_claim.py -q`
Expected: FAIL，`ImportError: cannot import name 'claim'`

- [ ] **Step 3: 实现上述签名于 `makerhub/jobs/queue.py`**

`claim` 用 `session.execute(text(SQL)).mappings()` 后以 `session.scalars(select(Job).where(Job.id.in_(ids)).order_by(...))` 取 ORM 对象（或用 `select(Job).from_statement(...)`），返回顺序与 SQL 的 `ORDER BY` 一致；每个领取的 job 发 `job.updated`。

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_queue_claim.py -q`
Expected: PASS（9 passed）

- [ ] **Step 5: Commit**

```bash
git add makerhub/jobs/queue.py makerhub/tests/jobs/test_queue_claim.py
git commit -m "feat: SKIP LOCKED 领取、条件终结与心跳"
```

---

### Task 5: 崩溃回收、`unblock`、阻塞复检与门禁接线

**Files:**
- Modify: `makerhub/jobs/queue.py`、`makerhub/jobs/__init__.py`（导出 `unblock`）
- Modify: `makerhub/accounts/gates.py`（`mark_ok` 内同事务调用 `unblock`；若阶段 02 已用延迟导入接好，只补测试）
- Test: `makerhub/tests/jobs/test_queue_recovery.py`

**Interfaces:**
- Consumes: 接口 D：`gate_key`、`is_open`、`trip_gate`、`mark_ok`、`get_gate`、`GateState`；`all_sites()`
- Produces:
  ```python
  STALE_AFTER_S = 300.0
  def reclaim_stale(session, *, stale_after_s: float | None = None) -> int: ...   # None 时读模块常量 STALE_AFTER_S
  def unblock(session, gate_key: str) -> int: ...
  def sweep_blocked(session) -> int: ...
  def parse_gate_key(key: str) -> tuple[str, str] | None: ...   # "cn:three_mf" -> ("cn","three_mf")；非门禁 key（如 "quota:cn:three_mf"）-> None
  ```

行为约定：
- `reclaim_stale`：`state='running' AND heartbeat_at < now() - stale_after_s`：`attempts < max_attempts` → `queued`、`next_run_at=now()`、`locked_by=NULL`；否则 → `failed`，`last_error_code="worker_lost"`，`last_error_detail={"code":"worker_lost","message":"执行进程中断，超过最大尝试次数","detail":{}}`。每条发 `job.updated`，返回总数。`blocked` 一律不动。
- `unblock`：`state='blocked' AND blocked_by=:key` → `queued`、`blocked_by=NULL`、`next_run_at=now()`，发事件，返回行数。
- `sweep_blocked`：对所有 `blocked` 的不同 `blocked_by`，`parse_gate_key` 成功且 `site` 属于 `all_sites()`、`kind ∈ ("browse","three_mf")` 且 `is_open(session, site, kind)` 时调用 `unblock`；返回恢复总数。
- `mark_ok`：在函数体内 `from makerhub.jobs.queue import unblock`（延迟导入避免循环），状态写入后 `unblock(session, gate_key(site, kind))`。

- [ ] **Step 1: 写失败测试**

```python
from datetime import timedelta
from sqlalchemy import update, func
from makerhub.core.db import session_scope
from makerhub.browser.errors import VerificationRequired
from makerhub.accounts.gates import trip_gate, mark_ok
from makerhub.jobs.models import Job
from makerhub.jobs.queue import (enqueue, claim, block_job, reclaim_stale, unblock, sweep_blocked, parse_gate_key)

VR = lambda: VerificationRequired("需要验证", detail={"site": "cn", "gate_kind": "three_mf"})

def _running(worker="dead", age_min=10, attempts=None, **kw):
    with session_scope() as s:
        j = enqueue(s, "download_3mf", target={}, site="cn", **kw); claim(s, worker, ["download_3mf"])
        vals = {"heartbeat_at": func.now() - timedelta(minutes=age_min)}
        if attempts is not None: vals["attempts"] = attempts
        s.execute(update(Job).where(Job.id == j.id).values(**vals)); return j.id

def _blocked(key="cn:three_mf"):
    jid = _running(age_min=0)
    with session_scope() as s: block_job(s, jid, "dead", key, VR())
    return jid

def test_reclaim_stale_requeues_running_with_old_heartbeat():
    jid = _running()
    with session_scope() as s: assert reclaim_stale(s, stale_after_s=300) == 1
    with session_scope() as s:
        j = s.get(Job, jid); assert (j.state, j.locked_by, j.attempts) == ("queued", None, 1)

def test_reclaim_stale_fails_when_attempts_exhausted():
    jid = _running(attempts=5)
    with session_scope() as s: reclaim_stale(s, stale_after_s=300)
    with session_scope() as s:
        j = s.get(Job, jid); assert (j.state, j.last_error_code) == ("failed", "worker_lost")

def test_reclaim_ignores_blocked_and_fresh():
    b = _blocked(); fresh = _running(worker="alive", age_min=0)
    with session_scope() as s: assert reclaim_stale(s, stale_after_s=300) == 0
    with session_scope() as s:
        assert (s.get(Job, b).state, s.get(Job, fresh).state) == ("blocked", "running")

def test_unblock_moves_only_matching_blocked():
    a = _blocked("cn:three_mf"); b = _blocked("cn:browse")
    with session_scope() as s: assert unblock(s, "cn:three_mf") == 1
    with session_scope() as s:
        assert (s.get(Job, a).state, s.get(Job, b).state) == ("queued", "blocked")

def test_mark_ok_unblocks_jobs_in_same_transaction():
    with session_scope() as s: trip_gate(s, "cn", "three_mf", VR())
    jid = _blocked("cn:three_mf")
    with session_scope() as s: mark_ok(s, "cn", "three_mf")
    with session_scope() as s: assert s.get(Job, jid).state == "queued"

def test_sweep_blocked_requeues_when_gate_open():
    # 竞态：门禁已 ok（mark_ok 先提交），job 后被阻塞
    with session_scope() as s: mark_ok(s, "cn", "three_mf")
    jid = _blocked("cn:three_mf")
    with session_scope() as s: assert sweep_blocked(s) == 1
    with session_scope() as s: assert s.get(Job, jid).state == "queued"

def test_sweep_blocked_keeps_closed_gate_and_non_gate_keys():
    with session_scope() as s: trip_gate(s, "cn", "three_mf", VR())
    a = _blocked("cn:three_mf"); b = _blocked("quota:cn:three_mf")
    with session_scope() as s: assert sweep_blocked(s) == 0

def test_parse_gate_key():
    assert parse_gate_key("cn:three_mf") == ("cn", "three_mf")
    assert parse_gate_key("quota:cn:three_mf") is None
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_queue_recovery.py -q`
Expected: FAIL，`ImportError: cannot import name 'reclaim_stale'`

- [ ] **Step 3: 实现上述签名，并修改 `mark_ok`**

- [ ] **Step 4: 运行确认通过（含阶段 02 的门禁测试不回归）**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_queue_recovery.py makerhub/tests/accounts -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/jobs/queue.py makerhub/jobs/__init__.py makerhub/accounts/gates.py makerhub/tests/jobs/test_queue_recovery.py
git commit -m "feat: 运行超时回收、unblock 与门禁恢复复检"
```

---

### Task 6: 重试决策 `retry.decide`

**Files:**
- Create: `makerhub/jobs/retry.py`
- Modify: `makerhub/jobs/__init__.py`（导出 `decide, Decision`）
- Test: `makerhub/tests/jobs/test_retry.py`

**Interfaces:**
- Consumes: 接口 C 错误类、`MakerHubError`
- Produces:
  ```python
  BACKOFF_BASE_S = 30.0; BACKOFF_MAX_S = 1800.0
  @dataclass(frozen=True)
  class Decision:
      action: Literal["retry", "fail", "block"]; delay_s: float; gate: GateKind | None
  def backoff_s(attempts: int) -> float: ...     # min(30 * 2**(attempts-1), 1800)
  def decide(error: Exception, attempts: int, max_attempts: int) -> Decision: ...
  ```

决策表（`attempts` 为本次运行后的已用次数）：

| 错误 | 决策 |
|---|---|
| `VerificationRequired` | `block`，`gate = detail.get("gate_kind")`，不在 `("browse","three_mf")` 时为 `"browse"`；不看 attempts |
| `CloudflareChallenge`、`AuthExpired` | `block`，gate 同上规则（通常 `"browse"`） |
| `NotFound`、`ParseError` | `fail` |
| `NetworkError`、`ProxyError`、`BrowserUnavailable` | `attempts < max_attempts` → `retry(backoff_s(attempts))`，否则 `fail` |
| `RateLimited` | 同上，delay = `max(detail.get("retry_after_s", 0), backoff_s(attempts))` |
| 其他 `MakerHubError`（业务确定性错误） | `fail` |
| 非 `MakerHubError` 异常 | 同 `NetworkError` 规则 |

- [ ] **Step 1: 写失败测试**

```python
import pytest
from makerhub.core.errors import MakerHubError
from makerhub.browser.errors import (NetworkError, ProxyError, BrowserUnavailable, RateLimited, NotFound,
                                     ParseError, VerificationRequired, CloudflareChallenge, AuthExpired)
from makerhub.jobs.retry import decide, Decision, backoff_s

class _Biz(MakerHubError):
    code = "biz_rule"

@pytest.mark.parametrize("error,attempts,expected", [
    (NetworkError("x"), 1, Decision("retry", 30.0, None)),
    (NetworkError("x"), 3, Decision("retry", 120.0, None)),
    (ProxyError("x"), 1, Decision("retry", 30.0, None)),
    (BrowserUnavailable("x"), 2, Decision("retry", 60.0, None)),
    (NetworkError("x"), 5, Decision("fail", 0.0, None)),
    (RateLimited("x", detail={"retry_after_s": 600}), 1, Decision("retry", 600.0, None)),
    (RateLimited("x", detail={}), 2, Decision("retry", 60.0, None)),
    (NotFound("x"), 1, Decision("fail", 0.0, None)),
    (ParseError("x"), 1, Decision("fail", 0.0, None)),
    (VerificationRequired("x", detail={"site": "cn", "gate_kind": "three_mf"}), 5, Decision("block", 0.0, "three_mf")),
    (VerificationRequired("x", detail={"site": "cn"}), 1, Decision("block", 0.0, "browse")),
    (CloudflareChallenge("x"), 1, Decision("block", 0.0, "browse")),
    (AuthExpired("x"), 1, Decision("block", 0.0, "browse")),
    (_Biz("x"), 1, Decision("fail", 0.0, None)),
    (RuntimeError("boom"), 1, Decision("retry", 30.0, None)),
    (RuntimeError("boom"), 5, Decision("fail", 0.0, None)),
])
def test_decide(error, attempts, expected):
    assert decide(error, attempts, 5) == expected

def test_backoff_caps_at_1800():
    assert backoff_s(1) == 30.0 and backoff_s(7) == 1800.0 and backoff_s(20) == 1800.0
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_retry.py -q`
Expected: FAIL，`ModuleNotFoundError: makerhub.jobs.retry`

- [ ] **Step 3: 实现 `Decision`、`backoff_s`、`decide`**（`isinstance` 分派，子类在前；不得出现站点分支）

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_retry.py -q`
Expected: PASS（17 passed）

- [ ] **Step 5: Commit**

```bash
git add makerhub/jobs/retry.py makerhub/jobs/__init__.py makerhub/tests/jobs/test_retry.py
git commit -m "feat: 按错误类型的重试/失败/阻塞决策"
```

---

### Task 7: handler 注册、`JobContext` 与单 job 执行

**Files:**
- Create: `makerhub/jobs/worker.py`（本任务部分）
- Modify: `makerhub/jobs/__init__.py`（导出 `handler, JobContext`）、`makerhub/tests/jobs/conftest.py`（加 `ctx`、`isolated_registry`）
- Test: `makerhub/tests/jobs/test_worker_execute.py`

**Interfaces:**
- Consumes: Task 4/5 的 `claim`、`complete_job`、`fail_job`、`reschedule_job`、`block_job`；Task 6 `decide`；接口 D `is_open`、`trip_gate`、`gate_key`；`log_event`；`publish`、`TOPIC_JOB_PROGRESS`
- Produces:
  ```python
  @dataclass(frozen=True)
  class HandlerSpec: kind: str; fn: Callable[["JobContext", Job], dict | None]; requires: tuple[GateKind, ...]
  REGISTRY: dict[str, HandlerSpec]
  def handler(kind: JobKind, *, requires: tuple[GateKind, ...] = ()) -> Callable: ...
      # kind 不在 JOB_KINDS 或重复注册 -> ValueError；返回原函数
  class JobCancelled(Exception): ...
  PROGRESS_MIN_INTERVAL_S = 1.0
  @dataclass
  class JobContext:
      session_factory: Callable[[], ContextManager[Session]]
      gateway: BrowserGateway
      settings: Settings
      def progress(self, job_id: int, percent: float, message: str) -> None: ...
  def execute_claimed(ctx: JobContext, job_id: int, worker_id: str) -> None: ...
  def run_once(ctx: JobContext, worker_id: str, *, limit: int = 1) -> list[int]: ...   # 同步领取并执行，返回处理的 id
  ```
  conftest：`isolated_registry` 夹具备份并清空 `REGISTRY`，测试后恢复；`ctx` 夹具 = `JobContext(session_factory=session_scope, gateway=object(), settings=get_settings())`。

`JobContext.progress`：同一 job 距上次写入 < `PROGRESS_MIN_INTERVAL_S` 且 `percent < 100` 时直接返回（节流状态存私有字段 `_last_progress: dict[int, float] = field(default_factory=dict, repr=False)`，用 `time.monotonic()`）；否则开新 session：job 状态不是 `running` → 抛 `JobCancelled`；是则写 `progress_percent/progress_message`（`message` 经 `redact`）并 `publish(TOPIC_JOB_PROGRESS, {"id", "progress_percent", "progress_message"}, job_id=...)`。

`execute_claimed` 流程（顺序固定）：

```text
1. 新 session：job = get；spec = REGISTRY.get(job.kind)
   - spec 为 None          -> fail_job(MakerHubError 子类 code="job_kind_unregistered")；return
   - spec.requires 且 site 为 None -> fail_job(code="job_site_missing")；return
   - 任一 g in requires 且 not is_open(site, g) -> block_job(gate_key(site,g), error=None)；return
   - session.expunge(job) 后提交（handler 拿到的是只读快照）
2. try: result = spec.fn(ctx, job)
   except JobCancelled: return
   except Exception as e:
       d = decide(e, job.attempts, job.max_attempts)；新 session：
       block: site = job.site 或 e.detail.get("site")；无 site -> fail_job
              否则 trip_gate(site, d.gate, e) 与 block_job(gate_key(site, d.gate), e) 同事务
       retry: reschedule_job(d.delay_s)    fail: fail_job
       log_event("jobs", "warning", ..., job_id=, kind=, code=error_payload(e)[0], action=d.action)
       return
3. 新 session：complete_job(result)
```

两个错误类在 `worker.py` 内定义：`JobKindUnregistered(MakerHubError) code="job_kind_unregistered"`、`JobSiteMissing(MakerHubError) code="job_site_missing"`。`run_once` 用 `claim(session, worker_id, list(REGISTRY), limit=limit)`，因此未注册 kind 永远不会被领取。

- [ ] **Step 1: 写失败测试**

```python
from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy import select, func
from makerhub.core.db import session_scope
from makerhub.browser.errors import NetworkError, ProxyError, NotFound, VerificationRequired
from makerhub.accounts.gates import get_gate, is_open, trip_gate, mark_ok, GateState
from makerhub.jobs.models import Job, JobEvent
from makerhub.jobs.queue import enqueue, cancel
from makerhub.jobs.worker import handler, run_once

pytestmark = pytest.mark.usefixtures("isolated_registry")
VR = lambda: VerificationRequired("需要验证", detail={"site": "cn", "gate_kind": "three_mf"})

def _job(kind="download_3mf", site="cn"):
    with session_scope() as s: return enqueue(s, kind, target={"model_id": "1"}, site=site).id

def _get(jid):
    with session_scope() as s:
        j = s.get(Job, jid); s.expunge(j); return j

def test_success_writes_result(ctx):
    handler("download_3mf")(lambda c, job: {"ok": 1}); jid = _job()
    assert run_once(ctx, "w") == [jid]
    assert (_get(jid).state, _get(jid).result) == ("succeeded", {"ok": 1})

def test_verification_required_blocks_and_trips_gate(ctx):
    @handler("download_3mf", requires=("three_mf",))
    def h(c, job): raise VR()
    jid = _job(); run_once(ctx, "w")
    j = _get(jid)
    assert (j.state, j.blocked_by, j.attempts, j.last_error_code) == ("blocked", "cn:three_mf", 0, "verification_required")
    with session_scope() as s:
        assert get_gate(s, "cn", "three_mf").state == GateState.verification_required
        assert is_open(s, "cn", "browse") is True

def test_closed_gate_blocks_without_calling_handler(ctx):
    calls = []
    handler("download_3mf", requires=("three_mf",))(lambda c, job: calls.append(job.id))
    with session_scope() as s: trip_gate(s, "cn", "three_mf", VR())
    jid = _job(); run_once(ctx, "w")
    assert calls == [] and _get(jid).blocked_by == "cn:three_mf"

def test_unblock_then_rerun_succeeds(ctx):
    state = {"fail": True}
    @handler("download_3mf", requires=("three_mf",))
    def h(c, job):
        if state["fail"]: raise VR()
        return {"ok": True}
    jid = _job(); run_once(ctx, "w")
    state["fail"] = False
    with session_scope() as s: mark_ok(s, "cn", "three_mf")
    assert _get(jid).state == "queued"
    run_once(ctx, "w")
    assert (_get(jid).state, _get(jid).attempts) == ("succeeded", 1)

@pytest.mark.parametrize("err,code", [(NetworkError("timeout"), "network_error"), (ProxyError("reset"), "proxy_error")])
def test_transient_error_reschedules_with_backoff_without_tripping_gate(ctx, err, code):
    def h(c, job): raise err
    handler("download_3mf", requires=("three_mf",))(h); jid = _job(); run_once(ctx, "w")
    j = _get(jid); now = datetime.now(timezone.utc)
    assert (j.state, j.attempts, j.last_error_code) == ("queued", 1, code)
    assert now + timedelta(seconds=25) < j.next_run_at < now + timedelta(seconds=35)
    with session_scope() as s:
        assert get_gate(s, "cn", "three_mf").state != GateState.auth_expired
        assert is_open(s, "cn", "three_mf") is True

def test_not_found_fails_immediately(ctx):
    def h(c, job): raise NotFound("gone")
    handler("archive_model")(h); jid = _job("archive_model"); run_once(ctx, "w")
    j = _get(jid)
    assert (j.state, j.attempts, j.last_error_code) == ("failed", 1, "not_found") and j.finished_at

def test_unexpected_exception_is_internal_error_and_retried(ctx):
    def h(c, job): raise RuntimeError("boom")
    handler("archive_model")(h); jid = _job("archive_model"); run_once(ctx, "w")
    j = _get(jid)
    assert (j.state, j.last_error_code) == ("queued", "internal_error")
    assert "RuntimeError" in j.last_error_detail["message"]

def test_unregistered_kind_is_not_claimed(ctx):
    handler("archive_model")(lambda c, job: None); jid = _job("refresh_model")
    assert run_once(ctx, "w") == [] and _get(jid).state == "queued"

def test_cancel_during_run_discards_result(ctx):
    @handler("archive_model")
    def h(c, job):
        with session_scope() as s: cancel(s, job.id)
        return {"x": 1}
    jid = _job("archive_model"); run_once(ctx, "w")
    assert (_get(jid).state, _get(jid).result) == ("cancelled", None)

def test_progress_raises_job_cancelled_after_cancel(ctx):
    reached = []
    @handler("archive_model")
    def h(c, job):
        with session_scope() as s: cancel(s, job.id)
        c.progress(job.id, 10, "下载中"); reached.append(True)
    jid = _job("archive_model"); run_once(ctx, "w")
    assert reached == [] and _get(jid).state == "cancelled"

def test_progress_throttled(ctx):
    @handler("archive_model")
    def h(c, job):
        for p in (10, 20, 30, 40, 50, 100): c.progress(job.id, p, f"{p}%")
    jid = _job("archive_model"); run_once(ctx, "w")
    with session_scope() as s:
        n = s.scalar(select(func.count()).select_from(JobEvent).where(JobEvent.topic == "job.progress"))
    assert n == 2 and _get(jid).progress_percent == 100

def test_handler_decorator_rejects_unknown_kind_and_duplicate():
    handler("archive_model")(lambda c, j: None)
    with pytest.raises(ValueError): handler("archive_model")(lambda c, j: None)
    with pytest.raises(ValueError): handler("self_update")(lambda c, j: None)
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_worker_execute.py -q`
Expected: FAIL，`ModuleNotFoundError: makerhub.jobs.worker`

- [ ] **Step 3: 实现上述签名于 `makerhub/jobs/worker.py`，conftest 加 `ctx`、`isolated_registry`**

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_worker_execute.py -q`
Expected: PASS（13 passed）

- [ ] **Step 5: Commit**

```bash
git add makerhub/jobs/worker.py makerhub/jobs/__init__.py makerhub/tests/jobs/conftest.py makerhub/tests/jobs/test_worker_execute.py
git commit -m "feat: handler 注册、门禁预检与单任务执行"
```

---

### Task 8: 线程池 worker 主循环 `run_worker` 与进程入口

**Files:**
- Modify: `makerhub/jobs/worker.py`、`makerhub/jobs/__init__.py`（导出 `run_worker`）
- Modify: `makerhub/__main__.py`（替换阶段 01 `worker` 子命令占位）
- Test: `makerhub/tests/jobs/test_worker_loop.py`

**Interfaces:**
- Consumes: Task 4/5 的 `claim`、`heartbeat`、`reclaim_stale`、`sweep_blocked`；Task 2 `prune_events`；`get_gateway()`、`get_settings()`、`session_scope`
- Produces:
  ```python
  POLL_INTERVAL_S = 1.0; HEARTBEAT_INTERVAL_S = 30.0; MAINTENANCE_INTERVAL_S = 30.0
  HANDLER_MODULES: tuple[str, ...] = ()        # 阶段 04–08 各自追加自己的 handlers 模块路径
  def load_handlers() -> None: ...             # importlib.import_module 每个 HANDLER_MODULES，幂等
  def make_worker_id() -> str: ...             # f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}"
  def run_worker(concurrency: int, *, stop: threading.Event,
                 ctx: JobContext | None = None) -> None: ...   # ctx 仅供测试注入
  ```

`run_worker` 流程：`load_handlers()`；构造 `ctx`（未注入时用 `session_scope`、`get_gateway()`、`get_settings()`）；启动时 `reclaim_stale` 一次；`ThreadPoolExecutor(concurrency, thread_name_prefix="makerhub-job")`；心跳线程每 `HEARTBEAT_INTERVAL_S` 对在途 id 调 `heartbeat`，直到 `stop`；主循环直到 `stop.is_set()`：每 `MAINTENANCE_INTERVAL_S` 依次 `reclaim_stale`、`sweep_blocked`、`prune_events`；`free = concurrency - len(inflight)`，`free > 0` 时 `claim(..., kinds=list(REGISTRY), limit=free)` 并提交 `execute_claimed`，future 完成回调从 `inflight` 移除；未领到则 `stop.wait(POLL_INTERVAL_S)`。主循环中任何异常 → `log_event("jobs","error",...)` 后 `stop.wait(5)` 继续。退出时 `executor.shutdown(wait=True)`，停止心跳线程。`execute_claimed` 抛出的未捕获异常在 future 回调中记录日志，不得杀死主循环。

`__main__.py` 的 `worker` 子命令：建 `stop = threading.Event()`，`SIGTERM`/`SIGINT` 处理函数调用 `stop.set()`，调用 `run_worker(get_settings().worker_concurrency, stop=stop)`，返回 0。

- [ ] **Step 1: 写失败测试**

```python
import threading, time
from datetime import timedelta
import pytest
from sqlalchemy import update, func
from makerhub.core.db import session_scope
from makerhub.jobs import worker as worker_mod
from makerhub.jobs.models import Job
from makerhub.jobs.queue import enqueue, claim, block_job, reclaim_stale
from makerhub.jobs.worker import handler, run_worker

pytestmark = pytest.mark.usefixtures("isolated_registry")

def _start(ctx, concurrency=2):
    stop = threading.Event()
    t = threading.Thread(target=run_worker, args=(concurrency,), kwargs={"stop": stop, "ctx": ctx}, daemon=True)
    t.start(); return stop, t

def _wait(pred, timeout=15):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred(): return True
        time.sleep(0.05)
    return False

def _states(ids):
    with session_scope() as s: return [s.get(Job, i).state for i in ids]

def test_two_workers_execute_each_job_once(ctx, monkeypatch):
    monkeypatch.setattr(worker_mod, "POLL_INTERVAL_S", 0.05)
    seen, lock = [], threading.Lock()
    @handler("archive_model")
    def h(c, job):
        time.sleep(0.02)
        with lock: seen.append(job.id)
    with session_scope() as s: ids = [enqueue(s, "archive_model", target={"i": i}).id for i in range(20)]
    (s1, t1), (s2, t2) = _start(ctx), _start(ctx)
    assert _wait(lambda: len(seen) >= 20)
    s1.set(); s2.set(); t1.join(5); t2.join(5)
    assert sorted(seen) == sorted(ids) and len(seen) == len(set(seen))
    assert set(_states(ids)) == {"succeeded"}

def test_run_worker_reclaims_stale_on_start(ctx, monkeypatch):
    monkeypatch.setattr(worker_mod, "POLL_INTERVAL_S", 0.05)
    handler("archive_model")(lambda c, job: {"ok": 1})
    with session_scope() as s:
        jid = enqueue(s, "archive_model", target={}).id; claim(s, "dead-worker", ["archive_model"])
        s.execute(update(Job).where(Job.id == jid).values(heartbeat_at=func.now() - timedelta(minutes=10)))
    stop, t = _start(ctx)
    assert _wait(lambda: _states([jid]) == ["succeeded"])
    stop.set(); t.join(5)
    with session_scope() as s: assert s.get(Job, jid).attempts == 2

def test_blocked_job_survives_worker_restart(ctx):
    handler("download_3mf")(lambda c, job: None)
    with session_scope() as s:
        jid = enqueue(s, "download_3mf", target={}, site="cn").id; claim(s, "w0", ["download_3mf"])
        block_job(s, jid, "w0", "cn:three_mf", None)
    for _ in range(2):
        stop, t = _start(ctx); time.sleep(0.3); stop.set(); t.join(5)
    assert _states([jid]) == ["blocked"]

def test_stop_event_ends_loop(ctx):
    stop, t = _start(ctx); stop.set(); t.join(5)
    assert not t.is_alive()

def test_heartbeat_keeps_long_job_alive(ctx, monkeypatch):
    monkeypatch.setattr(worker_mod, "HEARTBEAT_INTERVAL_S", 0.1)
    monkeypatch.setattr(worker_mod, "POLL_INTERVAL_S", 0.05)
    handler("archive_model")(lambda c, job: time.sleep(2))
    with session_scope() as s: jid = enqueue(s, "archive_model", target={}).id
    stop, t = _start(ctx)
    assert _wait(lambda: _states([jid]) == ["running"])
    time.sleep(1.2)
    with session_scope() as s: assert reclaim_stale(s, stale_after_s=1) == 0
    assert _wait(lambda: _states([jid]) == ["succeeded"])
    stop.set(); t.join(5)

def test_main_worker_subcommand_uses_configured_concurrency(monkeypatch):
    import makerhub.__main__ as entry
    calls = []
    monkeypatch.setattr(entry, "run_worker", lambda n, *, stop: calls.append(n))
    assert entry.main(["worker"]) == 0
    assert calls == [4]
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_worker_loop.py -q`
Expected: FAIL，`ImportError: cannot import name 'run_worker'`

- [ ] **Step 3: 实现 `load_handlers`、`make_worker_id`、`run_worker`，修改 `__main__.py`**（`__main__.py` 中 `from makerhub.jobs.worker import run_worker` 置于模块顶层，便于 monkeypatch）

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_worker_loop.py -q`
Expected: PASS（6 passed）

- [ ] **Step 5: Commit**

```bash
git add makerhub/jobs/worker.py makerhub/jobs/__init__.py makerhub/__main__.py makerhub/tests/jobs/test_worker_loop.py
git commit -m "feat: 线程池 worker 主循环、心跳维护与进程入口"
```

---

### Task 9: `EventHub`（LISTEN 线程）与 SSE 流生成器

**Files:**
- Modify: `makerhub/jobs/events.py`
- Test: `makerhub/tests/jobs/test_sse.py`

**Interfaces:**
- Consumes: Task 2 的 `events_after`、`format_sse`、`psycopg_dsn`、`NOTIFY_CHANNEL`
- Produces:
  ```python
  SSE_FALLBACK_WAIT_S = 15.0
  class EventWaiter:
      async def wait(self, timeout: float = SSE_FALLBACK_WAIT_S) -> bool: ...   # 被唤醒 True，超时 False
      def close(self) -> None: ...
  class EventHub:
      def __init__(self, dsn: str) -> None: ...
      def start(self) -> None: ...                 # 幂等；守护线程 LISTEN makerhub_events，断线 5s 后重连
      def subscribe(self) -> EventWaiter: ...      # 须在事件循环内调用
      def stop(self) -> None: ...
  def get_hub() -> EventHub: ...                   # 进程级单例，dsn = psycopg_dsn(get_settings().database_url)，首次调用即 start()
  async def sse_stream(*, last_id: int, prefixes: tuple[str, ...],
                       is_disconnected: Callable[[], Awaitable[bool]],
                       waiter: EventWaiter) -> AsyncIterator[str]: ...
  ```

从 v0 `app/services/state_events.py` 复制并清理：`_listen_for_database_notifications`（改为 `EventHub._run`，去掉 scope 过滤与 `database_configured` 判断）和 `StateEventWaiter`（改为 `EventWaiter`，用 `loop.call_soon_threadsafe(event.set)` 唤醒）。

`sse_stream` 流程：先 `yield "event: ready\ndata: {}\n\n"`；循环：`await is_disconnected()` 为真则结束；`await run_in_threadpool(_fetch, last_id, prefixes)`（`_fetch` 开 `session_scope` 调 `events_after(limit=100)`，返回 `(id, topic, payload)` 元组列表）；逐条 `yield format_sse(...)` 并推进 `last_id`；有事件则立即继续，否则 `await waiter.wait()`，返回 False 时 `yield ": ping\n\n"`；`finally: waiter.close()`。

- [ ] **Step 1: 写失败测试**

```python
import asyncio, threading
from makerhub.core.config import get_settings
from makerhub.core.db import session_scope
from makerhub.jobs.events import publish, EventHub, sse_stream, psycopg_dsn

class StubWaiter:
    def __init__(self): self.closed = False
    async def wait(self, timeout=15): return False
    def close(self): self.closed = True

def _collect(last_id, prefixes, rounds):
    async def run():
        n = {"i": 0}
        async def disconnected():
            n["i"] += 1; return n["i"] > rounds
        w = StubWaiter(); out = [c async for c in sse_stream(last_id=last_id, prefixes=prefixes,
                                                           is_disconnected=disconnected, waiter=w)]
        return out, w
    return asyncio.run(run())

def test_stream_sends_ready_then_matching_events_then_ping():
    with session_scope() as s:
        a = publish(s, "job.updated", {"id": 1}); publish(s, "gate.updated", {"site": "cn"})
    out, w = _collect(0, ("job.",), rounds=2)
    assert out[0] == "event: ready\ndata: {}\n\n"
    assert out[1] == f'id: {a}\nevent: job.updated\ndata: {{"id": 1}}\n\n'
    assert out[2] == ": ping\n\n" and len(out) == 3 and w.closed

def test_stream_resumes_after_last_id():
    with session_scope() as s:
        a = publish(s, "job.updated", {"n": 1}); b = publish(s, "job.updated", {"n": 2})
    out, _ = _collect(a, ("job.",), rounds=1)
    assert [c for c in out if c.startswith("id:")] == [f'id: {b}\nevent: job.updated\ndata: {{"n": 2}}\n\n']

def test_hub_wakes_waiter_on_notify():
    hub = EventHub(psycopg_dsn(get_settings().database_url)); hub.start()
    async def run():
        waiter = hub.subscribe(); await asyncio.sleep(0.5)   # 等 LISTEN 建立
        def pub():
            with session_scope() as s: publish(s, "job.created", {"id": 9})
        threading.Thread(target=pub).start()
        try: return await waiter.wait(timeout=5)
        finally: waiter.close()
    try:
        assert asyncio.run(run()) is True
    finally:
        hub.stop()
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_sse.py -q`
Expected: FAIL，`ImportError: cannot import name 'EventHub'`

- [ ] **Step 3: 实现 `EventWaiter`、`EventHub`、`get_hub`、`sse_stream`**

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_sse.py -q`
Expected: PASS（3 passed）

- [ ] **Step 5: Commit**

```bash
git add makerhub/jobs/events.py makerhub/tests/jobs/test_sse.py
git commit -m "feat: LISTEN/NOTIFY 事件中心与可续传 SSE 流"
```

---

### Task 10: 任务 HTTP API 与 `/api/events` 路由

**Files:**
- Create: `makerhub/jobs/api.py`
- Modify: `makerhub/core/app.py`（`create_app()` 挂载 `makerhub.jobs.api.router`）
- Test: `makerhub/tests/jobs/test_api.py`

**Interfaces:**
- Consumes: Task 3 `get_job`、`cancel`、`retry_job`、`job_to_dict`；Task 2 `events_after`、`latest_event_id`；Task 9 `get_hub`、`sse_stream`；`require_user()`、`get_session`
- Produces（全部 `Depends(require_user())`）：
  - `GET /api/jobs?state=&kind=&site=&limit=50&before_id=` → `{"items": [job_dict...], "next_before_id": int | None, "counts": {state: int}}`；按 `id DESC`，`limit` 范围 1–200（越界 422）；`next_before_id` = 本页最后一条 id（本页不足 `limit` 时为 `None`）；`counts` 为全表各状态计数（6 个键都在，缺省 0）
  - `GET /api/jobs/counts` → `{"counts": {...}}`
  - `GET /api/jobs/{id}` → `job_dict` + `"events": [{"id","ts","topic","payload"}...]`（该 job 最近 50 条，升序）
  - `POST /api/jobs/{id}/cancel` → `job_dict`；`POST /api/jobs/{id}/retry` → `job_dict`
  - `GET /api/events?topics=job.,gate.` → `text/event-stream`；`Last-Event-ID` 请求头优先，其次 `?last_event_id=`，都没有时从 `latest_event_id()` 开始（不回放历史）；`topics` 逗号分隔前缀，缺省为全部；响应头 `Cache-Control: no-cache`、`X-Accel-Buffering: no`
  - 错误：`MakerHubError` 由阶段 01 全局处理器转成 `{"code","message","detail"}` + `http_status`

- [ ] **Step 1: 写失败测试**

```python
from sqlalchemy import update
from makerhub.core.db import session_scope
from makerhub.jobs import api as jobs_api
from makerhub.jobs.models import Job
from makerhub.jobs.queue import enqueue

def _jobs(n, **kw):
    with session_scope() as s: return [enqueue(s, "archive_model", target={"i": i}, **kw).id for i in range(n)]

def test_jobs_routes_require_login(client):
    assert client.get("/api/jobs").status_code == 401
    assert client.get("/api/events").status_code == 401

def test_list_jobs_filters_paginates_and_counts(auth_client):
    ids = _jobs(3)
    with session_scope() as s: s.execute(update(Job).where(Job.id == ids[0]).values(state="failed"))
    r = auth_client.get("/api/jobs", params={"limit": 2}).json()
    assert [j["id"] for j in r["items"]] == [ids[2], ids[1]] and r["next_before_id"] == ids[1]
    assert r["counts"] == {"queued": 2, "running": 0, "succeeded": 0, "failed": 1, "blocked": 0, "cancelled": 0}
    r2 = auth_client.get("/api/jobs", params={"limit": 2, "before_id": ids[1]}).json()
    assert [j["id"] for j in r2["items"]] == [ids[0]] and r2["next_before_id"] is None
    assert [j["id"] for j in auth_client.get("/api/jobs", params={"state": "failed"}).json()["items"]] == [ids[0]]
    assert auth_client.get("/api/jobs", params={"limit": 500}).status_code == 422

def test_get_job_includes_events(auth_client):
    [jid] = _jobs(1)
    body = auth_client.get(f"/api/jobs/{jid}").json()
    assert body["id"] == jid and [e["topic"] for e in body["events"]] == ["job.created"]

def test_cancel_and_retry_endpoints(auth_client):
    [jid] = _jobs(1)
    assert auth_client.post(f"/api/jobs/{jid}/cancel").json()["state"] == "cancelled"
    assert auth_client.post(f"/api/jobs/{jid}/retry").json()["state"] == "queued"
    r = auth_client.post(f"/api/jobs/{jid}/retry")
    assert r.status_code == 409 and r.json()["code"] == "job_state_conflict"
    r = auth_client.post("/api/jobs/999999/cancel")
    assert r.status_code == 404 and r.json()["code"] == "job_not_found"

def test_events_route_passes_last_event_id_and_prefixes(auth_client, monkeypatch):
    seen = {}
    async def fake_stream(*, last_id, prefixes, is_disconnected, waiter):
        seen.update(last_id=last_id, prefixes=prefixes); yield "event: ready\ndata: {}\n\n"
    class FakeHub:
        def subscribe(self): return object()
    monkeypatch.setattr(jobs_api, "sse_stream", fake_stream)
    monkeypatch.setattr(jobs_api, "get_hub", lambda: FakeHub())
    r = auth_client.get("/api/events", params={"topics": "job.,gate."}, headers={"Last-Event-ID": "42"})
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.text.startswith("event: ready") and seen == {"last_id": 42, "prefixes": ("job.", "gate.")}
```

- [ ] **Step 2: 运行确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_api.py -q`
Expected: FAIL，`ModuleNotFoundError: makerhub.jobs.api` 或 404

- [ ] **Step 3: 实现 `router` 与上述路由，`create_app()` 挂载**（`api.py` 内 `from makerhub.jobs.events import get_hub, sse_stream` 于模块顶层，便于 monkeypatch；`/api/jobs/counts` 必须在 `/api/jobs/{id}` 之前声明）

- [ ] **Step 4: 运行确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/jobs/test_api.py -q`
Expected: PASS（5 passed）

- [ ] **Step 5: Commit**

```bash
git add makerhub/jobs/api.py makerhub/core/app.py makerhub/tests/jobs/test_api.py
git commit -m "feat: 任务列表/详情/取消/重试 API 与 SSE 路由"
```

---

### Task 11: 前端任务 API 封装与共享事件订阅

**Files:**
- Create: `webui/src/api/jobs.js`、`webui/src/stores/events.js`
- Test: `webui/src/api/jobs.test.js`、`webui/src/stores/events.test.js`

**Interfaces:**
- Consumes: 阶段 01 `request(method, path, body?)`；Task 10 路由
- Produces:
  ```js
  // webui/src/api/jobs.js
  export function listJobs({ state, kind, site, limit = 50, beforeId } = {}) // GET /api/jobs?...（参数顺序 state, kind, site, limit, before_id；空值不拼接；beforeId → before_id）
  export function getJobCounts()      // GET /api/jobs/counts
  export function getJob(id)          // GET /api/jobs/:id
  export function cancelJob(id)       // POST /api/jobs/:id/cancel
  export function retryJob(id)        // POST /api/jobs/:id/retry
  // webui/src/stores/events.js
  export const EVENT_TOPICS = ['job.created', 'job.updated', 'job.progress']   // 后续阶段追加主题
  export function subscribeEvents(prefixes, onEvent) // onEvent(topic, data, lastEventId)；返回 unsubscribe()
  ```
  `subscribeEvents`：首个订阅者出现时创建唯一 `new EventSource('/api/events', { withCredentials: true })`（不带 `topics`，前端过滤），为 `EVENT_TOPICS` 每个主题 `addEventListener`，收到后 `JSON.parse(e.data)` 分发给前缀匹配的订阅者；最后一个订阅者退订时 `close()` 并置空。浏览器原生 `EventSource` 自动带 `Last-Event-ID` 重连，不额外实现。

- [ ] **Step 1: 写失败测试**

```js
// webui/src/api/jobs.test.js
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { listJobs, cancelJob, retryJob, getJob } from './jobs.js'

const ok = (body) => Promise.resolve(new Response(JSON.stringify(body), { status: 200, headers: { 'content-type': 'application/json' } }))
beforeEach(() => { globalThis.fetch = vi.fn(() => ok({ items: [], counts: {}, next_before_id: null })) })

describe('jobs api', () => {
  it('拼接筛选参数并忽略空值', async () => {
    await listJobs({ state: 'failed', limit: 50, beforeId: 10, kind: '' })
    const [url, init] = fetch.mock.calls[0]
    expect(url).toBe('/api/jobs?state=failed&limit=50&before_id=10')
    expect((init?.method || 'GET').toUpperCase()).toBe('GET')
  })
  it('取消与重试使用 POST', async () => {
    await cancelJob(5); await retryJob(6); await getJob(7)
    expect(fetch.mock.calls.map(([u, i]) => [u, (i?.method || 'GET').toUpperCase()])).toEqual([
      ['/api/jobs/5/cancel', 'POST'], ['/api/jobs/6/retry', 'POST'], ['/api/jobs/7', 'GET']])
  })
  it('错误响应保留 code', async () => {
    fetch.mockImplementationOnce(() => Promise.resolve(new Response(JSON.stringify({ code: 'job_state_conflict', message: '状态不允许', detail: {} }), { status: 409, headers: { 'content-type': 'application/json' } })))
    await expect(retryJob(1)).rejects.toMatchObject({ code: 'job_state_conflict' })
  })
})
```

```js
// webui/src/stores/events.test.js
import { describe, it, expect, vi, beforeEach } from 'vitest'

class FakeES {
  static instances = []
  constructor(url, opts) { this.url = url; this.opts = opts; this.listeners = {}; this.close = vi.fn(); FakeES.instances.push(this) }
  addEventListener(t, fn) { (this.listeners[t] ||= []).push(fn) }
  emit(t, data, id) { (this.listeners[t] || []).forEach((fn) => fn({ data: JSON.stringify(data), lastEventId: id })) }
}
beforeEach(() => { FakeES.instances = []; globalThis.EventSource = FakeES; vi.resetModules() })

describe('subscribeEvents', () => {
  it('多个订阅者共享一个 EventSource 并按前缀分发', async () => {
    const { subscribeEvents } = await import('./events.js')
    const a = vi.fn(); const b = vi.fn()
    const ua = subscribeEvents(['job.'], a); const ub = subscribeEvents(['gate.'], b)
    expect(FakeES.instances).toHaveLength(1)
    expect(FakeES.instances[0].url).toBe('/api/events')
    FakeES.instances[0].emit('job.updated', { id: 1, state: 'running' }, '7')
    expect(a).toHaveBeenCalledWith('job.updated', { id: 1, state: 'running' }, '7')
    expect(b).not.toHaveBeenCalled()
    ua(); expect(FakeES.instances[0].close).not.toHaveBeenCalled()
    ub(); expect(FakeES.instances[0].close).toHaveBeenCalledTimes(1)
  })
})
```

- [ ] **Step 2: 运行确认失败**

Run: `npm --prefix webui test -- src/api/jobs.test.js src/stores/events.test.js`
Expected: FAIL，无法解析 `./jobs.js` / `./events.js`

- [ ] **Step 3: 实现 `jobs.js`、`events.js`**

- [ ] **Step 4: 运行确认通过**

Run: `npm --prefix webui test -- src/api/jobs.test.js src/stores/events.test.js`
Expected: PASS（4 passed）

- [ ] **Step 5: Commit**

```bash
git add webui/src/api/jobs.js webui/src/api/jobs.test.js webui/src/stores/events.js webui/src/stores/events.test.js
git commit -m "feat: 前端任务 API 封装与共享 SSE 订阅"
```

---

### Task 12: 任务展示组件（状态徽章、错误原因、任务表）

**Files:**
- Create: `webui/src/components/jobs/format.js`、`webui/src/components/jobs/errorReasons.js`
- Create: `webui/src/components/jobs/JobStateBadge.vue`、`JobErrorReason.vue`、`JobTable.vue`
- Test: `webui/src/components/jobs/jobs-components.test.js`

**Interfaces:**
- Consumes: Task 10 的 job dict 字段（`id, kind, site, site_label, target, state, attempts, max_attempts, blocked_by, last_error_code, last_error, progress_percent, progress_message, updated_at`）
- Produces:
  ```js
  // format.js
  export const KIND_LABELS = { archive_model: '归档模型', discover_batch: '批量发现', download_3mf: '下载 3MF',
    sync_subscription: '同步订阅', refresh_model: '源端刷新', organize_local: '本地整理', render_preview: '渲染封面' }
  export const STATE_LABELS = { queued: '排队中', running: '运行中', succeeded: '已完成', failed: '失败', blocked: '已阻塞', cancelled: '已取消' }
  export function formatDateTime(iso)   // Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', 年月日时分秒, hour12: false })；空值返回 '—'
  export function targetSummary(target) // target.title || target.url || target.model_id || JSON.stringify(target) 截断 80 字符
  export function blockedText(blockedBy, siteLabel) // "cn:three_mf" + "国内站" -> "等待 国内站 3MF 门禁"；kind browse -> "浏览"；非门禁 key 原样返回
  // errorReasons.js
  export const ERROR_REASONS = { [code]: { reason, action } }   // 见下表
  export function describeError(code, error) // 未知 code -> { reason: `错误代码 ${code}`, action: '在日志页查看详情' }；rate_limited 的 action 带 retry_after_s
  ```
  - `JobStateBadge` props：`state: String (required)`、`blockedBy: String = ''`、`siteLabel: String = ''`；渲染 `STATE_LABELS[state]`，根元素 class `job-state job-state--${state}`；`state === 'blocked'` 时附 `<small>` 显示 `blockedText(...)`。
  - `JobErrorReason` props：`code: String = ''`、`error: Object = null`；`code` 为空不渲染；否则渲染 `.job-error__reason` 与 `.job-error__action`。
  - `JobTable` props：`jobs: Array (required)`、`busyIds: Array = []`；emits：`select(id)`（点行）、`cancel(id)`、`retry(id)`（按钮 `@click.stop`）。列：ID、类型、站点、目标、状态、进度、尝试、更新时间、操作。`queued/running/blocked` 显示「取消」（`data-test="cancel-<id>"`），`failed/cancelled` 显示「重试」（`data-test="retry-<id>"`），`busyIds` 含该 id 时按钮 `disabled`。`running` 行进度列显示 `${Math.round(progress_percent)}% ${progress_message}`；`failed/blocked` 行在目标下方渲染 `JobErrorReason`。空列表显示「暂无任务」。

`ERROR_REASONS`（文案固定）：

| code | reason | action |
|---|---|---|
| `proxy_error` | 代理连接失败 | 检查设置页中该站点的代理配置 |
| `network_error` | 网络请求失败 | 系统会自动重试；持续失败请检查 NAS 网络 |
| `browser_unavailable` | CloakBrowser 无法连接 | 检查 cloakbrowser 容器是否在运行 |
| `auth_expired` | 站点登录已过期 | 在首页「需要你处理」中重新登录该站点 |
| `verification_required` | 需要完成 MakerWorld 验证 | 在首页「需要你处理」完成验证后自动恢复 |
| `cloudflare_challenge` | 需要通过 Cloudflare 验证 | 在首页「需要你处理」完成验证后自动恢复 |
| `not_found` | 源端模型不存在或已删除 | 无需重试 |
| `rate_limited` | 请求过于频繁被限流 | 约 {retry_after_s} 秒后自动重试（无值时：稍后自动重试） |
| `parse_error` | 页面解析失败 | 可能是源站改版，请在日志页导出详情反馈 |
| `worker_lost` | 执行进程中断 | 已超过最大尝试次数，可手动重试 |
| `internal_error` | 内部错误 | 在日志页查看详情 |

- [ ] **Step 1: 写失败测试**

```js
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import JobStateBadge from './JobStateBadge.vue'
import JobErrorReason from './JobErrorReason.vue'
import JobTable from './JobTable.vue'
import { blockedText, formatDateTime } from './format.js'

const job = (o = {}) => ({ id: 1, kind: 'archive_model', site: 'cn', site_label: '国内站', target: { url: 'https://x/1' },
  state: 'queued', attempts: 0, max_attempts: 5, blocked_by: null, last_error_code: null, last_error: null,
  progress_percent: null, progress_message: null, updated_at: '2026-12-10T00:00:00Z', ...o })

describe('format', () => {
  it('门禁 key 转中文并按上海时区展示', () => {
    expect(blockedText('cn:three_mf', '国内站')).toBe('等待 国内站 3MF 门禁')
    expect(blockedText('quota:cn:three_mf', '国内站')).toBe('quota:cn:three_mf')
    expect(formatDateTime('2026-12-10T00:00:00Z')).toContain('08:00:00')
    expect(formatDateTime(null)).toBe('—')
  })
})

describe('JobStateBadge', () => {
  it('blocked 显示门禁说明', () => {
    const w = mount(JobStateBadge, { props: { state: 'blocked', blockedBy: 'cn:three_mf', siteLabel: '国内站' } })
    expect(w.classes()).toContain('job-state--blocked')
    expect(w.text()).toContain('已阻塞'); expect(w.text()).toContain('等待 国内站 3MF 门禁')
  })
})

describe('JobErrorReason', () => {
  it('类型化原因与建议动作', () => {
    const w = mount(JobErrorReason, { props: { code: 'proxy_error', error: { code: 'proxy_error', message: 'reset', detail: {} } } })
    expect(w.find('.job-error__reason').text()).toBe('代理连接失败')
    expect(w.find('.job-error__action').text()).toBe('检查设置页中该站点的代理配置')
  })
  it('未知 code 显示代码而非笼统文案', () => {
    const w = mount(JobErrorReason, { props: { code: 'weird_code' } })
    expect(w.text()).toContain('weird_code'); expect(w.text()).not.toContain('服务不可用')
  })
  it('rate_limited 显示等待秒数', () => {
    const w = mount(JobErrorReason, { props: { code: 'rate_limited', error: { detail: { retry_after_s: 120 } } } })
    expect(w.text()).toContain('120')
  })
})

describe('JobTable', () => {
  it('按状态显示操作并发出事件', async () => {
    const w = mount(JobTable, { props: { jobs: [job(), job({ id: 2, state: 'failed', last_error_code: 'not_found' })], busyIds: [] } })
    await w.find('[data-test="cancel-1"]').trigger('click')
    await w.find('[data-test="retry-2"]').trigger('click')
    expect(w.emitted('cancel')).toEqual([[1]]); expect(w.emitted('retry')).toEqual([[2]])
    expect(w.emitted('select')).toBeUndefined()
    expect(w.find('[data-test="retry-1"]').exists()).toBe(false)
    expect(w.text()).toContain('源端模型不存在或已删除')
    await w.findAll('tbody tr')[0].trigger('click')
    expect(w.emitted('select')).toEqual([[1]])
  })
  it('busy 禁用按钮、运行中显示进度、空列表提示', () => {
    const w = mount(JobTable, { props: { jobs: [job({ state: 'running', progress_percent: 42.4, progress_message: '下载图片' })], busyIds: [1] } })
    expect(w.find('[data-test="cancel-1"]').attributes('disabled')).toBeDefined()
    expect(w.text()).toContain('42% 下载图片')
    expect(mount(JobTable, { props: { jobs: [] } }).text()).toContain('暂无任务')
  })
})
```

- [ ] **Step 2: 运行确认失败**

Run: `npm --prefix webui test -- src/components/jobs`
Expected: FAIL，无法解析组件

- [ ] **Step 3: 实现 `format.js`、`errorReasons.js` 与三个组件**（样式只用阶段 01 的设计令牌/CSS 变量，紧凑表格，6px 圆角徽章）

- [ ] **Step 4: 运行确认通过**

Run: `npm --prefix webui test -- src/components/jobs`
Expected: PASS（7 passed）

- [ ] **Step 5: Commit**

```bash
git add webui/src/components/jobs/
git commit -m "feat: 任务状态徽章、类型化错误原因与任务表组件"
```

---

### Task 13: 任务页 `TasksPage` 与详情面板

**Files:**
- Create: `webui/src/components/jobs/JobDetailPanel.vue`
- Create: `webui/src/pages/TasksPage.vue`
- Modify: `webui/src/router.js`（`/tasks` → `TasksPage`，`name: 'tasks'`）
- Test: `webui/src/pages/TasksPage.test.js`、`webui/src/components/jobs/JobDetailPanel.test.js`

**Interfaces:**
- Consumes: Task 11 `listJobs`、`getJobCounts`、`getJob`、`cancelJob`、`retryJob`、`subscribeEvents`；Task 12 组件与 `formatDateTime`
- Produces:
  - `JobDetailPanel` props：`jobId: Number (required)`；emits：`close`。挂载及 `jobId` 变化时 `getJob(jobId)`；显示类型/站点/状态（`JobStateBadge`）、`JobErrorReason`、`<pre data-test="target">`（`JSON.stringify(target, null, 2)`）、`result`（非空时）、事件时间线 `data-test="event"`（每条 `formatDateTime(ts)` + topic + `payload.state ?? payload.progress_message ?? ''`）；关闭按钮 `data-test="close"`。
  - `TasksPage`（无 props）：
    - 状态页签 `data-test="tab-<key>"`，key ∈ `all, running, queued, blocked, failed, succeeded, cancelled`，标签文字为 `全部` 或 `STATE_LABELS[key]`，后附计数（`all` = 各状态之和）。
    - 挂载：`listJobs({ limit: 50 })`（`all` 不传 state），用响应的 `items/counts/next_before_id`；切页签重新 `listJobs({ state, limit: 50 })`。
    - `next_before_id` 非空时显示「加载更多」`data-test="load-more"`，点击 `listJobs({ state, limit: 50, beforeId })` 追加（`all` 页签同样不传 `state` 键）。
    - `JobTable` 的 `cancel/retry`：将 id 放入 `busyIds` → 调 API → 用返回 job 替换行（若新状态不符合当前页签则移除）→ 移出 `busyIds`；失败时在 `data-test="action-error"` 显示 `${err.code}：${err.message}`。
    - `select` 打开 `JobDetailPanel`，`close` 关闭。
    - 挂载时 `subscribeEvents(['job.'], onEvent)`，卸载时调用返回的退订函数。`onEvent`：`job.updated` / `job.progress` → 按 id 合并字段到已有行（`job.updated` 后若不符合当前页签则移除）；`job.created` → 当前页签为 `all` 或 `queued` 时插到列表顶部（id 已存在则忽略）；任何 `job.created`/`job.updated` 都触发防抖 1000ms 的 `getJobCounts()` 刷新计数。

- [ ] **Step 1: 写失败测试**

```js
// webui/src/pages/TasksPage.test.js
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

vi.mock('../api/jobs.js', () => ({ listJobs: vi.fn(), getJobCounts: vi.fn(), getJob: vi.fn(), cancelJob: vi.fn(), retryJob: vi.fn() }))
vi.mock('../stores/events.js', () => ({ subscribeEvents: vi.fn() }))
import * as api from '../api/jobs.js'
import { subscribeEvents } from '../stores/events.js'
import TasksPage from './TasksPage.vue'

const counts = { queued: 1, running: 0, succeeded: 0, failed: 1, blocked: 0, cancelled: 0 }
const job = (o) => ({ id: 1, kind: 'archive_model', site: 'cn', site_label: '国内站', target: {}, state: 'queued',
  attempts: 0, max_attempts: 5, updated_at: '2026-12-10T00:00:00Z', ...o })
let onEvent; const unsubscribe = vi.fn()

beforeEach(() => {
  vi.useFakeTimers(); vi.clearAllMocks()
  api.listJobs.mockResolvedValue({ items: [job({ id: 2, state: 'failed', last_error_code: 'not_found' }), job({ id: 1 })], counts, next_before_id: null })
  api.getJobCounts.mockResolvedValue({ counts: { ...counts, queued: 2 } })
  subscribeEvents.mockImplementation((p, fn) => { onEvent = fn; return unsubscribe })
})
afterEach(() => vi.useRealTimers())

describe('TasksPage', () => {
  it('加载列表与计数并订阅 job 事件', async () => {
    const w = mount(TasksPage); await flushPromises()
    expect(api.listJobs).toHaveBeenCalledWith({ limit: 50 })
    expect(w.find('[data-test="tab-all"]').text()).toContain('2')
    expect(w.find('[data-test="tab-failed"]').text()).toContain('1')
    expect(subscribeEvents).toHaveBeenCalledWith(['job.'], expect.any(Function))
    w.unmount(); expect(unsubscribe).toHaveBeenCalled()
  })
  it('切换页签按状态请求', async () => {
    const w = mount(TasksPage); await flushPromises()
    await w.find('[data-test="tab-failed"]').trigger('click'); await flushPromises()
    expect(api.listJobs).toHaveBeenLastCalledWith({ state: 'failed', limit: 50 })
  })
  it('重试成功替换行，失败显示错误代码', async () => {
    api.retryJob.mockResolvedValueOnce(job({ id: 2, state: 'queued' }))
    const w = mount(TasksPage); await flushPromises()
    await w.find('[data-test="retry-2"]').trigger('click'); await flushPromises()
    expect(api.retryJob).toHaveBeenCalledWith(2)
    expect(w.find('[data-test="cancel-2"]').exists()).toBe(true)
    api.cancelJob.mockRejectedValueOnce(Object.assign(new Error('状态不允许'), { code: 'job_state_conflict' }))
    await w.find('[data-test="cancel-1"]').trigger('click'); await flushPromises()
    expect(w.find('[data-test="action-error"]').text()).toContain('job_state_conflict')
  })
  it('SSE 事件合并行、插入新任务并防抖刷新计数', async () => {
    const w = mount(TasksPage); await flushPromises()
    onEvent('job.progress', { id: 1, progress_percent: 50, progress_message: '下载图片' }, '10')
    onEvent('job.updated', job({ id: 1, state: 'running', progress_percent: 50, progress_message: '下载图片' }), '11')
    onEvent('job.created', job({ id: 3 }), '12'); onEvent('job.created', job({ id: 3 }), '12')
    await flushPromises()
    expect(w.text()).toContain('50% 下载图片')
    expect(w.findAll('tbody tr')).toHaveLength(3)
    expect(api.getJobCounts).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1000); await flushPromises()
    expect(api.getJobCounts).toHaveBeenCalledTimes(1)
    expect(w.find('[data-test="tab-queued"]').text()).toContain('2')
  })
  it('失败页签中任务被重新排队后移除', async () => {
    api.listJobs.mockResolvedValue({ items: [job({ id: 2, state: 'failed' })], counts, next_before_id: null })
    const w = mount(TasksPage); await flushPromises()
    await w.find('[data-test="tab-failed"]').trigger('click'); await flushPromises()
    onEvent('job.updated', job({ id: 2, state: 'queued' }), '20'); await flushPromises()
    expect(w.findAll('tbody tr').length).toBe(0)
  })
  it('加载更多追加下一页', async () => {
    api.listJobs.mockResolvedValueOnce({ items: [job({ id: 5 })], counts, next_before_id: 5 })
      .mockResolvedValueOnce({ items: [job({ id: 4 })], counts, next_before_id: null })
    const w = mount(TasksPage); await flushPromises()
    await w.find('[data-test="load-more"]').trigger('click'); await flushPromises()
    expect(api.listJobs).toHaveBeenLastCalledWith({ limit: 50, beforeId: 5 })
    expect(w.findAll('tbody tr')).toHaveLength(2); expect(w.find('[data-test="load-more"]').exists()).toBe(false)
  })
})
```

```js
// webui/src/components/jobs/JobDetailPanel.test.js
import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
vi.mock('../../api/jobs.js', () => ({ getJob: vi.fn() }))
import { getJob } from '../../api/jobs.js'
import JobDetailPanel from './JobDetailPanel.vue'

describe('JobDetailPanel', () => {
  it('加载详情、时间线并可关闭', async () => {
    getJob.mockResolvedValue({ id: 9, kind: 'download_3mf', site: 'cn', site_label: '国内站', state: 'blocked',
      blocked_by: 'cn:three_mf', target: { model_id: '123' }, last_error_code: 'verification_required', last_error: null,
      result: null, events: [{ id: 1, ts: '2026-12-10T00:00:00Z', topic: 'job.created', payload: { state: 'queued' } },
                             { id: 2, ts: '2026-12-10T00:01:00Z', topic: 'job.updated', payload: { state: 'blocked' } }] })
    const w = mount(JobDetailPanel, { props: { jobId: 9 } }); await flushPromises()
    expect(getJob).toHaveBeenCalledWith(9)
    expect(w.find('[data-test="target"]').text()).toContain('"model_id": "123"')
    expect(w.findAll('[data-test="event"]')).toHaveLength(2)
    expect(w.text()).toContain('需要完成 MakerWorld 验证')
    await w.find('[data-test="close"]').trigger('click')
    expect(w.emitted('close')).toHaveLength(1)
  })
})
```

- [ ] **Step 2: 运行确认失败**

Run: `npm --prefix webui test -- src/pages/TasksPage.test.js src/components/jobs/JobDetailPanel.test.js`
Expected: FAIL，无法解析 `./TasksPage.vue` / `./JobDetailPanel.vue`

- [ ] **Step 3: 实现 `JobDetailPanel.vue`、`TasksPage.vue`，修改 `router.js`**（`TasksPage.vue` 超过 400 行时把页签条拆成 `components/jobs/JobStateTabs.vue`）

- [ ] **Step 4: 运行确认通过并构建**

Run: `npm --prefix webui test -- src/pages/TasksPage.test.js src/components/jobs/JobDetailPanel.test.js && npm --prefix webui run build`
Expected: PASS（7 passed），构建无错误

- [ ] **Step 5: Commit**

```bash
git add webui/src/pages/TasksPage.vue webui/src/pages/TasksPage.test.js webui/src/components/jobs/JobDetailPanel.vue webui/src/components/jobs/JobDetailPanel.test.js webui/src/router.js
git commit -m "feat: 任务页（筛选/取消/重试/实时更新）与任务详情面板"
```

---

### Task 14: 阶段收尾：全量测试与约束检查

**Files:**
- Modify: 仅限修复本步骤发现的问题所涉及的本阶段文件

**Interfaces:**
- Consumes: 阶段 01–03 全部产出
- Produces: 阶段 03 完成状态（接口 E 全部可用）

- [ ] **Step 1: 确认接口 E 全部可从包根导入**

Run: `.venv-v1/bin/python -c "from makerhub.jobs import JobKind, JobState, Job, enqueue, unblock, cancel, handler, JobContext, run_worker, decide, Decision, publish; print('ok')"`
Expected: 输出 `ok`

- [ ] **Step 2: 运行后端全部测试（阶段 01、02、03）**

Run: `.venv-v1/bin/pytest makerhub -q`
Expected: 全部 PASS，0 failed / 0 error

- [ ] **Step 3: 运行前端全部测试与构建**

Run: `npm --prefix webui test && npm --prefix webui run build`
Expected: 全部 PASS，构建成功

- [ ] **Step 4: 约束检查**

Run: `find makerhub webui/src -type f \( -name '*.py' -o -name '*.js' -o -name '*.vue' \) -not -path '*/node_modules/*' | xargs wc -l | awk '$2 != "total" && $1 > 800'`
Expected: 无输出

Run: `grep -rnE "==\s*['\"](cn|global)['\"]" makerhub/jobs webui/src/components/jobs webui/src/pages/TasksPage.vue`
Expected: 无输出

Run: `git status --porcelain app frontend tests`
Expected: 无输出（v0 代码未被修改）

- [ ] **Step 5: 若前述步骤有修复则提交**

```bash
git add makerhub webui
git commit -m "test: 阶段 03 任务队列与事件全量测试通过"
```

---

## Self-Review 记录

1. **Spec 覆盖**：§5.6 字段/状态/SKIP LOCKED/按错误重试/`job_events`+SSE/kinds → Task 1–10；§5.4「进入非 ok 即熔断、恢复后自动转回 queued」→ Task 5（`mark_ok`→`unblock`、`sweep_blocked`）、Task 7（门禁预检与 `trip_gate`）；§5.4「网络/代理错误不得判定为 Cookie 失效」→ Task 7 `test_transient_error_reschedules_with_backoff_without_tripping_gate`；§5.9「状态通过 SSE 实时更新；每个错误展示类型化原因与建议动作」→ Task 11–13；总计划 Review Focus「验证进行中 worker 重启」→ Task 8 `test_blocked_job_survives_worker_restart`。额度阻塞（`blocked_by` 为额度 key）由阶段 04 使用通用 `block_job`/`unblock`，本阶段保证非门禁 key 不被 `sweep_blocked` 误放（Task 5）。首页「需要你处理」与任务页内嵌验证卡片属于阶段 05。
2. **步骤检查**：每个代码步骤都有文件 + 签名 + 规定值；只在领取 SQL、`execute_claimed` 流程、决策表处给出算法，其余由签名与测试决定。
3. **类型一致**：`block_job(session, job_id, worker_id, blocked_by, error)` 在 Task 4/5/7/8 一致；`claim(..., kinds, *, limit)` 一致；`reclaim_stale(session, *, stale_after_s)` 一致；job dict 错误字段统一为 `last_error_code` + `last_error`；前端 `beforeId` ↔ 后端 `before_id` 在 Task 11 明确映射。
4. **Review Focus**：五条均已落到具体测试（Task 3、7、5、2/3、9）。
5. **篇幅**：测试代码占主体，生产代码只给签名与少量算法，没有函数体转录。
