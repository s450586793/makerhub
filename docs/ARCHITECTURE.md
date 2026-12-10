# MakerHub v1 架构说明

MakerHub v1 采用“模块化单体 + Postgres 任务队列 + 独立 CloakBrowser 服务”的四容器架构，所有结构化状态均以 PostgreSQL（`makerhub_v1`）为唯一数据源，文件根目录 `/app/library` 仅保存模型本体、媒体、附件与导入收件箱。

## 运行形态

- `makerhub-app`（`makerhub/core/app.py`）：FastAPI API、鉴权守卫、静态托管 `webui/` 构建产物及轻量控制面操作。
- `makerhub-worker`（`makerhub/jobs/worker.py`）：消费 Postgres 任务队列，执行归档、补档、订阅同步、源端刷新、本地整理与封面生成。
- `makerhub-postgres`：PostgreSQL 16，存储配置、账号、任务队列、模型库索引、订阅、分享与脱敏业务日志；由 `makerhub/alembic/` 管理迁移。
- `cloakbrowser`：独立浏览器控制面，维护国内站与国际站持久化 profile、Cookie 与人机验证会话。

## 模块职责

所有业务代码按领域拆分为 `makerhub/` 下的 13 个模块，详见 [模块索引](MODULES.md)：

| 模块 | 目录 | 核心职责 |
| --- | --- | --- |
| Core | `makerhub/core/` | 配置、环境变量、数据库连接、Session/Token 鉴权、用户管理、脱敏业务日志、部署守卫与基础错误类型 |
| Sites | `makerhub/sites/` | 站点配置（国内站/国际站域名、路由特征与站点级默认策略） |
| Browser | `makerhub/browser/` | CloakBrowser 客户端、HTTP 控制面封装、人机验证交互与浏览器异常分类 |
| Accounts | `makerhub/accounts/` | 线上账号管理、站点连通性探测、门禁状态（登录态/验证态）判定 |
| Jobs | `makerhub/jobs/` | Postgres 任务队列、Worker 主循环、重试退避策略与实时事件投影 |
| Library | `makerhub/library/` | 模型库仓储、列表查询、详情聚合、文件/附件/下载路由、收藏与打印标记、存储路径规范 |
| Archive | `makerhub/archive/` | MakerWorld 单模型/批量发现、抓取流水线、静态资源下载、3MF 授权与配额、缺失 3MF 补档 |
| Verification | `makerhub/verification/` | 需要验证时的会话挂起、首页/任务页待办卡片生成、CloakBrowser 验证窗体桥接与复测恢复 |
| Subscriptions | `makerhub/subscriptions/` | 订阅 CRUD、定时调度、关注作者/收藏夹/合集导入、来源库聚合与 URL 解析 |
| Refresh | `makerhub/refresh/` | 已归档模型源端刷新（评论、附件、打印配置、源端删除检测）与增量合并 |
| Local Import | `makerhub/local_import/` | Web/iOS/`inbox/` 本地导入、压缩包解压与文件分类整理、去重、本地模型编辑与封面预览 |
| Sharing | `makerhub/sharing/` | 分享码生成与校验、匿名/受限接收页面、移动端 Token 与 iOS 快捷指令上传入口 |
| Migration | `makerhub/migration/` | v0 到 v1 的预检、断点续传复制、库表映射、报告生成与 `cleanup` 清理 |

前端工作台位于 `webui/src/`（Vue 3 + Vite），通过 REST API 与 SSE/事件接口与 `makerhub-app` 通信，设计规范见 [UI 设计系统](UI_DESIGN_SYSTEM.md)。

## 关键链路

### 1. 门禁（Gate）链路

```
任务入队 / 触发执行
  -> accounts/gates.py + sites/profiles.py 检查站点代理、登录态与验证锁
  -> 通过：放行至 archive / subscriptions / refresh 通过 browser/gateway.py 请求控制面
  -> 拦截（未登录 / 需人机验证）：
       写入 verification/attention.py 待办 -> 挂起同站点后续任务
       -> 用户在 Web UI 完成 MW 验证卡片或 CloakBrowser 窗口操作
       -> verification/sessions.py 复测通过 -> 自动解除门禁并恢复队列
```

### 2. 队列（Queue）链路

- 所有后台长任务（归档、缺失 3MF 补档、订阅同步、源端刷新、本地整理）统一由 `makerhub/jobs/queue.py` 持久化到 Postgres。
- `makerhub/jobs/worker.py` 按并发与站点约束拉取任务，调用各业务模块的 `handlers.py` 执行。
- 执行进度与状态变更通过 `makerhub/jobs/events.py` 广播，前端页面直接消费统一任务状态，不维护孤立内存进度。

### 3. 错误类型链路

- 底层异常在边界处收敛为类型化错误：`makerhub/browser/errors.py`（代理、网络、限流、登录过期、需要验证、源端已删除）、`makerhub/library/errors.py`、`makerhub/local_import/errors.py`、`makerhub/sharing/errors.py` 及 `makerhub/core/errors.py`。
- 任务失败时，错误类型与脱敏摘要同时写入任务记录与模型文件状态（如 `missing_3mf`）；`makerhub/jobs/retry.py` 依据错误类型决定自动重试、等待人工处理或终止。
- 所有写往 `makerhub/core/logs.py` 的日志必须经过 `makerhub/core/redact.py` 脱敏，禁止输出明文 Cookie、Token、密码或签名下载链接。

## 存储与部署边界

- **文件根目录 `/app/library`**：`makerworld/<site>/<id>/` 存放归档模型、`local/<uuid>/` 存放本地导入模型、`inbox/` 为本地扫描收件箱。
- **部署守卫**：`makerhub/core/deploy_guard.py` 在启动时校验 `/app/library` 挂载与 Postgres 库版本，检测到未迁移的 v0 环境时拒绝启动；标准更新通过 `docker compose pull && docker compose up -d --remove-orphans` 完成。
