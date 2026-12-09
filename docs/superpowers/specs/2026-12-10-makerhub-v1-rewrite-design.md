# MakerHub v1.0 重写设计

- 日期：2026-12-10
- 状态：待审批（已纳入审阅意见与用户答复）
- 基线：`v0.23.5`（`main@21c3ce3`）
- 目标版本：`v1.0.0`（major，不兼容升级 + 一次性迁移）

## 1. 意图与动机

MakerHub 是面向 NAS 的 MakerWorld 私有归档与订阅系统。`v0.x` 在 8 个月里累积了 983 次提交、217 个版本、约 10 万行代码，其中 387 次是 fix，189 次与 Cloak / Cookie / 验证 / 3MF / 代理有关。核心问题不是归档本身，而是：

1. **运行状态是 JSON 大块**（`makerhub_json_state`），队列/重试/暂停靠 3000+ 行 `TaskStateStore` 手工维护，没有真正的状态机。
2. **站点差异散落在 `if platform == "global"` 分支里**，导致 `MakerHub CN` 代理无人管理、国内账号探测漏改同源等 bug。
3. **错误被统一兜底**：代理断流、CORS、服务真挂都显示为「CloakBrowser 服务暂时不可用」。
4. **上帝文件**：`app/api/config.py` 5071 行、`legacy_archiver.py` 5012 行、`archive_worker.py` 4674 行。
5. **自动化与风控对抗**：自动识别 GeeTest、自动点 Turnstile 等约 4500 行代码，持续失效、持续修补。

用户决定一口气重写，成功标准：

- 无人值守归档稳定：遇到风控时**明确停住、明确告知、人工处理一次后自动恢复**，而不是反复撞墙或报错误归因。
- 每个失败都能看出真正原因（代理 / 网络 / 登录过期 / 需验证 / 404 / 限流）。
- 代码按模块可独立阅读，单文件不再上千行。

## 2. 目标 / 非目标 / 反目标

### 目标（v1.0 范围）

| 模块 | 内容 |
|---|---|
| 归档 | 单模型、作者页/收藏夹/合集批量发现、图片/评论/附件/打印配置/3MF、缺失 3MF |
| 订阅 / 来源库 | 订阅 CRUD、定时同步、关注作者/默认收藏夹/关注合集导入、来源卡 |
| 源端刷新 | 已归档模型的评论、附件、实例、源端删除状态刷新 |
| 模型库 | 列表/搜索/筛选、详情、附件、评论、收藏/已打印/软删除 flags、文件下载 |
| 本地导入 / 整理 | Web 上传、local 文件夹监听、zip/rar/文件夹整理、去重、本地模型编辑、Three.js 封面 |
| 分享 / 移动端 | 分享码、接收分享、iOS 快捷指令上传、移动端 Token |
| 核心 | 登录、API Token 权限、线上账号（CN/Global）、代理、业务日志（脱敏） |
| 验证 | 站点进入 `verification_required` 时**直接内嵌显示该站点 MW 官方验证卡片**，无「去验证」按钮 |
| 迁移 | `scripts/migrate_from_v0.py` + `docs/MIGRATION.md` + README「从 v0.x 升级」章节，随代码推到 GitHub |

### 非目标

- 网页一键更新（`self_update.py`）：删除，改为文档化的 `docker compose pull && docker compose up -d`，可选 Watchtower。
- 性能诊断页（`performance_routes.py`）。
- 迁移旧任务队列、旧业务日志、旧 Runtime Engine 状态：v1 从空队列开始。
- 托管 `Immortal 榜单`、`X1080X VR` 等非 MakerHub profile。

### 反目标（技术上能跑也算失败）

- **任何自动解验证码 / 自动点击人机验证**（GeeTest 识别、Turnstile 自动点选、captcha vision）。v1 不保留，也不新写。验证只能由用户在内嵌卡片里完成。
- 把任何失败兜底成一句「服务不可用」。
- 业务代码里出现 `if platform == "cn" / "global"` 分支。
- 迁移脚本改动或删除旧归档目录。
- 新增 JSON blob 形式的运行状态。

## 3. 约束

- 部署形态不变：NAS 上 Docker Compose，`app` / `worker` / `postgres` / `cloakbrowser` 四个容器，镜像 `ghcr.io/s450586793/makerhub`，`restart: unless-stopped`。
- 技术栈沿用：Python 3.12 + FastAPI、Vue 3 + Vite、PostgreSQL、CloakBrowser（Node `.mjs` 桥接脚本）。
- UI 遵循 `AGENTS.md` 与 `docs/UI_DESIGN_SYSTEM.md`：深色紧凑工作台、light/dark/auto、6/8px 圆角。
- 敏感信息（Cookie、Token、分享码、签名 URL、公网地址）不得写入明文日志。
- 发版规则遵循 `AGENTS.md`：只有用户明确要求才推 GitHub；推送 `v1.0.0` 视为发版（tag + Actions + Release + GHCR 校验）。
- `v1` 合并前，`main` 仍可发 `v0.23.x` 修复版。
- 3MF 授权有每日额度，必须保留额度/间隔/并发节奏控制。

## 4. 方案选择（Approaches）

| 方案 | 说明 | 取舍 |
|---|---|---|
| **A. 原仓库 `v1` 分支，新目录结构从零写，挑选复用老代码（已选）** | 在 `s450586793/makerhub` 开 `v1` 分支；MakerWorld 解析器、MW 官方验证码取题/提交流程、CloakBrowser fetch/登录脚本、3MF 节奏控制等经实战验证的部分清理后搬入并补测试；其余重写 | Issue/Release/GHCR 地址延续；旧版可继续托底发补丁；需要逐块判断搬还是重写 |
| B. 全新仓库 | 最干净 | 丢 Issue/Star/镜像地址，风控坑容易重踩 |
| C. 直接在 `main` 大改 | 最省事 | 改到一半无法发版，NAS 出问题无法打补丁 |

用户选择 **A**。

迁移方式另做过选择：

| 方式 | 取舍 |
|---|---|
| 原地接管旧目录 | 不搬文件、可回退，但新规范要兼容旧格式 |
| **新目录规范 + 一次性迁移脚本（已选）** | | **新目录规范 + 一次性迁移脚本（已选）** | 结构干净；迁移复制文件（不硬链接），验收通过后由单独的清理步骤删除旧数据 |

切换方式：**v0 与 v1 不同时运行**。先在 v0 运行中执行 `--dry-run`，然后停 v0 → 正式迁移 → 启动 v1。清理前可随时停 v1、重启 v0 回退。

## 5. 已决定的设计

### 5.1 仓库与代码组织

- 分支 `v1`，从 `main@21c3ce3` 切出。新代码放在新的包结构下（建议 `makerhub/`，与旧 `app/` 并存直到切换完成后删除 `app/`）。
- 后端按模块分包，每个模块含 `models.py`（表）、`service.py`、`api.py`、`tests/`：
  `core`（配置/鉴权/日志/DB）、`sites`（站点配置）、`browser`（浏览器网关）、`accounts`（账号与门禁）、`jobs`（队列）、`archive`、`subscriptions`、`refresh`、`library`、`local_import`、`sharing`。
- 软性约束：单文件 ≤ 800 行，超出须拆分。

### 5.2 站点配置 `SiteProfile`

每个站点一份声明式配置，业务代码只读配置：

```text
SiteProfile(
  key: "cn" | "global",
  web_origin: "https://makerworld.com.cn" | "https://makerworld.com",
  api_origin, same_origin_api_prefix,     # 页面内 fetch 统一走同源前缀
  auth_probe_paths,                       # 账号探测接口（同源）
  proxy: str | None,                      # 由用户在设置页配置；None 表示显式直连并清除 profile 残留代理
  rate_limits, three_mf_daily_quota, three_mf_min_interval,
  cloak_profile_name,
)
```

- 代理对两个站点一视同仁：配置为空时网关**主动清除** CloakBrowser profile 上的残留代理。
- 新增站点只需加配置，不改业务代码。

### 5.3 浏览器网关 `browser`

- 唯一与 CloakBrowser 交互的模块，对外只暴露：`fetch_page`、`fetch_api`、`authorize_3mf`、`get_challenge`、`submit_challenge`、`login_session_status`。
- **类型化错误**，从 Node 脚本到 API 响应全链路保留：
  `ProxyError`、`NetworkError`、`BrowserUnavailable`（容器/CDP 真不可达）、`AuthExpired`、`VerificationRequired(kind, site)`、`CloudflareChallenge`、`NotFound`、`RateLimited`、`ParseError`。Node 脚本以结构化 JSON 返回 `{code, detail}`，禁止抛字符串让 Python 猜。
- **按需用浏览器**：元数据优先尝试普通 HTTP/API 获取；只有 3MF 授权、需要登录态且普通请求被拒的接口才走浏览器。
- 生命周期：空闲 profile/标签页超时自动关闭；每站点浏览器并发上限可配。

### 5.4 账号门禁 `accounts`

每个站点账号一个显式状态机，存表 `account_gates`：

```text
unknown → ok
ok → verification_required | cloudflare_challenge | auth_expired | rate_limited
verification_required | cloudflare_challenge → (用户在卡片完成) → rechecking → ok | 原状态
auth_expired → (用户在 CloakBrowser 重新登录) → rechecking → ok
rate_limited → (到 retry_at 自动) → rechecking
```

- 进入非 `ok` 状态即**熔断**：依赖该站点的 job 置为 `blocked(gate)`，不再消耗请求；状态恢复后自动转回 `queued`。
- 门禁分维度：`three_mf_gate` 与 `browse_gate` 分开，3MF 被拦不影响元数据抓取。
- 账号探测走 `SiteProfile.auth_probe_paths`（同源），探测失败按错误类型区分，网络/代理错误不得判定为 Cookie 失效。

### 5.5 内嵌验证卡片（用户明确要求）

- 门禁为 `verification_required` 时，**首页顶部「需要你处理」区域与任务页直接渲染该站点的 MW 官方验证卡片**，无需点按钮。
- 实现沿用 v0 已验证的路径（`account_manual_verification.py` + `AccountVerificationDialog.vue` + `makerworld_captcha.challenge_config / encode_proof / fetch_authorization`）：后端经浏览器网关取题 → 前端加载 MW 官方验证组件渲染 → 用户作答 → 后端提交 proof 完成授权 → 自动复测 → 门禁 `ok` → 队列恢复。
- 多站点同时需要验证时各显示一张卡片，标明站点。
- 卡片会话有过期时间（沿用 10 分钟），过期自动重新取题；同一站点同时只有一个会话。
- `cloudflare_challenge` 与 `auth_expired` 无法做成 MW 卡片（Cloudflare 验证绑定其域名）：卡片位置以 iframe **嵌入对应站点 profile 的 CloakBrowser 窗口**（`MAKERHUB_CLOAKBROWSER_PUBLIC_URL`），由用户在其中手动完成；若 CloakBrowser 禁止被嵌入，则降级为直达链接。完成后系统自动复测。系统不代替用户点击或作答。
- 3MF 验证卡片和 Cloudflare 窗口均适用于 `three_mf_gate` 与 `browse_gate`：哪个门禁被拦，就按其拦截类型显示对应卡片。

### 5.6 任务队列 `jobs`

- 关系表 `jobs`：`id, kind, site, target(jsonb), state, priority, attempts, max_attempts, next_run_at, blocked_by, last_error_code, last_error_detail, parent_id, created_at, updated_at`。
- `state`：`queued → running → succeeded | failed | blocked | cancelled`；`blocked` 带 `blocked_by`（门禁 key 或额度）。
- 出队用 `SELECT ... FOR UPDATE SKIP LOCKED`；重试按错误类型决定（`NetworkError`/`RateLimited` 退避重试，`NotFound` 直接终止，`VerificationRequired` 转 `blocked`）。
- `job_events` 表记录进度与状态变更，前端通过 SSE 订阅；替代 v0 的 `state_events` + JSON 状态。
- kinds：`archive_model`、`discover_batch`、`download_3mf`、`sync_subscription`、`refresh_model`、`organize_local`、`render_preview`。

### 5.7 数据模型与新目录规范

- 表：`models`（标题、作者、描述、标签、flags、目录路径）、`model_sources`（一个模型可有多个来源：site、源 ID、URL、统计、`raw_source_payload`、源端删除状态；同时承接 Issue #8「本地修改版 3MF 合并到原模型」）、`model_files`（类型、配置/实例 ID、相对路径、大小、sha256、状态 present/missing/verification_required）、`model_images`、`model_attachments`、`comments`、`subscriptions`、`accounts`、`account_gates`、`api_tokens`、`shares`、`settings`、`logs`。
- **数据库是唯一数据源**；不再写 `meta.json` 作为运行期依赖（可选导出备份）。
- 新目录规范（相对数据根 `/app/library`）：

```text
makerworld/<site>/<source_model_id>/
  images/   files/   attachments/
local/<uuid>/
  images/   files/   attachments/
```

- 文件名保留可读原名并去除非法字符；同名冲突加短 hash 后缀。
- 写入规则：已有文件不原地修改，写临时文件后原子替换。
- 本地导入监听入口为 `/app/library/inbox`，整理后的文件移动到 `local/<uuid>/`。
- 一个模型挂在多个来源下时，目录归属其首个来源；v0 中已合并的记录保持合并，迁移不做自动跨站去重。

### 5.8 迁移脚本 `scripts/migrate_from_v0.py`

- 输入：旧数据根（v0 `/app/data`，只读挂载）、旧库（同一 postgres 实例的 `makerhub` 库，读取 flags、订阅、账号、Token、设置）；输出：新数据根 `/app/library` + 新库 `makerhub_v1`（同一 postgres 实例）。
- 运行方式：`docker compose run --rm makerhub-worker python scripts/migrate_from_v0.py migrate`。正式迁移前必须停 v0（脚本检测到 v0 容器在运行则拒绝，`--dry-run` 除外）。
- **复制，不移动、不硬链接**。迁移阶段旧目录与旧库只读访问，绝不修改。
- 每个文件复制后校验大小与 sha256，结果记录在 `migration_items`。
- 启动前估算所需空间（源大小 + 10% 余量），不足则拒绝执行。
  - 实测（2026-12-10）：旧归档 `/vol4/1000/entertainment/3D打印/makerhub` 为 **777G**，`/vol4` 剩余 **1.5T**，复制后剩余约 0.7T，空间足够。
  - 新数据根建议放在 `/vol4/1000/entertainment/3D打印/makerhub-v1`。
- 清理子命令 `scripts/migrate_from_v0.py cleanup`（用户要求「全部完成后删除原来的」）：
  - 前置条件：`migrate` 报告失败数为 0，所有文件校验通过；v1 已启动并通过验收（脚本检查 v1 健康接口与 `models` 数量和报告一致）；必须带 `--confirm`。
  - 删除内容：旧归档目录中已迁移且校验通过的模型目录、旧库 `makerhub`。未迁移的残留项（如旧入口 `/app/data/local` 中未整理的文件）不删除，在报告中列出。
  - 删除后无法回退到 v0，文档与命令输出中明确提示。
- `--dry-run`：只扫描并输出报告。
- 断点续跑：每个模型迁移结果写入新库 `migration_items` 表，重跑跳过已成功项。
- 迁移内容：模型元数据、图片、模型文件、附件、评论、flags（收藏/已打印/软删除/源端删除）、订阅、线上账号配置、代理、API Token、分享记录、用户设置。
- 不迁移：任务队列、业务日志、Runtime Engine 状态、锁/marker/临时文件。缺失 3MF 由迁移后重新扫描 `model_files.state` 生成。
- 结束输出报告（终端 + `migration-report.json`）：成功、跳过、缺文件、重复、失败明细。
- 文档：`docs/MIGRATION.md`（前置条件、空间估算、compose 变更、dry-run → 停 v0 → migrate → 启动 v1 → 验收 → cleanup 的完整步骤、cleanup 前回退到 `v0.23.5` 的步骤）；README 新增「从 v0.x 升级」章节。

### 5.8.1 外部兼容

- iOS 快捷指令上传接口、分享码协议（含接收 v0 实例分享）、`POST /api/archive` 等 API Token 接口：**路径与参数保持不变**，用户无需重装快捷指令。
- 有效的旧分享码随迁移保留。

### 5.9 前端

- Vue 3 SPA，页面：首页（含「需要你处理」区 + 内嵌验证卡片）、模型库、模型详情、订阅/来源库、源端刷新、任务、本地整理、设置、日志、登录。
- 状态通过 SSE 实时更新；每个错误展示类型化原因与建议动作。
- 保持现有设计系统与主题。

### 5.10 部署与发版

- compose 仍为四容器；数据卷新增 `/app/library`（新数据根），迁移期间同时挂载旧 `/app/data`（只读），cleanup 后移除该挂载。DSN 改为 `makerhub_v1` 库，迁移脚本额外读取旧库 DSN。
- 镜像 tag：`v1` 分支产出 `:v1-beta`，正式发版 `:v1.0.0` 并更新 `:latest`。
- `v1.0.0` 发版前必须在 NAS 真实数据上完成一次 `--dry-run` 与一次完整迁移验收。

## 6. 复用清单（从 v0 搬入，清理 + 补测试）

| v0 来源 | 用途 |
|---|---|
| `app/services/makerworld_parsers/*` | HTML/JSON 解析 |
| `app/services/makerworld_captcha.py`（取题/编码 proof/提交授权部分，不含 vision） | 内嵌验证卡片后端 |
| `frontend/src/components/AccountVerificationDialog.vue`、`frontend/src/lib/manualVerification.js` | 验证卡片前端 |
| `app/services/cloakbrowser_fetch.mjs`、`cloakbrowser_login.mjs`、`cloakbrowser_bridge.mjs` 中的会话/fetch 部分 | 浏览器网关底层 |
| `three_mf_pacing.py`、`three_mf_quota.py`、`three_mf.py`（3MF 检查） | 3MF 节奏与校验 |
| `local_organizer.py` 中的分类/去重规则、`local_preview_renderer.mjs` | 本地整理与封面 |
| `auth.py` 中的 Token 权限模型 | 鉴权 |

明确不搬：`makerworld_captcha_vision.py`、`cloakbrowser_verification.mjs` 中的自动作答/自动点选逻辑、`self_update.py`、`legacy_archiver.py`、`task_state.py`、`runtime_engine/`、`state_contracts.py`。

## 7. 留给实现者的决定

- 包名、ORM/迁移工具选择（建议 SQLAlchemy 2 + Alembic，或保持 psycopg 原生 SQL）。
- 元数据「普通 HTTP 优先」的具体接口清单与降级判定。
- SSE 事件格式、前端状态管理方式。
- 各表索引与具体字段类型。
- 测试分层与夹具（建议录制真实响应作为解析器夹具）。
- 前端组件拆分方式。
