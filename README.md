<p align="center">
  <img src="app/static/img/makerhub-logo.png" width="140" alt="MakerHub logo">
</p>

<h1 align="center">MakerHub</h1>

<p align="center">
  面向 NAS 的 MakerWorld 私有归档与订阅系统
</p>

<p align="center">
  <a href="https://github.com/s450586793/makerhub/actions/workflows/docker.yml"><img alt="Docker workflow" src="https://github.com/s450586793/makerhub/actions/workflows/docker.yml/badge.svg"></a>
  <a href="https://github.com/s450586793/makerhub/releases/latest"><img alt="GitHub release" src="https://img.shields.io/github/v/release/s450586793/makerhub"></a>
  <a href="https://github.com/s450586793/makerhub/pkgs/container/makerhub"><img alt="GHCR" src="https://img.shields.io/badge/GHCR-makerhub-2496ED?logo=docker&logoColor=white"></a>
</p>

> 当前版本：`v0.23.5`
>
> MakerHub 基于 [mw_archive_py](https://github.com/sonicmingit/mw_archive_py) 的抓取思路二次重构而来，感谢原作者 [sonicmingit](https://github.com/sonicmingit) 的开源分享。

MakerHub 把 MakerWorld 模型、图片、附件、评论、打印配置和 `3MF` 保存到自己的 NAS。它支持单模型和批量归档、作者与收藏夹订阅、本地文件导入、来源刷新、缺失 `3MF` 修复，并通过 CloakBrowser 复用真实浏览器登录态。

## 主要能力

- **MakerWorld 归档**：归档模型、作者页、收藏夹和合集，保存模型信息及关联资源。
- **订阅同步**：定时发现关注来源的新模型，并进入统一归档队列。
- **私有模型库**：分页搜索、筛选、收藏、打印标记、软删除和文件管理。
- **本地导入**：接收 `3MF`、`STL`、`STEP`、`OBJ`、压缩包和附件，自动整理与去重。
- **浏览器会话复用**：国内站和国际站使用独立 CloakBrowser profile，人工登录后由后台持续复用。
- **任务与诊断**：显示归档、刷新、整理和缺失 `3MF` 状态，并保留脱敏业务日志。
- **自托管更新**：支持 GHCR 镜像手动更新；可信内网可显式启用网页一键更新。

## 架构

默认部署包含 4 个容器：

| 服务 | 职责 |
| --- | --- |
| `makerhub-app` | FastAPI API、Vue 页面、鉴权和轻量请求 |
| `makerhub-worker` | 归档队列、订阅、来源刷新、本地整理和索引重建 |
| `makerhub-postgres` | 配置、任务状态、业务日志和模型卡片索引 |
| `makerhub-cloakbrowser` | MakerWorld 浏览器 profile、Cookie 和控制面抓取 |

Postgres 保存结构化状态；文件系统保存模型本体、图片、附件、导入文件和历史 `meta.json`。MakerHub 页面、列表、评论及 `3MF` 授权请求统一复用 CloakBrowser profile，已经取得签名地址的静态文件仍由普通下载器保存。

## 快速安装

### 1. 完整 Compose

GitHub 首页直接展示当前完整的 `compose.yaml`，包含 App、Worker、PostgreSQL 和 CloakBrowser 四个服务：

<!-- compose:start -->
```yaml
x-logging: &default-logging
  driver: local
  options:
    max-size: 10m
    max-file: "3"

services:
  makerhub-app:
    image: ghcr.io/s450586793/makerhub:latest
    container_name: makerhub-app
    init: true
    ports:
      - "9042:8000"
    environment:
      TZ: Asia/Shanghai
      MAKERHUB_ENTRYPOINT: app
      MAKERHUB_PROCESS_ROLE: app
      MAKERHUB_BACKGROUND_TASKS: "false"
      MAKERHUB_WORKER_CONTAINER_NAME: makerhub-worker
      MAKERHUB_WEB_WORKERS: "1"
      MAKERHUB_WORKER_CONCURRENCY: "4"
      MAKERHUB_DATABASE_URL: postgresql://makerhub:${MAKERHUB_POSTGRES_PASSWORD:?set MAKERHUB_POSTGRES_PASSWORD in .env}@makerhub-postgres:5432/makerhub
      MAKERHUB_CLOAKBROWSER_URL: http://cloakbrowser:8080
      MAKERHUB_CLOAKBROWSER_AUTH_TOKEN: ${MAKERHUB_CLOAKBROWSER_AUTH_TOKEN:?set MAKERHUB_CLOAKBROWSER_AUTH_TOKEN in .env}
      MAKERHUB_CLOAKBROWSER_PUBLIC_URL: ${MAKERHUB_CLOAKBROWSER_PUBLIC_URL:-}
      MAKERHUB_CLOAKBROWSER_TIMEOUT: "30"
      MAKERHUB_AUTO_VERIFY_3MF: "${MAKERHUB_AUTO_VERIFY_3MF:-true}"
      MAKERHUB_AUTO_VERIFY_CHALLENGES: "${MAKERHUB_AUTO_VERIFY_CHALLENGES:-true}"
      MAKERHUB_TRUSTED_PROXIES: ${MAKERHUB_TRUSTED_PROXIES:-}
    volumes:
      - ${MAKERHUB_CONFIG_PATH:-./data/config}:/app/config
      - ${MAKERHUB_ARCHIVE_PATH:-./data/archive}:/app/data
      # 高风险可选：只有明确需要网页一键更新时再挂载 Docker socket。
      # - /var/run/docker.sock:/var/run/docker.sock
    depends_on:
      makerhub-postgres:
        condition: service_healthy
      cloakbrowser:
        condition: service_started
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; response = urllib.request.urlopen('http://127.0.0.1:8000/api/public/health/ready', timeout=3); raise SystemExit(0 if response.status == 200 else 1)"]
      interval: 10s
      timeout: 5s
      retries: 10
      start_period: 20s
    stop_grace_period: 30s
    logging: *default-logging
    restart: unless-stopped

  makerhub-worker:
    image: ghcr.io/s450586793/makerhub:latest
    container_name: makerhub-worker
    init: true
    environment:
      TZ: Asia/Shanghai
      MAKERHUB_ENTRYPOINT: worker
      MAKERHUB_PROCESS_ROLE: worker
      MAKERHUB_BACKGROUND_TASKS: "true"
      MAKERHUB_WORKER_CONCURRENCY: "4"
      MAKERHUB_HEAVY_JOB_NICE: "10"
      MAKERHUB_DATABASE_URL: postgresql://makerhub:${MAKERHUB_POSTGRES_PASSWORD:?set MAKERHUB_POSTGRES_PASSWORD in .env}@makerhub-postgres:5432/makerhub
      MAKERHUB_CLOAKBROWSER_URL: http://cloakbrowser:8080
      MAKERHUB_CLOAKBROWSER_AUTH_TOKEN: ${MAKERHUB_CLOAKBROWSER_AUTH_TOKEN:?set MAKERHUB_CLOAKBROWSER_AUTH_TOKEN in .env}
      MAKERHUB_CLOAKBROWSER_PUBLIC_URL: ${MAKERHUB_CLOAKBROWSER_PUBLIC_URL:-}
      MAKERHUB_CLOAKBROWSER_TIMEOUT: "30"
      MAKERHUB_AUTO_VERIFY_3MF: "${MAKERHUB_AUTO_VERIFY_3MF:-true}"
      MAKERHUB_AUTO_VERIFY_CHALLENGES: "${MAKERHUB_AUTO_VERIFY_CHALLENGES:-true}"
      MAKERHUB_CLOAKBROWSER_IDLE_SECONDS: "${MAKERHUB_CLOAKBROWSER_IDLE_SECONDS:-1800}"
      MAKERHUB_CLOAKBROWSER_AUTOMATION_IDLE_SECONDS: "${MAKERHUB_CLOAKBROWSER_AUTOMATION_IDLE_SECONDS:-120}"
      MAKERHUB_WORKER_RECYCLE_RSS_MIB: "${MAKERHUB_WORKER_RECYCLE_RSS_MIB:-2048}"
      MAKERHUB_WORKER_HARD_RECYCLE_RSS_MIB: "${MAKERHUB_WORKER_HARD_RECYCLE_RSS_MIB:-4096}"
      MAKERHUB_ORGANIZER_RECYCLE_RSS_MIB: "${MAKERHUB_ORGANIZER_RECYCLE_RSS_MIB:-768}"
    volumes:
      - ${MAKERHUB_CONFIG_PATH:-./data/config}:/app/config
      - ${MAKERHUB_ARCHIVE_PATH:-./data/archive}:/app/data
    depends_on:
      makerhub-postgres:
        condition: service_healthy
      cloakbrowser:
        condition: service_started
    healthcheck:
      test: ["CMD", "python", "-m", "app.worker", "--healthcheck"]
      interval: 10s
      timeout: 5s
      retries: 10
      start_period: 20s
    stop_grace_period: 2m
    logging: *default-logging
    restart: unless-stopped

  makerhub-postgres:
    image: postgres:16-alpine
    container_name: makerhub-postgres
    environment:
      TZ: Asia/Shanghai
      POSTGRES_DB: makerhub
      POSTGRES_USER: makerhub
      POSTGRES_PASSWORD: ${MAKERHUB_POSTGRES_PASSWORD:?set MAKERHUB_POSTGRES_PASSWORD in .env}
    volumes:
      - ${MAKERHUB_POSTGRES_DATA_PATH:-./data/postgres}:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U $${POSTGRES_USER} -d $${POSTGRES_DB}"]
      interval: 10s
      timeout: 5s
      retries: 10
    stop_grace_period: 30s
    logging: *default-logging
    restart: unless-stopped

  cloakbrowser:
    image: cloakhq/cloakbrowser-manager@sha256:44836e982192e8fedb28617f2d39192bdef91f8dd62cf36c522c96d7d8e15914
    container_name: makerhub-cloakbrowser
    init: true
    ports:
      - "${MAKERHUB_CLOAKBROWSER_BIND_ADDRESS:-127.0.0.1}:9050:8080"
    environment:
      TZ: Asia/Shanghai
      AUTH_TOKEN: ${MAKERHUB_CLOAKBROWSER_AUTH_TOKEN:?set MAKERHUB_CLOAKBROWSER_AUTH_TOKEN in .env}
    volumes:
      - ${MAKERHUB_CLOAKBROWSER_DATA_PATH:-./data/cloakbrowser}:/data
    tmpfs:
      - /tmp:rw,nosuid,nodev,size=2g,mode=1777
    stop_grace_period: 30s
    logging: *default-logging
    restart: unless-stopped
```
<!-- compose:end -->

CloakBrowser 的 `/tmp` 使用上限 2 GiB、按需占用内存的临时盘，减少 Chromium 共享临时文件对磁盘的持续写入；登录资料仍保存在 `/data`。已有部署需要同步这项 Compose 配置并重建 `cloakbrowser` 服务才能生效，单独更新 App/Worker 镜像不会修改该挂载。请同时观察内存与交换空间使用情况。

可以直接下载同一份部署文件和环境变量模板：

```bash
mkdir makerhub
cd makerhub
curl -LO https://raw.githubusercontent.com/s450586793/makerhub/main/compose.yaml
curl -o .env https://raw.githubusercontent.com/s450586793/makerhub/main/.env.example
```

也可以克隆仓库后执行：

```bash
cp .env.example .env
```

### 2. 配置必填密钥

打开 `.env`，至少填写下面两个空值：

```env
MAKERHUB_POSTGRES_PASSWORD=
MAKERHUB_CLOAKBROWSER_AUTH_TOKEN=
```

可以分别使用 `openssl rand -hex 32` 生成。`MAKERHUB_POSTGRES_PASSWORD` 建议只使用英文和数字，避免数据库 URL 转义问题。`MAKERHUB_CLOAKBROWSER_AUTH_TOKEN` 是必填的强随机访问令牌，App、Worker 和 CloakBrowser Manager 使用同一个值。

镜像、端口、时区、并发、超时和日志轮转等运行默认值已经直接写在仓库根目录的 `compose.yaml` 中，不需要在 `.env` 里重复配置。默认文件可直接用于完整四容器部署；`.env` 只保存密钥和少量实例差异。

默认数据保存在 `compose.yaml` 同目录的 `./data/` 下：

```text
data/
├── archive/        # 模型、图片、附件和本地导入入口
├── cloakbrowser/   # 浏览器 profile 与会话
├── config/         # 兼容配置、暂存和备份
└── postgres/       # PostgreSQL 数据
```

### 3. 启动

```bash
docker compose up -d
```

默认访问地址：

```text
http://服务器 IP:9042
```

默认账号为 `admin`。新实例会生成一次性随机密码，可以通过下面的命令读取：

```bash
docker compose exec makerhub-app cat /app/config/state/admin-bootstrap-password
```

首次登录后立即修改密码。改密成功后，一次性密码文件会自动删除。Canonical Compose 不通过环境变量传递管理员明文密码。

### 4. 登录 MakerWorld

在 MakerHub 的“设置 → 线上账号”中打开国内站或国际站浏览器，在 CloakBrowser 内完成登录。关联成功后，MakerHub 直接复用该 profile，不再维护一份与浏览器竞争的旧 Cookie。

CloakBrowser Manager 默认只绑定 `127.0.0.1:9050`。如果 MakerHub 位于远端 NAS，需要从其他设备访问 Manager，请在 `.env` 中显式设置可信 LAN 地址：

```env
MAKERHUB_CLOAKBROWSER_BIND_ADDRESS=192.168.1.20
MAKERHUB_CLOAKBROWSER_PUBLIC_URL=http://192.168.1.20:9050
```

也可以把 `MAKERHUB_CLOAKBROWSER_PUBLIC_URL` 设置为受控反向代理地址。开放 Manager 会扩大攻击面，必须限制防火墙来源，禁止直接暴露到公网。配置项的通用写法是 `MAKERHUB_CLOAKBROWSER_BIND_ADDRESS=<LAN IP>`。

## DSM 路径示例

现有 DSM 实例不需要移动数据，只需在 `.env` 中覆盖宿主机路径：

```env
MAKERHUB_CONFIG_PATH=/volume4/docker/docker/makerhub
MAKERHUB_ARCHIVE_PATH=/volume2/entertainment/3D打印/makerhub
MAKERHUB_POSTGRES_DATA_PATH=/volume4/docker/docker/makerhub/postgres
MAKERHUB_CLOAKBROWSER_DATA_PATH=/volume4/docker/docker/makerhub/cloakbrowser
```

App 和 Worker 始终共享 `MAKERHUB_CONFIG_PATH` 与 `MAKERHUB_ARCHIVE_PATH`。不要让两个容器指向不同目录。

## 常用配置

大多数运行参数直接使用 `compose.yaml` 中的默认值。通常只有下面这些实例参数需要通过 `.env` 覆盖：

| 变量 | Compose 默认值 | 说明 |
| --- | --- | --- |
| `MAKERHUB_CONFIG_PATH` | `./data/config` | 配置、状态与备份目录 |
| `MAKERHUB_ARCHIVE_PATH` | `./data/archive` | 模型、图片、附件和导入目录 |
| `MAKERHUB_POSTGRES_DATA_PATH` | `./data/postgres` | PostgreSQL 数据目录 |
| `MAKERHUB_CLOAKBROWSER_DATA_PATH` | `./data/cloakbrowser` | 浏览器 profile 与会话目录 |
| `MAKERHUB_CLOAKBROWSER_BIND_ADDRESS` | `127.0.0.1` | Manager 宿主机监听地址 |
| `MAKERHUB_CLOAKBROWSER_PUBLIC_URL` | 空 | 用户浏览器能够访问的 Manager 地址 |
| `MAKERHUB_AUTO_VERIFY_3MF` | `true` | 自动处理已支持的 3MF 图形验证；设为 `false` 关闭 |
| `MAKERHUB_AUTO_VERIFY_CHALLENGES` | `true` | 自动处理页面前置 Cloudflare 验证；设为 `false` 关闭 |
| `MAKERHUB_WORKER_RECYCLE_RSS_MIB` | `2048` | Worker 在安全任务间隙主动重启的 RSS 阈值（MiB） |
| `MAKERHUB_WORKER_HARD_RECYCLE_RSS_MIB` | `4096` | Worker 可恢复重启的 RSS 硬上限（MiB） |
| `MAKERHUB_ORGANIZER_RECYCLE_RSS_MIB` | `768` | 本地整理 daemon 的独立回收阈值（MiB） |
| `MAKERHUB_TRUSTED_PROXIES` | 空 | 允许提供转发头的受控代理地址 |

不要把 `MAKERHUB_TRUSTED_PROXIES` 设置为 `*`、`0.0.0.0/0` 或公网网段。默认不信任 `X-Forwarded-*` 请求头。

页面和 API 抓取复用对应站点的同一浏览器 profile、代理与任务页面，通过页面原生 `fetch` 请求数据。Cloudflare 验证先等待原生通过，再有限尝试可见 Turnstile 复选框；3MF 保留已支持的 GeeTest 图标点选、按序点选和滑块处理。每次操作共享 50 秒验证预算，每个可见验证最多尝试 2 次；通过后 GET 最多恢复一次，不重复点击 Download。未知题型或验证失败仍需在指纹浏览器中人工完成，不保证通用图形验证码自动通过。

已有 `.env` 中显式设置的 `false` 会继续生效。需要开启时改为 `true`，同步 Compose 后重建 App 和 Worker；两个开关可以分别关闭。

## 更新

### 手动更新

```bash
docker compose pull
docker compose up -d --remove-orphans
```

App 和 Worker 在 `compose.yaml` 中使用同一个 MakerHub 镜像，应始终作为同一发布组更新。更新后可以检查：

```bash
docker compose ps
curl -fsS http://127.0.0.1:9042/api/public/health/ready
```

### 网页一键更新

默认 Compose 不挂载 Docker socket，因此 MakerHub 默认不能控制宿主机 Docker。只有在可信内网明确需要网页更新时，才取消 `makerhub-app` 下这行注释：

```yaml
# - /var/run/docker.sock:/var/run/docker.sock
```

网页更新会把 App 和 Worker 作为同一发布组处理，完成 HTTP readiness 与 Worker 心跳校验后再提交；失败时整组回滚。Docker socket 等同于宿主机高权限，不应在不可信环境中开放。

## 从 v0.x 升级

如果你正在运行 MakerHub `v0.23.5`（含 NAS 上已有大量模型归档），升级到 v1 请使用只读复制迁移工具，完整步骤见 [docs/MIGRATION.md](docs/MIGRATION.md)：

1. **升级前准备**：保持同一 PostgreSQL 实例并确保 `makerhub_v1` 库已就绪，为新数据根目录 `MAKERHUB_LIBRARY_PATH` 预留「源大小 + 10%」磁盘空间。
2. **在线 `dry-run`**：在 v0 正常运行期间执行 `python scripts/migrate_from_v0.py dry-run`，检查生成的 `migration-report.json`。
3. **停服与迁移**：停止 v0 的 App 与 Worker 后执行 `python scripts/migrate_from_v0.py migrate`（支持断点续传与 `--skip-item`）。
4. **启动验收与清理**：启动 `compose.v1.yaml` 并完成功能验收；确认无误后再以读写挂载执行 `cleanup --confirm` 清理旧目录与旧库（清理前随时可回退至 `v0.23.5`）。

## 从旧版迁移

旧单容器或旧 App / Web 双容器需要先停止，释放 `9042` 端口：

```bash
docker rm -f makerhub
docker rm -f makerhub-api makerhub-web
docker compose up -d --remove-orphans
```

如果设置页提示“需改 Compose”，说明当前部署缺少 Postgres、数据库连接或仍使用旧的分散挂载。首次迁移必须手动替换 `compose.yaml`；旧镜像不能依靠网页更新自动补齐新服务。

历史模型目录可以直接配置为 `MAKERHUB_ARCHIVE_PATH`，无需移动。首次接入 Postgres 后，Worker 会在后台建立模型卡片索引。

## 本地开发

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
npm --prefix frontend install
npm --prefix frontend run build
uvicorn app.main:app --reload
```

后端测试：

```bash
.venv/bin/python -m pytest -q
```

前端测试与构建：

```bash
npm --prefix frontend test
npm --prefix frontend run build
```

## iOS 快捷指令

- [下载“推送到 MakerHub”快捷指令](https://raw.githubusercontent.com/s450586793/makerhub/main/docs/%E6%8E%A8%E9%80%81%E5%88%B0%20MakerHub.shortcut)
- 使用前配置 `MakerHubToken` 和 `MakerHubBaseUrl`。
- 详细说明见 [iOS 快捷指令文档](docs/ios-makerhub-shortcut.md)。

## 文档

- [架构说明](docs/ARCHITECTURE.md)
- [模块索引](docs/MODULES.md)
- [部署与更新](docs/modules/deployment_update.md)
- [任务与 Worker](docs/modules/tasks_worker.md)
- [账号、配置与安全](docs/modules/core.md)
- [完整更新记录](CHANGELOG.md)

## 更新记录

### 2026-11-23 · v0.23.5

- 修复待重新下载列表的标题挤压、窄屏按钮重叠和错误空状态提示，兼容深浅主题。

### 2026-11-23 · v0.23.4

- 积分兑换模型明确显示“待兑换”，停止当作下载故障自动重试，保留模型资料。
- 提供源页面兑换入口，兑换后可手动补下载；不会自动消耗积分。
- 待重新下载的所有记录均可直接打开官网源页面，查看具体情况。

### 2026-11-22 · v0.23.3

- MW 图形验证去掉重复外框，直接显示原生验证码面板，手机完整显示，保留异常重试。
- 模型卡片上下显示采集时间和发布时间，窄卡片自动换行，兼容深浅色主题；未记录及本地模型发布时间显示“—”。

<details>
<summary>历史版本</summary>

### 2026-11-19 · v0.23.2

- 修复验证码题图缩得过小的问题，等待弹窗获得实际尺寸后再初始化，手机窄屏完整显示。

### 2026-11-18 · v0.23.1

- 修复浏览器已确认登录后仍显示旧登录错误的问题，及时更新自动恢复及人工验证码准备阶段的账号提示。
- 保留下载验证状态及账号变更保护，真实下载授权通过后才继续归档。

### 2026-11-18 · v0.23.0

- 首页与归档任务的“去验证”改为 MW 官方图形验证码弹窗，在当前浏览器完成解题并自动提交，无需远程整页画面。
- 用户解题期间释放后台临时页签和浏览器操作锁，关闭或过期清理会话；保留 CF 自动处理、额度、请求间隔和暂停保护。
- 验证结果由后端确认真实下载权限后才恢复归档，重复回调不重复预约下载额度。

### 2026-11-18 · v0.22.3

- 修复人工验证被后台浏览器任务长期阻塞的问题，增加人工操作优先、等待进度、取消与超时提示。
- 弹窗默认宽度缩至 680px，减小加载占位，保留长画面滚动及手机、短屏适配。

### 2026-11-18 · v0.22.2

- 首页两站“去验证”直接打开人工验证弹窗，支持点选、拖动、滚动和文字输入。
- 归档队列因验证暂停时保留弹窗入口，不再使用旧的“已验证”恢复按钮。
- 使用关联浏览器的同一验证页面，真实下载授权通过后继续归档，保留额度、请求间隔和手动暂停限制。
- 关闭或过期自动清理验证窗口；重新登录账号后需先在设置同步。

### 2026-11-14 · v0.21.13

- 首页账号恢复后清理过期操作错误，同一卡片显示当前操作反馈；失败后也重新核对状态。
- 实时状态连接建立或重连后刷新首页，避免漏掉首次加载期间的状态变化。

### 2026-11-14 · v0.21.12

- 浏览器登录态先保存，再由现有后台测试更新资料和检查认证，避免首次同步或切换账号时重复读取资料造成长时间等待。
- 后台检查完成前显示检查中，会话已保存不再误报为账号检查已通过。

### 2026-11-14 · v0.21.11

- 修复浏览器登录同步读取账号资料时阻塞 API，导致页面无响应和健康检查超时的问题；等待期间页面继续响应。

### 2026-11-14 · v0.21.10

- 修复国际站已登录后，账号健康检查仍因跨域预检失败而报错的问题。
- 国际站消息计数和个人偏好检查使用已核实的 MakerWorld 同源只读接口。

### 2026-11-14 · v0.21.9

- 修复登录时的 `CSRF error: bad_signature`：浏览器会话导入不再将站点的 CSRF Cookie 复制到其他登录域。
- 修复旧登录 token 遮住新会话后出现的“未知错误”；无域认证 token 仅迁移到 MakerWorld，带域 Cookie 保留原作用域和安全属性。

### 2026-11-14 · v0.21.8

- 模型详情改用各站点的同源元数据接口，修复跨域预检失败及无关遥测导致的成功请求误报。
- 等待账号验证或重新登录、无法执行的纯 3MF 排队任务不再阻塞源端刷新，国内站和国际站分别判断。
- 保留正常归档、运行任务、账号恢复任务和本地整理优先级，不清除验证状态或消耗下载额度。
- 已由源端刷新确认删除的打印配置保留归档，停止无效补下载；重新上架后恢复检查。

### 2026-11-13 · v0.21.7

- 缺失 3MF 任务的“处理账号验证”进入账号设置，使用关联浏览器完成人工登录或验证，再同步会话并等待下载状态检查。
- 源页面保留为查看入口，提示明确区分会话同步与下载状态检查。

### 2026-11-13 · v0.21.6

- 修复跨域下载授权被 `OPTIONS` 预检响应抢先匹配，导致验证码通过后仍误报失败的问题。
- 国际站登录回跳在原超时内等待文档加载完成，避免页面稍慢就被误判为未登录。
- 授权诊断区分前置预算耗尽与后置验证码处理已启动，继续保护下载地址和账号凭据。

### 2026-11-13 · v0.21.5

- 修复封闭 Shadow DOM 中的 Cloudflare 验证组件漏检，页面可见的官方复选框可通过 CDP 定位。
- 保留来源、可见位置、超时、次数与取消检查，验证未完成时不误报成功。
- 授权复测保留脱敏的验证阶段和结果摘要，便于区分页面验证与下载接口验证失败。

### 2026-11-13 · v0.21.4

- 浏览器登录同步增加真实登录检查，匿名首页不再误报同步成功。
- ticket 登录未完成时，有限尝试官方登录确认并复用页面验证处理；手动同步也核对真实登录态，仍需登录或验证时保留失败。

### 2026-11-13 · v0.21.3

- 复测先读取网页当前配置，跳过已删除的旧配置，下载前再次核对实际选中项。
- 浏览器掉登录时使用已保存账号同步一次；预检失败不占下载额度，保留冷却与脱敏诊断。

### 2026-11-13 · v0.21.2

- 已因验证阻断的排队任务不再挡住自动复测，成功后继续原任务。
- 使用归档调度器的真实可运行状态判断空闲，保留正常归档和手动暂停的优先级。

### 2026-11-13 · v0.21.1

- 旧的“需要浏览器确认”状态由空闲后台安排有限次真实授权复测，没有待处理队列时也可恢复；成功才解除暂停，失败保留人工入口。
- 保留每日限额、请求间隔、429 冷却和手动暂停，复测预约持久保存，避免轮询和重启重复请求。

### 2026-11-13 · v0.21.0

- 页面和 API 改为在同一浏览器 profile、代理与任务页面内通过原生 `fetch` 抓取，Cloudflare 前置验证先等待再有限交互，通过后 GET 最多恢复一次。
- 默认启用已支持的 3MF 图形验证，保留 GeeTest 图标、按序点选和滑块处理；未知或失败时人工完成，共享验证时长上限且不重复点击 Download。两个自动验证开关均可显式关闭。

### 2026-10-27 · v0.20.20

- 点击“疑似同一模型”后只查看该组，核对后再手动选择合并，支持返回全部和保留筛选上下文。
- 排除导入暂存名、哈希串等造成的误分组，切换组时清空旧勾选。

### 2026-10-26 · v0.20.19

- 修复详情页点击“相关模型”后地址已变化、内容却仍显示上一模型的问题。
- 连续跳转和浏览器前进后退时按目标链接加载，避免旧模型污染缓存。

### 2026-10-23 · v0.20.18

- 修复来源模型列表加载多页后删除模型，前面的卡片消失并导致滚动位置跳动的问题。
- 删除后保留已浏览范围和相邻卡片位置，重新核对分页边界，继续加载时避免遗漏或重复。

### 2026-10-22 · v0.20.17

- 后补的本地原图自动替换生成占位封面，后台渲染保护手动封面及实例图片绑定；模型包优先采用成品图和完整模型预览。
- 自动与交互预览按模型边界取景，卡片完整显示图片，取消悬停放大裁切，兼容深浅色主题。

### 2026-10-22 · v0.20.16

- 修复文件名含 `#`、`?` 时，本地模型详情缺失下载链接的问题。
- 模型、图片、附件和模型包保留原始文件名，HTML 中的 URL 继续按查询参数和片段规则处理。

### 2026-10-21 · v0.20.15

- 本地导入暂存定期清理，保护排队、运行和可恢复任务，失败暂存按保留期回收。
- 成功及重复导入后的暂存清理失败会记录日志并重试，完成模型登记和列表校验后才回收暂存。

### 2026-10-17 · v0.20.14

- 修复本地导入失败后缺少源文件、无法重试的问题，完成元数据登记后再删除源文件。
- `3MF + README` 文件夹保留模型包和说明文件，上传任务 ID 在后台接管后保持一致。
- 模型包采用可超时回收的独立进程；修复同名旧任务误判完成，以及失败进度静默消失的问题。

### 2026-10-17 · v0.20.13

- 指纹浏览器管理接口不再继承归档任务的业务代理，修复国际区手动下载正常、自动补档却返回 HTTP 502 的问题。
- 保留国际站浏览器出网代理、登录资料与下载验证、限额规则。

### 2026-10-17 · v0.20.12

- MakerWorld 3MF 修改后可按模型 ID 并入原模型，按文件 SHA-256 去重，保留原文件、来源配置 ID 和模型资料。
- 本地版本以上传文件名区分；归档文件缺失或无法读取时，不再仅凭配置 ID 跳过上传。
- 兼容仅有实例 ID 的旧 MakerWorld 归档，正确去重和标识本地版本，自动重建旧整理索引缓存。
- 同步浏览器登录态后不再因“检测中”阻塞真实补档，验证、每日限额和重试冷却继续生效。

### 2026-09-25 · v0.20.11

- 3MF 补下载直接复用已保存资料，只处理缺失配置，任务进度不再显示图片、附件等重复等待。
- 优先复用文件直链，明确失效后每轮最多重新授权一次；传输前保存新地址，减少重复授权。
- 持续的 CF 验证页明确提示浏览器验证并暂停补下载，不再泛化为 HTTP 错误。

### 2026-09-25 · v0.20.10

- 设置页标题与右上角账号头像同排，减少顶部留白。
- 窄屏标题自动换行，保留导航和账号操作，兼容深浅色主题。

### 2026-09-24 · v0.20.9

- 设置页“容器更新”和“更新日志”在宽屏并排，手机或窄窗口自动上下排列。
- 更新按钮、状态提示及长文本适配窄栏，保持深浅色主题兼容。

### 2026-09-23 · v0.20.8

- 下载控件排除搜索标签和导航链接，修复误点后授权一直超时的问题。
- 避免下载点击中的浏览器 JavaScript 上下文错误；点击前失效控件有限重查，遮挡或禁用时不点击。
- 授权响应超时、断连或监听过期后不盲目重复点击，减少无谓授权风险，保留现有并发、限额与账号状态规则。

### 2026-09-22 · v0.20.7

- 修复手动打开指纹浏览器后被后台抓取覆盖使用时间、提前按 2 分钟回收的问题，保留原有空闲释放机制。
- 手动打开可重试处于恢复冷却中的浏览器；已恢复的浏览器正常同步，连接失败时仍限制重复自动重启。

### 2026-09-22 · v0.20.6

- 模型库后台更新只显示“有更新”，点击刷新才重新排列卡片，刷新失败保留原列表。
- 返回模型库时保留已加载页和定位，修复浏览中卡片整批跳变、多页缩回一页及浏览器后退恢复旧缓存的问题。

### 2026-09-22 · v0.20.5

- 账号入口移到右上角圆形头像，菜单收纳个人信息、主题、版本和退出登录，详情页与搜索框同排。
- 适配深浅色主题和手机布局，支持键盘操作、点击外部收起及更新提示。

### 2026-09-22 · v0.20.4

- 修复 3MF 下载误点说明正文中的 Download 链接，避免重复打开模型页和授权超时。
- 众筹模型跳过 3MF，继续归档其他资料，完成后不再进入下载子任务或待补重试。
- 已有众筹待补下次处理后移出列表；刷新不恢复旧下载地址，保留已有文件，不误报账号验证成功。

### 2026-09-22 · v0.20.3

- 同账号 3MF 授权共享随机间隔，默认 5～10 秒；多个 Worker 和两种授权入口统一控制，国区、国际站独立计时。
- 429 自动冷却，明确需要验证时暂停后续授权；点击“已验证”后恢复，保留现有并发和每日额度设置。
- 短暂文件传输故障优先复用已取得的下载地址有限重试，减少重复授权；取消文件传输前的重复等待。

### 2026-09-21 · v0.20.2

- 订阅来源后台刷新保留已加载卡片，修复加载完成后整批卡片被最后一页替换的问题；继续使用按页请求。
- 返回页面时恢复对应页码，明确指定页码时避免复用其他页的缓存。
- 新封面优先显示，接口暂时缺图时保留已有预览。

### 2026-09-16 · v0.20.1

- CloakBrowser 临时目录改用有容量上限的内存盘，减少 SSD 写入；登录资料继续持久保存。
- 自动化可见标签记录归属，中断后按标签 ID 回收，保留用户手动打开的页面。
- Worker 遇到数据库暂时不可用时保留队列并退避重试，恢复后继续处理，避免短暂拥堵导致进程退出。

### 2026-09-15 · v0.20.0

- 模型详情对齐当前 MakerWorld 的双栏图集、打印机筛选、配置浮层、分盘详情和下载菜单，适配深浅主题与手机。
- 图集可放大切换，章节导航吸顶；许可与相关模型基于本地归档，下载、收藏和打印标记继续接入 MakerHub。
- 修复嵌套说明 HTML 导致详情加载失败，以及 3MF 预览解析器选择错误；3D 静止时停止持续渲染。

### 2026-09-14 · v0.19.0

- 分组详情改为数据库分页及按需标签搜索，来源封面仅查询目标分组；保留收藏夹顺序、删除状态及本地合并建议。
- 任务摘要合并数据库读取，缓存改用修订号；本地预览持久排队并支持中断恢复，减少全目录扫描。
- 增加脱敏 CB 阶段耗时记录，下载并发和每日限额继续沿用原配置。

### 2026-09-14 · v0.18.0

- 模型标签按需搜索，分页不再返回全库标签；本地整理无变化时不写状态，进度更新也不再触发本地库整页查询。
- 本地库卡片使用数据库统计和每组 4 张预览，归档与订阅判重只读取候选索引字段，减少传输和内存占用。
- 后台刷新与订阅发现先排队再启动隔离进程，浏览器临时故障共享退避；正式归档与 3MF 下载的并发、限额不变，无需迁移历史数据。

### 2026-09-12 · v0.17.2

- 缺失 `3MF` 重试不再复用已记录下载失败的历史直链，会重新获取授权地址后再下载。
- 静态资源错误在隐去签名参数和凭证的同时，保留 HTTP 状态码或超时、连接、重定向类别，便于区分 CDN 拒绝与网络故障。
- 任务页缺失 `3MF` 操作列修复了内层容器间距和窄屏按钮重叠，重试与取消操作可正常换行。

### 2026-09-06 · v0.17.1

- 首页和设置页打开 CloakBrowser 时会先完成占位窗口导航，再断开来源页引用，修复 Chrome 因过早清空 `opener` 而拒绝跳转到指纹浏览器地址的问题；两个入口统一使用相同的安全回退逻辑。

### 2026-09-05 · v0.17.0

- MakerWorld 单模型归档、批量发现和兼容入口统一收敛到同一 Pipeline；页面、列表、评论及 `3MF` 授权等控制请求只通过 CloakBrowser，取得签名地址后的图片、附件和 `3MF` 大文件仍由普通下载器传输。
- Parser 与 Downloader 已从流程编排中拆分；浏览器、解析和静态下载错误保持明确分类与脱敏边界，成功的单 endpoint 控制请求不会重复发送。
- Scrapling 运行时实现、分支和旧日志已退场，仅保留一版 `scraping_engine` schema 与旧客户端兼容；数据库 schema、历史配置、归档数据、账号 Gate 和下载限额均未改变。

### 2026-09-05 · v0.16.26

- 自动迁移旧版本地整理容器路径，确保 Web 上传和 Worker 使用同一个持久化目录；未被后台接管的上传也会明确显示失败，不再停在 35% 后消失。CloakBrowser 短暂故障遗留的 `waiting` 状态也会自动恢复并唤醒归档队列。

### 2026-09-05 · v0.16.25

- 单个模型没有可用 `3MF` 下载操作或授权桥接临时失败时，不再把整个站点账号误报为“状态待确认”；真实页面网络错误和成功授权仍会正确更新账号状态。

### 2026-09-05 · v0.16.24

- Global profile 的代理确认结果改为跨进程短时复用；归档子进程在代理未变化时直接连接已知 CDP，避免重复查询 CloakBrowser Manager 时被间歇 `HTTP 502` 阻断。

### 2026-09-04 · v0.16.23

- Global 验证成功后，如果 Cloudflare 仍单独拦截隐藏 CDP 抓取，MakerHub 会自动使用临时正常后台页完成抓取并立即关闭；已运行的 profile 也不再被旧恢复冷却误拦。

### 2026-09-04 · v0.16.22

- Global 指纹浏览器会在首次模型抓取时自动同步 MakerHub 代理，避免旧 profile 直连中国出口后停在地区提示页；同一配置后续仍复用 CDP 快速路径。

### 2026-09-04 · v0.16.21

- `3MF` 授权会直接复用归档页面抓取已启动的 profile，不再因额外查询 Manager 状态接口而在恢复窗口内误报 `HTTP 502`。

### 2026-09-04 · v0.16.20

- `3MF` 瞬时故障重试会复用已确认 running 的 CDP 会话，避免 Manager 刚释放高负载会话时，后续重试反而被 profile 状态查询 `502` 拦下。

### 2026-09-04 · v0.16.19

- `3MF` 授权遇到 CloakBrowser 短暂 `HTTP 502` 时，会在独占浏览器操作期间按 2 秒、5 秒退避恢复，不再因 Manager 刚释放高负载会话就立即进入补档冷却。

### 2026-09-04 · v0.16.18

- 国内站和国际站的 CloakBrowser 操作改为共享同一个跨进程串行队列，避免两条 CDP 会话同时占用 Manager 时触发 `HTTP 502` 并阻断缺失 `3MF` 补档。

### 2026-09-04 · v0.16.17

- CloakBrowser profile 下次启动时会自动关闭高占用的软件 GPU 路径，保留现有登录数据和自定义参数。
- 后台抓取结束后空闲 2 分钟即停止 profile；人工登录、同步和 3MF 验证仍保留 30 分钟窗口。

### 2026-09-01 · v0.16.16

- 限制 `3MF` 检查缓存数量，长期归档时仍会定期清理 catalog、来源库和 Python 堆内存。
- Worker 超过 4 GiB、整理 daemon 超过 768 MiB 时会在可恢复机制保护下自动回收，不再无限增长并占用 Swap。

### 2026-08-28 · v0.16.15

- 本地模型包内的多个 3MF 配置会分别提取并展示各自的内嵌缩略图，不再全部复用模型包封面。
- 设置模型总封面和生成 Three.js 预览时不再覆盖其他配置图片；打开旧本地模型详情还会一次性修复历史共享引用。

### 2026-08-26 · v0.16.14

- 识别 MakerWorld `SDFL-PPO` 仅限平台打印许可，不再把官方未提供下载入口的打印配置误算为缺失 3MF。
- 这类配置不会占用下载额度或 CloakBrowser 授权队列，待补任务会继续处理后续可下载模型。

### 2026-08-26 · v0.16.13

- 缺失 3MF 自动补档按国内站、国际站各保留 1 个浏览器任务，避免并发任务争抢同一个 profile。
- 3MF 真实点击授权优先于普通页面抓取；临时 `5xx/CDP` 故障会受控重试一次，下载按钮也能按多种页面信号识别。

### 2026-08-26 · v0.16.12

- 修复模型元数据页偶发 Cloudflare 页面被错误升级为整个账号需要验证的问题；只有实际 3MF 授权结果才能关闭下载 gate。
- CloakBrowser 隐藏抓取仅加载主文档，并为 CDP 正文启用受控持久缓存，避免 `Network.getResponseBody` 因 inspector cache 驱逐而反复失败。

### 2026-08-25 · v0.16.11

- 归档队列空闲且账号 gate 正常时自动分批重试历史缺失 3MF，不再需要反复手动点击“全部重试”。
- 自动补档按模型去重并沿用并发、每日上限与验证保护；失败后进入 15 分钟冷却，避免无效重复请求。

### 2026-08-25 · v0.16.10

- 源端刷新批次之间改为 1 小时冷却，避免剩余模型连续追赶时让 Worker 和 CloakBrowser 长时间满负载运行。
- 源端刷新选出当前批次后立即释放整库模型快照；本地整理器空闲时也清理 catalog 缓存，降低长时间运行后的内存占用。

### 2026-08-24 · v0.16.9

- 大型 3MF 元数据改为受限流式解析，不再把完整模型网格 XML 一次性解压进 Worker 内存。
- 文件名已精确匹配时跳过内部解析；源端刷新与本地整理共用同一安全路径，降低内存和 CPU 峰值。

### 2026-08-24 · v0.16.8

- 高频 MakerWorld 抓取优先直连已关联 profile 的 CDP，失败时才检查并自动启动 profile，避免 Manager 慢查询把页面抓取拖到数分钟。
- 同平台并发任务只同步一次浏览器登录态；CloakBrowser 临时故障会有限退避重试，不再直接进入最近失败或误报需要重新登录。

### 2026-08-23 · v0.16.7

- 修复新版浏览器确认提示未被底层恢复逻辑识别的问题；gate 开放后会真正放行 1 个 3MF 探测任务。
- 人工暂停和每日上限任务仍保持暂停，不会批量恢复或额外消耗下载次数。

### 2026-08-23 · v0.16.6

- gate 已开放时会自动恢复 1 个遗留的浏览器确认任务进行真实下载探测；MakerWorld 再次要求验证时重新暂停，不会一次放行整批任务。
- 纯暂停归档队列不再卡住定时订阅和源端刷新；真正排队或运行中的归档任务仍会优先执行。

### 2026-08-18 · v0.16.5

- 修复 App 已打开 3MF gate、独立 Worker 却仍等待旧的 10 分钟队列退避，导致“已验证”后归档没有立即恢复的问题。
- Worker 现在监听两个站点的 gate 变化，并在下一次轮询中取消退避、重新领取任务。

### 2026-08-17 · v0.16.4

- 首页“已验证”会立即打开站点 3MF gate 并恢复归档，后台继续逐项复核，不再停在“检测中”。
- 单个实例验证失败只保留该实例；两个不同实例连续失败时才暂停整站，避免一个异常实例阻塞全部任务。
- 任意真实 3MF 授权成功都会维持 gate 打开；无探测任务时，账号检测成功也会结束遗留的未知状态。

### 2026-08-08 · v0.16.3

- 指纹浏览器实际未登录时，设置页和归档队列统一显示需要重新登录，不再同时出现“可归档”和“尚未登录”。
- 对应平台的新任务会留在队列等待，不再逐条失败；其他平台继续归档。
- 浏览器重新登录并同步后会重新检测状态并立即唤醒队列，即使 token 没有变化也能恢复。
- 平台返回每日下载上限后会从首次报限起保护 24 小时；手动重试不会清除保护或重置计数。
- 元数据完成与 3MF 下载完成分别记录，日志会区分授权尝试、授权成功、实际新增和已有 3MF。

### 2026-08-07 · v0.16.2

- 修复 MakerWorld 国区真实坐标点选验证码被误判为滑块的问题。
- 本地 OpenCV 会识别目标序列和背景中的多个位置，并按目标顺序点击后确认；验证码截图不会上传或持久化。
- 识别结果不完整、置信度不足或页面发生变化时立即转人工验证，不会盲点、重复确认或把账号误报为退出登录。

### 2026-08-07 · v0.16.1

- 过期的 3MF 每日下载上限任务会在平台 gate 恢复后自动继续，不再永久停在“已暂停”。
- 国内站和国际站每次各只放行 1 个真实 3MF 探测，成功后再逐个继续；当前限额、真实验证和手动暂停不会被误恢复。

### 2026-08-07 · v0.16.0

- 新增可选的 3MF 自动验证：国内站尝试图标点击和滑块，国际站 Turnstile 等待浏览器原生响应后最多点击一个可见复选框；`MAKERHUB_AUTO_VERIFY_3MF` 默认关闭。
- 单个挑战最多 2 次，只有挑战内容变化后才会再次尝试；每个归档任务只点击一次 3MF 授权，未完成时保留人工回退。
- 容器包含 OpenCV 本地视觉依赖，带来一定镜像体积代价，但不上传或持久化验证图片、令牌和登录信息。

### 2026-08-06 · v0.15.23

- 暂停或验证受阻的归档队列改用空闲轮询，并阻止定时订阅继续扩大积压；手动同步和登录态修复仍可运行。
- Worker 和本地整理进程会在空闲时释放大型内存缓存；Worker 完全无活跃任务且 RSS 超过阈值时自动重启回收内存。
- CloakBrowser Manager 保持运行，国内站和国际站 profile 连续空闲 30 分钟后自动停止，下次使用时自动启动。

### 2026-08-03 · v0.15.22

- 模型元数据变化或删除时只增量修复对应数据库索引，不再清空全库，首页模型总数保持稳定。
- 修复失败按文件签名短暂防抖，文件修正后可立即重试，避免页面轮询反复提交相同任务。

### 2026-08-03 · v0.15.21

- 修复缺失 3MF 探测遇到已下架或私有模型时归档 Worker 线程退出的问题；终止任务会正常完成并继续下一条探测。
- Worker 启动时会立即恢复 gate 已打开的遗留暂停任务，不再受 10 分钟维护冷却影响。

### 2026-08-03 · v0.15.20

- 修复跨版本旧批次在归档队列繁忙时仍显示“运行中 / 恢复中”的问题；周期检查会将核心状态和源端任务卡统一校正为“已暂停”并保留最新进度。
- 旧版本遗留的“正在检测 3MF 下载权限”暂停队列会在账号 gate 已打开后自动恢复 1 条探测任务，不再永久停在排队状态。

### 2026-08-03 · v0.15.19

- 修复源端刷新绕过归档队列背压的问题；归档任务存在时不会继续启动或派发刷新模型。
- 新批次和恢复批次会正确显示为“已暂停”并保留完成进度，归档队列清空后从原批次继续，不再误报完成或重复刷新。

### 2026-08-03 · v0.15.18

- 修复 Cookie 更新后 3MF 权限一直停在“检测中”的问题；系统现在只执行一个真实下载探测，成功后自动恢复同平台归档队列。
- 普通 CDP 超时不再重启共享指纹浏览器 profile，避免浏览器频繁关闭、标签任务中断和登录态反复失效。
- 源端刷新产生归档任务后会暂停继续派发并在队列清空后续跑；大评论集和资源比较改为固定大小摘要，降低 Worker 内存与 CPU 峰值。

### 2026-08-02 · v0.15.17

- “打开指纹浏览器”改为立即返回 Manager 地址，profile 启动和 MakerWorld 登录页导航在后台执行，不再因等待归档 Worker 释放浏览器锁而被反向代理误报 `504`。
- 同一平台的重复打开请求会复用正在执行的后台任务；启动成功后继续沿用自动登录态同步，真实启动故障仍会写回账号状态和业务日志。

### 2026-08-01 · v0.15.16

- 修复旧版本遗留的浏览器登录态同步暂停任务无法自动恢复的问题；3MF gate 已打开时，Worker 启动会自动恢复一个探测任务，避免重复消耗下载额度。

### 2026-08-01 · v0.15.15

- 修复浏览器登录态同步和账号配置更新并发时，旧同步结果被误判为 profile 切换、页面错误提示“需要重新登录”的问题。
- 归档任务会自动改用已保存的最新浏览器登录态；真实浏览器未登录和实际验证要求仍会保留原有提示。

### 2026-07-31 · v0.15.14

- 设置页账号卡与首页统一使用账号健康状态和 3MF gate 作为归档结论，不再让过期的浏览器过程状态覆盖“可归档”等真实状态。
- 指纹浏览器恢复后，即使有效登录 Cookie 没有变化，也会清理旧的“等待登录 / 需要确认”提示并写回“浏览器已同步”；缺少登录 token 时不会误报同步成功。

### 2026-07-31 · v0.15.13

- Global 指纹浏览器 profile 会复用 MakerHub 的 HTTP/HTTPS 代理；新建 profile 和每次启动前都会校验该配置。
- 代理变更时，系统会先停止 Global profile、写入新代理并重新启动，避免浏览器继续使用旧的直连网络；国内 profile 保持用户原有设置并直连。

### 2026-07-31 · v0.15.12

- 修复首页轻量归档队列查询在 Postgres 下将 MakerWorld URL 的 `%` 误判为 SQL 参数，导致接口返回 `500` 并让卡片错误显示为全零的问题。
- 原有订阅、归档任务、本地库与源端刷新数据未被修改；修复后首页会重新读取原持久化数据。

### 2026-07-31 · v0.15.11

- 首页账号状态会识别仍在归档队列中等待浏览器验证的 3MF 任务，不再在这类任务存在时笼统显示“可归档”。
- 完成浏览器验证后可直接点击“已验证，继续归档”；系统只恢复一个受阻 3MF 探测任务，确认成功后再按既有流程继续，避免定时 Cookie 检测造成无谓下载。

### 2026-07-30 · v0.15.10

- 指纹浏览器启动、Xvnc 或 CDP 发生瞬时故障后，同一 profile 会进入跨 App/Worker 的冷却期；自动归档、同步和抓取请求直接短路，不再持续重复启动。
- Worker 会复用 2 分钟内已同步的浏览器登录态，不再为每个归档子任务重复读取一次 profile。
- 用户打开浏览器后的自动同步首次遇到浏览器服务不可用即停止轮询，并明确保留“服务暂时不可用”状态，不会误提示重新登录。

### 2026-07-30 · v0.15.9

- MakerWorld 返回“今日下载次数已达到上限”、`daily quota` 等限额文案时，会优先识别为平台每日上限，即使上游状态码或字段同时表现为浏览器验证。
- 每日上限会立即写入对应站点的 3MF 限额守卫，暂停当天后续 3MF 重试，并让首页账号卡显示“今日下载受限”。
- 从指纹浏览器同步 Cookie 不再覆盖当天已经确认的每日上限状态，避免卡片退回“检测中”。

### 2026-07-30 · v0.15.8

- 首页已关联指纹浏览器的账号卡现在会启动对应 profile 并自动进入 MakerWorld 登录页，与设置页“打开浏览器”使用同一流程；未关联账号继续打开官网。
- 点击时预开浏览器窗口，等待后端启动 profile 后再跳转，避免异步操作被浏览器拦截。

### 2026-07-29 · v0.15.7

- 关注收藏夹同步改为读取 MakerWorld 当前的 `collections/likes` 页面，并以页面实际可访问总数为准，不再因旧接口与过期统计显示“0 已同步”。
- 订阅来源卡在新快照生成前继续显示上一张有效图片；每个订阅归档批次完成后立即重建对应四宫格，不再等到下次同步或 App 重启。

### 2026-07-28 · v0.15.6

- 兼容 CloakBrowser 将隐藏 target 暴露为 `other` 类型的行为：API 抓取直接通过原始 CDP 完成，不再要求 Puppeteer 将隐藏 target 转换为 `Page`。
- `3MF` 真实点击使用后台 page target，并继续按 `targetId` 强制回收；DSM 实测国内站 API 返回 `200`，请求结束后没有残留 API target。

更早版本的完整说明见 [CHANGELOG.md](CHANGELOG.md)。

</details>
