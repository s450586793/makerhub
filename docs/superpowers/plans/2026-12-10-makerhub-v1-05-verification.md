# MakerHub v1 阶段 05：内嵌验证卡片（verification）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 门禁非 `ok` 时，首页「需要你处理」区与任务页直接渲染卡片（无按钮）：`verification_required` → MW 官方验证码卡片；`cloudflare_challenge` / `auth_expired` → 嵌入 CloakBrowser 窗口（不可嵌入时降级为直达链接）；完成后自动复测 → `mark_ok` → 队列 `unblock`，卡片经 SSE 实时出现/消失。

**Architecture:** 配合总计划 `2026-12-10-makerhub-v1-00-master.md` 执行（目录结构与接口 A–F 以总计划为准）。后端 `makerhub/verification/` 在 app 进程内维护「每站点一个」的内存验证码会话（`VerificationManager`，10 分钟过期），取题/提交只经 `BrowserGateway.get_challenge / submit_challenge`；`attention.py` 把 `account_gates` 聚合成卡片列表，`viewer.py` 负责 CloakBrowser 窗口可嵌入探测与限频复测；门禁与会话变化通过 `jobs.events.publish` 推 SSE（topic `gate.updated` / `verification.updated`，沿用阶段 3 的点分主题命名）。前端 `webui/src/components/verification/` 移植 v0 `geetestFrame.js` 与 `manualVerification.js`（改为卡片内联、自动重新取题、无按钮），`AttentionPanel` 同时挂在首页与任务页。

**Tech Stack:** Python 3.12、FastAPI、SQLAlchemy 2.0、httpx、pytest + pgserver；Vue 3 + vitest + @vue/test-utils（`vi.useFakeTimers`）。

**Spec:** [docs/superpowers/specs/2026-12-10-makerhub-v1-rewrite-design.md](../specs/2026-12-10-makerhub-v1-rewrite-design.md)（§5.4 账号门禁、§5.5 内嵌验证卡片、§5.9 前端、§6 复用清单）

## Global Constraints

- 反目标：**禁止任何自动解验证码 / 自动点击人机验证**（GeeTest 识别、Turnstile 自动点选、captcha vision、OpenCV）。验证只能由用户在内嵌卡片里完成；系统不代替用户点击或作答。不移植 `makerworld_captcha_vision.py`、`cloakbrowser_verification.mjs`。
- 卡片直接渲染，**无「去验证」按钮**；所有卡片组件内 `button` 元素数量为 0（vitest 断言）。
- 验证码会话有效期 `SESSION_SECONDS = 600`（10 分钟），过期后由前端在卡片可见时自动重新取题；同一站点同时只有一个会话。
- 失败冷却 `FAILURE_COOLDOWN_S = 15`：冷却期内重复 `ensure` 不再访问 MW。
- 多站点同时需要验证时各显示一张卡片，标明站点（`SiteProfile.label`）。
- 3MF 验证卡片与 Cloudflare 窗口均适用于 `three_mf` 与 `browse` 门禁：哪个门禁被拦，就按其拦截类型显示对应卡片。
- 业务代码禁止 `if site == "cn"` / `== "global"`；站点顺序与名称只来自 `all_sites()` / `get_site()`。
- 网络 / 代理 / 浏览器不可用错误**不得**改变门禁状态（不得判定为 `auth_expired`）。
- API 响应与日志不得含公网地址、签名 URL、Cookie、Token：CloakBrowser 公开地址只出现在 `GET /api/verification/{site}/viewer` 的 302 `Location` 头里；JSON 中只给 `viewer_path`。日志统一经 `log_event`（内部 redact）。
- 会话保存在 app 进程内存：app 必须单进程运行（uvicorn `--workers 1`，阶段 1 已如此）；worker 进程不使用 `VerificationManager`。
- 单文件 ≤ 800 行（含测试文件）。
- UI 遵循 `AGENTS.md` 与 `docs/UI_DESIGN_SYSTEM.md`：深色紧凑工作台、light/dark/auto、6/8px 圆角、无渐变/玻璃拟态/emoji。
- 命令：后端 `.venv-v1/bin/pytest makerhub -q`；前端 `npm --prefix webui test`；构建 `npm --prefix webui run build`。
- Commit 信息中文，`类型: 描述`。
- 测试中构造类型化错误写作 `VerificationRequired("需要验证", detail={...})`；若阶段 1 `MakerHubError.__init__` 签名不同，按实际签名调整构造方式，断言不变。
- 测试夹具：阶段 1 根 conftest 已在 session 级启动 `pgserver` 并 `alembic upgrade head`（与阶段 3 计划相同假设）；已登录 / 未登录 TestClient 夹具记作 `auth_client` / `client`（名字不同则在本目录 conftest 做别名夹具）。本阶段在 `makerhub/tests/verification/conftest.py`（Task 2 创建）中定义：autouse `clean_db`（`TRUNCATE jobs, job_events, account_gates, models RESTART IDENTITY CASCADE`）与 `db_session`（`Session(get_engine())`，yield 后 `rollback()`+`close()`）；`makerhub/tests/accounts/test_gate_events.py` 复用同样写法的本地 `db_session`。被测代码的 `session_factory` 在测试中传 `lambda: nullcontext(db_session)`，所有辅助函数只 `flush` 不 `commit`。

## Review Focus

- **首页标签页挂着好几天**：验证码 10 分钟过期后，只有页面可见时才重新取题；后台标签页不得每 10 分钟打一次 MW（Task 8 `does not refetch while hidden`）。
- **两个标签页 / 手机和电脑同时打开首页**：同站点只建一个会话，两边拿到同一 `challenge_id`；同一题重复提交只提交一次（Task 3 `test_concurrent_ensure_single_session`、Task 4 `test_complete_is_idempotent_for_same_challenge`）。
- **取题时 CloakBrowser 代理断流**：卡片显示 `network_error`/`proxy_error` 的真实原因，门禁不变，冷却 15 秒内不重复请求（Task 3 `test_network_error_does_not_trip_gate_and_cools_down`）。
- **用户作答时 app 容器重启**：内存会话丢失，提交返回 `verification_session_not_found`，卡片自动重新取题而不是卡死（Task 8 `re-ensures when session vanished`、Task 7 `test_get_session_404_when_none`）。
- **CloakBrowser 禁止被嵌入（X-Frame-Options / CSP）或公开地址未配置**：降级为直达链接或配置提示，JSON 不泄露公网地址（Task 5 `test_probe_*`、Task 6 `test_viewer_url_not_in_payload`、Task 10 `falls back to link`）。

---

## 文件结构

| 文件 | 职责 |
|---|---|
| `makerhub/accounts/gates.py`（修改） | 每次门禁状态写入后 `publish(session, "gate.updated", ...)` |
| `makerhub/archive/quota.py`（必要时修改） | 暴露 `reserve_3mf_slot(session, site) -> bool`（若阶段 4 已有同义函数则加薄包装） |
| `makerhub/verification/sessions.py` | `public_challenge`、`ChallengeTarget`、`find_target`、`CaptchaSession`、`VerificationManager`、`get_manager` |
| `makerhub/verification/viewer.py` | `probe_embeddable`、`ViewerRechecker`、`get_viewer_rechecker` |
| `makerhub/verification/attention.py` | `AttentionItem`、`list_attention` |
| `makerhub/verification/api.py` | `router`（`/api/verification/*`） |
| `makerhub/core/app.py`（修改） | 挂载 `makerhub.verification.api.router` |
| `makerhub/tests/verification/{conftest.py,fakes.py,test_*.py}` | 夹具、`ScriptedGateway`、`FakeClock`、测试 |
| `webui/src/components/verification/geetestFrame.js` | 从 v0 复制的 GeeTest 隔离 iframe 宿主 |
| `webui/src/components/verification/captchaController.js` | 会话控制器（自动取题、过期重取、退避、去重提交） |
| `webui/src/components/verification/VerificationCaptchaCard.vue` | MW 官方验证码卡片 |
| `webui/src/components/verification/VerificationViewerCard.vue` | CloakBrowser 嵌入卡片 + 降级链接 + 自动复测 |
| `webui/src/stores/attention.js` | `useAttention()`：拉取卡片列表并按 SSE 刷新 |
| `webui/src/components/verification/AttentionPanel.vue` | 「需要你处理」区 |
| 首页、任务页（修改） | 顶部挂 `AttentionPanel` |

> `attention.py`、`viewer.py` 是 `verification/` 模块内新增文件，总计划目录只列了 `sessions.py api.py`，已在 interface_changes 中说明。

## 本阶段对外接口（Produces，供后续阶段与前端使用）

```python
# makerhub/verification/sessions.py
SESSION_SECONDS = 600; FAILURE_COOLDOWN_S = 15
CaptchaStatus = Literal["preparing", "challenge", "verifying", "completed", "failed", "expired", "cancelled"]
class VerificationSessionError(MakerHubError): ...      # code 由构造参数给出，见下表
def public_challenge(raw: Any) -> dict | None: ...      # {"captcha_id","api_servers","static_servers"}
@dataclass(frozen=True)
class ChallengeTarget: model_id: str; instance_id: str; job_id: int | None
def find_target(session: Session, site: SiteKey, kinds: tuple[GateKind, ...]) -> ChallengeTarget | None: ...
def next_quota_reset(now: datetime) -> datetime: ...    # 下一个 Asia/Shanghai 00:00（UTC 表示）
class VerificationManager:
    def __init__(self, *, session_factory=session_scope, gateway_factory=get_gateway,
                 recheck_fn=recheck, reserve_quota=reserve_3mf_slot,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None: ...
    def ensure(self, site: SiteKey) -> dict: ...         # 返回会话 public dict
    def current(self, site: SiteKey) -> dict | None: ...
    def complete(self, site: SiteKey, challenge_id: str, proof: dict) -> dict: ...
def get_manager() -> VerificationManager: ...            # lru_cache 单例，FastAPI 依赖

# makerhub/verification/viewer.py
def probe_embeddable(url: str, *, client: httpx.Client | None = None) -> bool | None: ...   # 结果缓存 300 秒
class ViewerRechecker:
    def __init__(self, *, session_factory=session_scope, recheck_fn=recheck,
                 now=lambda: datetime.now(UTC), min_interval_s: int = 15) -> None: ...
    def recheck(self, site: SiteKey) -> dict: ...        # {"throttled": bool, "gates": [{"kind","state"}]}
def get_viewer_rechecker() -> ViewerRechecker: ...

# makerhub/verification/attention.py
CardType = Literal["captcha", "viewer", "info"]
@dataclass(frozen=True)
class AttentionItem:
    key: str; site: SiteKey; site_label: str; card: CardType; kinds: tuple[GateKind, ...]
    state: GateState; reason_code: str | None; viewer_path: str | None; embeddable: bool | None
    retry_at: datetime | None; updated_at: datetime
    def to_dict(self) -> dict: ...                       # datetime → ISO8601 UTC 字符串
def list_attention(session: Session, *, gateway: BrowserGateway,
                   embeddable: Callable[[str], bool | None] = probe_embeddable) -> list[AttentionItem]: ...
```

会话 public dict 固定键：`{"site","status","message","challenge","expires_at","error_code","retry_after","kinds"}`；`challenge` 为 `{"challenge_id","captcha_id","api_servers","static_servers"}` 或 `None`。

错误码（`VerificationSessionError` / HTTP）：`verification_not_needed` 409、`verification_target_missing` 409、`verification_stale_challenge` 409、`verification_invalid_proof` 400、`verification_session_not_found` 404、`unknown_site` 404、`viewer_not_configured` 404。会话内 `error_code` 额外取值：`quota_exhausted`、`challenge_unavailable`，或网关错误的 `code`（`network_error`、`proxy_error`、`browser_unavailable`、`cloudflare_challenge`、`auth_expired`、`rate_limited`、`parse_error`）。

SSE topic（阶段 3 点分命名）：`gate.updated` → `{"site","kind","state","reason_code"}`；`verification.updated` → 会话 public dict。前端需把这两个主题追加到 `webui/src/stores/events.js` 的 `EVENT_TOPICS`（Task 11）。

HTTP（全部 `require_user`）：

| 方法 路径 | 响应 |
|---|---|
| `GET /api/verification/attention` | `{"items": [AttentionItem.to_dict()]}` |
| `POST /api/verification/{site}/session` | 会话 public dict（ensure） |
| `GET /api/verification/{site}/session` | 会话 public dict；无会话 404 |
| `POST /api/verification/{site}/session/complete` | body `{"challenge_id", "proof": {captcha_id, lot_number, pass_token, gen_time, captcha_output}}` → 会话 public dict |
| `POST /api/verification/{site}/recheck` | `ViewerRechecker.recheck()` 结果 |
| `GET /api/verification/{site}/viewer` | 302 → `gateway.viewer_url(site)`，`Cache-Control: no-store`，`Referrer-Policy: no-referrer` |

文案（固定）：

| 场景 | message |
|---|---|
| preparing | `正在获取 MW 验证码。` |
| challenge | `请完成 MW 图形验证码，通过后队列将自动继续。` |
| 提交被 MW 拒绝后换题 | `验证未通过，已换一题，请重试。` |
| verifying | `正在确认 MW 下载权限。` |
| completed | `验证已通过，队列已自动恢复。` |
| MW 不再要求验证码且复测通过 | `MW 已不再要求验证，队列已自动恢复。` |
| expired | `验证码已过期，正在重新获取。` |
| cancelled | `门禁状态已变化，此验证已失效。` |
| quota_exhausted | `今日 3MF 下载额度已用完，明日自动继续。` |
| challenge_unavailable | `MW 没有返回验证码，稍后自动重试。` |
| 其他网关错误 | 该 `BrowserError.message`（类型化原因，原样） |

---

### Task 1: 门禁状态变化发布 SSE 事件

**Files:**
- Modify: `makerhub/accounts/gates.py`（`trip_gate`、`mark_rechecking`、`mark_ok` 及其他写 `state` 的函数）
- Test: `makerhub/tests/accounts/test_gate_events.py`

**Interfaces:**
- Consumes: `trip_gate / mark_rechecking / mark_ok`（接口 D）；`publish(session, topic, payload)`（接口 E，`makerhub.jobs.events`）
- Produces: 每次门禁 `state` 写入后，同事务调用 `publish(session, "gate.updated", {"site", "kind", "state", "reason_code"})`

- [ ] **Step 1: 写失败测试**

```python
from makerhub.accounts import gates
from makerhub.browser.errors import VerificationRequired, CloudflareChallenge

def _record(monkeypatch):
    calls = []
    monkeypatch.setattr(gates, "publish", lambda s, topic, payload: calls.append((topic, payload)), raising=False)
    return calls

def test_trip_gate_publishes_gate_event(db_session, monkeypatch):
    calls = _record(monkeypatch)
    gates.trip_gate(db_session, "cn", "three_mf", VerificationRequired("需要验证", detail={"site": "cn", "gate_kind": "three_mf"}))
    assert calls[-1] == ("gate.updated", {"site": "cn", "kind": "three_mf",
                                   "state": "verification_required", "reason_code": "verification_required"})

def test_recheck_and_ok_publish_in_order(db_session, monkeypatch):
    calls = _record(monkeypatch)
    gates.trip_gate(db_session, "global", "browse", CloudflareChallenge("需要 Cloudflare 验证"))
    gates.mark_rechecking(db_session, "global", "browse")
    gates.mark_ok(db_session, "global", "browse")
    assert [p["state"] for t, p in calls if t == "gate.updated"] == ["cloudflare_challenge", "rechecking", "ok"]
    assert all(p["site"] == "global" and p["kind"] == "browse" for _, p in calls)
```

- [ ] **Step 2: 运行测试**

Run: `.venv-v1/bin/pytest makerhub/tests/accounts/test_gate_events.py -v`
Expected: FAIL（`calls` 为空）。若阶段 2/3 已按同一 topic 与 payload 发布事件而直接 PASS，跳过 Step 3，只提交测试。

- [ ] **Step 3: 在 `gates.py` 顶部 `from makerhub.jobs.events import publish`，新增模块内函数 `_emit(session, gate: AccountGate) -> None` 并在每处写 `state` 之后调用**

`reason_code` 取 `gate.reason_code`（`ok`/`rechecking` 时为 `None`）。注意导入环：`jobs.events` 不得导入 `accounts`。

- [ ] **Step 4: 运行测试**

Run: `.venv-v1/bin/pytest makerhub/tests/accounts -q`
Expected: PASS（含阶段 2 原有门禁测试）

- [ ] **Step 5: Commit**

```bash
git add makerhub/accounts/gates.py makerhub/tests/accounts/test_gate_events.py
git commit -m "feat: 门禁状态变化推送 gates 事件"
```

---

### Task 2: 验证码配置净化与验证目标查找

**Files:**
- Create: `makerhub/verification/__init__.py`（空）、`makerhub/verification/sessions.py`（本任务只写 `public_challenge`、`ChallengeTarget`、`find_target`）
- Create: `makerhub/tests/verification/__init__.py`、`makerhub/tests/verification/conftest.py`、`makerhub/tests/verification/test_targets.py`

**Interfaces:**
- Consumes: `enqueue`、`JobState`、`Job`（`makerhub.jobs.models`，字段 `kind, site, state, blocked_by, target, created_at`）；`gate_key`；`upsert_source_model`、`add_file`、`SourceModel`；ORM `ModelFile`、`ModelSource`（`makerhub.library.models`，阶段 4）
- Produces: `public_challenge(raw: Any) -> dict | None`；`ChallengeTarget`；`find_target(session, site, kinds) -> ChallengeTarget | None`；测试辅助夹具（conftest，均返回可调用对象）`set_gate(db_session, site, kind, state)`、`blocked_download_job(db_session, site, model_id, instance_id, kind="three_mf") -> Job`、`make_source_model(db_session, *, site, source_model_id) -> Model`（构造最小 `SourceModel` 调 `upsert_source_model`）

- [ ] **Step 1: 写 conftest 辅助与失败测试**

`conftest.py`：`set_gate` 用 `trip_gate` 配合 `{"verification_required": VerificationRequired, "cloudflare_challenge": CloudflareChallenge, "auth_expired": AuthExpired, "rate_limited": RateLimited}` 构造错误，`state == "ok"` 时调用 `mark_rechecking` + `mark_ok`；`blocked_download_job` 调 `enqueue(db_session, "download_3mf", site=site, target={"model_id": ..., "instance_id": ...})` 后把 `state=JobState.blocked`、`blocked_by=gate_key(site, kind)` 并 `flush`。

```python
import pytest
from makerhub.verification.sessions import public_challenge, find_target, ChallengeTarget

CID = "a" * 32

def test_public_challenge_whitelists_fields_and_servers():
    raw = {"captchaId": CID, "apiServers": ["gcaptcha4.geetest.com"], "staticServers": ["static.geetest.com"], "extra": "x"}
    assert public_challenge(raw) == {"captcha_id": CID, "api_servers": ["gcaptcha4.geetest.com"],
                                     "static_servers": ["static.geetest.com"]}

def test_public_challenge_defaults_servers_when_absent():
    out = public_challenge({"captcha_id": CID})
    assert out["api_servers"] == ["gcaptcha4.geetest.com", "gcaptcha4.geevisit.com", "gcaptcha4.gsensebot.com"]
    assert out["static_servers"] == ["static.geetest.com", "static.geevisit.com"]

@pytest.mark.parametrize("raw", [{}, None, {"captcha_id": "xyz"}, {"captcha_id": CID, "api_servers": ["evil.example.com"]},
                                 {"captcha_id": CID, "static_servers": []}])
def test_public_challenge_rejects(raw):
    assert public_challenge(raw) is None

def test_find_target_prefers_oldest_blocked_download_job(db_session, blocked_download_job):
    first = blocked_download_job(db_session, "cn", "111", "222")
    blocked_download_job(db_session, "cn", "333", "444")
    assert find_target(db_session, "cn", ("three_mf",)) == ChallengeTarget("111", "222", first.id)

def test_find_target_skips_invalid_ids_and_other_sites(db_session, blocked_download_job):
    blocked_download_job(db_session, "cn", "0", "abc")
    blocked_download_job(db_session, "global", "555", "666")
    assert find_target(db_session, "cn", ("three_mf",)) is None

def test_find_target_falls_back_to_verification_required_file(db_session, make_source_model):
    model = make_source_model(db_session, site="cn", source_model_id="777")   # conftest：upsert_source_model 的薄包装
    add_file(db_session, model, kind="3mf", rel_path="files/a.3mf", size=0, sha256="", instance_id="888",
             state="verification_required")
    assert find_target(db_session, "cn", ("three_mf",)) == ChallengeTarget("777", "888", None)

def test_find_target_uses_browse_gate_jobs_when_only_browse(db_session, blocked_download_job):
    job = blocked_download_job(db_session, "cn", "121", "343", kind="browse")
    assert find_target(db_session, "cn", ("browse",)) == ChallengeTarget("121", "343", job.id)
```

- [ ] **Step 2: 运行测试**

Run: `.venv-v1/bin/pytest makerhub/tests/verification/test_targets.py -v`
Expected: FAIL（`ModuleNotFoundError: makerhub.verification.sessions`）

- [ ] **Step 3: 实现 `public_challenge` 与 `find_target`**

`public_challenge`：从 v0 `app/services/makerworld_captcha.py` 的 `challenge_config` + `_official_servers` 复制并清理（常量 `_CAPTCHA_ID`、`_API_SERVERS`、`_STATIC_SERVERS` 原样保留），不复制 `encode_proof`/`fetch_authorization`（属网关，阶段 2）。
`find_target` 查找顺序：按 `kinds` 顺序，对每个 kind 查 `Job.site == site AND Job.state == blocked AND Job.blocked_by == gate_key(site, kind)`，按 `created_at, id` 升序，取第一个 `target["model_id"]` 与 `target["instance_id"]` 都匹配 `^[1-9][0-9]{0,19}$` 的；都没有时查 `ModelFile.state == "verification_required" AND instance_id IS NOT NULL` 关联 `ModelSource.site == site`，按 `ModelFile.id` 升序，`model_id` 取 `ModelSource.source_model_id`。

- [ ] **Step 4: 运行测试**

Run: `.venv-v1/bin/pytest makerhub/tests/verification/test_targets.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/verification makerhub/tests/verification
git commit -m "feat: 验证码配置净化与验证目标查找"
```

---

### Task 3: 验证码会话管理（取题、复用、过期、冷却、单会话）

**Files:**
- Modify: `makerhub/verification/sessions.py`（加 `CaptchaSession`、`VerificationSessionError`、`VerificationManager.__init__/ensure/current`、`next_quota_reset`、`get_manager`）
- Create: `makerhub/tests/verification/fakes.py`、`makerhub/tests/verification/test_sessions_ensure.py`

**Interfaces:**
- Consumes: `get_gate`、`trip_gate`、`mark_rechecking`、`GateState`；`recheck(site, kind) -> AccountGate`（`grep -rn "def recheck" makerhub/accounts` 定位导入路径）；`BrowserGateway.get_challenge(site, model_id, instance_id) -> dict`；`publish`；`log_event`；`find_target`、`public_challenge`（Task 2）
- Produces: 见「本阶段对外接口」中 `VerificationManager.ensure/current`、`SESSION_SECONDS`、`FAILURE_COOLDOWN_S`、`get_manager`

`fakes.py`：`FakeClock(start: datetime)`（可调用返回当前时间，`advance(seconds)`）；`ScriptedGateway`：`challenge_results: list[dict | Exception]`、`submit_results: list[ThreeMfAuthorization | Exception]`、`viewer: str | None`，记录 `challenge_calls: list[tuple]`、`submit_calls: list[tuple]`，可选 `delay_s` 模拟慢请求；结果列表用尽时重复最后一项。测试中 manager 构造：`VerificationManager(session_factory=lambda: nullcontext(db_session), gateway_factory=lambda: gw, recheck_fn=rechecks, reserve_quota=quota, now=clock)`。conftest 新增夹具：`clock`（`FakeClock(datetime(2026, 12, 10, 0, 0, tzinfo=UTC))`）、`gw`（`ScriptedGateway()`）、`rechecks`（可调用记录器：`calls: list[tuple]`，`result_state` 默认 `"ok"`，被调用时把门禁置为 `result_state`——`ok` 走 `mark_ok`，否则 `set_gate` 恢复原状态——并返回 `get_gate(...)`）、`quota`（可调用记录器：`calls: list[str]`，`result` 默认 `True`）、`manager`、`events`（monkeypatch `makerhub.verification.sessions.publish` 记录 `(topic, payload)`）。测试文件按需 `import re`、`pytest`、`get_gate`、`ThreadPoolExecutor`。

- [ ] **Step 1: 写失败测试**

```python
from datetime import timedelta
from makerhub.browser.errors import NetworkError, CloudflareChallenge
from makerhub.verification.sessions import VerificationSessionError, next_quota_reset

RAW = {"captchaId": "a" * 32}

def test_ensure_creates_challenge_session(db_session, manager, gw, clock, set_gate, blocked_download_job, events):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results = [RAW]
    s = manager.ensure("cn")
    assert s["status"] == "challenge" and s["kinds"] == ["three_mf"]
    assert re.fullmatch(r"[0-9a-f]{32}", s["challenge"]["challenge_id"]) and s["challenge"]["captcha_id"] == "a" * 32
    assert s["expires_at"] == (clock() + timedelta(seconds=600)).isoformat()
    assert gw.challenge_calls == [("cn", "111", "222")]
    assert [p["status"] for t, p in events if t == "verification.updated"] == ["preparing", "challenge"]

def test_ensure_reuses_active_session(...):     # 第二次 ensure 返回同一 challenge_id，challenge_calls 长度 1

def test_ensure_refetches_after_expiry(...):
    first = manager.ensure("cn"); clock.advance(601)
    assert manager.current("cn")["status"] == "expired" and manager.current("cn")["challenge"] is None
    second = manager.ensure("cn")
    assert second["challenge"]["challenge_id"] != first["challenge"]["challenge_id"] and len(gw.challenge_calls) == 2

def test_ensure_not_needed_cancels_existing(...):
    manager.ensure("cn"); set_gate(db_session, "cn", "three_mf", "ok")
    with pytest.raises(VerificationSessionError) as e: manager.ensure("cn")
    assert e.value.code == "verification_not_needed" and manager.current("cn")["status"] == "cancelled"

def test_ensure_target_missing(...):            # 门禁 verification_required 但无目标 → code verification_target_missing，gateway 未调用

def test_network_error_does_not_trip_gate_and_cools_down(...):
    gw.challenge_results = [NetworkError("代理连接被重置"), RAW]
    s = manager.ensure("cn")
    assert s["status"] == "failed" and s["error_code"] == "network_error" and s["message"] == "代理连接被重置"
    assert get_gate(db_session, "cn", "three_mf").state == "verification_required"
    manager.ensure("cn"); assert len(gw.challenge_calls) == 1
    clock.advance(16); assert manager.ensure("cn")["status"] == "challenge" and len(gw.challenge_calls) == 2

def test_cloudflare_during_fetch_trips_gate(...):
    gw.challenge_results = [CloudflareChallenge("需要 Cloudflare 验证")]
    assert manager.ensure("cn")["error_code"] == "cloudflare_challenge"
    assert get_gate(db_session, "cn", "three_mf").state == "cloudflare_challenge"

def test_challenge_unavailable_triggers_recheck(...):
    gw.challenge_results = [{}]; rechecks.result_state = "ok"
    s = manager.ensure("cn")
    assert rechecks.calls == [("cn", "three_mf")] and s["status"] == "completed"
    assert s["message"] == "MW 已不再要求验证，队列已自动恢复。"

def test_concurrent_ensure_single_session(...):
    gw.delay_s = 0.1
    with ThreadPoolExecutor(2) as pool: a, b = pool.map(lambda _: manager.ensure("cn"), range(2))
    assert a["challenge"]["challenge_id"] == b["challenge"]["challenge_id"] and len(gw.challenge_calls) == 1

def test_sites_are_independent(...):            # cn 与 global 同时 verification_required → 两个会话、两次 get_challenge

def test_next_quota_reset_is_shanghai_midnight():
    assert next_quota_reset(datetime(2026, 12, 10, 0, 30, tzinfo=UTC)) == datetime(2026, 12, 10, 16, 0, tzinfo=UTC)
    assert next_quota_reset(datetime(2026, 12, 10, 16, 0, tzinfo=UTC)) == datetime(2026, 12, 11, 16, 0, tzinfo=UTC)
```

（省略号测试按注释写出完整断言，夹具同第一个测试。）

- [ ] **Step 2: 运行测试**

Run: `.venv-v1/bin/pytest makerhub/tests/verification/test_sessions_ensure.py -v`
Expected: FAIL（`ImportError: VerificationManager`）

- [ ] **Step 3: 实现 `ensure` / `current`**

状态与转换（manager 内 `_sessions: dict[SiteKey, CaptchaSession]`，每站点一把 `threading.Lock`，`ensure` 与 `complete` 整个函数体（含读门禁、取题、提交）都在该锁内执行，保证同站点单会话；不同站点互不阻塞）：

```text
ensure(site):
  kinds = [k for k in ("three_mf", "browse") if get_gate(k).state == verification_required]
  无 kinds → 现有会话置 cancelled 并 publish → raise verification_not_needed
  现有会话 status ∈ {preparing, verifying} 或 (challenge 且未过期) → 返回
  现有会话 status == failed 且 retry_after > now → 返回（冷却，不访问 MW）
  target = find_target(...)；None → raise verification_target_missing
  新会话 preparing（publish）→ get_challenge → public_challenge(raw)
    有配置 → challenge（challenge_id=uuid4().hex，expires_at=now+600s）
    None → 对每个 kind：mark_rechecking + recheck_fn；全部 ok → completed（「MW 已不再要求」文案）
           否则 failed/challenge_unavailable，retry_after=now+15s
    CloudflareChallenge/AuthExpired → trip_gate(kinds[0])，failed，error_code=err.code，retry_after=now+15s
    其他 BrowserError → failed，error_code=err.code，message=err.message，门禁不动，retry_after=now+15s
current(site): 若 challenge 已过期，先置 expired、challenge=None 并 publish，再返回 public；无会话返回 None
```

每次状态变化 `publish(session, "verification.updated", public)` 并 `log_event("verification", "info", "captcha session", site=..., status=..., error_code=...)`（不记录 challenge/proof）。`get_manager()` 用 `functools.lru_cache` 返回默认构造的单例。

- [ ] **Step 4: 运行测试**

Run: `.venv-v1/bin/pytest makerhub/tests/verification -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/verification/sessions.py makerhub/tests/verification
git commit -m "feat: 每站点单会话的 MW 验证码取题与过期重取"
```

---

### Task 4: 提交验证结果、额度占用、门禁恢复

**Files:**
- Modify: `makerhub/verification/sessions.py`（`VerificationManager.complete`）
- Modify（仅当缺失）: `makerhub/archive/quota.py` 增加 `reserve_3mf_slot`
- Test: `makerhub/tests/verification/test_sessions_complete.py`；（若改 quota）`makerhub/tests/archive/test_quota_reserve_slot.py`

**Interfaces:**
- Consumes: `BrowserGateway.submit_challenge(site, model_id, instance_id, proof: dict) -> ThreeMfAuthorization`（网关内部负责把五字段 proof 编码为 `x-bbl-captcha-result` 头；MW 拒绝 proof 时抛 `VerificationRequired`）；`mark_rechecking`、`mark_ok`（同事务 `unblock`）、`recheck`；`reserve_3mf_slot(session, site) -> bool`
- Produces: `VerificationManager.complete(site, challenge_id, proof) -> dict`；`makerhub.archive.quota.reserve_3mf_slot(session: Session, site: SiteKey) -> bool`（原子占用当日一个 3MF 授权额度，额度满返回 `False`）

- [ ] **Step 0: 确认额度接口**

Run: `grep -n "def reserve_3mf_slot" makerhub/archive/quota.py`
若无输出：在 `quota.py` 增加 `reserve_3mf_slot`，作为阶段 4 现有额度占用函数的薄包装（同一计数，额度上限取 `get_site(site).three_mf_daily_quota`），并写测试 `test_reserve_3mf_slot_stops_at_daily_quota`：quota=2 时连续三次返回 `[True, True, False]`。

- [ ] **Step 1: 写失败测试**

```python
PROOF = {"captcha_id": "a" * 32, "lot_number": "lot", "pass_token": "pass", "gen_time": "1765300000", "captcha_output": "out"}
AUTH = ThreeMfAuthorization(url="https://cdn.example/x.3mf?sign=1", expires_at=None)

def test_complete_success_marks_gate_ok_and_unblocks_job(db_session, manager, gw, quota, set_gate, blocked_download_job):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    job = blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results, gw.submit_results = [RAW], [AUTH]
    cid = manager.ensure("cn")["challenge"]["challenge_id"]
    s = manager.complete("cn", cid, PROOF)
    assert s["status"] == "completed" and s["message"] == "验证已通过，队列已自动恢复。"
    assert gw.submit_calls == [("cn", "111", "222", PROOF)] and quota.calls == ["cn"]
    assert get_gate(db_session, "cn", "three_mf").state == "ok"
    db_session.refresh(job); assert job.state == "queued"

def test_complete_rejects_stale_challenge_id(...):      # 错误 id → VerificationSessionError code verification_stale_challenge，submit 未调用
def test_complete_is_idempotent_for_same_challenge(...): # 同 id 第二次调用返回 completed，submit_calls 长度 1
def test_complete_proof_captcha_mismatch(...):           # proof["captcha_id"]="b"*32 → code verification_invalid_proof

def test_complete_quota_exhausted(...):
    quota.result = False
    s = manager.complete("cn", cid, PROOF)
    assert s["status"] == "failed" and s["error_code"] == "quota_exhausted" and gw.submit_calls == []
    assert s["retry_after"] == next_quota_reset(clock()).isoformat()
    assert get_gate(db_session, "cn", "three_mf").state == "verification_required"
    clock.advance(3600); manager.ensure("cn"); assert len(gw.challenge_calls) == 1

def test_complete_rejected_proof_fetches_new_challenge(...):
    gw.challenge_results = [RAW, {"captchaId": "c" * 32}]
    gw.submit_results = [VerificationRequired("验证码未通过"), AUTH]
    s = manager.complete("cn", cid, PROOF)
    assert s["status"] == "challenge" and s["message"] == "验证未通过，已换一题，请重试。"
    assert s["challenge"]["captcha_id"] == "c" * 32
    manager.complete("cn", s["challenge"]["challenge_id"], {**PROOF, "captcha_id": "c" * 32})
    assert quota.calls == ["cn"]                          # 每会话最多占用一次额度

def test_complete_after_expiry_returns_expired(...):     # clock.advance(601) → status expired，submit 未调用
def test_complete_auth_expired_trips_gate(...):          # submit 抛 AuthExpired → failed/auth_expired，门禁 auth_expired
def test_complete_network_error_keeps_gate(...):         # submit 抛 ProxyError → failed/proxy_error，门禁仍 verification_required

def test_complete_browse_kind_uses_recheck(...):
    set_gate(db_session, "cn", "browse", "verification_required")   # three_mf 也已 verification_required
    manager.complete("cn", cid, PROOF)
    assert get_gate(db_session, "cn", "three_mf").state == "ok" and rechecks.calls == [("cn", "browse")]

def test_complete_when_gate_changed_cancels(...):
    set_gate(db_session, "cn", "three_mf", "ok")
    assert manager.complete("cn", cid, PROOF)["status"] == "cancelled" and gw.submit_calls == []
```

- [ ] **Step 2: 运行测试**

Run: `.venv-v1/bin/pytest makerhub/tests/verification/test_sessions_complete.py -v`
Expected: FAIL（`AttributeError: complete`）

- [ ] **Step 3: 实现 `complete`（持站点锁）**

```text
无会话 → raise verification_session_not_found
challenge_id ∈ submitted 且 status ∈ {verifying, completed} → 返回 public（幂等）
已过期 → 置 expired 返回
status != challenge 或 id 不符 → raise verification_stale_challenge
proof["captcha_id"] != challenge.captcha_id → raise verification_invalid_proof
重新读门禁：会话 kinds 中已无 verification_required → cancelled 返回
未占额度 → reserve_quota(session, site)；False → failed/quota_exhausted，retry_after=next_quota_reset(now)
submitted.add(id)；verifying（publish）；submit_challenge(site, target.model_id, target.instance_id, proof)
  成功 → 对每个 kind：three_mf → mark_rechecking + mark_ok（授权成功即复测证据，不再额外探测、不再占额度）；
         browse → mark_rechecking + recheck_fn(site, "browse")；→ completed
  VerificationRequired → 重新 get_challenge，新 challenge_id、expires_at=now+600s，换题文案
  CloudflareChallenge / AuthExpired → trip_gate(site, "three_mf" 若在 kinds 否则 kinds[0])，failed
  其他 BrowserError → failed，门禁不动，retry_after=now+15s
```

`proof` 不得写入日志或事件。

- [ ] **Step 4: 运行测试**

Run: `.venv-v1/bin/pytest makerhub/tests/verification makerhub/tests/archive -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/verification/sessions.py makerhub/tests/verification makerhub/archive/quota.py makerhub/tests/archive
git commit -m "feat: 提交 MW 验证结果后恢复门禁并解除阻塞任务"
```

---

### Task 5: CloakBrowser 窗口可嵌入探测与限频复测

**Files:**
- Create: `makerhub/verification/viewer.py`
- Test: `makerhub/tests/verification/test_viewer.py`

**Interfaces:**
- Consumes: `get_gate`、`mark_rechecking`、`recheck`、`GateState`
- Produces: `probe_embeddable(url, *, client=None) -> bool | None`；`ViewerRechecker(...).recheck(site) -> {"throttled": bool, "gates": [{"kind": GateKind, "state": str}]}`；`get_viewer_rechecker()`

- [ ] **Step 1: 写失败测试**

```python
def _client(headers, counter=None, exc=None):
    def handler(request):
        if counter is not None: counter.append(request.url)
        if exc: raise exc
        return httpx.Response(200, headers=headers)
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)

@pytest.mark.parametrize("headers,expected", [
    ({"X-Frame-Options": "DENY"}, False), ({"X-Frame-Options": "sameorigin"}, False),
    ({"Content-Security-Policy": "frame-ancestors 'none'"}, False),
    ({"Content-Security-Policy": "default-src 'self'; frame-ancestors *"}, True),
    ({"Content-Security-Policy": "frame-ancestors https://nas.local"}, None),
    ({}, True),
])
def test_probe_headers(headers, expected):
    probe_embeddable.cache_clear()          # 模块级缓存提供 cache_clear()
    assert probe_embeddable("http://cloak.test/v/cn", client=_client(headers)) is expected

def test_probe_network_failure_is_unknown():
    assert probe_embeddable("http://cloak.test/x", client=_client({}, exc=httpx.ConnectError("x"))) is None

def test_probe_caches_for_300s():
    seen = []; c = _client({}, seen)
    probe_embeddable("http://cloak.test/y", client=c); probe_embeddable("http://cloak.test/y", client=c)
    assert len(seen) == 1

def test_rechecker_only_rechecks_viewer_gates(db_session, set_gate, clock):
    set_gate(db_session, "cn", "browse", "cloudflare_challenge")
    set_gate(db_session, "cn", "three_mf", "verification_required")
    states_at_call = []
    def fake_recheck(site, kind):
        states_at_call.append((kind, get_gate(db_session, site, kind).state)); return get_gate(db_session, site, kind)
    r = ViewerRechecker(session_factory=lambda: nullcontext(db_session), recheck_fn=fake_recheck, now=clock)
    out = r.recheck("cn")
    assert states_at_call == [("browse", "rechecking")] and out["throttled"] is False

def test_rechecker_throttles_15s(...):        # 第二次（clock+5s）→ throttled True、recheck 调用数不变；clock+16s → 再次调用
def test_rechecker_includes_auth_expired(...): # three_mf auth_expired 也被复测
```

- [ ] **Step 2: 运行测试**

Run: `.venv-v1/bin/pytest makerhub/tests/verification/test_viewer.py -v`
Expected: FAIL（`ModuleNotFoundError`）

- [ ] **Step 3: 实现**

`probe_embeddable`：`GET url`（timeout 3s、跟随重定向，默认 client 每次新建并关闭），判定规则：`X-Frame-Options` ∈ {deny, sameorigin}（大小写不敏感）→ False；CSP 中 `frame-ancestors` 为 `'none'` → False，含 `*` → True，列出具体来源 → None；均无 → True；任何 `httpx.HTTPError` → None。按 url 缓存 300 秒（模块级 dict + `time.monotonic`），提供 `probe_embeddable.cache_clear`。
`ViewerRechecker.recheck`：同站点距上次 < `min_interval_s` 返回 `throttled=True` 与当前门禁；否则对 state ∈ {cloudflare_challenge, auth_expired} 的每个 kind 先 `mark_rechecking`（提交，使 SSE 先显示「正在复测」）再 `recheck_fn(site, kind)`。

- [ ] **Step 4: 运行测试**

Run: `.venv-v1/bin/pytest makerhub/tests/verification/test_viewer.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/verification/viewer.py makerhub/tests/verification/test_viewer.py
git commit -m "feat: CloakBrowser 窗口可嵌入探测与限频复测"
```

---

### Task 6: 「需要你处理」卡片聚合

**Files:**
- Create: `makerhub/verification/attention.py`
- Test: `makerhub/tests/verification/test_attention.py`

**Interfaces:**
- Consumes: `all_sites()`、`get_gate`、`GateState`；`find_target`（Task 2）；`BrowserGateway.viewer_url(site)`；`probe_embeddable`（Task 5）
- Produces: `AttentionItem`、`list_attention(session, *, gateway, embeddable=probe_embeddable) -> list[AttentionItem]`

卡片规则：

```text
每站点按 kinds 顺序 ("three_mf", "browse") 读门禁：
  verification_required → 有 find_target → captcha；否则 → viewer
  cloudflare_challenge / auth_expired → viewer
  rate_limited / rechecking → info
  ok / unknown → 无卡片
同站点同 card 类型合并为一项：kinds 合并，state 取第一个 kind 的状态，retry_at 取最早
key = f"{site}:{card}"；viewer_path = f"/api/verification/{site}/viewer"（viewer_url 为 None 时 None）
embeddable = embeddable(viewer_url)（仅 viewer 卡且已配置时调用，否则 None）
排序：all_sites() 顺序，同站点 captcha < viewer < info
```

- [ ] **Step 1: 写失败测试**

```python
def test_empty_when_all_ok(db_session, gw):                 # 无门禁记录或全 ok → []
def test_captcha_card_when_target_exists(db_session, gw, set_gate, blocked_download_job):
    set_gate(db_session, "cn", "three_mf", "verification_required"); blocked_download_job(db_session, "cn", "1", "2")
    [item] = list_attention(db_session, gateway=gw, embeddable=lambda u: True)
    assert (item.key, item.card, item.kinds, item.site_label) == ("cn:captcha", "captcha", ("three_mf",), get_site("cn").label)
def test_viewer_card_when_no_target(...):                   # 无目标 → card "viewer"
def test_cloudflare_on_both_kinds_merges(...):              # 两个 kind 均 cloudflare → 一项，kinds ("three_mf","browse")
def test_two_sites_two_cards_in_site_order(...):            # global auth_expired + cn verification_required → keys ["cn:captcha","global:viewer"]
def test_mixed_card_types_same_site(...):                   # three_mf verification_required(有目标) + browse cloudflare → ["cn:captcha","cn:viewer"]
def test_viewer_not_configured(...):                        # gw.viewer=None → viewer_path None、embeddable None，embeddable 未被调用
def test_viewer_url_not_in_payload(...):
    gw.viewer = "https://public.example.com:8443/cloak/cn?token=s3cret"
    payload = json.dumps([i.to_dict() for i in list_attention(db_session, gateway=gw, embeddable=lambda u: False)])
    assert "public.example.com" not in payload and "s3cret" not in payload
    assert '"viewer_path": "/api/verification/cn/viewer"' in payload and '"embeddable": false' in payload
def test_rate_limited_info_with_retry_at(...):              # card "info"，to_dict()["retry_at"] 为 ISO 字符串
def test_rechecking_info(...):                              # state rechecking → card "info"
```

- [ ] **Step 2: 运行测试**

Run: `.venv-v1/bin/pytest makerhub/tests/verification/test_attention.py -v`
Expected: FAIL（`ModuleNotFoundError`）

- [ ] **Step 3: 实现 `AttentionItem` 与 `list_attention`**（按上方规则；`to_dict` 中 `kinds` 输出 list，datetime 输出 `isoformat()`）

- [ ] **Step 4: 运行测试**

Run: `.venv-v1/bin/pytest makerhub/tests/verification/test_attention.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/verification/attention.py makerhub/tests/verification/test_attention.py
git commit -m "feat: 门禁聚合为需要你处理卡片列表"
```

---

### Task 7: 验证 API 与端到端恢复

**Files:**
- Create: `makerhub/verification/api.py`
- Modify: `makerhub/core/app.py`（`create_app` 挂载 `makerhub.verification.api.router`）
- Test: `makerhub/tests/verification/test_api.py`

**Interfaces:**
- Consumes: `require_user`、`get_session`、`get_gateway`、`get_site`/`all_sites`；`get_manager`、`get_viewer_rechecker`、`list_attention`；阶段 1 的 `MakerHubError` 异常处理器（响应体为 `to_dict()`）
- Produces: `router = APIRouter(prefix="/api/verification")`，路由见「本阶段对外接口」表

请求模型：`VerificationProof`、`VerificationComplete` 从 v0 `app/api/account_verification_routes.py` 复制（`extra="forbid"`、字段正则与长度原样）。`{site}` 经模块内 `_site(site: str) -> SiteKey` 校验，不在 `all_sites()` 中 → `MakerHubError` code `unknown_site` 404。manager / rechecker / gateway 均通过 `Depends(get_manager)` 等注入，同步 `def` 端点（FastAPI 线程池执行，网关阻塞不卡事件循环）。

- [ ] **Step 1: 写失败测试**

```python
@pytest.fixture
def api(auth_client, manager, gw, db_session):
    app = auth_client.app
    app.dependency_overrides[get_manager] = lambda: manager
    app.dependency_overrides[get_gateway] = lambda: gw
    def _same_session():
        yield db_session
    app.dependency_overrides[get_session] = _same_session          # 让端点看到测试事务内未提交的数据
    app.dependency_overrides[get_viewer_rechecker] = lambda: ViewerRechecker(session_factory=lambda: nullcontext(db_session), recheck_fn=..., now=...)
    yield auth_client
    app.dependency_overrides.clear()

def test_requires_login(client):
    assert client.get("/api/verification/attention").status_code == 401
def test_attention_lists_items(api, ...):          # 设置 cn verification_required + 目标 → items[0]["key"] == "cn:captcha"
def test_ensure_session(api, ...):                 # POST /api/verification/cn/session → 200，status "challenge"
def test_ensure_not_needed_409(api):
    r = api.post("/api/verification/cn/session"); assert r.status_code == 409 and r.json()["code"] == "verification_not_needed"
def test_get_session_404_when_none(api):           # GET → 404，code verification_session_not_found
def test_unknown_site_404(api):                    # POST /api/verification/jp/session → 404，code unknown_site
def test_complete_rejects_extra_proof_field(api, ...):   # proof 多一个键 → 422
def test_recheck_endpoint(api, ...):               # POST /api/verification/cn/recheck → {"throttled": False, "gates": [...]}
def test_viewer_redirect(api, gw):
    gw.viewer = "https://public.example.com/cloak/cn"
    r = api.get("/api/verification/cn/viewer", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == gw.viewer
    assert r.headers["cache-control"] == "no-store" and r.headers["referrer-policy"] == "no-referrer"
def test_viewer_not_configured(api, gw):           # gw.viewer=None → 404，code viewer_not_configured
def test_router_mounted():
    assert "/api/verification/attention" in {r.path for r in create_app().routes}

def test_end_to_end_captcha_unblocks_job(api, db_session, gw, set_gate, blocked_download_job):
    set_gate(db_session, "cn", "three_mf", "verification_required")
    job = blocked_download_job(db_session, "cn", "111", "222")
    gw.challenge_results, gw.submit_results = [RAW], [AUTH]
    cid = api.post("/api/verification/cn/session").json()["challenge"]["challenge_id"]
    r = api.post("/api/verification/cn/session/complete", json={"challenge_id": cid, "proof": PROOF})
    assert r.json()["status"] == "completed"
    assert api.get("/api/verification/attention").json()["items"] == []
    db_session.refresh(job); assert job.state == "queued"
```

- [ ] **Step 2: 运行测试**

Run: `.venv-v1/bin/pytest makerhub/tests/verification/test_api.py -v`
Expected: FAIL（404 / ImportError）

- [ ] **Step 3: 实现 `api.py` 并在 `create_app` 中 `include_router`**

- [ ] **Step 4: 运行测试**

Run: `.venv-v1/bin/pytest makerhub -q`
Expected: PASS（含之前阶段全部后端测试）

- [ ] **Step 5: Commit**

```bash
git add makerhub/verification/api.py makerhub/core/app.py makerhub/tests/verification/test_api.py
git commit -m "feat: 验证卡片 API 与 CloakBrowser 窗口跳转"
```

---

### Task 8: 前端 GeeTest 宿主与会话控制器

**Files:**
- Create: `webui/src/components/verification/geetestFrame.js`（从 v0 `frontend/src/lib/geetestFrame.js` 原样复制，仅把 iframe class 改为 `verification-captcha__frame`）
- Create: `webui/src/components/verification/geetestFrame.test.js`（把 v0 `geetestFrame.test.mjs` 中 `harness` 单元用例改写为 vitest；删除依赖 puppeteer 的浏览器用例）
- Create: `webui/src/components/verification/captchaController.js`、`captchaController.test.js`

**Interfaces:**
- Consumes: 阶段 1 统一请求封装（与阶段 3 计划一致，下文记为 `request(method, path, body?) => Promise<any>`，从 `webui/src/api/client.js` 导入；非 2xx 时抛出带 `.code`、`.status`、`.message` 的 Error；实际模块名/导出名不同时按实际导入，测试断言不变）；HTTP 接口见 Task 7
- Produces:
  - `createGeetestFrame({ container, challenge, onReady, onSuccess, onError, onClose, ... }) => { destroy }`（与 v0 相同）
  - `createCaptchaController({ site, request, onChange, schedule = setTimeout, unschedule = clearTimeout, now = Date.now, isVisible = () => document.visibilityState === "visible", onVisible = (cb) => { document.addEventListener("visibilitychange", cb); return () => document.removeEventListener("visibilitychange", cb); } }) => { start(), stop(), complete(challengeId, proof), applyEvent(payload) }`
  - `export const RETRY_DELAYS_MS = [15000, 30000, 60000]`

控制器行为（移植 v0 `manualVerification.js` 的去重与迟到响应保护，去掉轮询与 DELETE）：

```text
start / ensure: request("POST", `/api/verification/${site}/session`) → apply(state)
apply: status challenge → 在 expires_at 安排 ensure；expired → 立即 ensure；failed → 按 RETRY_DELAYS_MS 退避 ensure
       （有 retry_after 时取 max(退避, retry_after - now)）；completed/cancelled → 清定时器，不再请求
到时但 !isVisible() → 不请求，等 onVisible 回调再 ensure
ensure 返回 409 verification_not_needed → onChange({ status: "cancelled", ... })，不重试
complete: 同一 challengeId 只发一次 request("POST", `.../session/complete`, { challenge_id, proof })；返回 404 verification_session_not_found → ensure
applyEvent(payload): payload.site !== site 忽略；否则同 apply
stop: 清全部定时器与 visibility 监听，之后迟到响应不触发 onChange
```

- [ ] **Step 1: 写失败测试（`captchaController.test.js`）**

```js
import { describe, it, expect, vi, beforeEach } from "vitest";
import { createCaptchaController, RETRY_DELAYS_MS } from "./captchaController.js";

const challengeState = (id = "c1", expiresInMs = 600000) => ({ site: "cn", status: "challenge", challenge: { challenge_id: id, captcha_id: "a".repeat(32) },
  expires_at: new Date(Date.now() + expiresInMs).toISOString(), kinds: ["three_mf"], error_code: null, retry_after: null });

describe("captchaController", () => {
  let request, states, visible, visibleCb;
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date("2026-12-10T00:00:00Z")); states = []; visible = true; });
  const make = () => createCaptchaController({ site: "cn", request, onChange: (s) => states.push(s),
    isVisible: () => visible, onVisible: (cb) => { visibleCb = cb; return () => {}; } });

  it("ensures a session on start", async () => {
    request = vi.fn().mockResolvedValue(challengeState());
    await make().start();
    expect(request).toHaveBeenCalledWith("POST", "/api/verification/cn/session");
    expect(states.at(-1).status).toBe("challenge");
  });
  it("refetches when the challenge expires", async () => {
    request = vi.fn().mockResolvedValueOnce(challengeState("c1", 1000)).mockResolvedValue(challengeState("c2"));
    await make().start(); await vi.advanceTimersByTimeAsync(1000);
    expect(request).toHaveBeenCalledTimes(2); expect(states.at(-1).challenge.challenge_id).toBe("c2");
  });
  it("does not refetch while hidden", async () => {
    request = vi.fn().mockResolvedValueOnce(challengeState("c1", 1000)).mockResolvedValue(challengeState("c2"));
    await make().start(); visible = false; await vi.advanceTimersByTimeAsync(3600000);
    expect(request).toHaveBeenCalledTimes(1);
    visible = true; visibleCb(); await vi.runOnlyPendingTimersAsync();
    expect(request).toHaveBeenCalledTimes(2);
  });
  it("backs off after failures", async () => {
    request = vi.fn().mockResolvedValue({ site: "cn", status: "failed", error_code: "network_error", retry_after: null, challenge: null });
    await make().start();
    for (const [i, ms] of [...RETRY_DELAYS_MS, 60000].entries()) { await vi.advanceTimersByTimeAsync(ms); expect(request).toHaveBeenCalledTimes(i + 2); }
  });
  it("submits each challenge once", async () => { /* 两次 complete("c1", proof) → request 仅一次以 ("POST", "/api/verification/cn/session/complete", { challenge_id: "c1", proof }) 调用 */ });
  it("re-ensures when session vanished", async () => { /* complete 抛 { code: "verification_session_not_found", status: 404 } → 下一次调用为 ("POST", "/api/verification/cn/session") */ });
  it("stops on verification_not_needed", async () => { /* start 抛 409 code verification_not_needed → states.at(-1).status === "cancelled"，推进 120000ms 无新请求 */ });
  it("ignores events of other sites and stops on completed", async () => { /* applyEvent({site:"global",...}) 不改变 states；applyEvent({site:"cn",status:"completed"}) 后推进 600000ms 无新请求 */ });
  it("stop clears timers", async () => { /* start 后 stop()，推进 3600000ms，request 次数 1 */ });
});
```

（注释形式的用例按注释写出完整断言。）

- [ ] **Step 2: 运行测试**

Run: `npm --prefix webui test -- src/components/verification`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 复制 `geetestFrame.js`，实现 `captchaController.js`**（按上方行为表）

- [ ] **Step 4: 运行测试**

Run: `npm --prefix webui test -- src/components/verification`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add webui/src/components/verification
git commit -m "feat: 前端验证码宿主与自动取题控制器"
```

---

### Task 9: MW 官方验证码卡片 `VerificationCaptchaCard.vue`

**Files:**
- Create: `webui/src/components/verification/VerificationCaptchaCard.vue`、`VerificationCaptchaCard.test.js`

**Interfaces:**
- Consumes: `createCaptchaController`、`createGeetestFrame`（Task 8）；`request`；`subscribeEvents(prefixes, onEvent) => unsubscribe`（`webui/src/stores/events.js`，阶段 3；`onEvent(topic, data, lastEventId)`）
- Produces: 组件 `VerificationCaptchaCard`，props `{ item: { type: Object, required: true } }`（`AttentionItem.to_dict()`），emits `["resolved"]`（会话 `completed` 时触发一次，参数为会话 public dict）

渲染：`<article class="verification-card">`，标题 `${item.site_label} · MW 验证`；`role="status"` 段落显示 `state.message`；`error_code` 非空时显示 `form-status is-error`；captcha 容器 `div.verification-captcha` 内联（不使用 Teleport/弹层），高度 404px、宽度 ≤ 340px 自适应。挂载时 `controller.start()` 并 `subscribeEvents(["verification."], (topic, data) => controller.applyEvent(data))`；`state.challenge` 变化时销毁旧 frame、`createGeetestFrame` 新 frame；`onSuccess(proof)` → `controller.complete(challenge.challenge_id, proof)`；`onClose`/`onError` → 3000ms 后用当前 challenge 重新挂载 frame（无按钮）。卸载时 `frame.destroy()`、`controller.stop()`、退订。

- [ ] **Step 1: 写失败测试**

```js
vi.mock("../../api/client.js", () => ({ request: vi.fn() }));
vi.mock("../../stores/events.js", () => ({ subscribeEvents: vi.fn(() => vi.fn()) }));
vi.mock("./geetestFrame.js", () => ({ createGeetestFrame: vi.fn(() => ({ destroy: vi.fn() })) }));
const item = { key: "cn:captcha", site: "cn", site_label: "国内站", card: "captcha", kinds: ["three_mf"], state: "verification_required" };

it("renders inline captcha without buttons", async () => {
  request.mockResolvedValue(challengeState());
  const w = mount(VerificationCaptchaCard, { props: { item } }); await flushPromises();
  expect(w.text()).toContain("国内站 · MW 验证");
  expect(request).toHaveBeenCalledWith("POST", "/api/verification/cn/session");
  expect(createGeetestFrame).toHaveBeenCalledWith(expect.objectContaining({ container: w.find(".verification-captcha").element,
    challenge: expect.objectContaining({ challenge_id: "c1" }) }));
  expect(w.findAll("button")).toHaveLength(0);
});
it("submits proof from the official widget", async () => { /* 调用 createGeetestFrame.mock.calls[0][0].onSuccess(proof) → request 被调用 ("POST", "/api/verification/cn/session/complete", { challenge_id: "c1", proof }) */ });
it("emits resolved on completed", async () => { /* complete 返回 status completed → w.emitted("resolved").length === 1，文本含「验证已通过」 */ });
it("remounts widget after close", async () => { /* onClose() 后推进 3000ms → createGeetestFrame 调用 2 次，第一个 destroy 已调用 */ });
it("applies SSE session updates for its site", async () => { /* 取 subscribeEvents.mock.calls[0]：prefixes 为 ["verification."]；onEvent("verification.updated", {site:"cn",status:"completed",...}) → emitted resolved */ });
it("cleans up on unmount", async () => { /* unmount → frame.destroy 调用、subscribeEvents 返回的退订函数调用；推进 3600000ms request 次数不变 */ });
```

- [ ] **Step 2: 运行测试**

Run: `npm --prefix webui test -- VerificationCaptchaCard`
Expected: FAIL

- [ ] **Step 3: 实现组件**（样式用设计系统变量 `--surface`、`--border-strong`，圆角 8px）

- [ ] **Step 4: 运行测试**

Run: `npm --prefix webui test -- VerificationCaptchaCard`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add webui/src/components/verification/VerificationCaptchaCard.*
git commit -m "feat: 内嵌 MW 官方验证码卡片"
```

---

### Task 10: CloakBrowser 嵌入卡片 `VerificationViewerCard.vue`

**Files:**
- Create: `webui/src/components/verification/VerificationViewerCard.vue`、`VerificationViewerCard.test.js`

**Interfaces:**
- Consumes: `request`；`POST /api/verification/{site}/recheck`；`GET /api/verification/{site}/viewer`（作为 iframe `src` 与链接 `href`）
- Produces: 组件 `VerificationViewerCard`，props `{ item: { type: Object, required: true } }`，无 emits；组件内部常量 `VIEWER_LOAD_TIMEOUT_MS = 8000`、`RECHECK_INTERVAL_MS = 20000`（不导出，测试直接用数值）

渲染与行为：

| 条件 | 展示 |
|---|---|
| `state === "cloudflare_challenge"` | 文案 `请在下方窗口完成 Cloudflare 验证，完成后系统会自动复测。` |
| `state === "auth_expired"` | 文案 `登录已过期，请在下方窗口重新登录 MakerWorld，完成后系统会自动复测。` |
| `state === "verification_required"`（无验证目标的回退） | 文案 `请在下方窗口打开任一模型完成 MW 验证，完成后系统会自动复测。` |
| `viewer_path` 且 `embeddable !== false` 且未降级 | `<iframe :src="viewer_path" title="CloakBrowser" referrerpolicy="no-referrer" allow="clipboard-read; clipboard-write">`（高 560px）+ 下方小号链接 `在新窗口打开 CloakBrowser` |
| `embeddable === false`、iframe `error` 事件、或 8000ms 内无 `load` 事件 | 移除 iframe，提示 `无法嵌入 CloakBrowser 窗口，请在新窗口中完成。` + 链接 `<a :href="viewer_path" target="_blank" rel="noopener noreferrer">` |
| `viewer_path === null` | 提示 `未配置 MAKERHUB_CLOAKBROWSER_PUBLIC_URL，请直接在 NAS 上打开 CloakBrowser 完成验证。`，无 iframe、无链接 |

自动复测：挂载后每 20000ms 且 `document.visibilityState === "visible"` 时 `POST /api/verification/{site}/recheck`；`visibilitychange` 变为可见时立即复测一次；卸载清理。复测失败静默（下一轮再试），结果不直接改卡片——卡片消失由 SSE 刷新列表驱动。

- [ ] **Step 1: 写失败测试**

```js
const item = { key: "cn:viewer", site: "cn", site_label: "国内站", card: "viewer", kinds: ["browse"],
  state: "cloudflare_challenge", viewer_path: "/api/verification/cn/viewer", embeddable: true };

it("embeds viewer iframe with link and no buttons", () => {
  const w = mount(VerificationViewerCard, { props: { item } });
  expect(w.find("iframe").attributes("src")).toBe("/api/verification/cn/viewer");
  expect(w.text()).toContain("请在下方窗口完成 Cloudflare 验证");
  expect(w.findAll("button")).toHaveLength(0);
});
it("falls back to link when not embeddable", () => {
  const w = mount(VerificationViewerCard, { props: { item: { ...item, embeddable: false } } });
  expect(w.find("iframe").exists()).toBe(false);
  const a = w.find('a[href="/api/verification/cn/viewer"]');
  expect(a.attributes("target")).toBe("_blank"); expect(a.attributes("rel")).toContain("noopener");
});
it("falls back after load timeout", async () => { /* 推进 8000ms 未触发 load → iframe 消失，文本含「无法嵌入 CloakBrowser 窗口」 */ });
it("keeps iframe once loaded", async () => { /* trigger("load") 后推进 8000ms → iframe 仍在 */ });
it("falls back on iframe error", async () => { /* trigger("error") → 链接出现 */ });
it("shows config hint when viewer not configured", () => { /* viewer_path null → 文本含 MAKERHUB_CLOAKBROWSER_PUBLIC_URL，无 iframe、无 a */ });
it("auth_expired copy", () => { /* state auth_expired → 文本含「登录已过期」 */ });
it("rechecks every 20s only when visible", async () => {
  /* 推进 20000ms → request("POST", "/api/verification/cn/recheck") 1 次；
     设 visibilityState hidden 推进 60000ms → 仍 1 次；设回 visible 并派发 visibilitychange → 2 次 */
});
```

- [ ] **Step 2: 运行测试**

Run: `npm --prefix webui test -- VerificationViewerCard`
Expected: FAIL

- [ ] **Step 3: 实现组件**

- [ ] **Step 4: 运行测试**

Run: `npm --prefix webui test -- VerificationViewerCard`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add webui/src/components/verification/VerificationViewerCard.*
git commit -m "feat: CloakBrowser 嵌入卡片与直达链接降级"
```

---

### Task 11: 卡片列表 store 与 `AttentionPanel.vue`

**Files:**
- Create: `webui/src/stores/attention.js`、`webui/src/stores/attention.test.js`
- Modify: `webui/src/stores/events.js`（`EVENT_TOPICS` 追加 `'gate.updated'`、`'verification.updated'`）
- Create: `webui/src/components/verification/AttentionPanel.vue`、`AttentionPanel.test.js`

**Interfaces:**
- Consumes: `request`、`subscribeEvents`、`EVENT_TOPICS`（`webui/src/stores/events.js`）；`GET /api/verification/attention`；Task 9/10 组件
- Produces:
  - `useAttention() => { items: Ref<Array>, error: Ref<string>, refresh: () => Promise<void> }`：模块级单例；首个使用者挂载时拉取并 `subscribeEvents(["gate.", "verification."], onEvent)`（一次订阅），任一事件 300ms 防抖后 `refresh()`；按引用计数在最后一个使用者 `onUnmounted` 时退订；`error` 为 `无法获取待处理事项：${err.message}`
  - 组件 `AttentionPanel`，props `{ compact: { type: Boolean, default: false } }`，无 emits

`AttentionPanel` 渲染：`items` 为空且无 error → 不渲染任何元素（根 `v-if`）；否则 `<section class="attention-panel" aria-label="需要你处理">`，标题 `需要你处理`，按顺序渲染：`captcha` → `VerificationCaptchaCard`，`viewer` → `VerificationViewerCard`（`:key="item.key"`），`info` → 单行：`rate_limited` 文本 `${site_label} 被限流，将于 HH:mm 自动复测`（`retry_at` 按 `Asia/Shanghai` 格式化），`rechecking` 文本 `${site_label} 正在复测…`。`compact` 为 true 时加 class `attention-panel--compact`（多卡片横向网格、卡片间距收紧）。子卡片 `resolved` → `refresh()`。

- [ ] **Step 1: 写失败测试**

```js
// attention.test.js
it("shares one fetch between consumers and refreshes on SSE with debounce", async () => {
  request.mockResolvedValue({ items: [] });
  const A = defineComponent({ setup: () => useAttention(), render: () => null });
  const a = mount(A), b = mount(A); await flushPromises();
  expect(request).toHaveBeenCalledTimes(1); expect(subscribeEvents).toHaveBeenCalledTimes(1);
  const [prefixes, onEvent] = subscribeEvents.mock.calls[0];
  expect(prefixes).toEqual(["gate.", "verification."]);
  onEvent("gate.updated", {}); onEvent("verification.updated", {}); await vi.advanceTimersByTimeAsync(300);
  expect(request).toHaveBeenCalledTimes(2);
  a.unmount(); expect(unsubscribeSpy).not.toHaveBeenCalled(); b.unmount(); expect(unsubscribeSpy).toHaveBeenCalledTimes(1);
});
it("registers verification topics for the shared EventSource", () => {
  expect(EVENT_TOPICS).toEqual(expect.arrayContaining(["gate.updated", "verification.updated"]));
});

// AttentionPanel.test.js（子卡片用 stubs）
it("renders nothing when empty", async () => { /* items [] → w.find("section").exists() === false */ });
it("renders cards by type", async () => { /* captcha+viewer → 存在 VerificationCaptchaCard / VerificationViewerCard stub，props item.key 正确；标题「需要你处理」 */ });
it("formats rate limited retry in Asia/Shanghai", async () => {
  /* item { card:"info", state:"rate_limited", site_label:"国际站", retry_at:"2026-12-10T00:30:00+00:00" } → 文本含「国际站 被限流，将于 08:30 自动复测」 */
});
it("shows typed load error", async () => { /* request 抛 Error("代理连接被重置") → 文本含「无法获取待处理事项：代理连接被重置」 */ });
it("refreshes when a card resolves", async () => { /* stub emit("resolved") → request 次数 +1 */ });
it("compact adds modifier class", async () => { /* props compact → section 含 attention-panel--compact */ });
```

- [ ] **Step 2: 运行测试**

Run: `npm --prefix webui test -- attention AttentionPanel`
Expected: FAIL

- [ ] **Step 3: 实现 store 与组件**

- [ ] **Step 4: 运行测试**

Run: `npm --prefix webui test -- attention AttentionPanel`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add webui/src/stores/attention.* webui/src/components/verification/AttentionPanel.*
git commit -m "feat: 需要你处理区与 SSE 实时刷新"
```

---

### Task 12: 首页与任务页挂载「需要你处理」区

**Files:**
- Modify: `webui/src/router.js`（仅当 `/` 未指向页面组件时）
- Create 或 Modify: 首页组件——若 `router.js` 中 path `/` 已有组件，修改该组件；否则创建 `webui/src/pages/HomePage.vue` 并注册 `{ path: "/", name: "home", component: HomePage }`
- Modify: `webui/src/pages/TasksPage.vue`（阶段 3 创建，路由 `/tasks`、`name: 'tasks'`）
- Test: `webui/src/pages/HomePage.test.js`（或首页同名 `.test.js`）、`webui/src/pages/TasksPage.test.js` 中新增用例

**Interfaces:**
- Consumes: `AttentionPanel`（Task 11）
- Produces: 首页顶部（页面标题之后、其他内容之前）渲染 `<AttentionPanel />`；任务页顶部渲染 `<AttentionPanel compact />`

- [ ] **Step 1: 写失败测试**

```js
it("home page shows attention panel first", () => {
  const w = mount(HomePage, { global: { stubs: { AttentionPanel: { name: "AttentionPanel", props: ["compact"], template: "<section data-test='attention'/>" } } } });
  const panel = w.findComponent({ name: "AttentionPanel" });
  expect(panel.exists()).toBe(true); expect(panel.props("compact")).toBeFalsy();
});
it("tasks page shows compact attention panel", () => {
  /* 同法挂载 TasksPage（其余依赖沿用 TasksPage.test.js 已有 mock），断言 AttentionPanel 存在且 props("compact") === true */
});
```

- [ ] **Step 2: 运行测试**

Run: `npm --prefix webui test -- pages`
Expected: FAIL（找不到 AttentionPanel）

- [ ] **Step 3: 在两个页面引入并放置 `AttentionPanel`**

- [ ] **Step 4: 运行测试与构建**

Run: `npm --prefix webui test && npm --prefix webui run build`
Expected: 全部 PASS，构建成功

- [ ] **Step 5: Commit**

```bash
git add webui/src/pages webui/src/router.js
git commit -m "feat: 首页与任务页直接渲染验证卡片"
```

---

### Task 13: 阶段验收：全部测试与约束检查

**Files:** 无新增（仅修复本检查发现的问题）

- [ ] **Step 1: 后端全部测试（含阶段 01–04）**

Run: `.venv-v1/bin/pytest makerhub -q`
Expected: 全部 PASS，0 failed

- [ ] **Step 2: 前端全部测试与构建**

Run: `npm --prefix webui test && npm --prefix webui run build`
Expected: 全部 PASS，构建成功

- [ ] **Step 3: 约束检查**

Run: `wc -l makerhub/verification/*.py makerhub/tests/verification/*.py webui/src/components/verification/* webui/src/stores/attention.* | sort -n | tail -5`
Expected: 每个文件 ≤ 800 行

Run: `grep -rnE "== *['\"](cn|global)['\"]" makerhub/verification webui/src/components/verification webui/src/stores/attention.js`
Expected: 无输出

Run: `grep -rniE "vision|opencv|cv2|initGeetest4\(.*(click|drag)|dispatchEvent\(.*mouse" makerhub/verification webui/src/components/verification`
Expected: 无输出（`geetestFrame.js` 中仅有官方 `initGeetest4` 初始化调用，不含模拟点击）

Run: `grep -rn "<button" webui/src/components/verification`
Expected: 无输出

- [ ] **Step 4: 手动冒烟（有 CloakBrowser 的开发环境时执行，否则记录跳过原因）**

用 `compose.v1.yaml` 启动，在 psql 中把 `account_gates` 某站点 `three_mf` 置为 `verification_required` 并插入一个 blocked 的 `download_3mf` job → 首页无需刷新即出现卡片并显示 MW 官方验证码；完成后卡片消失、任务页该 job 变为 `queued`。把 `browse` 置为 `cloudflare_challenge` → 出现 CloakBrowser 嵌入窗口或直达链接。

- [ ] **Step 5: Commit（仅当前面步骤产生修复时）**

```bash
git add -A makerhub webui
git commit -m "test: 阶段 05 验证卡片验收修复"
```

---

## Self-Review 记录

1. **Spec 覆盖**：§5.5 直接渲染无按钮 → Task 9–12（无 button 断言）；MW 官方验证码取题/作答/提交/复测/恢复 → Task 2–4、7；多站点各一张并标明站点 → Task 6、3（`test_sites_are_independent`）；10 分钟过期自动重新取题、同站点单会话 → Task 3、8；Cloudflare/登录过期嵌入 CloakBrowser、禁止嵌入降级链接、完成后自动复测 → Task 5、6、10；两类门禁都适用 → Task 2（browse 目标）、Task 4（browse recheck）、Task 6（kinds 合并）；SSE 实时出现/消失 → Task 1、3、11；§5.4 网络错误不判为登录失效 → Task 3/4；反目标（无自动解题）→ Global Constraints + Task 13 grep；脱敏/公网地址 → Task 6、7。无遗漏。
2. **步骤扫描**：省略号测试均以注释给出具体断言；`find_target` 查询顺序、状态机、卡片合并规则、可嵌入判定规则以伪代码给出（签名与测试不能唯一决定）；未转录函数体。
3. **类型一致**：`ChallengeTarget(model_id, instance_id, job_id)`、`VerificationManager(session_factory, gateway_factory, recheck_fn, reserve_quota, now)`、`ViewerRechecker.recheck -> {"throttled","gates"}`、`AttentionItem` 字段、会话 public dict 键、HTTP 路径在 Task 2–12 中一致；前端 `createCaptchaController` 选项与 Task 9 用法一致。
4. **Review Focus**：五条均已落到具体测试名（Task 3、4、5、6、7、8、10）。
5. **比例**：13 个任务，代码块以测试断言为主，无实现函数体。
