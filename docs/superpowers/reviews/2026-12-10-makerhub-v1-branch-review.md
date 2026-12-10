# MakerHub v1.0.0 全分支代码评审与发版前检查

- **分支**: `v1`（相对 `main@21c3ce3`）
- **评审基线**: `2eb61f1` → 修复提交 `a6e6cf2`
- **评审结论**: **PASS**（修复 2 项 Critical + 1 项 Important + Minor 项后，Scoped Re-review 通过）

---

## 一、15 项清单逐项评审

| # | 检查项 | 结果 | 证据来源与说明 |
|---|---|---|---|
| 1 | 设计 §2 每个模块都有对应 API/handlers、WebUI 页面与测试 | ✅ | `makerhub/core/app.py` 挂载 10 个路由模块；`makerhub/jobs/worker.py` 注册 4 个 handler 模块；`webui/src/router.js` 与 `webui/src/navigation.js` 覆盖全部页面（修复波次 `a6e6cf2` 已补充 `/organizer` 侧栏入口）；`makerhub/tests/` 与 `webui/src/**/*.test.js` 覆盖全部模块。 |
| 2 | 跨阶段接口 A–F 与总计划一致 | ✅ | 接口 A–E 签名与 `00-master.md` 一致；接口 F 实际位于 `makerhub/archive/discovery.py:discover_source` 与 `makerhub/refresh/handlers.py:fetch_source_model`，`00-master.md` 已在 `a6e6cf2` 同步路径说明。 |
| 3 | 浏览器错误全链路类型化、无笼统「不可用」兜底 | ✅ | `makerhub/browser/node/errors.mjs` 与 `bridge.mjs` 仅输出 `{ok:false, code, detail}`；`makerhub/browser/client.py` 与 `core/app.py` 保留错误码；`rg "不可用\|unavailable"` 仅命中语义明确的错误码与提示，无笼统兜底文案。 |
| 4 | 门禁逻辑与独立维度 | ✅ | `makerhub/accounts/gates.py` 与 `probes.py` 不会将网络/代理错误判为 `auth_expired`；`browse` 与 `three_mf` 分维度独立控制；`mark_ok()` 同事务调用 `unblock()` 唤醒阻塞任务。 |
| 5 | 内嵌验证卡片（无「去验证」按钮） | ✅ | 全仓库无「去验证」按钮；`HomePage.vue` 与 `TasksPage.vue` 内嵌 `<AttentionPanel />`；`verification/sessions.py` 维护单站单会话与 10 分钟过期重取；`VerificationViewerCard.vue` 支持 iframe 嵌入及降级直达链接。 |
| 6 | 反目标检查 | ✅ | `requirements.txt` 无 `opencv`/`cv2`；`test_codebase_rules.py` 与 `test_code_rules.py` 守护无自动过码、无 `self_update`、无 `makerhub_json_state`、无硬编码站点分支；`JSONB` 仅用于载荷/详情/快照。 |
| 7 | 日志与 API 响应脱敏 | ✅ | `makerhub/core/redact.py` 覆盖敏感键名与正则脱敏（`a6e6cf2` 已补齐 `mhi_` 前缀与 `mht_` 一并脱敏）；`logs.py`、`errors.py`、`jobs/`、`migration/report.py` 均经 `redact()`。 |
| 8 | 3MF 每日额度、最小间隔、并发与重启持久性 | ✅ | `makerhub/archive/quota.py` 使用 `three_mf_quota_usage` 与 `three_mf_pacing` 表（`Asia/Shanghai` 自然日、`SELECT ... FOR UPDATE` 串行化、`1.0–1.5s` 间隔、额度耗尽 `Deferred` 延后至次日 00:00）。 |
| 9 | 外部兼容接口与权限 | ✅ | `POST /api/archive`（`archive_write`）、`/api/mobile-import*`（`mobile_import`）、`/api/public/shares/*`、`/api/public/share-access/*`、`/api/sharing/*` 路径与权限名保留；`a6e6cf2` 已将 `POST /api/archive` 的 `create_subscription=True` 接入 `makerhub.subscriptions.service.create_subscription`。 |
| 10 | 迁移工具（只复制、sha256、断点续跑、空间 +10%、cleanup 安全门） | ✅ | `scan.py`、`preflight.py`、`copy.py`、`runner.py`、`cleanup.py` 实现完整；`a6e6cf2` 修复 `check_v1_health()` 从误用的 `/api/health` 改为 `/api/public/health/ready` 并校验 `ready is True`。 |
| 11 | 原子文件写入、文件名与路径穿越防护 | ✅ | `makerhub/library/storage.py` 使用同目录临时文件 + `fsync` + `os.replace`；`safe_filename()`、`unique_child_path()` 与 `library/files.py` 严格拦截目录穿越与越界符号链接。 |
| 12 | 前端规范与主题 | ✅ | `light`/`dark`/`auto` 三主题、6px/8px 圆角、无渐变/玻璃拟态/emoji 图标；统一使用 `PageToolbar`；`a6e6cf2` 修复 `HomePage.vue` 在存在待办卡片时重复显示空状态的问题。 |
| 13 | 部署配置与启动守卫 | ✅ | `compose.yaml` 四容器架构（`restart: unless-stopped`、`/app/library`、`/app/data:ro`、`makerhub_v1`）；`a6e6cf2` 修复 `deploy_guard.py` 在 `migrate-db` 尚未建库前连接 `makerhub_v1` 报错的问题（允许库尚未创建时放行给 `ensure_database()`，仍拦截 `makerhub_json_state`）。 |
| 14 | 文档一致性 | ✅ | `README.md`、`CHANGELOG.md`、`docs/MIGRATION.md`、`docs/ARCHITECTURE.md`、`docs/MODULES.md`、`AGENTS.md`、`CLAUDE.md` 与当前 v1 实现及部署配置一致。 |
| 15 | 行数限制、遗留标记与密钥文件 | ✅ | `makerhub/`、`webui/src/`、`scripts/`、`docker/` 全量文件 `<= 800` 行；无 `TODO`/`FIXME`；前端无 `console.*`；`git ls-files` 无 `.env`/`.pem`/`.key` 密钥文件。 |

---

## 二、发版前检查

- [x] `v1` HEAD 上全量测试、Node 浏览器测试、WebUI 测试与构建、版本检查均通过（`920 passed` / `25 passed` / `190 passed` / `vite build` / `check_release_version.py --tag v1.0.0`）
- [x] `git log --oneline 21c3ce3..v1` 每个阶段均有提交，commit 信息采用中文 `类型: 描述` 格式
- [x] 无已跟踪密钥文件（`git ls-files | grep -E "\.env$|\.pem$|\.key$"` 无输出）
- [ ] 本地 Docker 镜像构建与四容器冒烟：当前宿主环境无 `/var/run/docker.sock` 权限（`permission denied`），仅完成 `docker compose config --quiet` 校验，实际镜像构建与容器冒烟待在有 Docker 权限的构建机 / CI 或 NAS 上执行。

---

## 三、待用户明确指示（本分支未自动推送或操作线上 NAS）

1. 在 NAS 真实数据上执行 `docker compose run --rm makerhub-worker python scripts/migrate_from_v0.py migrate --dry-run`，检查 `migration-report.json`（v0 运行中执行）。
2. 停 v0 → 执行 `docker compose run --rm makerhub-worker migrate-db` → 正式 `migrate` → 用新 `compose.yaml` 启动 v1 → 验收（模型数量与报告一致、抽查文件、首页无异常门禁）。
3. 推送 `v1` 分支（触发 `:v1-beta`），观察 GitHub Actions `verify` / `beta` 通过。
4. 将 `v1` 合并到 `main` 并推送 `main`（`release` job 要求 tag 提交是 `origin/main` 的祖先）。
5. 创建并推送 annotated tag：`git tag -a v1.0.0 -m "MakerHub v1.0.0"`、`git push origin v1.0.0`；等待 Actions 完成。
6. 校验 GitHub Release `v1.0.0` 存在，`docker buildx imagetools inspect ghcr.io/s450586793/makerhub:v1.0.0` 与 `:latest` 指向同一 digest。
7. 验收稳定后执行 `migrate_from_v0.py cleanup --confirm`（不可回退），并从 `compose.yaml` 移除旧 `/app/data` 挂载。
