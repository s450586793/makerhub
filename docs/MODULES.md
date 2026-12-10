# MakerHub v1 模块索引

本索引用于快速定位需求所属的 v1 模块与核心文件。修改跨模块契约时，请先阅读 [架构说明](ARCHITECTURE.md)。

| 模块 | 目录 | 负责范围 | 主要文件 |
| --- | --- | --- | --- |
| Core | `makerhub/core/` | 配置、数据库、Alembic 入口、Session/Token 鉴权、用户、脱敏日志、部署守卫 | `makerhub/core/app.py`, `makerhub/core/config.py`, `makerhub/core/db.py`, `makerhub/core/auth.py`, `makerhub/core/logs.py`, `makerhub/core/redact.py`, `makerhub/core/errors.py` |
| Sites | `makerhub/sites/` | 国内站/国际站配置与站点特征抽象 | `makerhub/sites/profiles.py`, `makerhub/sites/service.py` |
| Browser | `makerhub/browser/` | CloakBrowser 客户端、HTTP 控制面网关、人机验证交互与浏览器异常 | `makerhub/browser/client.py`, `makerhub/browser/gateway.py`, `makerhub/browser/http.py`, `makerhub/browser/captcha.py`, `makerhub/browser/errors.py` |
| Accounts | `makerhub/accounts/` | 线上账号 CRUD、站点探测与任务门禁检查 | `makerhub/accounts/api.py`, `makerhub/accounts/service.py`, `makerhub/accounts/probes.py`, `makerhub/accounts/gates.py` |
| Jobs | `makerhub/jobs/` | Postgres 任务队列、Worker 循环、重试策略、事件通知 | `makerhub/jobs/api.py`, `makerhub/jobs/queue.py`, `makerhub/jobs/worker.py`, `makerhub/jobs/retry.py`, `makerhub/jobs/events.py` |
| Library | `makerhub/library/` | 模型库目录、详情聚合、附件与文件下载、flags、存储路径管理 | `makerhub/library/api.py`, `makerhub/library/catalog.py`, `makerhub/library/detail.py`, `makerhub/library/downloads.py`, `makerhub/library/repository.py`, `makerhub/library/storage.py` |
| Archive | `makerhub/archive/` | MakerWorld 模型/作者/合集发现与抓取、静态资源下载、3MF 配额与补档 | `makerhub/archive/api.py`, `makerhub/archive/pipeline.py`, `makerhub/archive/discovery.py`, `makerhub/archive/assets.py`, `makerhub/archive/three_mf.py`, `makerhub/archive/missing.py` |
| Verification | `makerhub/verification/` | 验证会话挂起、待办注意力卡片、CloakBrowser 窗口桥接与自动复测 | `makerhub/verification/api.py`, `makerhub/verification/attention.py`, `makerhub/verification/sessions.py`, `makerhub/verification/viewer.py` |
| Subscriptions | `makerhub/subscriptions/` | 订阅 CRUD、定时同步调度、关注来源导入、来源库聚合 | `makerhub/subscriptions/api.py`, `makerhub/subscriptions/service.py`, `makerhub/subscriptions/scheduler.py`, `makerhub/subscriptions/follows.py`, `makerhub/subscriptions/source_library.py` |
| Refresh | `makerhub/refresh/` | 已归档模型的源端刷新、删除检测与元数据合并 | `makerhub/refresh/api.py`, `makerhub/refresh/service.py`, `makerhub/refresh/merge.py`, `makerhub/refresh/handlers.py` |
| Local Import | `makerhub/local_import/` | Web/iOS/`inbox/` 导入、压缩包整理、去重、本地模型编辑与预览图生成 | `makerhub/local_import/api.py`, `makerhub/local_import/organizer.py`, `makerhub/local_import/inbox.py`, `makerhub/local_import/edit.py`, `makerhub/local_import/preview.py` |
| Sharing | `makerhub/sharing/` | 分享码管理、分享接收、移动端 Token 与 iOS 快捷指令上传接口 | `makerhub/sharing/api.py`, `makerhub/sharing/service.py`, `makerhub/sharing/receive.py`, `makerhub/sharing/mobile.py` |
| Migration | `makerhub/migration/` | v0 到 v1 迁移 CLI（`dry-run` / `migrate` / `cleanup`）、预检、复制与报告 | `makerhub/migration/cli.py`, `makerhub/migration/runner.py`, `makerhub/migration/preflight.py`, `makerhub/migration/copy.py`, `makerhub/migration/cleanup.py`, `scripts/migrate_from_v0.py` |
| Web UI | `webui/src/` | Vue 3 工作台页面、组件、API 客户端与深浅色样式 token | `webui/src/styles/tokens.css`, `webui/src/styles/base.css`, `webui/src/styles/shell.css`, `webui/src/styles/forms.css` |
| 部署与入口 | `docker/` | 容器启动入口、Compose 编排与版本校验脚本 | `docker/entrypoint-v1.sh`, `makerhub/__main__.py`, `scripts/check_release_version.py` |

## 跨模块约定

- **模型库读取**：页面与下载接口统一通过 `makerhub/library/catalog.py`、`makerhub/library/detail.py` 与 `makerhub/library/repository.py` 访问，不在路由层直接扫描 `/app/library`。
- **任务与状态**：长任务统一接入 `makerhub/jobs/queue.py`，通过 `makerhub/jobs/events.py` 对外投影进度。
- **站点与浏览器边界**：MakerWorld 控制面请求统一经 `makerhub/browser/gateway.py` 与 `makerhub/accounts/gates.py`，静态签名资源由 `makerhub/archive/assets.py` 下载。
- **本地整理复用**：Web 上传、iOS 快捷指令（`makerhub/sharing/mobile.py`）与 `inbox/` 扫描统一进入 `makerhub/local_import/organizer.py`。
- **安全与脱敏**：鉴权边界由 `makerhub/core/auth.py` 控制，日志统一经过 `makerhub/core/redact.py` 脱敏。
