# MakerHub v0 到 v1 迁移指南

本文档适用于将运行中的 MakerHub v0.x（目标基线 `v0.23.5`）平滑迁移至 MakerHub v1。

## 概览

- **只读复制，不移动原文件**：迁移脚本以复制（copy）方式将旧归档中的模型与附件写入 v1 新库目录，旧目录（`/app/data`）与旧数据库（`makerhub`）全程保持只读，不会被修改。
- **v0 与 v1 不同时运行**：为避免端口冲突与数据写入分叉，`dry-run` 可以在 v0 运行期间执行，但正式 `migrate` 前必须先停止 v0 的 App 与 Worker。
- **`cleanup` 前随时可回退**：在执行不可逆的 `cleanup --confirm` 之前，旧目录与旧数据库均保持原样，随时可以停掉 v1 并切回 `v0.23.5`。

## 前置条件

1. **v0 版本**：建议先确认当前旧版已处于 `v0.23.5`（旧版镜像 `ghcr.io/s450586793/makerhub:v0.23.5`）。
2. **同一 PostgreSQL 实例**：v1 与 v0 共用同一个 PostgreSQL 服务（`makerhub-postgres`），旧库名为 `makerhub`，新库名为 `makerhub_v1`。
3. **环境变量 `.env`**：确保 `.env` 中已配置 `MAKERHUB_POSTGRES_PASSWORD`（以及 v1 所需的 `MAKERHUB_CLOAKBROWSER_AUTH_TOKEN` 等变量）。
4. **创建 `makerhub_v1` 数据库与表结构**：
   - `compose.yaml` 中 `makerhub-postgres` 配置的 `POSTGRES_DB: makerhub_v1` 与 `POSTGRES_USER: makerhub` 仅在使用全新空 `postgres` 数据目录初始化时才会自动创建数据库；升级场景下通常复用已有 `postgres` 数据目录（其中已存在 `makerhub` 库），PostgreSQL 不会再次执行首次初始化脚本。
   - 根据 v1 启动入口（`docker/entrypoint-v1.sh` 与 `makerhub/__main__.py`），`migrate-db` 子命令（以及 `makerhub-app` 启动时运行的 `app` 子命令）会自动调用 `ensure_database()` 连接 `postgres` 库检查并在缺失时创建 `makerhub_v1` 数据库，随后执行 Alembic `upgrade head` 创建全部 v1 表结构（包含 `migration_items`、`migration_files` 等表）。
   - 因此无需手动使用 `psql` 建库，只需在步骤 3 执行正式 `migrate` 前运行一次 `migrate-db` 命令即可完成建库与建表。

## 空间估算

- **估算规则**：目标磁盘可用空间必须大于等于「待迁移源数据总大小 + 10% 安全余量」（`required = source_bytes * 1.10`）。
- **NAS 实测参考**：旧归档约 `777G`，目标卷 `/vol4` 剩余约 `1.5T`，按规则复制后预计仍剩约 `0.7T`，满足迁移要求。
- **自查命令**：在宿主机执行以下命令确认源目录占用与目标卷剩余空间：

```bash
du -sh /path/to/v0/archive
df -h /vol4
```

- **预检保护**：在执行正式 `migrate` 时，脚本会自动核算待迁移数据量与目标磁盘可用空间；若空间不足，脚本会直接拒绝启动迁移（退出码 `2`，错误原因 `insufficient_space`）。

## Compose 变更

在 `compose.yaml` 中，v1 使用独立的新数据根目录 `MAKERHUB_LIBRARY_PATH` 挂载到容器内 `/app/library`，同时在 `makerhub-worker` 中以只读方式挂载旧归档目录并传入 `MAKERHUB_V0_DATABASE_URL`。

`.env` 中对应配置示例：

```env
MAKERHUB_LIBRARY_PATH=/vol4/1000/entertainment/3D打印/makerhub-v1
MAKERHUB_V0_ARCHIVE_PATH=/path/to/v0/archive
MAKERHUB_POSTGRES_PASSWORD=your_postgres_password
```

`compose.yaml` 中 `makerhub-worker` 的关键片段如下（变量名与 `compose.yaml` 保持一致）：

```yaml
  makerhub-worker:
    image: ghcr.io/s450586793/makerhub:latest
    command: ["worker"]
    environment:
      MAKERHUB_DATABASE_URL: postgresql://makerhub:${MAKERHUB_POSTGRES_PASSWORD:?set MAKERHUB_POSTGRES_PASSWORD in .env}@makerhub-postgres:5432/makerhub_v1
      # 仅迁移期间需要，cleanup 后删除
      MAKERHUB_V0_DATABASE_URL: postgresql://makerhub:${MAKERHUB_POSTGRES_PASSWORD:?set MAKERHUB_POSTGRES_PASSWORD in .env}@makerhub-postgres:5432/makerhub
    volumes:
      - ${MAKERHUB_LIBRARY_PATH:-./data/library}:/app/library
      - ${MAKERHUB_CONFIG_PATH:-./data/config-v1}:/app/config
      # 仅迁移期间需要，cleanup 后删除
      - ${MAKERHUB_V0_ARCHIVE_PATH:-./data/archive}:/app/data:ro
```

## 步骤 1：在 v0 运行中 dry-run

无需停服，可在 v0 正常提供服务期间先运行一次 `dry-run`，仅扫描旧目录与旧库并生成报告，不修改任何数据库或文件：

```bash
docker compose -f compose.yaml run --rm makerhub-worker python scripts/migrate_from_v0.py dry-run
```

> [!NOTE]
> `python -m makerhub migrate` 与 `python scripts/migrate_from_v0.py` 完全等价（例如 `python -m makerhub migrate dry-run`），下同。

执行完成后，报告默认输出到 `${MAKERHUB_LIBRARY_PATH}/migration-report.json`。重点检查以下字段：

- `failed`：扫描阶段即解析失败的条目（例如 `meta.json` 损坏或缺少关键字段），需提前排查或决定是否用 `--skip-item` 跳过。
- `duplicates`：同一 `source_key` 对应的重复目录列表，迁移时会保留最新或主条目，其余标记为重复而不覆盖。
- `missing_files`：`meta.json` 中引用的模型、附件或图片在磁盘上缺失的文件列表。
- `residual`：旧归档目录中未被识别为有效模型目录的残留文件或目录。

## 步骤 2：停止 v0

> [!NOTE]
> **旧冻结部署**：若旧实例启用了 `v0.23.5` 的冻结监控脚本 `makerhub_monitor.py`（位于旧版 `scripts` 目录，可从 `v0.23.5` tag 获取），请先停用该监控进程与相关定时任务，再停止 v0 容器并执行迁移，避免监控脚本自动拉起旧服务。

确认 `dry-run` 报告无误后，进入**旧版 `compose.yaml` 所在目录**，停止 v0 的 App 与 Worker（保留 `makerhub-postgres` 继续运行）：

```bash
docker compose stop makerhub-app makerhub-worker
```

> [!IMPORTANT]
> 正式迁移脚本会检查旧库 `makerhub` 的活跃连接（`pg_stat_activity`）以及 `makerhub_json_state` 中 `worker_heartbeat` 时间戳。如果检测到旧库仍有活跃连接或 Worker 心跳在 120 秒内有更新，脚本会拒绝执行（`v0_running`）。

## 步骤 3：正式迁移

在 `compose.yaml` 所在目录，先运行一次 `migrate-db` 初始化 v1 数据库与表结构（通过 `docker/entrypoint-v1.sh` 调用 `python -m makerhub migrate-db`，执行 `ensure_database()` + Alembic `upgrade head`），确保 `makerhub_v1` 库以及 `migration_items`、`migration_files` 等迁移记录表在 `migrate` 运行前已就绪：

```bash
docker compose -f compose.yaml run --rm makerhub-worker migrate-db
```

> [!TIP]
> 也可以改用 `docker compose -f compose.yaml run --rm makerhub-app migrate-db`，效果相同。

确认数据库与表结构初始化完成后，执行正式迁移：

```bash
docker compose -f compose.yaml run --rm makerhub-worker python scripts/migrate_from_v0.py migrate
```

（也可使用等价命令 `docker compose -f compose.yaml run --rm makerhub-worker python -m makerhub migrate migrate`。）

- **断点续传**：迁移过程按条目记录状态到 v1 数据库；若中途因断电、Ctrl+C 或异常中断，直接重新执行同一条 `migrate` 命令即可从断点继续，已校验完成的条目不会重复复制。
- **跳过异常条目**：若个别目录损坏且确认不需要迁移，可使用 `--skip-item <目录>`（支持重复传入多个）：

```bash
docker compose -f compose.yaml run --rm makerhub-worker python scripts/migrate_from_v0.py migrate --skip-item makerworld/broken-dir
```

  被 `--skip-item` 指定的目录**不会被迁移到 v1**，且在后续执行 `cleanup` 时**不会被自动删除**，会保留在旧归档中供人工处置。

### 退出码说明

| 退出码 | 含义 | 处理建议 |
|---|---|---|
| `0` | 全部条目迁移成功，无失败 | 可继续执行步骤 4 启动 v1 |
| `1` | 存在失败条目或迁移中途被中止 | 查看 `migration-report.json` 中的 `failed` 列表，排查后重跑或使用 `--skip-item` |
| `2` | 预检被拒绝（如 `v0_running`、`insufficient_space` 等） | 根据错误提示处理前置条件后重试 |
| `3` | 命令行参数错误或环境配置缺失 | 检查 `--legacy-database-url` / `MAKERHUB_V0_DATABASE_URL` 等参数 |

## 步骤 4：启动 v1 并验收

迁移退出码为 `0` 后，启动 v1 全套服务：

```bash
docker compose -f compose.yaml up -d
```

请按以下清单逐项验收（建议在浏览器与客户端中实测）：

1. **模型总数一致**：v1 页面展示的模型数量与 `migration-report.json` 中 `totals.succeeded` 一致。
2. **详情与文件下载**：随机抽查若干模型，确认封面图、多图、模型附件与 3MF 实例可正常预览与下载。
3. **账号登录**：使用 v0 的用户名与旧密码登录 v1，确认认证正常。
4. **旧 iOS 快捷指令上传**：使用原 iOS 快捷指令向 v1 发起一次上传，确认旧 Token 与接口兼容。
5. **旧分享码访问**：打开历史分享链接或输入旧分享码，确认仍可正常访问。
6. **订阅列表**：进入订阅页，确认 v0 订阅的作者/合集列表已完整迁入。
7. **代理设置**：检查系统设置中的网络代理配置是否与迁移前一致。

## 步骤 5：清理旧数据（不可回退）

> [!CAUTION]
> **警告：清理会删除旧归档中已迁移的模型目录和旧库 `makerhub`，完成后无法回退到 v0。**
> 请务必先完成步骤 4 的全部验收，确认 v1 运行稳定后再执行清理。

1. **先预览清理计划（不带 `--confirm`）**：

```bash
docker compose -f compose.yaml run --rm makerhub-worker python scripts/migrate_from_v0.py cleanup
```

   此时不会删除任何文件或数据库，仅检查前置条件并输出待删除的目录与数据库清单。

2. **以读写方式挂载旧目录并执行清理**：

   由于 `compose.yaml` 中旧目录默认为 `:ro` 只读挂载，执行真正清理时需临时以读写方式覆盖挂载 `/app/data`，并加上 `--confirm`：

```bash
docker compose -f compose.yaml run --rm -v "${MAKERHUB_V0_ARCHIVE_PATH}:/app/data" makerhub-worker python scripts/migrate_from_v0.py cleanup --confirm
```

3. **清理前置条件列表**（任一不满足都会被拒绝并写入 `cleanup-report.json`）：
   - `legacy_root` 必须具备写权限（不能是只读挂载 `legacy_readonly`）；
   - v0 数据库与 v1 数据库不能是同一个库（`same_database`）；
   - v0 必须已完全停止（无活跃连接且 Worker 心跳已过期）；
   - v1 服务健康检查（`--v1-url`，默认 `http://makerhub-app:8000`）必须正常通过；
   - 不存在 `failed` 或 `pending`/`copying` 状态的迁移条目；
   - v1 库中 `models` 数量与每个已成功迁移条目对应的目标文件大小均校验通过。

4. **清理范围与 `cleanup-report.json` 残留项说明**：
   - `cleanup --confirm` **只删除已完成校验的旧模型目录**以及**旧数据库 `makerhub`**。
   - 任何未迁入 v1 的文件（如 `--skip-item` 跳过的目录、重复目录、迁移后新增或变更的文件、无法识别的杂项文件）都会保留在原位，并记录在 `${MAKERHUB_LIBRARY_PATH}/cleanup-report.json` 的 `residual` 字段中。

5. **清理后的 Compose 收尾**：
   清理完成后，请编辑 `compose.yaml`，删除 `makerhub-worker` 中以下两项临时配置，然后重建 worker：
   - 环境变量 `MAKERHUB_V0_DATABASE_URL`
   - 卷挂载 `${MAKERHUB_V0_ARCHIVE_PATH:-./data/archive}:/app/data:ro`

```bash
docker compose -f compose.yaml up -d makerhub-worker
```

## 回退到 v0.23.5（仅限 cleanup 前）

只要尚未执行 `cleanup --confirm`，旧归档目录与旧数据库 `makerhub` 均完好无损，回退步骤如下：

1. 停止 v1 服务（保留 `makerhub-postgres` 或按旧 Compose 重新拉起）：

```bash
docker compose -f compose.yaml stop makerhub-app makerhub-worker
```

2. 在旧版 `compose.yaml` 中将镜像版本固定为 `ghcr.io/s450586793/makerhub:v0.23.5`：

```yaml
image: ghcr.io/s450586793/makerhub:v0.23.5
```

3. 在旧版 `compose.yaml` 所在目录重新启动 v0：

```bash
docker compose up -d
```

4. **数据处置**：旧数据未被任何迁移命令改动，可直接恢复服务；v1 产生的 `makerhub_v1` 库与 `${MAKERHUB_LIBRARY_PATH}` 新目录可按需保留（便于排查或二次迁移）或直接删除。

## 不迁移的内容

以下运行态或临时数据不会从 v0 迁移到 v1：

- **任务队列**：v0 尚未执行的下载/处理队列任务。
- **业务日志**：v0 历史运行日志与事件记录。
- **Runtime Engine 状态**：旧版解析引擎的运行时缓存与状态。
- **登录 Session**：所有用户需在 v1 重新登录一次（原账号密码保持可用）。
- **锁文件与临时文件**：`.tmp-*` 等临时文件与目录锁。
- **缺失的 3MF 缓存/衍生文件**：若原记录存在缺失的 3MF 文件，迁移后会由 `model_files.state` 标记并在 v1 中按需重新生成。

## 常见问题

| 错误码 / 现象 | 原因 | 处理方法 |
|---|---|---|
| `v0_running` | 检测到旧库 `makerhub` 仍有连接，或 v0 Worker 心跳在 120 秒内有活动 | 在旧 Compose 目录执行 `docker compose stop makerhub-app makerhub-worker`，等待旧连接断开及心跳超过 120 秒后重试 |
| `insufficient_space` | 目标磁盘剩余空间小于待迁移源大小的 110% | 清理目标卷空间，或更换更大容量的 `MAKERHUB_LIBRARY_PATH` 挂载路径 |
| `library_inside_legacy` | 目标库目录 `MAKERHUB_LIBRARY_PATH` 位于旧归档目录内部（嵌套挂载） | 将 `MAKERHUB_LIBRARY_PATH` 修改为与 `MAKERHUB_V0_ARCHIVE_PATH` 互不嵌套的独立目录 |
| `meta_invalid` | 旧模型目录中的 `meta.json` 缺失、JSON 语法损坏或字段类型异常 | 检查对应模型目录的 `meta.json` 并修复，或使用 `--skip-item <目录>` 跳过该条目 |
| `source_changed` | 复制文件过程中检测到源文件大小发生变化（通常因外部程序或 v0 仍在写入） | 确认已停止所有写入旧目录的进程后，直接重新运行 `migrate` |
| `disk_full` | 复制文件期间目标磁盘空间耗尽，脚本已自动中止并清理临时文件 | 释放目标磁盘空间后，直接重新运行 `migrate` 从断点继续 |
| `legacy_readonly` | 执行 `cleanup` 时 `/app/data` 仍为只读挂载，无法删除旧目录 | 按步骤 5 使用 `-v "${MAKERHUB_V0_ARCHIVE_PATH}:/app/data"` 覆盖为读写挂载后重新运行 |
