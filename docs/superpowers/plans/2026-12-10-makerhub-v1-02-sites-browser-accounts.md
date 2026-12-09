# MakerHub v1 阶段 02：站点 / 浏览器网关 / 账号门禁 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 交付 `makerhub.sites`（声明式 `SiteProfile` + 站点代理设置）、`makerhub.browser`（CloakBrowser 唯一网关、Node 桥接脚本、类型化错误、普通 HTTP 通道）、`makerhub.accounts`（`account_gates` 门禁状态机、同源账号探测、线上账号/代理 API）以及设置页「线上账号」区块。

**Architecture:** 配合总计划 `2026-12-10-makerhub-v1-00-master.md` 执行（目录结构与接口 B/C/D 以总计划为准）。站点差异只写在 `makerhub/sites/profiles.py`，Python 把站点配置作为数据传给 Node 桥接脚本，Node 侧同样没有站点分支；Node 以结构化 JSON `{ok:false, code, detail}` 返回失败，Python 用 `error_from_payload` 还原为类型化异常，HTTP 响应的分类（Cloudflare / 401 / 404 / 429 / 418 / 解析失败）只在 Python 的 `raise_for_response` 一处完成。门禁状态变化通过本模块内的监听钩子通知外部（阶段 03 在钩子里调用 `jobs.unblock` 与 `events.publish`）。

**Tech Stack:** Python 3.12、FastAPI、SQLAlchemy 2.0 + Alembic、httpx、pytest + pgserver；Node 20 `.mjs` + `puppeteer-core`（`node --test`）；Vue 3 + vitest + @vue/test-utils。

**Spec:** [docs/superpowers/specs/2026-12-10-makerhub-v1-rewrite-design.md](../specs/2026-12-10-makerhub-v1-rewrite-design.md)（§5.2 SiteProfile、§5.3 浏览器网关、§5.4 账号门禁；§5.5 卡片 UI 属阶段 05）

## Global Constraints

- 总计划 Global Constraints 全部适用（`v1` 分支、v0 代码只读、单文件 ≤ 800 行、中文 commit、脱敏、UTC 存储）。
- 业务代码与 Node 脚本禁止 `== "cn"` / `== "global"` 类分支；站点差异只能写在 `makerhub/sites/profiles.py`（Task 1 有静态守卫测试）。
- 「代理对两个站点一视同仁：配置为空时网关**主动清除** CloakBrowser profile 上的残留代理。」（spec §5.2）
- 「页面内 fetch 统一走同源前缀」：两个站点 `same_origin_api_prefix` 均为 `"/api"`，`same_origin_api_url` 产出 `<web_origin>/api<path>`（spec §5.2，钉住 v0 cn 漏改同源的 bug）。
- 「Node 脚本以结构化 JSON 返回 `{code, detail}`，禁止抛字符串让 Python 猜。」（spec §5.3）
- `BrowserUnavailable` 只表示「容器/CDP 真不可达」；CORS、代理、超时一律是 `proxy_error` / `network_error`（spec §5.3、§1.3）。
- 「探测失败按错误类型区分，网络/代理错误不得判定为 Cookie 失效。」（spec §5.4）
- 「`three_mf_gate` 与 `browse_gate` 分开，3MF 被拦不影响元数据抓取。」（spec §5.4）
- 禁止移植 `cloakbrowser_verification.mjs` 的自动作答/点选、`makerworld_captcha_vision.py`、`cloakbrowser_bridge.mjs` 中的 `coordinateThreeMfAuthorization` / `clickAuthorization` 按钮点击流程、`cloakbrowser_preflight.mjs`；对页面只做**被动**检测。
- 3MF 授权请求失败后不得在网关内自动重发（会重复消耗每日额度）。
- 后端测试 `.venv-v1/bin/pytest makerhub -q`；Node 测试 `node --test makerhub/browser/node/tests/`；前端 `npm --prefix webui test`、`npm --prefix webui run build`。

## 前置约定（来自阶段 01，按其实际命名替换）

- `makerhub/tests/conftest.py` 提供：`db_session`（已 `alembic upgrade head` 的 pgserver 库，每测试事务回滚）、`client`（已登录的 `TestClient(create_app())`）、`anon_client`（未登录）。
- `makerhub.core.config.override_settings(**kw)`、`makerhub.core.settings_store.get_setting/set_setting`、`makerhub.core.errors.MakerHubError`、`makerhub.core.redact.redact`、`makerhub.core.logs.log_event`、`makerhub.core.auth.require_user`。
- `makerhub/core/app.py:create_app()` 用显式列表挂载各模块 `router`。
- `webui/src/api/client.js` 导出 `apiRequest(path, { method = "GET", body } = {}) -> Promise<any>`，失败抛出带 `code`、`message`、`detail` 的 `ApiError`；`webui/src/pages/SettingsPage.vue` 以 tab 组织各设置区块；vitest 收集 `webui/src/**/*.test.js`。

## Bridge 协议（本阶段内部，Python ⇄ Node）

Python 经 stdin 写入一个 JSON，Node 向 stdout 写**恰好一个** JSON 后以退出码 0 结束（仅当 stdin 无法解析时退出码 1，仍输出 `{ok:false,code:"browser_error"}`）。

```text
请求 {
  action: "fetch" | "session_status" | "open_login",
  cdp_url: "<cloakbrowser_url>/api/profiles/<id>/cdp", auth_token: str,
  site: {key, web_origin, home_url, login_url, allowed_domains: [str]},
  proxy_configured: bool, timeout_ms: int, targets_path: str,
  request?: {url: str, method: "GET"|"POST", headers: {str: str}, json: any|null}   # 仅 fetch
}
成功 {ok: true, timings: {...}, ...}
  fetch:          {status_code, url, content_type, headers: {content-type?, retry-after?, location?, cf-mitigated?}, text}
  session_status: {authenticated: bool, reason: "ready" | "auth_required"}
  open_login:     {current_url}
失败 {ok: false, code: <接口 C 的 code 值>, detail: {stage: "connect"|"navigate"|"fetch"|"action", reason: str}}
```

`detail.reason` ≤ 200 字符且不含 URL 查询串。

## Review Focus

- **CloakBrowser 慢或代理断流**：bridge 超时、`net::ERR_PROXY_*`、页面内 `fetch` 抛 `TypeError`（CORS/代理）应得到 `proxy_error` / `network_error`，账号门禁保持原状态，绝不进入 `auth_expired`（Task 2、3、5、11 测试）。
- **用户把某站点代理清空改直连**：两个站点都应对 profile 发送 `{"proxy": null}`；运行中的 profile 先停再改；改完立即生效（Task 6 测试）。
- **代理地址带账号密码**：`GET /api/accounts` 响应、日志中不出现密码，只出现 `***`（Task 1、12 测试）。
- **CloakBrowser 容器未启动或 token 错误**：前者为 `browser_unavailable`，后者为 `browser_error`（非 unavailable），二者都不改动门禁（Task 5、11 测试）。
- **3MF 授权中途浏览器断开**：网关不自动重发授权请求，bridge 只被调用一次，错误原样上抛（Task 8 测试）。

---

### Task 1: sites 模块——SiteProfile、同源 URL、站点代理设置

**Files:**
- Create: `makerhub/sites/__init__.py`、`makerhub/sites/profiles.py`、`makerhub/sites/service.py`
- Test: `makerhub/tests/sites/test_profiles.py`、`makerhub/tests/sites/test_service.py`、`makerhub/tests/sites/test_no_site_branches.py`

**Interfaces:**
- Consumes: `get_setting(session, key, default)`、`set_setting(session, key, value)`、`MakerHubError`、`redact`
- Produces（接口 B，含本阶段新增字段，见 interface_changes）:
  ```python
  # makerhub/sites/profiles.py
  SiteKey = Literal["cn", "global"]
  @dataclass(frozen=True)
  class SiteProfile:
      key: SiteKey; label: str
      web_origin: str; api_origin: str; same_origin_api_prefix: str
      auth_probe_paths: tuple[str, ...]
      cloak_profile_name: str
      rate_limit_per_minute: int; three_mf_daily_quota: int; three_mf_min_interval_s: int
      home_url: str; login_url: str; allowed_domains: tuple[str, ...]; locale: str; timezone: str   # 新增
  def get_site(key: str) -> SiteProfile: ...            # 未知 key 抛 UnknownSite
  def all_sites() -> tuple[SiteProfile, ...]: ...       # 顺序 (cn, global)
  def same_origin_api_url(site: SiteProfile, path: str) -> str: ...
  def site_for_url(url: str) -> SiteProfile | None: ...  # 按 allowed_domains 匹配主机
  class UnknownSite(MakerHubError): code = "unknown_site"; http_status = 404
  # makerhub/sites/service.py
  def site_proxy(session, key: SiteKey) -> str | None: ...        # settings "proxy.<key>"，空串/None → None
  def set_site_proxy(session, key: SiteKey, proxy: str | None) -> str | None: ...  # 校验后保存，返回规范化值
  def validate_proxy_url(value: str | None) -> str | None: ...
  def mask_proxy(value: str | None) -> str | None: ...           # 密码替换为 ***
  class InvalidProxy(MakerHubError): code = "invalid_proxy"; http_status = 400
  ```

`PROFILES` 固定值（本表即全部站点差异）：

| 字段 | cn | global |
|---|---|---|
| label | `国内站` | `国际站` |
| web_origin | `https://makerworld.com.cn` | `https://makerworld.com` |
| api_origin | `https://api.bambulab.cn` | `https://api.bambulab.com` |
| same_origin_api_prefix | `/api` | `/api` |
| auth_probe_paths | `("/v1/user-service/my/message/count", "/v1/design-user-service/my/preference")` | 同左 |
| cloak_profile_name | `MakerHub CN` | `MakerHub Global` |
| rate_limit_per_minute / three_mf_daily_quota / three_mf_min_interval_s | `30 / 100 / 5` | `30 / 100 / 5` |
| home_url | `https://makerworld.com.cn/zh` | `https://makerworld.com/zh` |
| login_url | `https://bambulab.cn/zh-cn/sign-in?ticket=1&to=` + quote(`https://makerworld.com.cn/api/sign-in/ticket?to=https://makerworld.com.cn/zh`) | 同构，域名换 `bambulab.com` / `makerworld.com` |
| allowed_domains | `("makerworld.com.cn", "bambulab.cn")` | `("makerworld.com", "bambulab.com")` |
| locale / timezone | `zh-CN` / `Asia/Shanghai` | `en-US` / `UTC` |

（login_url 来自 v0 `cloakbrowser_login.mjs:makerWorldLoginUrl`；3MF 额度/间隔来自 v0 `three_mf_quota.DEFAULT_THREE_MF_DAILY_LIMIT` 与 `legacy_archiver.THREE_MF_DOWNLOAD_WAIT_MIN_SECONDS`。）

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/sites/test_profiles.py
import pytest
from makerhub.sites.profiles import all_sites, get_site, same_origin_api_url, site_for_url, UnknownSite

def test_all_sites_order_and_keys():
    assert [s.key for s in all_sites()] == ["cn", "global"]

@pytest.mark.parametrize("key,expected", [
    ("cn", "https://makerworld.com.cn/api/v1/user-service/my/message/count"),
    ("global", "https://makerworld.com/api/v1/user-service/my/message/count"),
])
def test_same_origin_api_url_for_both_sites(key, expected):
    # v0 bug：cn 账号探测未走同源前缀 → CORS 失败
    assert same_origin_api_url(get_site(key), "/v1/user-service/my/message/count") == expected

def test_same_origin_api_url_keeps_query_and_rejects_absolute():
    site = get_site("cn")
    assert same_origin_api_url(site, "/v1/design-service/design/1?lang=zh") == \
        "https://makerworld.com.cn/api/v1/design-service/design/1?lang=zh"
    with pytest.raises(ValueError):
        same_origin_api_url(site, "https://api.bambulab.cn/v1/x")
    with pytest.raises(ValueError):
        same_origin_api_url(site, "v1/no-leading-slash")

def test_auth_probe_paths_identical_and_relative():
    for s in all_sites():
        assert s.auth_probe_paths == ("/v1/user-service/my/message/count",
                                      "/v1/design-user-service/my/preference")

def test_unknown_site():
    with pytest.raises(UnknownSite) as e:
        get_site("jp")
    assert e.value.code == "unknown_site"

def test_site_for_url():
    assert site_for_url("https://makerworld.com.cn/zh/models/1").key == "cn"
    assert site_for_url("https://MAKERWORLD.com/en/models/1").key == "global"
    assert site_for_url("https://evil-makerworld.com/") is None
```

```python
# makerhub/tests/sites/test_service.py
import pytest
from makerhub.core.redact import redact
from makerhub.sites.service import site_proxy, set_site_proxy, validate_proxy_url, mask_proxy, InvalidProxy

def test_proxy_unset_and_empty_are_none(db_session):
    assert site_proxy(db_session, "cn") is None
    set_site_proxy(db_session, "cn", "  ")
    assert site_proxy(db_session, "cn") is None

def test_set_and_read_per_site(db_session):
    assert set_site_proxy(db_session, "global", " http://10.0.0.2:7890 ") == "http://10.0.0.2:7890"
    assert site_proxy(db_session, "global") == "http://10.0.0.2:7890"
    assert site_proxy(db_session, "cn") is None

@pytest.mark.parametrize("value", ["ftp://h:1", "http://", "http://h:99999", "h:7890", "http://h:1/path"])
def test_invalid_proxy(value):
    with pytest.raises(InvalidProxy):
        validate_proxy_url(value)

@pytest.mark.parametrize("value", ["http://h:7890", "https://h:443", "socks5://u:p@h:1080"])
def test_valid_proxy(value):
    assert validate_proxy_url(value) == value

def test_mask_proxy_hides_password():
    assert mask_proxy("socks5://user:s3cret@h:1080") == "socks5://user:***@h:1080"
    assert mask_proxy(None) is None

def test_redact_hides_proxy_password():
    assert "s3cret" not in str(redact({"proxy": "http://u:s3cret@h:1"}))
```

```python
# makerhub/tests/sites/test_no_site_branches.py
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # makerhub/
PATTERN = re.compile(r"""(==|!=)\s*["'](cn|global)["']|["'](cn|global)["']\s*(==|!=)|\bin\s*[\(\[\{]\s*["'](cn|global)["']""")

def test_no_site_branches_outside_profiles():
    offenders = []
    for path in [*ROOT.rglob("*.py"), *ROOT.rglob("*.mjs")]:
        rel = path.relative_to(ROOT).as_posix()
        if rel == "sites/profiles.py" or rel.startswith("tests/") or "/tests/" in rel or rel.startswith("alembic/"):
            continue
        for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if PATTERN.search(line):
                offenders.append(f"{rel}:{no}: {line.strip()}")
    assert offenders == []
```

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/sites -q`
Expected: FAIL（`ModuleNotFoundError: makerhub.sites`；`test_redact_hides_proxy_password` 若阶段 01 已覆盖 URL userinfo 则此条通过）

- [ ] **Step 3: 实现 `makerhub/sites/profiles.py` 与 `makerhub/sites/service.py`**

按上方 Interfaces 与固定值表实现。`same_origin_api_url`：`path` 必须以 `/` 开头且不含 `://`，否则 `ValueError`；返回 `site.web_origin + site.same_origin_api_prefix + path`。`validate_proxy_url`：`strip()` 后空串返回 `None`；scheme ∈ `{http, https, socks5}`、必须有 host 与 1–65535 的 port、path 只能为空或 `/`，否则 `InvalidProxy`。`site_proxy` 读 `get_setting(session, f"proxy.{key}")`。若 `test_redact_hides_proxy_password` 失败，在 `makerhub/core/redact.py` 增加「URL userinfo 中的密码替换为 `***`」规则（该文件阶段 01 创建，本步允许修改）。

- [ ] **Step 4: 运行测试确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/sites -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/sites makerhub/tests/sites makerhub/core/redact.py
git commit -m "feat: 新增 SiteProfile 站点配置与站点代理设置"
```

---

### Task 2: 类型化浏览器错误与响应分类

**Files:**
- Create: `makerhub/browser/__init__.py`、`makerhub/browser/errors.py`
- Test: `makerhub/tests/browser/test_errors.py`

**Interfaces:**
- Consumes: `MakerHubError`、`SiteKey`
- Produces（接口 C 错误部分 + 本模块内部分类函数）:
  ```python
  class BrowserError(MakerHubError): code = "browser_error"; http_status = 502
  class ProxyError(BrowserError): code = "proxy_error"; http_status = 502
  class NetworkError(BrowserError): code = "network_error"; http_status = 504
  class BrowserUnavailable(BrowserError): code = "browser_unavailable"; http_status = 503
  class AuthExpired(BrowserError): code = "auth_expired"; http_status = 409
  class VerificationRequired(BrowserError): code = "verification_required"; http_status = 409  # detail {"site","gate_kind"}
  class CloudflareChallenge(BrowserError): code = "cloudflare_challenge"; http_status = 409
  class NotFound(BrowserError): code = "not_found"; http_status = 404
  class RateLimited(BrowserError): code = "rate_limited"; http_status = 429                   # detail {"retry_after_s"}
  class ParseError(BrowserError): code = "parse_error"; http_status = 502
  ERROR_CLASSES: dict[str, type[BrowserError]]          # code -> class
  def error_from_payload(payload: dict) -> BrowserError: ...
  def is_cloudflare_html(text: str) -> bool: ...
  def raise_for_response(site: SiteKey, status: int, headers: Mapping[str, str], text: str, *,
                         expect: Literal["json", "html"], gate_kind: Literal["browse", "three_mf"] = "browse") -> Any: ...
  ```

每个类的 `__init__(self, message: str | None = None, detail: dict | None = None)`，`message` 缺省取下表固定文案：

| code | 默认 message |
|---|---|
| browser_error | `浏览器操作失败。` |
| proxy_error | `代理连接失败，请检查该站点的代理设置。` |
| network_error | `网络请求失败或超时，将自动重试。` |
| browser_unavailable | `CloakBrowser 服务无法连接，请检查容器是否运行。` |
| auth_expired | `登录已过期，请在 CloakBrowser 中重新登录。` |
| verification_required | `MakerWorld 要求完成验证。` |
| cloudflare_challenge | `需要在 CloakBrowser 中完成 Cloudflare 验证。` |
| not_found | `目标在 MakerWorld 上不存在或已删除。` |
| rate_limited | `MakerWorld 限流，稍后自动重试。` |
| parse_error | `MakerWorld 返回了无法解析的内容。` |

`raise_for_response` 判定顺序（算法由此固定）：
1. `cf-mitigated: challenge` 头，或响应是 HTML 且 `is_cloudflare_html(text)` → `CloudflareChallenge`
2. `418` → `VerificationRequired(detail={"site": site, "gate_kind": gate_kind})`
3. `401`，或 `403` 且非 HTML → `AuthExpired`
4. `404` → `NotFound`
5. `429` → `RateLimited(detail={"retry_after_s": n})`，`n` 取 `Retry-After`（秒数或 HTTP-date，转秒，下限 1），缺失为 60
6. `>= 500` → `NetworkError(detail={"status": status})`
7. 其他 `>= 400`（含 403 HTML 非 CF） → `BrowserError(detail={"status": status})`
8. `expect == "json"`：正文是 HTML 或 JSON 解析失败 → `ParseError`；否则返回解析后的对象。`expect == "html"`：返回 `text`。

`is_cloudflare_html` 从 v0 `app/services/makerworld_parsers/model.py:is_cloudflare_challenge` 复制并清理。

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/browser/test_errors.py
import pytest
from makerhub.browser import errors as E

@pytest.mark.parametrize("code,cls", [
    ("proxy_error", E.ProxyError), ("network_error", E.NetworkError),
    ("browser_unavailable", E.BrowserUnavailable), ("auth_expired", E.AuthExpired),
    ("verification_required", E.VerificationRequired), ("cloudflare_challenge", E.CloudflareChallenge),
    ("not_found", E.NotFound), ("rate_limited", E.RateLimited), ("parse_error", E.ParseError),
])
def test_error_from_payload_known_codes(code, cls):
    err = E.error_from_payload({"ok": False, "code": code, "detail": {"stage": "fetch", "reason": "x"}})
    assert type(err) is cls and err.code == code and err.detail["stage"] == "fetch"

def test_unknown_or_missing_code_is_generic_not_unavailable():
    for payload in ({"ok": False, "code": "weird"}, {"ok": False}, {}):
        err = E.error_from_payload(payload)
        assert type(err) is E.BrowserError and err.code == "browser_error"
    assert E.error_from_payload({"ok": False, "code": "weird"}).detail["original_code"] == "weird"

def test_to_dict_has_code_and_chinese_message():
    d = E.ProxyError().to_dict()
    assert d["code"] == "proxy_error" and d["message"] == "代理连接失败，请检查该站点的代理设置。"

CF_HTML = "<html><title>Just a moment...</title><div id='cf-chl-widget'></div></html>"

def test_raise_for_response_matrix():
    h = {"content-type": "application/json"}
    with pytest.raises(E.CloudflareChallenge):
        E.raise_for_response("cn", 403, {"content-type": "text/html"}, CF_HTML, expect="json")
    with pytest.raises(E.CloudflareChallenge):
        E.raise_for_response("cn", 200, {"cf-mitigated": "challenge"}, "", expect="html")
    with pytest.raises(E.VerificationRequired) as v:
        E.raise_for_response("global", 418, h, "{}", expect="json", gate_kind="three_mf")
    assert v.value.detail == {"site": "global", "gate_kind": "three_mf"}
    with pytest.raises(E.AuthExpired):
        E.raise_for_response("cn", 401, h, "{}", expect="json")
    with pytest.raises(E.NotFound):
        E.raise_for_response("cn", 404, h, "{}", expect="json")
    with pytest.raises(E.RateLimited) as r:
        E.raise_for_response("cn", 429, {"retry-after": "120"}, "", expect="json")
    assert r.value.detail["retry_after_s"] == 120
    with pytest.raises(E.RateLimited) as r2:
        E.raise_for_response("cn", 429, {}, "", expect="json")
    assert r2.value.detail["retry_after_s"] == 60
    with pytest.raises(E.NetworkError):
        E.raise_for_response("cn", 502, h, "", expect="json")
    with pytest.raises(E.ParseError):
        E.raise_for_response("cn", 200, {"content-type": "text/html"}, "<html>login</html>", expect="json")
    with pytest.raises(E.ParseError):
        E.raise_for_response("cn", 200, h, "{not json", expect="json")
    assert E.raise_for_response("cn", 200, h, '{"a":1}', expect="json") == {"a": 1}
    assert E.raise_for_response("cn", 200, {}, "<html>ok</html>", expect="html") == "<html>ok</html>"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/browser/test_errors.py -q`
Expected: FAIL（`ModuleNotFoundError: makerhub.browser.errors`）

- [ ] **Step 3: 实现 `makerhub/browser/errors.py`**

按 Interfaces、文案表与判定顺序实现；`detail` 通过 `MakerHubError.to_dict()` 输出（已 redact）。

- [ ] **Step 4: 运行测试确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/browser/test_errors.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/browser/__init__.py makerhub/browser/errors.py makerhub/tests/browser/test_errors.py
git commit -m "feat: 新增类型化浏览器错误与响应分类"
```

---

### Task 3: Node 公共模块与页面内 fetch（errors / site / targets / fetch）

**Files:**
- Create: `makerhub/browser/node/errors.mjs`、`makerhub/browser/node/site.mjs`、`makerhub/browser/node/targets.mjs`、`makerhub/browser/node/fetch.mjs`
- Test: `makerhub/browser/node/tests/errors.test.mjs`、`makerhub/browser/node/tests/site.test.mjs`、`makerhub/browser/node/tests/fetch.test.mjs`

**Interfaces:**
- Consumes: Bridge 协议中的 `site` 对象 `{key, web_origin, home_url, login_url, allowed_domains}`
- Produces:
  ```js
  // errors.mjs
  export class BridgeFailure extends Error { constructor(code, detail) }   // code ∈ 接口 C code 值
  export function classifyError(error, { stage, proxyConfigured }) -> { code, detail: { stage, reason } }
  // site.mjs
  export function hostnameMatchesDomains(hostname, domains) -> boolean
  export function isAllowedUrl(value, site) -> boolean          // https、无 userinfo、端口空/443、主机属 allowed_domains
  export function cleanFetchHeaders(headers) -> object          // 白名单同 v0 ALLOWED_FETCH_HEADERS
  export function browserAuthTokenForUrl(cookies, targetUrl) -> string
  export function headersWithBrowserAuth(headers, cookies, targetUrl) -> object
  export function isCloudflareResponse({ status_code, content_type, headers, text }) -> boolean
  export function safeResponseHeaders(headers) -> object        // 仅 content-type/retry-after/location/cf-mitigated
  // targets.mjs —— 从 v0 cloakbrowser_bridge.mjs 复制 cleanupStaleAutomationTargets / withTemporaryTarget / withTemporaryPage
  // fetch.mjs
  export async function fetchInPage(input, deps) -> { status_code, url, content_type, headers, text }
  //   input: { browser, context, site, request: {url, method, headers, json}, timeoutMs, proxyConfigured }
  //   deps:  { withTemporaryPage }
  ```

`classifyError` 映射表（按顺序匹配 `error.message`，大小写不敏感）：

| 匹配 | code |
|---|---|
| `error instanceof BridgeFailure` | 其自身 `code` |
| `net::ERR_PROXY_`、`ERR_TUNNEL_CONNECTION_FAILED`、`ERR_SOCKS_`、`ERR_NO_SUPPORTED_PROXIES` | `proxy_error` |
| `stage === "connect"` 且（`ECONNREFUSED`、`ENOTFOUND`、`EHOSTUNREACH`、`CDP endpoint returned HTTP 5`、`webSocketDebuggerUrl`、`socket hang up`） | `browser_unavailable` |
| `stage === "connect"` 且 `CDP endpoint returned HTTP 401/403` | `browser_error`（reason 含 `auth_token_rejected`） |
| `page_fetch_failed`（页面内 `fetch` 抛异常，CORS/代理不可区分） | `proxyConfigured ? "proxy_error" : "network_error"` |
| `net::ERR_NAME_NOT_RESOLVED`、`ERR_CONNECTION_`、`ERR_INTERNET_DISCONNECTED`、`ERR_TIMED_OUT`、`ERR_ADDRESS_UNREACHABLE`、`timed out`、`timeout`、`ECONNRESET`、`Target closed`、`Session closed` | `network_error` |
| 其余 | `browser_error` |

`reason` 为截断到 200 字符、去掉 `?` 之后查询串的消息。

`fetchInPage` 从 v0 `app/services/cloakbrowser_fetch.mjs:fetchInBusinessPage` 复制并清理，差异：
- **删除** `sameOriginApiUrl` 改写（Python 已给出同源 URL）；`request.url` 必须 `isAllowedUrl` 且 origin 等于 `site.web_origin`，否则 `BridgeFailure("browser_error", {stage:"fetch", reason:"target_not_allowed"})`。
- **删除** `inspectPageVerificationState` / `ensurePageVerification` / `allowInteraction` 及一切验证交互与重试；保留 CDP `Fetch.requestPaused` 外域拦截与 Cloudflare `challengeHint`（CORS 读不到正文时以响应头识别）。
- 支持 `request.method`（GET/POST）与 `request.json`（POST 时 `content-type: application/json`）。
- 页面内 `fetch` 抛异常时：有 `challengeHint` 则返回 hint；否则抛 `BridgeFailure` 经 `classifyError(new Error("page_fetch_failed"), {stage:"fetch", proxyConfigured})` 得到的 code；中止（超时）抛 `network_error`。
- 导航 `site.home_url` 时 `page.goto` 抛错 → `classifyError(err, {stage:"navigate", proxyConfigured})`。
- 不做 HTTP 状态判定，原样返回响应。

- [ ] **Step 1: 写失败测试**

```js
// makerhub/browser/node/tests/errors.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";
import { BridgeFailure, classifyError } from "../errors.mjs";

test("proxy navigation errors map to proxy_error", () => {
  for (const m of ["net::ERR_PROXY_CONNECTION_FAILED at https://x", "net::ERR_TUNNEL_CONNECTION_FAILED"]) {
    assert.equal(classifyError(new Error(m), { stage: "navigate", proxyConfigured: true }).code, "proxy_error");
  }
});
test("page fetch failure is proxy_error with proxy, network_error without (CORS never browser_unavailable)", () => {
  const e = new Error("page_fetch_failed");
  assert.equal(classifyError(e, { stage: "fetch", proxyConfigured: true }).code, "proxy_error");
  assert.equal(classifyError(e, { stage: "fetch", proxyConfigured: false }).code, "network_error");
});
test("only connect-stage refusals are browser_unavailable", () => {
  assert.equal(classifyError(new Error("connect ECONNREFUSED 10.0.0.5:9050"), { stage: "connect" }).code, "browser_unavailable");
  assert.equal(classifyError(new Error("connect ECONNREFUSED 1.2.3.4:443"), { stage: "fetch" }).code, "network_error");
  assert.equal(classifyError(new Error("CDP endpoint returned HTTP 401"), { stage: "connect" }).code, "browser_error");
});
test("timeouts are network_error and reasons drop query strings", () => {
  const r = classifyError(new Error("Navigation timeout of 30000 ms exceeded https://a/b?token=SECRET"), { stage: "navigate" });
  assert.equal(r.code, "network_error");
  assert.ok(!r.detail.reason.includes("SECRET"));
  assert.ok(r.detail.reason.length <= 200);
});
test("BridgeFailure keeps its code", () => {
  assert.equal(classifyError(new BridgeFailure("parse_error", { stage: "fetch", reason: "x" }), { stage: "fetch" }).code, "parse_error");
});
```

```js
// makerhub/browser/node/tests/site.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";
import { isAllowedUrl, headersWithBrowserAuth, isCloudflareResponse } from "../site.mjs";
const cn = { key: "cn", web_origin: "https://makerworld.com.cn", allowed_domains: ["makerworld.com.cn", "bambulab.cn"] };

test("allowed url respects site domains, scheme, port and userinfo", () => {
  assert.equal(isAllowedUrl("https://makerworld.com.cn/api/v1/x", cn), true);
  assert.equal(isAllowedUrl("https://makerworld.com/api/v1/x", cn), false);
  assert.equal(isAllowedUrl("http://makerworld.com.cn/", cn), false);
  assert.equal(isAllowedUrl("https://u:p@makerworld.com.cn/", cn), false);
  assert.equal(isAllowedUrl("https://makerworld.com.cn:8443/", cn), false);
});
test("browser auth token header only added for API paths", () => {
  const cookies = [{ name: "token", value: "T", domain: ".makerworld.com.cn" }];
  assert.equal(headersWithBrowserAuth({}, cookies, "https://makerworld.com.cn/api/v1/x").authorization, "Bearer T");
  assert.equal(headersWithBrowserAuth({}, cookies, "https://makerworld.com.cn/zh").authorization, undefined);
});
test("cloudflare detection by header and html markers", () => {
  assert.equal(isCloudflareResponse({ status_code: 403, content_type: "text/html", headers: { "cf-mitigated": "challenge" }, text: "<html>" }), true);
  assert.equal(isCloudflareResponse({ status_code: 200, content_type: "application/json", headers: {}, text: "{}" }), false);
});
```

```js
// makerhub/browser/node/tests/fetch.test.mjs —— 使用 v0 cloakbrowser-fetch.test.mjs 的假 page/session 风格
import assert from "node:assert/strict";
import { test } from "node:test";
import { fetchInPage } from "../fetch.mjs";
import { BridgeFailure } from "../errors.mjs";
const cn = { key: "cn", web_origin: "https://makerworld.com.cn", home_url: "https://makerworld.com.cn/zh",
  allowed_domains: ["makerworld.com.cn", "bambulab.cn"] };
function fakePage({ evaluateResult, gotoError } = {}) {
  let url = "about:blank";
  const session = { on() {}, off() {}, detach: async () => {},
    send: async (m) => m === "Page.getFrameTree" ? { frameTree: { frame: { id: "main" } } } : {} };
  return { target: () => ({ createCDPSession: async () => session }),
    goto: async (u) => { if (gotoError) throw gotoError; url = u; return { status: () => 200, headers: () => ({}) }; },
    url: () => url, content: async () => "<html></html>",
    evaluate: async (_fn, opts) => ({ url: opts.url, status_code: 200, content_type: "application/json", headers: {}, text: "{}", ...evaluateResult }) };
}
const deps = (page) => ({ withTemporaryPage: async (_b, _c, cb) => cb(page) });
const ctx = { cookies: async () => [], setCookie: async () => {} };

test("fetches the same-origin url as given (no rewrite) and returns raw response", async () => {
  const r = await fetchInPage({ context: ctx, site: cn, timeoutMs: 5000, proxyConfigured: false,
    request: { url: "https://makerworld.com.cn/api/v1/user-service/my/message/count", method: "GET", headers: {} } }, deps(fakePage()));
  assert.equal(r.url, "https://makerworld.com.cn/api/v1/user-service/my/message/count");
  assert.equal(r.status_code, 200);
});
test("rejects cross-origin api host (would hit CORS)", async () => {
  await assert.rejects(fetchInPage({ context: ctx, site: cn, timeoutMs: 5000,
    request: { url: "https://api.bambulab.cn/v1/user-service/my/message/count", method: "GET", headers: {} } }, deps(fakePage())),
    (e) => e instanceof BridgeFailure && e.code === "browser_error");
});
test("in-page fetch failure maps to proxy_error when proxy configured", async () => {
  await assert.rejects(fetchInPage({ context: ctx, site: cn, timeoutMs: 5000, proxyConfigured: true,
    request: { url: "https://makerworld.com.cn/api/v1/x", method: "GET", headers: {} } },
    deps(fakePage({ evaluateResult: { transport_error: "network_error" } }))),
    (e) => e instanceof BridgeFailure && e.code === "proxy_error");
});
test("navigation proxy failure maps to proxy_error", async () => {
  await assert.rejects(fetchInPage({ context: ctx, site: cn, timeoutMs: 5000, proxyConfigured: true,
    request: { url: "https://makerworld.com.cn/api/v1/x", method: "GET", headers: {} } },
    deps(fakePage({ gotoError: new Error("net::ERR_PROXY_CONNECTION_FAILED") }))),
    (e) => e instanceof BridgeFailure && e.code === "proxy_error");
});
```

- [ ] **Step 2: 运行测试确认失败**

Run: `node --test makerhub/browser/node/tests/`
Expected: FAIL（`ERR_MODULE_NOT_FOUND`）

- [ ] **Step 3: 实现四个 `.mjs` 模块**

按 Interfaces、映射表与差异清单实现。`site.mjs` 中函数从 v0 `cloakbrowser_bridge.mjs`（`hostnameMatchesDomains`、`cleanFetchHeaders`、`headersWithBrowserAuth`、`isControlApiUrl`）、`cloakbrowser_login.mjs:browserAuthTokenForUrl`、`cloakbrowser_fetch.mjs:isCloudflareResponse/safeResponseHeaders` 复制，`platformDomains(platform)` 改为读 `site.allowed_domains`。`targets.mjs` 原样复制三个函数及 `saveAutomationTargets`。

- [ ] **Step 4: 运行测试确认通过**

Run: `node --test makerhub/browser/node/tests/`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/browser/node
git commit -m "feat: 移植 CloakBrowser 页面内 fetch 与结构化错误分类"
```

---

### Task 4: Node 登录态读取与 bridge 入口

**Files:**
- Create: `makerhub/browser/node/login.mjs`、`makerhub/browser/node/bridge.mjs`
- Modify: `webui/package.json`（`dependencies` 增加 `"puppeteer-core": "^24.43.1"`）、`Dockerfile.v1`（运行镜像保留 `webui/node_modules/puppeteer-core` 及其依赖）
- Test: `makerhub/browser/node/tests/login.test.mjs`、`makerhub/browser/node/tests/bridge.test.mjs`

**Interfaces:**
- Consumes: Task 3 全部导出
- Produces:
  ```js
  // login.mjs
  export function hasSessionCookie(cookies, site, pathname = "/") -> boolean   // 来自 v0 hasMakerWorldSessionCookie，host 取 new URL(site.web_origin).hostname
  export async function readAuthenticationState(context, page, site) -> { authenticated, reason: "ready"|"auth_required" }
  //   页面 HTML isCloudflareResponse → throw BridgeFailure("cloudflare_challenge", {stage:"action"})
  // bridge.mjs
  export async function runBridge(input, { connect, withTemporaryPage, fetchInPage, readAuthenticationState }) -> object  // 返回协议 JSON
  ```

`runBridge` 行为（依赖注入，便于 node --test）：
1. `connect(input)` 失败 → `classifyError(err, {stage:"connect"})`。
2. `action === "fetch"` → `fetchInPage`；`"session_status"` → 在临时标签导航 `site.home_url` 后 `readAuthenticationState`；`"open_login"` → 取 context 第一个页面（无则新建，**可见**标签不登记为临时目标），已有会话 cookie 时导航 `home_url`，否则导航 `login_url`，返回 `current_url`。其余 action → `{ok:false, code:"browser_error", detail:{stage:"action", reason:"unknown_action"}}`。
3. 任意异常 → `{ok:false, ...classifyError(err, {stage, proxyConfigured: input.proxy_configured})}`；`finally` 中 `browser.disconnect()`。
4. 成功返回 `{ok:true, ...result, timings}`。
5. `main()`（仅当 `process.argv[1]` 指向本文件时运行）：读 stdin → `runBridge` → `process.stdout.write(JSON.stringify(out))` → 退出码 0；stdin 解析失败 → 输出 `{ok:false,code:"browser_error",detail:{stage:"action",reason:"invalid_input"}}`，退出码 1。`puppeteer-core` 在 `main()` 内用 `createRequire(<repo>/webui/node_modules/package.json)` 加载，测试不加载。

`readAuthenticationState` 从 v0 `cloakbrowser_login.mjs:readMakerWorldAuthenticationState` 复制，去掉 `inspectPageVerificationState`，改为对 `page.content()` 做 `isCloudflareResponse` 被动检测。不移植 `completeMakerWorldTicketSession`、`completeBambuLoginConfirmation`（自动操作登录页）。

- [ ] **Step 1: 写失败测试**

```js
// makerhub/browser/node/tests/login.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";
import { hasSessionCookie } from "../login.mjs";
const g = { key: "global", web_origin: "https://makerworld.com" };
test("session cookie must be on the site web host and unexpired", () => {
  const now = Date.now() / 1000;
  assert.equal(hasSessionCookie([{ name: "token", value: "x", domain: ".makerworld.com", expires: now + 60 }], g), true);
  assert.equal(hasSessionCookie([{ name: "token", value: "x", domain: ".makerworld.com", expires: now - 60 }], g), false);
  assert.equal(hasSessionCookie([{ name: "token", value: "x", domain: ".bambulab.com" }], g), false);
});
```

```js
// makerhub/browser/node/tests/bridge.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";
import { runBridge } from "../bridge.mjs";
import { BridgeFailure } from "../errors.mjs";
const site = { key: "cn", web_origin: "https://makerworld.com.cn", home_url: "https://makerworld.com.cn/zh",
  login_url: "https://bambulab.cn/zh-cn/sign-in", allowed_domains: ["makerworld.com.cn", "bambulab.cn"] };
const browser = { disconnect: async () => {}, browserContexts: () => [], defaultBrowserContext: () => ({}) };
const base = { action: "fetch", site, proxy_configured: false, request: { url: "https://makerworld.com.cn/api/v1/x", method: "GET", headers: {} } };

test("connect refusal is browser_unavailable", async () => {
  const out = await runBridge(base, { connect: async () => { throw new Error("connect ECONNREFUSED 10.0.0.5:9050"); } });
  assert.deepEqual([out.ok, out.code, out.detail.stage], [false, "browser_unavailable", "connect"]);
});
test("fetch success returns ok with raw response", async () => {
  const out = await runBridge(base, { connect: async () => ({ browser, context: {} }),
    fetchInPage: async () => ({ status_code: 200, url: base.request.url, content_type: "application/json", headers: {}, text: "{}" }) });
  assert.equal(out.ok, true); assert.equal(out.status_code, 200); assert.ok(out.timings);
});
test("typed failures pass through as structured json", async () => {
  const out = await runBridge({ ...base, proxy_configured: true }, { connect: async () => ({ browser, context: {} }),
    fetchInPage: async () => { throw new BridgeFailure("proxy_error", { stage: "fetch", reason: "page_fetch_failed" }); } });
  assert.deepEqual([out.ok, out.code], [false, "proxy_error"]);
});
test("unknown action is browser_error", async () => {
  const out = await runBridge({ ...base, action: "click" }, { connect: async () => ({ browser, context: {} }) });
  assert.deepEqual([out.code, out.detail.reason], ["browser_error", "unknown_action"]);
});
test("session_status cloudflare page surfaces cloudflare_challenge", async () => {
  const out = await runBridge({ ...base, action: "session_status" }, { connect: async () => ({ browser, context: {} }),
    withTemporaryPage: async (_b, _c, cb) => cb({ goto: async () => ({}), url: () => site.home_url }),
    readAuthenticationState: async () => { throw new BridgeFailure("cloudflare_challenge", { stage: "action", reason: "cf" }); } });
  assert.equal(out.code, "cloudflare_challenge");
});
```

- [ ] **Step 2: 运行测试确认失败**

Run: `node --test makerhub/browser/node/tests/`
Expected: FAIL（`login.mjs` / `bridge.mjs` 不存在）

- [ ] **Step 3: 实现 `login.mjs`、`bridge.mjs`，修改 `webui/package.json` 与 `Dockerfile.v1`**

按 Interfaces 与行为清单实现。`connect` 的生产实现：`fetch(<cdp_url>/json/version, {headers: Authorization Bearer})` 取 `webSocketDebuggerUrl` 后 `puppeteer.connect`（来自 v0 `resolveWebSocketEndpoint`），连接后执行 `cleanupStaleAutomationTargets(browser, context, input.targets_path)`。运行 `npm --prefix webui install` 更新 lockfile。

- [ ] **Step 4: 运行测试确认通过**

Run: `node --test makerhub/browser/node/tests/ && node -e "require('module').createRequire(process.cwd()+'/webui/node_modules/package.json')('puppeteer-core')"`
Expected: 全部 PASS，第二条命令无输出、退出码 0

- [ ] **Step 5: Commit**

```bash
git add makerhub/browser/node webui/package.json webui/package-lock.json Dockerfile.v1
git commit -m "feat: 新增 CloakBrowser bridge 入口与被动登录态检测"
```

---

### Task 5: CloakBrowser REST 客户端与 bridge 运行器

**Files:**
- Create: `makerhub/browser/client.py`
- Test: `makerhub/tests/browser/test_client.py`

**Interfaces:**
- Consumes: Task 2 错误类、`log_event`
- Produces（browser 模块内部）:
  ```python
  @dataclass(frozen=True)
  class CloakProfile:
      id: str; name: str; status: str; proxy: str | None; launch_args: tuple[str, ...]; tags: tuple[str, ...]
  class CloakClient:
      def __init__(self, base_url: str, token: str, timeout: float, *, transport: httpx.BaseTransport | None = None): ...
      def list_profiles(self) -> list[CloakProfile]: ...
      def get_profile(self, profile_id: str) -> CloakProfile | None: ...       # 404 → None
      def create_profile(self, payload: dict) -> CloakProfile: ...
      def update_profile(self, profile_id: str, payload: dict) -> CloakProfile: ...
      def launch(self, profile_id: str) -> CloakProfile: ...
      def stop(self, profile_id: str) -> None: ...
      def cdp_url(self, profile_id: str) -> str: ...                            # f"{base_url}/api/profiles/{id}/cdp"
  BRIDGE_SCRIPT: Path   # makerhub/browser/node/bridge.mjs
  def run_bridge(payload: dict, *, timeout_s: float,
                 runner: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> dict: ...
  ```

REST 端点（来自 v0 `cloakbrowser_session.py`）：`GET/POST /api/profiles`、`GET/PUT /api/profiles/{id}`、`POST /api/profiles/{id}/launch`、`POST /api/profiles/{id}/stop`；请求头 `Authorization: Bearer <token>`；`httpx.Client(trust_env=False)`（管理接口不走业务代理）。

错误映射（固定）：

| 情况 | 结果 |
|---|---|
| `base_url` 为空或 token 为空 | `BrowserUnavailable(detail={"reason": "not_configured"})` |
| `httpx.ConnectError` / `ConnectTimeout` | `BrowserUnavailable(detail={"reason": "connect_failed"})` |
| `httpx.ReadTimeout` / 其他 `TimeoutException` | `NetworkError(detail={"stage": "cloak_api"})` |
| HTTP 401/403 | `BrowserError(detail={"reason": "auth_token_rejected"})` |
| 其他 ≥ 400 | `BrowserError(detail={"status": n})` |
| `run_bridge`：`FileNotFoundError`（无 node） | `BrowserUnavailable(detail={"reason": "node_missing"})` |
| `run_bridge`：`subprocess.TimeoutExpired` | `NetworkError(detail={"stage": "bridge_timeout"})` |
| `run_bridge`：stdout 非 JSON 对象 | `BrowserError(detail={"stage": "protocol"})` |
| `run_bridge`：`ok` 为 false | `error_from_payload(output)` |

`run_bridge` 以 `["node", BRIDGE_SCRIPT]` 运行，环境只保留 `PATH HOME TMPDIR LANG LC_ALL NODE_OPTIONS`（同 v0 `_safe_bridge_env`），结束后 `log_event("browser", ..., "bridge", action=..., site=..., ok=..., code=..., ms=...)`（不记录 URL、token、cookies）。

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/browser/test_client.py
import json, subprocess
import httpx, pytest
from makerhub.browser import errors as E
from makerhub.browser.client import CloakClient, run_bridge

def client_with(handler):
    return CloakClient("http://cloak:9050", "tok", 5, transport=httpx.MockTransport(handler))

def test_requests_carry_bearer_and_parse_profile():
    seen = {}
    def h(req):
        seen["auth"] = req.headers["authorization"]
        return httpx.Response(200, json=[{"id": "p1", "name": "MakerHub CN", "status": "running", "proxy": None}])
    [p] = client_with(h).list_profiles()
    assert seen["auth"] == "Bearer tok" and p.id == "p1" and p.proxy is None

def test_get_profile_404_is_none():
    assert client_with(lambda r: httpx.Response(404)).get_profile("x") is None

def test_connect_failure_is_unavailable_but_token_rejection_is_not():
    def refuse(req): raise httpx.ConnectError("refused", request=req)
    with pytest.raises(E.BrowserUnavailable):
        client_with(refuse).list_profiles()
    with pytest.raises(E.BrowserError) as e:
        client_with(lambda r: httpx.Response(401)).list_profiles()
    assert type(e.value) is E.BrowserError and e.value.detail["reason"] == "auth_token_rejected"

def test_not_configured():
    with pytest.raises(E.BrowserUnavailable):
        CloakClient("", "", 5).list_profiles()

def fake_runner(stdout="", exc=None):
    def run(*a, **kw):
        if exc: raise exc
        return subprocess.CompletedProcess(a, 0, stdout=stdout, stderr="")
    return run

def test_run_bridge_maps_failures():
    with pytest.raises(E.NetworkError) as t:
        run_bridge({"action": "fetch"}, timeout_s=1, runner=fake_runner(exc=subprocess.TimeoutExpired("node", 1)))
    assert t.value.detail["stage"] == "bridge_timeout"
    with pytest.raises(E.BrowserUnavailable):
        run_bridge({"action": "fetch"}, timeout_s=1, runner=fake_runner(exc=FileNotFoundError()))
    with pytest.raises(E.BrowserError) as p:
        run_bridge({"action": "fetch"}, timeout_s=1, runner=fake_runner("not json"))
    assert p.value.detail["stage"] == "protocol"
    with pytest.raises(E.ProxyError):
        run_bridge({"action": "fetch"}, timeout_s=1,
                   runner=fake_runner(json.dumps({"ok": False, "code": "proxy_error", "detail": {"stage": "fetch"}})))

def test_run_bridge_success_returns_output():
    out = run_bridge({"action": "fetch"}, timeout_s=1, runner=fake_runner(json.dumps({"ok": True, "status_code": 200})))
    assert out["status_code"] == 200
```

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/browser/test_client.py -q`
Expected: FAIL（`ModuleNotFoundError: makerhub.browser.client`）

- [ ] **Step 3: 实现 `makerhub/browser/client.py`**

按 Interfaces 与错误映射表实现；`CloakProfile` 解析规则同 v0 `_profile_from_payload`（`tags` 取每项的 `tag` 小写）。

- [ ] **Step 4: 运行测试确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/browser/test_client.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/browser/client.py makerhub/tests/browser/test_client.py
git commit -m "feat: 新增 CloakBrowser REST 客户端与 bridge 运行器"
```

---

### Task 6: 网关 profile 管理——代理对账、并发、空闲回收

**Files:**
- Create: `makerhub/browser/gateway.py`
- Test: `makerhub/tests/browser/test_gateway_profile.py`

**Interfaces:**
- Consumes: `CloakClient`、`run_bridge`（Task 5）、`get_site`/`all_sites`（Task 1）、`site_proxy`（Task 1）、`get_settings`、`session_scope`、`get_setting`
- Produces:
  ```python
  class BrowserGateway:
      def __init__(self, client: CloakClient, *, settings: Settings,
                   proxy_resolver: Callable[[SiteKey], str | None] | None = None,   # 默认 session_scope + site_proxy
                   bridge_runner: Callable[..., dict] = run_bridge,
                   max_concurrency_per_site: int = 1,
                   clock: Callable[[], float] = time.monotonic): ...
      def ensure_profile(self, site: SiteKey) -> None: ...
      def stop_idle(self, idle_s: float = 1800) -> list[SiteKey]: ...    # 新增（见 interface_changes）
      # 内部（供 Task 7/8）：
      def _bridge(self, site: SiteKey, action: str, *, request: dict | None = None,
                  timeout_s: float | None = None) -> dict: ...
  def get_gateway() -> BrowserGateway: ...                                  # 进程级单例
  def override_gateway(gateway: Any) -> ContextManager[Any]: ...           # 新增：测试替换
  ```

`ensure_profile(site)` 算法（钉住 v0「cn 不清残留代理」bug）：

```text
desired = proxy_resolver(site)                      # None 表示直连
cached = self._ready.get(site)                      # (profile_id, desired, at)
if cached and cached.desired == desired and clock() - cached.at < 1800: return
profile = 按 name == site.cloak_profile_name 或 tags ⊇ {"makerhub", site.key} 查找；
          找不到 → create_profile({name, locale, timezone, platform:"windows", humanize:True,
                   human_preset:"careful", headless:False, auto_launch:False,
                   launch_args:["--disable-gpu"], tags:[{tag:"makerhub"},{tag:site.key}], proxy: desired})
if (profile.proxy or None) != desired:
    if profile.status == "running": stop → 每 0.2s get_profile 直到 status == "stopped"（≤15s，超时 NetworkError(stage="profile_stop")）
    update_profile(id, {"proxy": desired})          # desired 为 None 时发送 JSON null
if profile.status != "running":
    若 launch_args 缺 "--disable-gpu" → update_profile(id, {"launch_args": [...]})
    launch(id)
self._ready[site] = (profile.id, desired, clock())
```

`_bridge`：每站点 `threading.BoundedSemaphore(max_concurrency_per_site)` 内执行 → `ensure_profile` → 组装 Bridge 协议请求（`site` 字段取 `SiteProfile` 的 `key/web_origin/home_url/login_url/allowed_domains`；`proxy_configured = desired is not None`；`timeout_ms = (timeout_s or settings.cloakbrowser_timeout) * 1000`；`targets_path = settings.config_dir / "browser-targets" / f"{sha256(profile_id)[:24]}.json"`）→ `bridge_runner(payload, timeout_s=timeout+30)`；记录 `self._last_used[site] = clock()`。`stop_idle`：对 `clock() - last_used > idle_s` 的站点调用 `client.stop(profile_id)` 并清除 `_ready`，返回被停站点。`get_gateway()` 用 `get_settings()` 构造 `CloakClient(settings.cloakbrowser_url, settings.cloakbrowser_token, settings.cloakbrowser_timeout)`，并发上限读 settings 表 `browser.max_concurrency_per_site`（默认 1，夹在 1–4）。

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/browser/test_gateway_profile.py
import pytest
from makerhub.browser.client import CloakProfile
from makerhub.browser.gateway import BrowserGateway, get_gateway, override_gateway

class FakeClient:
    def __init__(self, profiles):
        self.profiles = {p.id: p for p in profiles}; self.calls = []
    def list_profiles(self): return list(self.profiles.values())
    def get_profile(self, pid): return self.profiles.get(pid)
    def create_profile(self, payload):
        self.calls.append(("create", payload))
        p = CloakProfile("new", payload["name"], "stopped", payload.get("proxy"), tuple(payload["launch_args"]), ("makerhub",))
        self.profiles["new"] = p; return p
    def update_profile(self, pid, payload):
        self.calls.append(("update", pid, payload)); p = self.profiles[pid]
        self.profiles[pid] = CloakProfile(p.id, p.name, p.status, payload.get("proxy", p.proxy),
                                          tuple(payload.get("launch_args", p.launch_args)), p.tags)
        return self.profiles[pid]
    def stop(self, pid):
        self.calls.append(("stop", pid)); p = self.profiles[pid]
        self.profiles[pid] = CloakProfile(p.id, p.name, "stopped", p.proxy, p.launch_args, p.tags)
    def launch(self, pid):
        self.calls.append(("launch", pid)); p = self.profiles[pid]
        self.profiles[pid] = CloakProfile(p.id, p.name, "running", p.proxy, p.launch_args, p.tags); return self.profiles[pid]
    def cdp_url(self, pid): return f"http://cloak/api/profiles/{pid}/cdp"

def gw(client, proxies, settings_stub, now=[0.0]):
    return BrowserGateway(client, settings=settings_stub, proxy_resolver=lambda s: proxies.get(s), clock=lambda: now[0])

@pytest.mark.parametrize("site,name", [("cn", "MakerHub CN"), ("global", "MakerHub Global")])
def test_empty_proxy_clears_residual_proxy_on_both_sites(site, name, settings_stub):
    c = FakeClient([CloakProfile("p", name, "running", "http://old:1", ("--disable-gpu",), ())])
    gw(c, {}, settings_stub).ensure_profile(site)
    assert c.calls[:3] == [("stop", "p"), ("update", "p", {"proxy": None}), ("launch", "p")]

def test_configured_proxy_applied_and_cached(settings_stub):
    c = FakeClient([CloakProfile("p", "MakerHub Global", "stopped", None, ("--disable-gpu",), ())])
    g = gw(c, {"global": "http://h:7890"}, settings_stub)
    g.ensure_profile("global"); g.ensure_profile("global")
    assert c.calls == [("update", "p", {"proxy": "http://h:7890"}), ("launch", "p")]

def test_proxy_change_invalidates_cache(settings_stub):
    c = FakeClient([CloakProfile("p", "MakerHub CN", "stopped", None, ("--disable-gpu",), ())])
    proxies = {}
    g = gw(c, proxies, settings_stub); g.ensure_profile("cn")
    proxies["cn"] = "http://h:1"; g.ensure_profile("cn")
    assert ("update", "p", {"proxy": "http://h:1"}) in c.calls

def test_creates_profile_with_site_locale_and_proxy(settings_stub):
    c = FakeClient([])
    gw(c, {"cn": None}, settings_stub).ensure_profile("cn")
    kind, payload = c.calls[0]
    assert kind == "create" and payload["name"] == "MakerHub CN" and payload["locale"] == "zh-CN"
    assert payload["timezone"] == "Asia/Shanghai" and payload["proxy"] is None and "--disable-gpu" in payload["launch_args"]

def test_stop_idle(settings_stub):
    now = [0.0]
    c = FakeClient([CloakProfile("p", "MakerHub CN", "running", None, ("--disable-gpu",), ())])
    g = BrowserGateway(c, settings=settings_stub, proxy_resolver=lambda s: None, clock=lambda: now[0],
                       bridge_runner=lambda payload, timeout_s: {"ok": True})
    g._bridge("cn", "session_status")
    now[0] = 1801
    assert g.stop_idle(1800) == ["cn"] and ("stop", "p") in c.calls

def test_override_gateway():
    sentinel = object()
    with override_gateway(sentinel):
        assert get_gateway() is sentinel
```

在 `makerhub/tests/browser/conftest.py` 新建 fixture `settings_stub`：`override_settings(cloakbrowser_url="http://cloak:9050", cloakbrowser_token="tok", cloakbrowser_public_url="https://nas.example:9050", config_dir=tmp_path)` 的值。

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/browser/test_gateway_profile.py -q`
Expected: FAIL（`ModuleNotFoundError: makerhub.browser.gateway`）

- [ ] **Step 3: 实现 `BrowserGateway.__init__`、`ensure_profile`、`_bridge`、`stop_idle`、`get_gateway`、`override_gateway`**

按上方算法实现；`gateway.py` 本任务只含 profile 与 bridge 相关代码，后续方法在 Task 7、8 追加（文件 ≤ 800 行；若超出，把 3MF 相关方法放到 Task 8 的 `captcha.py` 辅助函数中）。

- [ ] **Step 4: 运行测试确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/browser -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/browser/gateway.py makerhub/tests/browser/conftest.py makerhub/tests/browser/test_gateway_profile.py
git commit -m "feat: 网关 profile 管理与代理对账（直连时清除残留代理）"
```

---

### Task 7: 网关页面/API 抓取、登录态、登录窗口与 FakeGateway

**Files:**
- Modify: `makerhub/browser/gateway.py`
- Create: `makerhub/browser/fake.py`
- Modify: `makerhub/tests/conftest.py`（新增 `fake_gateway` fixture）
- Test: `makerhub/tests/browser/test_gateway_fetch.py`

**Interfaces:**
- Consumes: `_bridge`（Task 6）、`raise_for_response`（Task 2）、`same_origin_api_url`、`get_site`
- Produces（接口 C）:
  ```python
  @dataclass
  class PageResult: status: int; url: str; html: str
  @dataclass
  class SessionStatus: logged_in: bool; user_id: str | None; display_name: str | None
  class BrowserGateway:
      def fetch_page(self, site: SiteKey, url: str, *, timeout: float | None = None) -> PageResult: ...
      def fetch_api(self, site: SiteKey, path: str, *, method: str = "GET", json: Any = None) -> Any: ...
      def login_session_status(self, site: SiteKey) -> SessionStatus: ...
      def open_login(self, site: SiteKey) -> None: ...           # 新增（见 interface_changes）
      def viewer_url(self, site: SiteKey) -> str | None: ...
  class InvalidTargetUrl(MakerHubError): code = "invalid_target_url"; http_status = 400
  # makerhub/browser/fake.py
  class FakeGateway:
      calls: list[tuple]
      def queue(self, method: str, site: SiteKey, result: Any) -> None: ...   # result 为 Exception 时抛出
      # 与 BrowserGateway 同名同签名的公开方法：按 (method, site) FIFO 弹出结果；未排队 → AssertionError
  ```

行为：
- `fetch_api`：`url = same_origin_api_url(get_site(site), path)`；`_bridge(site, "fetch", request={"url": url, "method": method.upper(), "headers": {"accept": "application/json, text/plain, */*"}, "json": json})`；结果交 `raise_for_response(site, status, headers, text, expect="json")`。
- `fetch_page`：`url` 主机不在 `get_site(site).allowed_domains` 或非 https → `InvalidTargetUrl`；GET；`raise_for_response(..., expect="html")`；返回 `PageResult(status, final_url, html)`。
- `login_session_status`：`_bridge(site, "session_status")`；`authenticated` 为 false → `SessionStatus(False, None, None)`；为 true 时再 `fetch_api(site, get_site(site).auth_probe_paths[-1])` 并用 `_extract_profile(payload)`（从 v0 `online_accounts.py:_extract_profile` 复制）取 `uid`→`user_id`、`name or handle`→`display_name`；该附加调用抛 `AuthExpired` → `logged_in=False`；抛 `ParseError` → `logged_in=True` 且两字段为 None；其他错误原样上抛。
- `open_login`：`_bridge(site, "open_login")`，记录站点为人工活动（`stop_idle` 同样按 1800s 计）。
- `viewer_url`：`settings.cloakbrowser_public_url.rstrip("/")`，空串返回 None。

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/browser/test_gateway_fetch.py
import pytest
from makerhub.browser import errors as E
from makerhub.browser.gateway import BrowserGateway, InvalidTargetUrl
from makerhub.tests.browser.test_gateway_profile import FakeClient
from makerhub.browser.client import CloakProfile

def make(settings_stub, responses, proxies=None):
    sent = []
    def runner(payload, timeout_s):
        sent.append(payload); return responses.pop(0)
    c = FakeClient([CloakProfile("p", n, "running", None, ("--disable-gpu",), ())
                    for n in ("MakerHub CN", "MakerHub Global")][:1])
    c.profiles["g"] = CloakProfile("g", "MakerHub Global", "running", None, ("--disable-gpu",), ())
    g = BrowserGateway(c, settings=settings_stub, proxy_resolver=lambda s: (proxies or {}).get(s), bridge_runner=runner)
    return g, sent

def ok(status=200, text="{}", ctype="application/json", headers=None):
    return {"ok": True, "status_code": status, "url": "u", "content_type": ctype, "headers": headers or {"content-type": ctype}, "text": text}

def test_cn_fetch_api_uses_same_origin_prefix(settings_stub):
    g, sent = make(settings_stub, [ok(text='{"count":1}')])
    assert g.fetch_api("cn", "/v1/user-service/my/message/count") == {"count": 1}
    assert sent[0]["request"]["url"] == "https://makerworld.com.cn/api/v1/user-service/my/message/count"
    assert sent[0]["site"]["allowed_domains"] == ["makerworld.com.cn", "bambulab.cn"]
    assert sent[0]["proxy_configured"] is False

def test_proxy_configured_flag(settings_stub):
    g, sent = make(settings_stub, [ok()], proxies={"global": "http://h:1"})
    g.fetch_api("global", "/v1/x")
    assert sent[0]["proxy_configured"] is True

def test_bridge_proxy_failure_propagates_as_proxy_error(settings_stub):
    g, _ = make(settings_stub, [])
    g._bridge_runner = lambda payload, timeout_s: (_ for _ in ()).throw(E.ProxyError())
    with pytest.raises(E.ProxyError):
        g.fetch_api("cn", "/v1/x")

def test_fetch_api_status_mapping(settings_stub):
    g, _ = make(settings_stub, [ok(401), ok(404), ok(429, headers={"retry-after": "30"})])
    with pytest.raises(E.AuthExpired): g.fetch_api("cn", "/v1/x")
    with pytest.raises(E.NotFound): g.fetch_api("cn", "/v1/x")
    with pytest.raises(E.RateLimited): g.fetch_api("cn", "/v1/x")

def test_fetch_page_rejects_foreign_host(settings_stub):
    g, _ = make(settings_stub, [])
    with pytest.raises(InvalidTargetUrl):
        g.fetch_page("cn", "https://makerworld.com/zh/models/1")

def test_login_session_status(settings_stub):
    g, _ = make(settings_stub, [{"ok": True, "authenticated": True, "reason": "ready"},
                                ok(text='{"data":{"uid":"42","name":"Maker"}}')])
    assert g.login_session_status("cn").__dict__ == {"logged_in": True, "user_id": "42", "display_name": "Maker"}
    g2, _ = make(settings_stub, [{"ok": True, "authenticated": False, "reason": "auth_required"}])
    assert g2.login_session_status("cn").logged_in is False

def test_viewer_url(settings_stub):
    g, _ = make(settings_stub, [])
    assert g.viewer_url("cn") == "https://nas.example:9050"

def test_fake_gateway_queue():
    from makerhub.browser.fake import FakeGateway
    f = FakeGateway(); f.queue("fetch_api", "cn", {"a": 1}); f.queue("fetch_api", "cn", E.NetworkError())
    assert f.fetch_api("cn", "/v1/x") == {"a": 1}
    with pytest.raises(E.NetworkError): f.fetch_api("cn", "/v1/x")
    with pytest.raises(AssertionError): f.fetch_api("cn", "/v1/x")
    assert f.calls[0] == ("fetch_api", "cn", "/v1/x")
```

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/browser/test_gateway_fetch.py -q`
Expected: FAIL（`ImportError: cannot import name 'InvalidTargetUrl'`）

- [ ] **Step 3: 实现上述方法、`makerhub/browser/fake.py`，并在 `makerhub/tests/conftest.py` 增加 fixture**

```python
@pytest.fixture
def fake_gateway():
    from makerhub.browser.fake import FakeGateway
    from makerhub.browser.gateway import override_gateway
    fake = FakeGateway()
    with override_gateway(fake):
        yield fake
```

- [ ] **Step 4: 运行测试确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/browser -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/browser/gateway.py makerhub/browser/fake.py makerhub/tests/conftest.py makerhub/tests/browser/test_gateway_fetch.py
git commit -m "feat: 网关页面与同源 API 抓取、登录态读取与 FakeGateway"
```

---

### Task 8: 网关 3MF 授权与 MW 官方验证码取题/提交

**Files:**
- Create: `makerhub/browser/captcha.py`
- Modify: `makerhub/browser/gateway.py`、`makerhub/browser/fake.py`
- Test: `makerhub/tests/browser/test_captcha.py`、`makerhub/tests/browser/test_gateway_3mf.py`

**Interfaces:**
- Consumes: `_bridge`、`raise_for_response`、`VerificationRequired`、`RateLimited`、`ParseError`
- Produces:
  ```python
  # makerhub/browser/captcha.py（browser 模块内部）
  def challenge_config(payload: Any) -> dict | None: ...    # {"captcha_id","api_servers","static_servers"}
  def encode_proof(proof: Any, captcha_id: str) -> str: ... # ValueError("验证码结果无效，请重新验证。")
  def parse_download_url(payload: Any) -> str | None: ...    # 合法签名下载 URL 或 None
  def is_daily_limit(text: str) -> bool: ...
  # 接口 C
  @dataclass
  class ThreeMfAuthorization: url: str; expires_at: datetime | None
  class BrowserGateway:
      def authorize_3mf(self, site, model_id: str, instance_id: str) -> ThreeMfAuthorization: ...
      def get_challenge(self, site, model_id: str, instance_id: str) -> dict: ...
      def submit_challenge(self, site, model_id: str, instance_id: str, proof: dict) -> ThreeMfAuthorization: ...
  class InvalidProof(MakerHubError): code = "invalid_proof"; http_status = 400
  ```

来源：`challenge_config`、`encode_proof` 从 v0 `app/services/makerworld_captcha.py` 原样复制（含 `_PROOF_FIELDS`、长度上限、官方服务器白名单）；`parse_download_url` 合并 v0 `account_verification_recovery.py:_extract_instance_download` 与 `_valid_download`；`is_daily_limit` 关键词来自 v0 `three_mf.py:_THREE_MF_FAILURE_INFERENCE_KEYWORDS["download_limited"]`。**不复制** `fetch_authorization` 之外的任何文件，不引入 vision/OpenCV。

授权请求（三方法共用的内部 `_authorization_request(site, instance_id, proof_header: str | None)`）：
- `instance_id` 不匹配 `^[1-9][0-9]{0,19}$` → `InvalidTargetUrl`。
- 路径 `f"/v1/design-service/instance/{instance_id}/f3mf?type=download&fileType=3mf"`，经 `same_origin_api_url`；请求头 `accept` + 有 proof 时 `x-bbl-captcha-result`；**只调用一次 `_bridge`，任何异常不重试**。
- 判定顺序：`418` 且 `challenge_config(json)` 非空 → 返回 `("challenge", config)`；`is_daily_limit(text)` → `RateLimited(detail={"retry_after_s": <到下一个 Asia/Shanghai 00:00 的秒数>, "gate_kind": "three_mf"})`；否则 `raise_for_response(..., expect="json", gate_kind="three_mf")`；2xx 且 `parse_download_url` 非空 → 返回 `("authorized", ThreeMfAuthorization(url, expires_at))`，`expires_at` 取查询参数 `Expires`/`expires`（epoch 秒，UTC），否则 None；2xx 无合法 URL → `ParseError`。
- `authorize_3mf`：challenge → 抛 `VerificationRequired(detail={"site": site, "gate_kind": "three_mf"})`。
- `get_challenge`：challenge → 返回 config；authorized → 返回 `{"authorization": ThreeMfAuthorization}`（MW 未要求验证，调用方直接使用，避免浪费额度）。
- `submit_challenge`：`encode_proof(proof, proof.get("captcha_id"))` 的 `ValueError` → `InvalidProof`；challenge 再次出现 → `VerificationRequired`；authorized → 返回授权。
- 日志只记录 `site`、`model_id`、`instance_id`、结果 code，不记录 URL 与 proof。

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/browser/test_captcha.py
import pytest
from makerhub.browser.captcha import challenge_config, encode_proof, parse_download_url, is_daily_limit
CID = "a" * 32

def test_challenge_config_whitelists_official_servers():
    assert challenge_config({"captchaId": CID})["captcha_id"] == CID
    assert challenge_config({"captchaId": CID, "apiServers": ["evil.example"]}) is None
    assert challenge_config({"captchaId": "short"}) is None

def test_encode_proof_validates_fields():
    proof = {"captcha_id": CID, "lot_number": "l", "pass_token": "p", "gen_time": "1700000000", "captcha_output": "o"}
    assert isinstance(encode_proof(proof, CID), str)
    with pytest.raises(ValueError):
        encode_proof({**proof, "extra": "x"}, CID)

def test_parse_download_url():
    assert parse_download_url({"url": "https://cdn.example/f/a.3mf?Expires=1&Signature=s"}) == "https://cdn.example/f/a.3mf?Expires=1&Signature=s"
    assert parse_download_url({"url": "https://makerworld.com/api/v1/design-service/instance/1/f3mf"}) is None
    assert parse_download_url({"data": {}}) is None

def test_daily_limit():
    assert is_daily_limit("You've reached your daily download limit.")
```

```python
# makerhub/tests/browser/test_gateway_3mf.py
import json, pytest
from makerhub.browser import errors as E
from makerhub.browser.gateway import ThreeMfAuthorization, InvalidProof
from makerhub.tests.browser.test_gateway_fetch import make, ok
CID = "a" * 32
SIGNED = "https://cdn.example/f/a.3mf?Expires=1893456000&Signature=s"

def test_authorize_success_parses_url_and_expiry(settings_stub):
    g, sent = make(settings_stub, [ok(text=json.dumps({"url": SIGNED}))])
    auth = g.authorize_3mf("cn", "100", "200")
    assert auth.url == SIGNED and auth.expires_at.year == 2030
    assert sent[0]["request"]["url"] == "https://makerworld.com.cn/api/v1/design-service/instance/200/f3mf?type=download&fileType=3mf"

def test_authorize_418_is_three_mf_verification(settings_stub):
    g, _ = make(settings_stub, [ok(418, text=json.dumps({"captchaId": CID}))])
    with pytest.raises(E.VerificationRequired) as e:
        g.authorize_3mf("global", "1", "2")
    assert e.value.detail == {"site": "global", "gate_kind": "three_mf"}

def test_authorize_daily_limit_is_rate_limited(settings_stub):
    g, _ = make(settings_stub, [ok(200, text='{"message":"You have reached your daily download limit"}')])
    with pytest.raises(E.RateLimited) as e:
        g.authorize_3mf("cn", "1", "2")
    assert 0 < e.value.detail["retry_after_s"] <= 86400 and e.value.detail["gate_kind"] == "three_mf"

def test_authorize_never_retries_after_disconnect(settings_stub):
    calls = []
    g, _ = make(settings_stub, [])
    def runner(payload, timeout_s):
        calls.append(1); raise E.NetworkError(detail={"stage": "fetch"})
    g._bridge_runner = runner
    with pytest.raises(E.NetworkError):
        g.authorize_3mf("cn", "1", "2")
    assert len(calls) == 1

def test_get_challenge_and_submit(settings_stub):
    g, sent = make(settings_stub, [ok(418, text=json.dumps({"captchaId": CID})), ok(text=json.dumps({"url": SIGNED}))])
    assert g.get_challenge("cn", "1", "2")["captcha_id"] == CID
    proof = {"captcha_id": CID, "lot_number": "l", "pass_token": "p", "gen_time": "1700000000", "captcha_output": "o"}
    assert g.submit_challenge("cn", "1", "2", proof).url == SIGNED
    assert "x-bbl-captcha-result" in sent[1]["request"]["headers"]

def test_get_challenge_when_already_authorized(settings_stub):
    g, _ = make(settings_stub, [ok(text=json.dumps({"url": SIGNED}))])
    assert isinstance(g.get_challenge("cn", "1", "2")["authorization"], ThreeMfAuthorization)

def test_invalid_proof_and_instance(settings_stub):
    g, _ = make(settings_stub, [])
    with pytest.raises(InvalidProof):
        g.submit_challenge("cn", "1", "2", {"captcha_id": CID})
    with pytest.raises(Exception) as e:
        g.authorize_3mf("cn", "1", "../2")
    assert e.value.code == "invalid_target_url"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/browser/test_captcha.py makerhub/tests/browser/test_gateway_3mf.py -q`
Expected: FAIL（`ModuleNotFoundError: makerhub.browser.captcha`）

- [ ] **Step 3: 实现 `captcha.py` 与三个网关方法；`FakeGateway` 增加同名方法**

- [ ] **Step 4: 运行测试确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/browser -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/browser/captcha.py makerhub/browser/gateway.py makerhub/browser/fake.py makerhub/tests/browser/test_captcha.py makerhub/tests/browser/test_gateway_3mf.py
git commit -m "feat: 网关 3MF 授权与 MW 官方验证码取题提交"
```

---

### Task 9: 普通 HTTP 优先通道与代理连通性测试

**Files:**
- Create: `makerhub/browser/http.py`
- Test: `makerhub/tests/browser/test_http.py`

**Interfaces:**
- Consumes: `get_site`、`site_proxy`、`session_scope`、`raise_for_response`、`PageResult`
- Produces（接口 C + 新增 `probe_proxy`）:
  ```python
  def plain_get_json(site: SiteKey, path: str) -> Any: ...          # GET f"{api_origin}{path}"
  def plain_get_html(site: SiteKey, url: str) -> PageResult: ...    # url 必须属 allowed_domains
  @dataclass
  class ProxyProbe: ok: bool; code: str | None; elapsed_ms: int; status: int | None
  def probe_proxy(site: SiteKey, proxy: str | None) -> ProxyProbe: ...   # GET site.home_url，经指定代理
  # 内部可注入：_client_factory(proxy: str | None) -> httpx.Client
  ```

规则：`httpx.Client(proxy=<site_proxy>, trust_env=False, timeout=get_settings().cloakbrowser_timeout, follow_redirects=True, headers={"user-agent": <v0 source_health.MW_BROWSER_USER_AGENT>, "accept-language": "zh-CN,zh;q=0.9,en;q=0.8"})`；异常映射：`httpx.ProxyError` 或（配置了代理且 `ConnectError` / `ConnectTimeout`）→ `ProxyError`；其余 `TransportError`/`TimeoutException` → `NetworkError`；响应交 `raise_for_response`。`probe_proxy` 不抛异常：成功 `ok=True, code=None`；失败 `ok=False, code=<异常 code>`（`CloudflareChallenge` 视为 `ok=True`，说明代理已到达站点）。

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/browser/test_http.py
import httpx, pytest
from makerhub.browser import errors as E, http as H

@pytest.fixture
def transport(monkeypatch):
    holder = {}
    def factory(proxy):
        holder["proxy"] = proxy
        return httpx.Client(transport=httpx.MockTransport(holder["handler"]))
    monkeypatch.setattr(H, "_client_factory", factory)
    monkeypatch.setattr(H, "_resolve_proxy", lambda site: holder.get("site_proxy"))
    return holder

def test_plain_get_json_hits_api_origin(transport):
    transport["handler"] = lambda r: httpx.Response(200, json={"ok": 1}) if str(r.url) == "https://api.bambulab.cn/v1/x" else httpx.Response(500)
    assert H.plain_get_json("cn", "/v1/x") == {"ok": 1}

def test_proxy_failure_maps_to_proxy_error(transport):
    transport["site_proxy"] = "http://h:1"
    def h(r): raise httpx.ConnectError("refused", request=r)
    transport["handler"] = h
    with pytest.raises(E.ProxyError):
        H.plain_get_json("global", "/v1/x")

def test_direct_connect_failure_is_network_error(transport):
    def h(r): raise httpx.ConnectError("refused", request=r)
    transport["handler"] = h
    with pytest.raises(E.NetworkError):
        H.plain_get_json("cn", "/v1/x")

def test_probe_proxy_reports_code_without_raising(transport):
    def h(r): raise httpx.ProxyError("bad", request=r)
    transport["handler"] = h
    p = H.probe_proxy("global", "http://h:1")
    assert (p.ok, p.code) == (False, "proxy_error") and transport["proxy"] == "http://h:1"

def test_plain_get_html_rejects_foreign(transport):
    with pytest.raises(Exception) as e:
        H.plain_get_html("cn", "https://example.com/")
    assert e.value.code == "invalid_target_url"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/browser/test_http.py -q`
Expected: FAIL（`ModuleNotFoundError: makerhub.browser.http`）

- [ ] **Step 3: 实现 `makerhub/browser/http.py`**

`_resolve_proxy(site)` 默认 `with session_scope() as s: return site_proxy(s, site)`；`_client_factory(proxy)` 构造上述 httpx.Client。

- [ ] **Step 4: 运行测试确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/browser -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/browser/http.py makerhub/tests/browser/test_http.py
git commit -m "feat: 新增普通 HTTP 通道与站点代理连通性测试"
```

---

### Task 10: 账号与门禁表、门禁状态机

**Files:**
- Create: `makerhub/accounts/__init__.py`、`makerhub/accounts/models.py`、`makerhub/accounts/gates.py`、`makerhub/alembic/versions/0002_accounts_gates.py`
- Test: `makerhub/tests/accounts/test_gates.py`

**Interfaces:**
- Consumes: `Base`、`SiteKey`、Task 2 错误类
- Produces（接口 D + 新增监听钩子）:
  ```python
  # models.py
  class Account(Base):        # 表 accounts
      site: str (pk); user_id: str | None; display_name: str | None
      last_checked_at: datetime | None; last_check_code: str | None; created_at; updated_at
  class AccountGate(Base):    # 表 account_gates，PK(site, kind)
      site: str; kind: str; state: str; reason_code: str | None; detail: dict (jsonb, 默认 {})
      retry_at: datetime | None; recheck_from: str | None; updated_at: datetime
  # gates.py
  GateKind = Literal["browse", "three_mf"]
  class GateState(StrEnum): unknown; ok; verification_required; cloudflare_challenge; auth_expired; rate_limited; rechecking
  TRIPPED: frozenset[GateState]   # verification_required, cloudflare_challenge, auth_expired, rate_limited
  def gate_key(site, kind) -> str: ...                       # f"{site}:{kind}"
  def get_gate(session, site, kind) -> AccountGate: ...      # 不存在则 INSERT ... ON CONFLICT DO NOTHING 后读取
  def is_open(session, site, kind) -> bool: ...
  def trip_gate(session, site, kind, error: BrowserError) -> AccountGate: ...
  def mark_rechecking(session, site, kind) -> AccountGate: ...
  def mark_ok(session, site, kind) -> AccountGate: ...
  def restore_after_recheck(session, site, kind, *, reason_code: str | None) -> AccountGate: ...   # 新增
  def reset_gate(session, site, kind) -> AccountGate: ...    # 新增：→ unknown（解除账号关联时）
  GateListener = Callable[[Session, AccountGate, GateState], None]   # (session, gate, previous_state)
  def register_gate_listener(fn: GateListener) -> None: ...  # 新增：阶段 03 注册 jobs.unblock / events.publish
  class InvalidGateTransition(MakerHubError): code = "invalid_gate_transition"; http_status = 409
  ```

转换规则（固定）：

| 调用 | 允许的当前状态 | 结果 |
|---|---|---|
| `trip_gate(err)`，`err` 为 VerificationRequired / CloudflareChallenge / AuthExpired / RateLimited | 任意 | `state` = 对应状态，`reason_code = err.code`，`detail = err.detail`，`recheck_from = None`；RateLimited 时 `retry_at = now + detail.retry_after_s`（缺省 900s），其他清空 `retry_at` |
| `trip_gate(err)`，其他错误（Proxy/Network/BrowserUnavailable/NotFound/Parse/BrowserError） | 任意 | **不改动**，原样返回 |
| `mark_rechecking` | TRIPPED | `recheck_from = 原 state`，`state = rechecking` |
| `mark_rechecking` | ok / unknown / rechecking | `InvalidGateTransition` |
| `mark_ok` | 任意 | `state = ok`，清空 `reason_code/detail/retry_at/recheck_from` |
| `restore_after_recheck` | rechecking | `state = recheck_from`，`reason_code` 写入参数值（为 None 时保留原值）；非 rechecking 时只更新 `reason_code` |
| `reset_gate` | 任意 | `state = unknown`，清空其余字段 |

每次 `state` 实际变化后，按注册顺序调用全部监听器（同一 session、同一事务）；状态未变不调用。`is_open` = `state in (ok, unknown)`。迁移 `0002_accounts_gates.py` 的 `down_revision` 设为阶段 01 的 head（`alembic heads` 查得），`downgrade` 删除两表。

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/accounts/test_gates.py
import pytest
from makerhub.accounts import gates as G
from makerhub.browser import errors as E

@pytest.fixture
def events():
    seen = []
    G._listeners.clear()
    G.register_gate_listener(lambda s, gate, prev: seen.append((gate.site, gate.kind, prev, gate.state)))
    yield seen
    G._listeners.clear()

def test_new_gate_is_unknown_and_open(db_session):
    g = G.get_gate(db_session, "cn", "browse")
    assert g.state == G.GateState.unknown and G.is_open(db_session, "cn", "browse")
    assert G.gate_key("cn", "three_mf") == "cn:three_mf"

def test_get_gate_twice_no_duplicate(db_session):
    assert G.get_gate(db_session, "cn", "browse") is G.get_gate(db_session, "cn", "browse")

@pytest.mark.parametrize("err,state", [
    (E.VerificationRequired(detail={"site": "cn", "gate_kind": "three_mf"}), "verification_required"),
    (E.CloudflareChallenge(), "cloudflare_challenge"),
    (E.AuthExpired(), "auth_expired"),
])
def test_trip_blocking_errors(db_session, err, state, events):
    g = G.trip_gate(db_session, "cn", "three_mf", err)
    assert g.state == state and g.reason_code == err.code and not G.is_open(db_session, "cn", "three_mf")
    assert events == [("cn", "three_mf", "unknown", state)]

@pytest.mark.parametrize("err", [E.ProxyError(), E.NetworkError(), E.BrowserUnavailable(), E.ParseError(), E.NotFound()])
def test_network_like_errors_never_trip(db_session, err, events):
    G.mark_ok(db_session, "cn", "browse"); events.clear()
    assert G.trip_gate(db_session, "cn", "browse", err).state == "ok"
    assert events == []

def test_rate_limited_sets_retry_at(db_session):
    g = G.trip_gate(db_session, "global", "browse", E.RateLimited(detail={"retry_after_s": 120}))
    assert g.state == "rate_limited" and g.retry_at is not None

def test_three_mf_trip_does_not_affect_browse(db_session):
    G.trip_gate(db_session, "cn", "three_mf", E.VerificationRequired(detail={"site": "cn", "gate_kind": "three_mf"}))
    assert G.is_open(db_session, "cn", "browse")

def test_recheck_cycle(db_session, events):
    G.trip_gate(db_session, "cn", "browse", E.AuthExpired())
    assert G.mark_rechecking(db_session, "cn", "browse").state == "rechecking"
    g = G.restore_after_recheck(db_session, "cn", "browse", reason_code="network_error")
    assert g.state == "auth_expired" and g.reason_code == "network_error"
    G.mark_rechecking(db_session, "cn", "browse")
    assert G.mark_ok(db_session, "cn", "browse").state == "ok"
    assert events[-1] == ("cn", "browse", "rechecking", "ok")

def test_rechecking_from_ok_is_invalid(db_session):
    G.mark_ok(db_session, "cn", "browse")
    with pytest.raises(G.InvalidGateTransition):
        G.mark_rechecking(db_session, "cn", "browse")

def test_reset_gate(db_session):
    G.trip_gate(db_session, "cn", "browse", E.AuthExpired())
    assert G.reset_gate(db_session, "cn", "browse").state == "unknown"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/accounts/test_gates.py -q`
Expected: FAIL（`ModuleNotFoundError: makerhub.accounts`）

- [ ] **Step 3: 实现 `models.py`、`gates.py` 与 Alembic 迁移**

`get_gate` 用 `sqlalchemy.dialects.postgresql.insert(...).on_conflict_do_nothing()` 后 `session.get(AccountGate, (site, kind))`；监听器列表为模块级 `_listeners: list[GateListener]`。

- [ ] **Step 4: 运行测试与迁移检查确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/accounts/test_gates.py -q && .venv-v1/bin/alembic -c makerhub/alembic.ini check`
Expected: PASS；`alembic check` 输出 `No new upgrade operations detected.`（alembic.ini 路径以阶段 01 为准）

- [ ] **Step 5: Commit**

```bash
git add makerhub/accounts makerhub/alembic/versions/0002_accounts_gates.py makerhub/tests/accounts/test_gates.py
git commit -m "feat: 新增账号与门禁表及门禁状态机"
```

---

### Task 11: 账号探测与复测

**Files:**
- Create: `makerhub/accounts/probes.py`、`makerhub/accounts/service.py`
- Test: `makerhub/tests/accounts/test_probes.py`、`makerhub/tests/accounts/test_service.py`

**Interfaces:**
- Consumes: `BrowserGateway.fetch_api`、`login_session_status`（Task 7）、`get_gateway`、gates（Task 10）、`all_sites`、`session_scope`
- Produces:
  ```python
  # probes.py
  ProbeState = Literal["ok", "auth_expired", "verification_required", "cloudflare_challenge", "rate_limited", "inconclusive"]
  @dataclass
  class ProbeOutcome: state: ProbeState; error: BrowserError | None; paths: list[dict]   # [{"path","ok","code"}]
  def probe_auth(gateway, site: SiteKey) -> ProbeOutcome: ...
  # service.py
  RECHECK_INTERVAL_S = 12 * 3600
  def recheck_with(session, gateway, site: SiteKey, kind: GateKind) -> AccountGate: ...
  def recheck(site: SiteKey, kind: GateKind) -> AccountGate: ...          # 接口 D：session_scope + get_gateway
  def recheck_due(now: datetime | None = None) -> list[AccountGate]: ...  # 新增：阶段 03 worker 周期调用
  def link_account(session, gateway, site: SiteKey) -> Account: ...       # 读 login_session_status，写 accounts 行
  def unlink_account(session, site: SiteKey) -> None: ...                 # 删行 + 两个门禁 reset_gate
  ```

`probe_auth` 规则：依次对 `get_site(site).auth_probe_paths` 调 `gateway.fetch_api`。
- 全部成功 → `ok`。
- 任一抛 VerificationRequired / CloudflareChallenge / RateLimited → 立即返回对应 state（该错误作 `error`）。
- 无成功且至少一个 AuthExpired → `auth_expired`。
- 有成功且另一个 AuthExpired → `ok`（同 v0：以成功接口为准）。
- 其余（ProxyError / NetworkError / BrowserUnavailable / ParseError / NotFound / BrowserError）→ `inconclusive`，`error` 为首个此类错误。

`recheck_with(session, gateway, site, kind)`：
```text
prev = get_gate(...).state
if prev in TRIPPED: mark_rechecking
outcome = probe_auth(gateway, site)
if outcome.state == "ok":
    if kind == "three_mf" and (recheck_from or prev) == verification_required:
        restore_after_recheck(reason_code="verification_pending")     # 3MF 验证只能由阶段 05 提交 proof 后 mark_ok
    else: mark_ok
elif outcome.state == "inconclusive": restore_after_recheck(reason_code=outcome.error.code)   # 网络/代理不判失效
else: trip_gate(outcome.error)
更新 accounts 行（若存在）：last_checked_at = now，last_check_code = "ok" 或 outcome.error.code
```
`recheck_due(now)`：对每个已关联站点（accounts 行存在）与每个 kind：`rate_limited` 且 `retry_at <= now` → `recheck`；`ok`/`unknown` 且 `updated_at <= now - RECHECK_INTERVAL_S` 且 kind == "browse" → `recheck`。返回复测后的门禁列表。

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/accounts/test_probes.py
import pytest
from makerhub.accounts.probes import probe_auth
from makerhub.browser import errors as E

def queue(fake, *results):
    for r in results: fake.queue("fetch_api", "cn", r)

def test_all_ok(fake_gateway):
    queue(fake_gateway, {"count": 0}, {"uid": "1"})
    assert probe_auth(fake_gateway, "cn").state == "ok"
    assert [c[2] for c in fake_gateway.calls] == ["/v1/user-service/my/message/count", "/v1/design-user-service/my/preference"]

@pytest.mark.parametrize("err", [E.ProxyError(), E.NetworkError(), E.BrowserUnavailable()])
def test_network_errors_are_inconclusive_not_expired(fake_gateway, err):
    queue(fake_gateway, err, err)
    out = probe_auth(fake_gateway, "cn")
    assert out.state == "inconclusive" and out.error.code == err.code

def test_auth_expired_only_when_nothing_succeeds(fake_gateway):
    queue(fake_gateway, E.AuthExpired(), E.AuthExpired())
    assert probe_auth(fake_gateway, "cn").state == "auth_expired"
    queue(fake_gateway, {"count": 0}, E.AuthExpired())
    assert probe_auth(fake_gateway, "cn").state == "ok"

def test_cloudflare_short_circuits(fake_gateway):
    queue(fake_gateway, E.CloudflareChallenge())
    assert probe_auth(fake_gateway, "cn").state == "cloudflare_challenge"
```

```python
# makerhub/tests/accounts/test_service.py
from datetime import datetime, timedelta, timezone
from makerhub.accounts import gates as G
from makerhub.accounts.service import recheck_with, link_account, unlink_account
from makerhub.accounts.models import Account
from makerhub.browser import errors as E
from makerhub.browser.gateway import SessionStatus

def test_proxy_outage_during_recheck_keeps_auth_expired(db_session, fake_gateway):
    G.trip_gate(db_session, "cn", "browse", E.AuthExpired())
    fake_gateway.queue("fetch_api", "cn", E.ProxyError()); fake_gateway.queue("fetch_api", "cn", E.ProxyError())
    g = recheck_with(db_session, fake_gateway, "cn", "browse")
    assert g.state == "auth_expired" and g.reason_code == "proxy_error"

def test_network_outage_on_ok_gate_stays_ok(db_session, fake_gateway):
    G.mark_ok(db_session, "global", "browse")
    fake_gateway.queue("fetch_api", "global", E.NetworkError()); fake_gateway.queue("fetch_api", "global", E.NetworkError())
    assert recheck_with(db_session, fake_gateway, "global", "browse").state == "ok"

def test_successful_recheck_opens_gate(db_session, fake_gateway):
    G.trip_gate(db_session, "cn", "browse", E.CloudflareChallenge())
    fake_gateway.queue("fetch_api", "cn", {}); fake_gateway.queue("fetch_api", "cn", {})
    assert recheck_with(db_session, fake_gateway, "cn", "browse").state == "ok"

def test_three_mf_verification_not_cleared_by_probe(db_session, fake_gateway):
    G.trip_gate(db_session, "cn", "three_mf", E.VerificationRequired(detail={"site": "cn", "gate_kind": "three_mf"}))
    fake_gateway.queue("fetch_api", "cn", {}); fake_gateway.queue("fetch_api", "cn", {})
    g = recheck_with(db_session, fake_gateway, "cn", "three_mf")
    assert g.state == "verification_required" and g.reason_code == "verification_pending"

def test_link_and_unlink(db_session, fake_gateway):
    fake_gateway.queue("login_session_status", "cn", SessionStatus(True, "42", "Maker"))
    acc = link_account(db_session, fake_gateway, "cn")
    assert (acc.user_id, acc.display_name) == ("42", "Maker")
    G.trip_gate(db_session, "cn", "browse", E.AuthExpired())
    unlink_account(db_session, "cn")
    assert db_session.get(Account, "cn") is None and G.get_gate(db_session, "cn", "browse").state == "unknown"
```

`recheck_due` 另加一条测试：构造 `rate_limited` 且 `retry_at` 已过的门禁 + accounts 行，`monkeypatch` `makerhub.accounts.service.recheck` 记录调用，断言被调用参数为 `("cn", "browse")`；`retry_at` 未到时不调用。

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/accounts -q`
Expected: FAIL（`ModuleNotFoundError: makerhub.accounts.probes`）

- [ ] **Step 3: 实现 `probes.py` 与 `service.py`**

`link_account`：`status = gateway.login_session_status(site)`；`logged_in` 为 false → 抛 `AuthExpired`（不建行）；否则 upsert `accounts` 行并对两个门禁 `mark_ok`。

- [ ] **Step 4: 运行测试确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/accounts -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/accounts/probes.py makerhub/accounts/service.py makerhub/tests/accounts/test_probes.py makerhub/tests/accounts/test_service.py
git commit -m "feat: 同源账号探测与门禁复测（网络错误不判失效）"
```

---

### Task 12: 线上账号与代理 API

**Files:**
- Create: `makerhub/accounts/api.py`
- Modify: `makerhub/core/app.py`（挂载 `makerhub.accounts.api.router`）
- Test: `makerhub/tests/accounts/test_api.py`

**Interfaces:**
- Consumes: `require_user`、`get_session`、Task 1 `all_sites/get_site/site_proxy/set_site_proxy/mask_proxy`、Task 7 `get_gateway().ensure_profile/open_login/viewer_url`、Task 9 `probe_proxy`、Task 10 `get_gate`、Task 11 `recheck_with/link_account/unlink_account`
- Produces（全部需要 `require_user`；错误体为 `MakerHubError.to_dict()`，HTTP 码取 `http_status`）:

| 方法与路径 | 请求体 | 响应 |
|---|---|---|
| `GET /api/accounts` | — | `{"sites": [SiteAccountView, ...]}`，顺序同 `all_sites()` |
| `PUT /api/accounts/{site}/proxy` | `{"proxy": str \| null}` | `{"site": SiteAccountView, "apply_error": ErrorDict \| null}` |
| `POST /api/accounts/{site}/proxy/test` | `{"proxy": str \| null}` | `{"ok": bool, "code": str \| null, "elapsed_ms": int, "status": int \| null}` |
| `POST /api/accounts/{site}/login` | — | `{"viewer_url": str \| null}` |
| `POST /api/accounts/{site}/check` | — | `SiteAccountView`（先 `link_account`，再 `recheck_with` browse 与 three_mf） |
| `DELETE /api/accounts/{site}` | — | `SiteAccountView` |

```text
SiteAccountView = {
  "key", "label", "web_origin",
  "account": null | {"user_id", "display_name", "last_checked_at", "last_check_code"},
  "proxy": {"configured": bool, "display": str | null},       # display 为 mask_proxy 结果
  "gates": {"browse": GateView, "three_mf": GateView},
  "viewer_url": str | null
}
GateView = {"state", "reason_code", "retry_at", "updated_at"}
```

规则：`{site}` 非法 → 404 `unknown_site`；`PUT proxy` 先 `set_site_proxy` 提交，再调用 `ensure_profile(site)`，其 `BrowserError` 不使请求失败而是放进 `apply_error`；`/check` 中 `link_account` 抛 `AuthExpired` 时同时对 browse 门禁 `trip_gate` 再返回 409；其他 `BrowserError` 原样返回对应 HTTP 码，**不改门禁**。

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/accounts/test_api.py
from makerhub.browser import errors as E
from makerhub.browser.gateway import SessionStatus

def test_requires_login(anon_client):
    assert anon_client.get("/api/accounts").status_code == 401

def test_list_sites_shape(client, fake_gateway):
    body = client.get("/api/accounts").json()
    assert [s["key"] for s in body["sites"]] == ["cn", "global"]
    cn = body["sites"][0]
    assert cn["proxy"] == {"configured": False, "display": None}
    assert cn["gates"]["browse"]["state"] == "unknown" and cn["account"] is None

def test_save_proxy_masks_password_and_applies(client, fake_gateway):
    fake_gateway.queue("ensure_profile", "global", None)
    r = client.put("/api/accounts/global/proxy", json={"proxy": "http://u:s3cret@h:7890"})
    assert r.status_code == 200 and "s3cret" not in r.text
    assert r.json()["site"]["proxy"] == {"configured": True, "display": "http://u:***@h:7890"}
    assert r.json()["apply_error"] is None
    assert ("ensure_profile", "global") in fake_gateway.calls

def test_clear_proxy_applies_direct_even_for_cn(client, fake_gateway):
    fake_gateway.queue("ensure_profile", "cn", None)
    r = client.put("/api/accounts/cn/proxy", json={"proxy": None})
    assert r.json()["site"]["proxy"]["configured"] is False
    assert ("ensure_profile", "cn") in fake_gateway.calls

def test_apply_failure_reported_not_raised(client, fake_gateway):
    fake_gateway.queue("ensure_profile", "cn", E.BrowserUnavailable())
    r = client.put("/api/accounts/cn/proxy", json={"proxy": "http://h:1"})
    assert r.status_code == 200 and r.json()["apply_error"]["code"] == "browser_unavailable"

def test_invalid_proxy_and_unknown_site(client, fake_gateway):
    assert client.put("/api/accounts/cn/proxy", json={"proxy": "ftp://x"}).json()["code"] == "invalid_proxy"
    assert client.get("/api/accounts").status_code == 200
    r = client.post("/api/accounts/jp/check")
    assert r.status_code == 404 and r.json()["code"] == "unknown_site"

def test_check_network_error_keeps_gates(client, fake_gateway):
    fake_gateway.queue("login_session_status", "cn", E.NetworkError())
    r = client.post("/api/accounts/cn/check")
    assert r.status_code == 504 and r.json()["code"] == "network_error"
    assert client.get("/api/accounts").json()["sites"][0]["gates"]["browse"]["state"] == "unknown"

def test_check_success_links_account(client, fake_gateway):
    fake_gateway.queue("login_session_status", "cn", SessionStatus(True, "42", "Maker"))
    for _ in range(4): fake_gateway.queue("fetch_api", "cn", {})
    body = client.post("/api/accounts/cn/check").json()
    assert body["account"]["display_name"] == "Maker" and body["gates"]["browse"]["state"] == "ok"

def test_login_returns_viewer_url(client, fake_gateway):
    fake_gateway.queue("open_login", "cn", None); fake_gateway.queue("viewer_url", "cn", "https://nas:9050")
    assert client.post("/api/accounts/cn/login").json() == {"viewer_url": "https://nas:9050"}
```

（`FakeGateway.viewer_url` 也按队列返回；未排队时 `GET /api/accounts` 需要的 `viewer_url` 默认返回 None——在 Task 7 的 FakeGateway 中把 `viewer_url` 设为「有队列则弹出，否则 None」，本任务若未实现则一并修改 `makerhub/browser/fake.py`。）

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv-v1/bin/pytest makerhub/tests/accounts/test_api.py -q`
Expected: FAIL（404，路由未挂载）

- [ ] **Step 3: 实现 `makerhub/accounts/api.py` 并在 `create_app()` 挂载 `router`**

- [ ] **Step 4: 运行测试确认通过**

Run: `.venv-v1/bin/pytest makerhub/tests/accounts -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/accounts/api.py makerhub/core/app.py makerhub/browser/fake.py makerhub/tests/accounts/test_api.py
git commit -m "feat: 新增线上账号与站点代理 API"
```

---

### Task 13: 设置页「线上账号」区块

**Files:**
- Create: `webui/src/api/accounts.js`、`webui/src/components/common/errorCopy.js`、`webui/src/components/accounts/GateBadge.vue`、`webui/src/components/accounts/SiteProxyForm.vue`、`webui/src/components/accounts/SiteAccountCard.vue`、`webui/src/pages/settings/AccountsSection.vue`
- Modify: `webui/src/pages/SettingsPage.vue`（新增 tab `{ key: "accounts", label: "线上账号" }`，渲染 `AccountsSection`）
- Test: `webui/src/components/common/errorCopy.test.js`、`webui/src/components/accounts/GateBadge.test.js`、`webui/src/components/accounts/SiteProxyForm.test.js`、`webui/src/components/accounts/SiteAccountCard.test.js`、`webui/src/pages/settings/AccountsSection.test.js`

**Interfaces:**
- Consumes: `apiRequest`（阶段 01）、Task 12 路由与 `SiteAccountView`
- Produces:
  ```js
  // api/accounts.js
  export const listAccounts = () => apiRequest("/api/accounts")                                  // -> {sites}
  export const saveProxy = (site, proxy) => apiRequest(`/api/accounts/${site}/proxy`, { method: "PUT", body: { proxy } })
  export const testProxy = (site, proxy) => apiRequest(`/api/accounts/${site}/proxy/test`, { method: "POST", body: { proxy } })
  export const openLogin = (site) => apiRequest(`/api/accounts/${site}/login`, { method: "POST" })
  export const checkAccount = (site) => apiRequest(`/api/accounts/${site}/check`, { method: "POST" })
  export const unlinkAccount = (site) => apiRequest(`/api/accounts/${site}`, { method: "DELETE" })
  // components/common/errorCopy.js（后续阶段复用）
  export function describeError(code) -> { reason: string, action: string }
  export function gateStateLabel(state) -> string
  ```
- 组件：
  - `GateBadge` props `{ kind: "browse" | "three_mf", gate: GateView }`；渲染 `浏览` / `3MF` 前缀 + `gateStateLabel(gate.state)`；`rate_limited` 时附 `retry_at` 的 `Asia/Shanghai` `HH:mm`；根元素 class `gate-badge is-<state>`。
  - `SiteProxyForm` props `{ site: string, configured: boolean, display: string | null }`，emits `saved(siteView)`、`error(apiError)`；一个输入框（placeholder 为 `display || "直连（不使用代理）"`）、按钮「测试」「保存」「改为直连」；「改为直连」调用 `saveProxy(site, null)`；测试结果显示 `describeError(code).reason` 或「代理可用（xx ms）」。保存后若 `apply_error` 非空，显示其 `describeError` 文案。
  - `SiteAccountCard` props `{ account: SiteAccountView }`，emits `changed(siteView)`；显示 label、账号名（未关联显示「未关联」）、两个 `GateBadge`、`SiteProxyForm`；按钮「在 CloakBrowser 登录」（`openLogin` 后 `window.open(viewer_url, "_blank", "noopener")`，viewer_url 为空时显示「未配置 CloakBrowser 公开地址」）、「检测」（`checkAccount`）、「解除关联」（`unlinkAccount`，仅已关联时显示）。错误统一显示 `describeError(err.code)` 的 reason + action。
  - `AccountsSection` 无 props；挂载时 `listAccounts()`，对 `sites` 逐个渲染 `SiteAccountCard`（**不硬编码站点**），`changed` 时替换对应项。

`describeError` 固定文案（`reason` / `action`）：

| code | reason | action |
|---|---|---|
| proxy_error | 代理连接失败 | 检查该站点代理地址，或改为直连 |
| network_error | 网络请求失败或超时 | 稍后自动重试；持续失败请检查网络 |
| browser_unavailable | CloakBrowser 服务无法连接 | 检查 cloakbrowser 容器是否运行 |
| browser_error | 浏览器操作失败 | 查看日志中的详细原因 |
| auth_expired | 登录已过期 | 点「在 CloakBrowser 登录」重新登录 |
| verification_required | MakerWorld 要求完成验证 | 在首页「需要你处理」完成验证 |
| cloudflare_challenge | 需要完成 Cloudflare 验证 | 在 CloakBrowser 窗口中手动完成 |
| rate_limited | MakerWorld 限流 | 到期后自动恢复 |
| not_found | 目标不存在或已删除 | 无需处理 |
| parse_error | 返回内容无法解析 | 查看日志并反馈 |
| invalid_proxy | 代理地址格式不正确 | 使用 http://、https:// 或 socks5://主机:端口 |
| 其他 / 缺失 | 未知错误 | 查看日志 |

`gateStateLabel`：`unknown→未检测`、`ok→正常`、`verification_required→需验证`、`cloudflare_challenge→需 CF 验证`、`auth_expired→登录过期`、`rate_limited→限流中`、`rechecking→复测中`。样式只用阶段 01 的设计 token，6px 圆角，无渐变/emoji。

- [ ] **Step 1: 写失败测试**

```js
// webui/src/components/common/errorCopy.test.js
import { describe, it, expect } from "vitest";
import { describeError, gateStateLabel } from "./errorCopy.js";
describe("errorCopy", () => {
  it("proxy and network errors are never described as service unavailable", () => {
    expect(describeError("proxy_error").reason).toBe("代理连接失败");
    expect(describeError("network_error").reason).toBe("网络请求失败或超时");
    expect(describeError("browser_unavailable").reason).toBe("CloakBrowser 服务无法连接");
  });
  it("unknown code falls back", () => {
    expect(describeError(undefined)).toEqual({ reason: "未知错误", action: "查看日志" });
  });
  it("gate labels", () => { expect(gateStateLabel("auth_expired")).toBe("登录过期"); });
});
```

```js
// webui/src/components/accounts/GateBadge.test.js
import { mount } from "@vue/test-utils";
import { it, expect } from "vitest";
import GateBadge from "./GateBadge.vue";
it("renders kind prefix, state label and class", () => {
  const w = mount(GateBadge, { props: { kind: "three_mf", gate: { state: "verification_required" } } });
  expect(w.text()).toContain("3MF"); expect(w.text()).toContain("需验证");
  expect(w.classes()).toContain("is-verification_required");
});
```

```js
// webui/src/components/accounts/SiteProxyForm.test.js
import { mount, flushPromises } from "@vue/test-utils";
import { it, expect, vi, beforeEach } from "vitest";
vi.mock("../../api/accounts.js", () => ({ saveProxy: vi.fn(), testProxy: vi.fn() }));
import { saveProxy, testProxy } from "../../api/accounts.js";
import SiteProxyForm from "./SiteProxyForm.vue";
beforeEach(() => vi.clearAllMocks());

it("save sends trimmed value and emits saved", async () => {
  saveProxy.mockResolvedValue({ site: { key: "cn" }, apply_error: null });
  const w = mount(SiteProxyForm, { props: { site: "cn", configured: false, display: null } });
  await w.find("input").setValue(" http://h:7890 ");
  await w.find("[data-test=save]").trigger("click"); await flushPromises();
  expect(saveProxy).toHaveBeenCalledWith("cn", "http://h:7890");
  expect(w.emitted("saved")[0][0]).toEqual({ key: "cn" });
});
it("direct button clears proxy with null", async () => {
  saveProxy.mockResolvedValue({ site: { key: "cn" }, apply_error: null });
  const w = mount(SiteProxyForm, { props: { site: "cn", configured: true, display: "http://u:***@h:1" } });
  await w.find("[data-test=direct]").trigger("click"); await flushPromises();
  expect(saveProxy).toHaveBeenCalledWith("cn", null);
});
it("test shows typed reason", async () => {
  testProxy.mockResolvedValue({ ok: false, code: "proxy_error", elapsed_ms: 10, status: null });
  const w = mount(SiteProxyForm, { props: { site: "global", configured: false, display: null } });
  await w.find("input").setValue("http://h:1");
  await w.find("[data-test=test]").trigger("click"); await flushPromises();
  expect(w.text()).toContain("代理连接失败");
});
it("apply_error after save is shown", async () => {
  saveProxy.mockResolvedValue({ site: { key: "cn" }, apply_error: { code: "browser_unavailable" } });
  const w = mount(SiteProxyForm, { props: { site: "cn", configured: false, display: null } });
  await w.find("input").setValue("http://h:1");
  await w.find("[data-test=save]").trigger("click"); await flushPromises();
  expect(w.text()).toContain("CloakBrowser 服务无法连接");
});
```

```js
// webui/src/components/accounts/SiteAccountCard.test.js
import { mount, flushPromises } from "@vue/test-utils";
import { it, expect, vi } from "vitest";
vi.mock("../../api/accounts.js", () => ({ openLogin: vi.fn(), checkAccount: vi.fn(), unlinkAccount: vi.fn(),
  saveProxy: vi.fn(), testProxy: vi.fn() }));
import { openLogin, checkAccount } from "../../api/accounts.js";
import SiteAccountCard from "./SiteAccountCard.vue";
const view = { key: "cn", label: "国内站", web_origin: "https://makerworld.com.cn", account: null,
  proxy: { configured: false, display: null }, viewer_url: null,
  gates: { browse: { state: "unknown" }, three_mf: { state: "unknown" } } };

it("shows unlinked state and both gate badges", () => {
  const w = mount(SiteAccountCard, { props: { account: view } });
  expect(w.text()).toContain("国内站"); expect(w.text()).toContain("未关联");
  expect(w.findAll(".gate-badge")).toHaveLength(2);
  expect(w.find("[data-test=unlink]").exists()).toBe(false);
});
it("login opens viewer url in new tab", async () => {
  openLogin.mockResolvedValue({ viewer_url: "https://nas:9050" });
  const open = vi.spyOn(window, "open").mockReturnValue(null);
  const w = mount(SiteAccountCard, { props: { account: view } });
  await w.find("[data-test=login]").trigger("click"); await flushPromises();
  expect(openLogin).toHaveBeenCalledWith("cn");
  expect(open).toHaveBeenCalledWith("https://nas:9050", "_blank", "noopener");
});
it("check failure shows typed reason and action, not generic unavailable", async () => {
  checkAccount.mockRejectedValue(Object.assign(new Error("x"), { code: "network_error" }));
  const w = mount(SiteAccountCard, { props: { account: view } });
  await w.find("[data-test=check]").trigger("click"); await flushPromises();
  expect(w.text()).toContain("网络请求失败或超时");
  expect(w.text()).not.toContain("服务无法连接");
});
it("check success emits changed", async () => {
  checkAccount.mockResolvedValue({ ...view, account: { display_name: "Maker" } });
  const w = mount(SiteAccountCard, { props: { account: view } });
  await w.find("[data-test=check]").trigger("click"); await flushPromises();
  expect(w.emitted("changed")[0][0].account.display_name).toBe("Maker");
});
```

```js
// webui/src/pages/settings/AccountsSection.test.js
import { mount, flushPromises } from "@vue/test-utils";
import { it, expect, vi } from "vitest";
vi.mock("../../api/accounts.js", () => ({ listAccounts: vi.fn() }));
import { listAccounts } from "../../api/accounts.js";
import AccountsSection from "./AccountsSection.vue";
it("renders one card per site from the API", async () => {
  listAccounts.mockResolvedValue({ sites: [{ key: "cn" }, { key: "global" }, { key: "x" }] });
  const w = mount(AccountsSection, { global: { stubs: { SiteAccountCard: { props: ["account"], template: "<div class='card'>{{ account.key }}</div>" } } } });
  await flushPromises();
  expect(listAccounts).toHaveBeenCalledWith();
  expect(w.findAll(".card").map((c) => c.text())).toEqual(["cn", "global", "x"]);
});
```

- [ ] **Step 2: 运行测试确认失败**

Run: `npm --prefix webui test -- src/components/common src/components/accounts src/pages/settings`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现 API 模块、`errorCopy.js`、四个组件，并在 `SettingsPage.vue` 增加 tab**

- [ ] **Step 4: 运行测试与构建确认通过**

Run: `npm --prefix webui test && npm --prefix webui run build`
Expected: 全部 PASS，构建成功

- [ ] **Step 5: Commit**

```bash
git add webui/src/api/accounts.js webui/src/components/common webui/src/components/accounts webui/src/pages/settings webui/src/pages/SettingsPage.vue
git commit -m "feat: 设置页新增线上账号与站点代理区块"
```

---

### Task 14: 阶段 02 验收

**Files:**
- 无新增；仅在发现问题时修复对应任务文件

**Interfaces:**
- Consumes: 本阶段全部产出与阶段 01 全部测试
- Produces: 阶段 02 完成状态

- [ ] **Step 1: 运行后端全部测试（含阶段 01）**

Run: `.venv-v1/bin/pytest makerhub -q`
Expected: 全部 PASS，0 failed

- [ ] **Step 2: 运行 Node 测试**

Run: `node --test makerhub/browser/node/tests/`
Expected: 全部 PASS

- [ ] **Step 3: 运行前端测试与构建**

Run: `npm --prefix webui test && npm --prefix webui run build`
Expected: 全部 PASS，构建成功

- [ ] **Step 4: 静态约束检查**

Run: `wc -l makerhub/sites/*.py makerhub/browser/*.py makerhub/browser/node/*.mjs makerhub/accounts/*.py webui/src/components/accounts/*.vue | sort -n | tail -5 && ! grep -rniE "geetest.*(solve|click)|captcha_vision|opencv|cv2" makerhub/ && ! git diff --name-only main...HEAD -- app frontend tests | grep .`
Expected: 最大文件 ≤ 800 行；grep 无匹配；v0 目录无改动（最后一条命令无输出）

- [ ] **Step 5: Commit（仅当前面步骤产生修复时）**

```bash
git add -A makerhub webui
git commit -m "test: 阶段 02 验收修复"
```

---

## Self-Review 记录

1. **Spec 覆盖**：§5.2 SiteProfile/同源/代理一视同仁 → Task 1、6；§5.3 六个网关方法 → Task 7、8，类型化错误全链路 → Task 2、3、4、5，普通 HTTP 优先 → Task 9，空闲关闭与并发上限 → Task 6；§5.4 状态机/分维度/同源探测/网络错误不判失效 → Task 10、11，`rate_limited → retry_at 自动 rechecking` → Task 11 `recheck_due`（由阶段 03 worker 周期调用），熔断 job → 阶段 03 经 `register_gate_listener` 接入；§2 核心「线上账号（CN/Global）、代理」→ Task 12、13；§2 反目标（自动解验证码、笼统错误、站点分支）→ Global Constraints + Task 1 守卫测试 + Task 14 grep。§5.5 卡片 UI、`verification/sessions.py` 属阶段 05，不在本阶段。
2. **步骤扫描**：每个代码步骤给出文件、签名与固定值；`ensure_profile` 与 `recheck_with`、`raise_for_response`、`probe_auth` 的判定算法以伪代码/有序表固定；函数体未转录。
3. **类型一致性**：`SiteKey`、`SiteProfile` 新字段、`BrowserGateway` 方法名、`ThreeMfAuthorization`、`SessionStatus`、`GateState` 值、`register_gate_listener`、`FakeGateway.queue(method, site, result)` 在 Task 6–13 中一致；错误 `code` 值与总计划接口 C 完全一致。
4. **Review Focus**：五条均已在对应任务加测试（代理断流 → Task 3/5/11；直连清残留 → Task 6；代理密码 → Task 1/12；容器未启动 vs token 错 → Task 5/12；3MF 不重发 → Task 8）。
5. **比例**：计划主体为测试断言与固定值表，实现代码仅给算法伪代码，未转录函数体。
