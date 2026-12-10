# MakerHub v1 阶段 10：切换（Cutover）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 `v1` 分支上删除 v0 代码、把 `*.v1` 部署文件改为正式名、把版本升到 `1.0.0` 并同步 CI / README / CHANGELOG / 文档，跑通全量测试与镜像构建，完成全分支评审，停在「本地提交 + 发版前检查」，推送与发版等待用户明确指示。

**Architecture:** 配合总计划 00-master 执行（[2026-12-10-makerhub-v1-00-master.md](2026-12-10-makerhub-v1-00-master.md)：目录结构与跨阶段接口 A–F 已锁定）。本阶段几乎不写业务代码：唯一新增运行期代码是 `makerhub/core/deploy_guard.py`（防止 v1 镜像被旧 v0 compose 拉起后写进旧库或容器层）；其余是删除、改名、配置与文档。原 v0 `tests/test_release_contract.py` 中的发布契约按新路径移植到 `makerhub/tests/release/`（拆成多个 ≤800 行的文件），作为 CI、Compose、Dockerfile、版本、README、文档的守护测试。

**Tech Stack:** Python 3.12、pytest、PyYAML（解析 workflow/compose）、FastAPI；Node 20、Vue 3 + Vite、vitest；Docker / Docker Compose；GitHub Actions；GHCR。

**Spec:** [docs/superpowers/specs/2026-12-10-makerhub-v1-rewrite-design.md](../specs/2026-12-10-makerhub-v1-rewrite-design.md)

## Global Constraints

- 目标版本 `v1.0.0`（major，不兼容升级 + 一次性迁移）；基线 `v0.23.5`（`main@21c3ce3`）。
- 部署形态不变：NAS 上 Docker Compose，`app` / `worker` / `postgres` / `cloakbrowser` 四个容器，镜像 `ghcr.io/s450586793/makerhub`，`restart: unless-stopped`。
- 数据卷新增 `/app/library`（新数据根）；迁移期间同时挂载旧 `/app/data`（只读）；DSN 改为 `makerhub_v1` 库。
- 镜像 tag：`v1` 分支产出 `:v1-beta`，正式发版 `:v1.0.0` 并更新 `:latest`。
- 网页一键更新（`self_update.py`）删除，改为文档化的 `docker compose pull && docker compose up -d`，可选 Watchtower。
- 反目标：任何自动解验证码 / 自动点击人机验证；把失败兜底成「服务不可用」；业务代码中 `if platform == "cn" / "global"` 分支；新增 JSON blob 运行状态。
- 单文件 ≤ 800 行（含测试文件）。
- 敏感信息（Cookie、Token、分享码、签名 URL、公网地址）不得写入明文日志。
- 发版规则遵循 `AGENTS.md`：只有用户明确要求才推 GitHub；推送 `v1.0.0` 视为发版（`main` 之后推 annotated tag `v1.0.0` → 等 Actions → 校验 GitHub Release 与 `ghcr.io/s450586793/makerhub:v1.0.0`）。**本计划不执行任何 `git push`。**
- `v1.0.0` 发版前必须在 NAS 真实数据上完成一次 `--dry-run` 与一次完整迁移验收（用户执行，见 Task 11 的「待用户明确指示」）。
- README 更新记录只直接展示最近三条，旧的放入折叠区 `<details><summary>历史版本</summary>`。
- Commit 信息中文，格式 `类型: 描述`；每个任务结束各自 commit（主控若统一提交，按任务顺序保留这些 commit 粒度）。
- 运行命令：后端 `.venv-v1/bin/pytest makerhub -q`；前端 `npm --prefix webui test`；构建 `npm --prefix webui run build`。

## Review Focus

- **v0 用户照旧 `docker compose pull` 拉到 v1 `:latest`**（旧 compose：DSN 指向 v0 库 `makerhub`，未挂 `/app/library`）：v1 必须拒绝启动并提示 `docs/MIGRATION.md`，绝不在旧库建表、绝不把数据写进容器可写层 → Task 1 `test_rejects_v0_database`、`test_rejects_unmounted_library_in_container`、`test_entrypoint_runs_check_before_migrations`。
- **删掉 `app/`、`tests/` 后 v1 悄悄依赖旧路径**（解析器夹具放在 `tests/fixtures`、README logo 在 `app/static/img`、Node 脚本从 `app/services` 引用）：测试与运行期都不得引用 v0 路径 → Task 2 `test_v1_sources_do_not_reference_v0_paths`、Task 8 `test_relative_links_resolve`。
- **版本源不一致导致 tag 发版 job 失败**（`VERSION`、`webui/package.json`、`webui/package-lock.json` 两处、README「当前版本」、CHANGELOG 顶部条目）→ Task 5、Task 6、Task 7 的一致性测试。
- **文档残留已删除功能**（网页一键更新、挂载 `docker.sock`、`MAKERHUB_AUTO_VERIFY_*` 自动验证开关）：用户照做会开放宿主机高权限或期待不存在的功能 → Task 7 `test_readme_has_no_removed_features`、Task 8 `test_docs_have_no_v0_leftovers`。
- **镜像缺 `webui/dist` 或 Node 桥接脚本**（`makerhub/browser/node/*.mjs`、`makerhub/local_import/node/*.mjs`）：容器能启动但 3MF 授权/封面渲染在运行时才失败 → Task 4 CI 冒烟断言、Task 10 本地镜像冒烟。

---

## 文件结构

| 路径 | 动作 | 职责 |
|---|---|---|
| `makerhub/core/deploy_guard.py` | 新建 | 启动前部署校验（拒绝 v0 库 / 未挂载数据根） |
| `makerhub/__main__.py` | 修改 | 新增 `check-deploy` 子命令 |
| `docker/entrypoint-v1.sh` | 修改 | 迁移/启动前先执行 `check-deploy` |
| `makerhub/tests/core/test_deploy_guard.py` | 新建 | Task 1 测试 |
| `makerhub/tests/release/conftest.py` | 新建 | `repo_root` 夹具、读文件/YAML 小工具 |
| `makerhub/tests/release/test_repo_layout.py` | 新建 | v0 路径已删除、改名完成、无旧路径引用 |
| `makerhub/tests/release/test_compose_docker.py` | 新建 | compose / Dockerfile / requirements / ignore 文件契约 |
| `makerhub/tests/release/test_ci_workflow.py` | 新建 | `.github/workflows/docker.yml` 契约 |
| `makerhub/tests/release/test_release_version.py` | 新建 | `scripts/check_release_version.py` 与版本一致性 |
| `makerhub/tests/release/test_readme_changelog.py` | 新建 | README / CHANGELOG / `.env.example` 契约 |
| `makerhub/tests/release/test_docs.py` | 新建 | docs、AGENTS.md、CLAUDE.md 无 v0 残留，链接可达 |
| `makerhub/tests/release/test_codebase_rules.py` | 新建 | 全分支规则守护（行数、站点分支、自动验证、self_update、JSON blob） |
| `app/`、`frontend/`、`tests/`、`docker/entrypoint.sh` | 删除 | v0 代码 |
| `scripts/check_runtime_engine_flows.sh`、`scripts/check_runtime_pressure.sh`、`scripts/makerhub_monitor.py` | 删除 | v0 运行时工具 |
| `Dockerfile.v1`→`Dockerfile`、`compose.v1.yaml`→`compose.yaml`、`requirements-v1.txt`→`requirements.txt`、`requirements-v1-dev.txt`→`requirements-dev.txt` | 改名（覆盖 v0 同名文件） | 正式部署文件 |
| `.dockerignore`、`.gitignore`、`.env.example` | 修改 | 适配 `webui/`、去掉自动验证开关 |
| `.github/workflows/docker.yml` | 修改 | 适配新路径；合并阶段 01 的 v1 workflow（若独立存在则删除之） |
| `scripts/check_release_version.py` | 修改 | 版本源改为 `webui/` |
| `VERSION`、`webui/package.json`、`webui/package-lock.json`、`CHANGELOG.md` | 修改 | `1.0.0` |
| `README.md` | 修改 | 版本、compose 区块、更新方式、v0 升级、更新记录 |
| `docs/assets/makerhub-logo.png` | 移入 | 原 `app/static/img/makerhub-logo.png` |
| `docs/ARCHITECTURE.md`、`docs/MODULES.md`、`docs/UI_DESIGN_SYSTEM.md`、`docs/MIGRATION.md`、`AGENTS.md`、`CLAUDE.md` | 修改 | v1 结构与路径 |
| `docs/modules/`、`docs/NEW_VERSION_DATA_MODEL_AND_MIGRATION.md` | 删除 | v0 模块文档（含 self_update / 部署更新说明） |
| `docs/superpowers/reviews/2026-12-10-makerhub-v1-branch-review.md` | 新建 | Task 11 全分支评审记录 |

`docs/superpowers/`（历史计划与设计）不改、不纳入「无 v0 残留」扫描。`videos/`、`pelican-on-a-bicycle.svg`、`docs/ios-makerhub-shortcut.md`、`docs/makerhub-ios-shortcut-template.json`、`docs/推送到 MakerHub.shortcut` 保留不动（快捷指令接口兼容）。

本阶段没有新增前端组件；前端只涉及 `webui/package.json` 版本号与全量 vitest / build 回归。

---

### Task 1: 部署守卫——v1 镜像被旧 compose 拉起时拒绝启动

**Files:**
- Create: `makerhub/core/deploy_guard.py`
- Modify: `makerhub/__main__.py`（新增 `check-deploy` 子命令）
- Modify: `docker/entrypoint-v1.sh`（最先执行 `python -m makerhub check-deploy`）
- Test: `makerhub/tests/core/test_deploy_guard.py`

**Interfaces:**
- Consumes: `MakerHubError`（接口 A，`code/message/detail/http_status`）、`get_settings()`、`get_engine()`；阶段 01 `makerhub/tests/conftest.py` 中的 Postgres 引擎夹具（执行前 `grep -n "def " makerhub/tests/conftest.py` 确认名字，下文记作 `pg_engine`）。
- Produces（core 模块内部新增，仅 `makerhub/__main__.py` 调用）:
  - `class DeploymentMismatch(MakerHubError)`：`code = "deployment_mismatch"`，`http_status = 500`，`detail = {"reason": "v0_database" | "library_not_mounted", "doc": "docs/MIGRATION.md"}`
  - `def assert_v1_deployment(*, library_dir: Path, engine: Engine, in_container: bool | None = None) -> None`
  - `makerhub/__main__.py`: `def main(argv: list[str] | None = None) -> int`，子命令 `check-deploy`：通过返回 0，`DeploymentMismatch` 时把 `code` 与 `message` 打到 stderr 并返回 2。

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/core/test_deploy_guard.py
import pytest
from pathlib import Path
from sqlalchemy import text
from makerhub.core import deploy_guard
from makerhub.core.deploy_guard import DeploymentMismatch, assert_v1_deployment

REPO = Path(__file__).resolve().parents[3]

@pytest.fixture
def v0_table(pg_engine):
    with pg_engine.begin() as c:
        c.execute(text("CREATE TABLE makerhub_json_state (key text primary key, value jsonb)"))
    yield
    with pg_engine.begin() as c:
        c.execute(text("DROP TABLE makerhub_json_state"))

def test_rejects_v0_database(pg_engine, v0_table, tmp_path):
    with pytest.raises(DeploymentMismatch) as exc:
        assert_v1_deployment(library_dir=tmp_path, engine=pg_engine, in_container=False)
    assert exc.value.code == "deployment_mismatch"
    assert exc.value.detail == {"reason": "v0_database", "doc": "docs/MIGRATION.md"}
    assert "docs/MIGRATION.md" in exc.value.message

def test_rejects_unmounted_library_in_container(pg_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(deploy_guard.os.path, "ismount", lambda p: False)
    with pytest.raises(DeploymentMismatch) as exc:
        assert_v1_deployment(library_dir=tmp_path, engine=pg_engine, in_container=True)
    assert exc.value.detail["reason"] == "library_not_mounted"
    assert str(tmp_path) in exc.value.message

def test_allows_unmounted_library_outside_container(pg_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(deploy_guard.os.path, "ismount", lambda p: False)
    assert assert_v1_deployment(library_dir=tmp_path, engine=pg_engine, in_container=False) is None

def test_passes_on_clean_v1_deployment(pg_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(deploy_guard.os.path, "ismount", lambda p: True)
    assert assert_v1_deployment(library_dir=tmp_path, engine=pg_engine, in_container=True) is None

def test_cli_check_deploy_exits_2_on_mismatch(monkeypatch, capsys):
    from makerhub import __main__ as cli
    def boom(**_):
        raise DeploymentMismatch("检测到 v0 数据库，请按 docs/MIGRATION.md 迁移",
                                 detail={"reason": "v0_database", "doc": "docs/MIGRATION.md"})
    monkeypatch.setattr(cli, "assert_v1_deployment", boom)
    assert cli.main(["check-deploy"]) == 2
    assert "deployment_mismatch" in capsys.readouterr().err

def test_entrypoint_runs_check_before_migrations():
    script = (REPO / "docker/entrypoint-v1.sh").read_text(encoding="utf-8")
    check = script.index("python -m makerhub check-deploy")
    for later in ("alembic", "python -m makerhub app", "python -m makerhub worker"):
        if later in script:
            assert check < script.index(later)
```

`DeploymentMismatch(message, detail=...)` 的构造参数按阶段 01 `MakerHubError.__init__` 的实际签名写；若不同，调整测试中这一处构造调用即可。

- [ ] **Step 2: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/core/test_deploy_guard.py -v`
Expected: FAIL，`ModuleNotFoundError: makerhub.core.deploy_guard`

- [ ] **Step 3: 实现 `assert_v1_deployment(*, library_dir: Path, engine: Engine, in_container: bool | None = None) -> None`**

- 先查库：`sqlalchemy.inspect(engine).has_table("makerhub_json_state")` 为真 → `reason="v0_database"`，message：`当前数据库是 v0 MakerHub 的库，v1 不能直接使用。请按 docs/MIGRATION.md 迁移到 makerhub_v1 库。`
- 再查挂载：`in_container is None` 时取 `Path("/.dockerenv").exists()`；`in_container and not os.path.ismount(library_dir)` → `reason="library_not_mounted"`，message 包含 `library_dir` 并提示「compose 中需把数据根挂载到 /app/library，见 docs/MIGRATION.md」。
- 守卫只读，不建表、不写文件。
- `__main__.py` 的 `check-deploy` 以 `get_settings().library_dir` 与 `get_engine()` 调用；`app` / `worker` 子命令本身不重复调用（由 entrypoint 保证顺序）。若阶段 01 的 `main` 不接受 `argv`，改为接受 `argv: list[str] | None = None`，`None` 时读 `sys.argv[1:]`。
- `docker/entrypoint-v1.sh` 在任何 `alembic upgrade` 与进程启动之前插入 `python -m makerhub check-deploy`（`set -e` 下失败即退出）。`migrate` 子命令路径不加守卫（迁移脚本需要读取 v0 库）。

- [ ] **Step 4: 运行看通过**

Run: `.venv-v1/bin/pytest makerhub/tests/core/test_deploy_guard.py -v`
Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
git add makerhub/core/deploy_guard.py makerhub/__main__.py docker/entrypoint-v1.sh makerhub/tests/core/test_deploy_guard.py
git commit -m "feat: 启动前拒绝 v0 数据库与未挂载的数据根"
```

---

### Task 2: 删除 v0 代码并迁出仍需的资源

**Files:**
- Create: `makerhub/tests/release/conftest.py`、`makerhub/tests/release/test_repo_layout.py`（若阶段 01 约定测试目录需要 `__init__.py`，一并创建）
- Move: `app/static/img/makerhub-logo.png` → `docs/assets/makerhub-logo.png`
- Delete: `app/`、`frontend/`、`tests/`、`docker/entrypoint.sh`、`scripts/check_runtime_engine_flows.sh`、`scripts/check_runtime_pressure.sh`、`scripts/makerhub_monitor.py`
- Modify: `README.md` 第 2 行 logo 路径（只改这一处，其余 README 在 Task 7）

**Interfaces:**
- Consumes: 无
- Produces（供 Task 3–9 的 release 测试使用，定义在 `makerhub/tests/release/conftest.py`）:
  - fixture `repo_root() -> Path`：`Path(__file__).resolve().parents[3]`；若其下没有 `VERSION` 文件则 `pytest.skip("not a repository checkout")`
  - `def read_text(root: Path, rel: str) -> str`（UTF-8）
  - `def load_yaml(root: Path, rel: str) -> dict`（`yaml.safe_load`）
  - `def iter_files(root: Path, rels: tuple[str, ...], suffixes: tuple[str, ...]) -> Iterator[Path]`：递归，跳过 `node_modules`、`dist`、`__pycache__`、`.venv*`

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/release/test_repo_layout.py
import re
from .conftest import iter_files

V0_PATHS = ("app", "frontend", "tests", "docker/entrypoint.sh",
            "scripts/check_runtime_engine_flows.sh", "scripts/check_runtime_pressure.sh",
            "scripts/makerhub_monitor.py")
V0_REF = re.compile(r"(?<![\w./-])(app/(static|services|api|core|main)|frontend/|tests/fixtures|from app\.|import app\b)")

def test_v0_paths_removed(repo_root):
    assert [p for p in V0_PATHS if (repo_root / p).exists()] == []

def test_logo_moved(repo_root):
    assert (repo_root / "docs/assets/makerhub-logo.png").is_file()

def test_v1_sources_do_not_reference_v0_paths(repo_root):
    hits = []
    for f in iter_files(repo_root, ("makerhub", "webui/src", "webui/vite.config.js", "scripts", "docker"),
                        (".py", ".js", ".mjs", ".vue", ".sh", ".json")):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if V0_REF.search(line) and "test_repo_layout.py" not in f.name:
                hits.append(f"{f.relative_to(repo_root)}:{n}: {line.strip()}")
    assert hits == []
```

`makerhub/migration/` 读取的是 v0 **数据目录**（`/app/data`）与 v0 库，不是 v0 源码；若扫描误报 `/app/data` 之类的数据路径，收紧正则而不是加白名单文件。

- [ ] **Step 2: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/release/test_repo_layout.py -v`
Expected: FAIL，`test_v0_paths_removed` 列出全部 7 个路径，`test_logo_moved` 失败；`test_v1_sources_do_not_reference_v0_paths` 若列出命中行，说明 v1 代码仍依赖 v0（例如阶段 4 解析器测试读 `tests/fixtures/...`），先把被引用的夹具复制到 `makerhub/tests/<module>/fixtures/` 并改路径。

- [ ] **Step 3: 执行删除与迁移**

```bash
mkdir -p docs/assets
git mv app/static/img/makerhub-logo.png docs/assets/makerhub-logo.png
git rm -r -q app frontend tests docker/entrypoint.sh \
  scripts/check_runtime_engine_flows.sh scripts/check_runtime_pressure.sh scripts/makerhub_monitor.py
rm -rf frontend/node_modules frontend/dist app tests   # 清掉未跟踪残留（__pycache__ 等）
sed -i 's#app/static/img/makerhub-logo.png#docs/assets/makerhub-logo.png#' README.md
```

- [ ] **Step 4: 运行看通过，并确认 v1 全量未受影响**

Run: `.venv-v1/bin/pytest makerhub/tests/release/test_repo_layout.py -v && .venv-v1/bin/pytest makerhub -q && npm --prefix webui test`
Expected: release 3 passed；后端与前端全量 PASS（数量与删除前一致）。

- [ ] **Step 5: Commit**

```bash
git add -u
git add docs/assets README.md makerhub/tests/release
git commit -m "chore: 删除 v0 代码与运行时脚本"
```

---

### Task 3: 部署文件改为正式名并修正所有引用

**Files:**
- Rename（覆盖 v0 同名文件）: `Dockerfile.v1`→`Dockerfile`、`compose.v1.yaml`→`compose.yaml`、`requirements-v1.txt`→`requirements.txt`、`requirements-v1-dev.txt`→`requirements-dev.txt`
- Modify: `Dockerfile`（内部 `COPY requirements-v1.txt` 等引用）、`requirements-dev.txt`（`-r requirements.txt`，并确保含 `PyYAML`）、`.dockerignore`、`.gitignore`、`.env.example`、`docs/MIGRATION.md`、`README.md`（仅「从 v0.x 升级」章节内的文件名）、`makerhub/`、`webui/`、`scripts/` 中引用旧文件名之处
- Test: `makerhub/tests/release/test_compose_docker.py`；`test_repo_layout.py` 追加一个测试

**Interfaces:**
- Consumes: Task 2 `repo_root`、`read_text`、`load_yaml`、`iter_files`
- Produces: 正式文件名 `Dockerfile`、`compose.yaml`、`requirements.txt`、`requirements-dev.txt`（Task 4 CI、Task 7 README、Task 10 构建使用）

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/release/test_compose_docker.py
import re
from .conftest import load_yaml, read_text

SERVICES = {"makerhub-app", "makerhub-worker", "makerhub-postgres", "cloakbrowser"}

def patterns(root, rel):
    return {l.strip().rstrip("/") for l in read_text(root, rel).splitlines()
            if l.strip() and not l.lstrip().startswith("#")}

def test_compose_has_four_services_restart_and_image(repo_root):
    services = load_yaml(repo_root, "compose.yaml")["services"]
    assert set(services) == SERVICES
    for name, svc in services.items():
        assert svc["restart"] == "unless-stopped", name
        assert svc["logging"]["driver"] == "local"
    for name in ("makerhub-app", "makerhub-worker"):
        assert services[name]["image"] == "ghcr.io/s450586793/makerhub:latest"

def test_compose_uses_v1_database_and_library_mount(repo_root):
    services = load_yaml(repo_root, "compose.yaml")["services"]
    for name in ("makerhub-app", "makerhub-worker"):
        env, vols = services[name]["environment"], services[name]["volumes"]
        assert env["MAKERHUB_DATABASE_URL"].endswith("/makerhub_v1")
        assert any(v.split(":")[-1] == "/app/library" or ":/app/library" in v for v in vols)
        assert all(v.endswith(":ro") for v in vols if ":/app/data" in v)

def test_compose_has_no_removed_features(repo_root):
    text = read_text(repo_root, "compose.yaml")
    for banned in ("docker.sock", "MAKERHUB_AUTO_VERIFY", "MAKERHUB_ENTRYPOINT", "MAKERHUB_BACKGROUND_TASKS"):
        assert banned not in text

def test_dockerfile_builds_v1(repo_root):
    df = read_text(repo_root, "Dockerfile")
    assert "python:3.12" in df
    assert "COPY requirements.txt" in df
    assert "COPY makerhub" in df and "webui" in df
    assert "COPY compose.yaml ./compose.yaml" in df
    for banned in ("COPY app", "frontend", "requirements-v1"):
        assert banned not in df, banned
    assert not re.search(r"docker/entrypoint\.sh\b", df)
    assert "docker/entrypoint-v1.sh" in df

def test_requirements_have_no_vision_stack(repo_root):
    for rel in ("requirements.txt", "requirements-dev.txt"):
        assert "opencv" not in read_text(repo_root, rel).lower(), rel
    assert read_text(repo_root, "requirements-dev.txt").splitlines()[0].strip() == "-r requirements.txt"
    assert "pyyaml" in read_text(repo_root, "requirements-dev.txt").lower()

def test_dockerignore_excludes_non_build_content(repo_root):
    expected = {".env", ".env.*", ".git", ".venv", ".venv-v1", "venv", "**/node_modules", "webui/dist",
                ".workflow", ".superpowers", ".worktrees", "config", "data", "logs", "state",
                "archive", "local", "library", "docs", "makerhub/tests", "videos/**/output"}
    got = patterns(repo_root, ".dockerignore")
    assert expected <= got, expected - got
    assert not {"frontend/dist", "tests"} & got

def test_gitignore_covers_webui_and_venv(repo_root):
    got = patterns(repo_root, ".gitignore")
    assert {"webui/node_modules", "webui/dist", ".venv-v1"} <= got
    assert not {"frontend/node_modules", "frontend/dist"} & got
```

在 `test_repo_layout.py` 追加：

```python
V1_SUFFIX = ("Dockerfile.v1", "compose.v1.yaml", "requirements-v1")

def test_renamed_files_and_no_v1_suffixed_references(repo_root):
    for rel in ("Dockerfile", "compose.yaml", "requirements.txt", "requirements-dev.txt"):
        assert (repo_root / rel).is_file()
    for rel in ("Dockerfile.v1", "compose.v1.yaml", "requirements-v1.txt", "requirements-v1-dev.txt"):
        assert not (repo_root / rel).exists()
    files = list(iter_files(repo_root, ("makerhub", "webui/src", "scripts", "docker", ".github", "docs"),
                            (".py", ".js", ".mjs", ".vue", ".sh", ".yml", ".yaml", ".md")))
    files += [repo_root / p for p in ("Dockerfile", "README.md", ".env.example", "requirements-dev.txt")]
    hits = [str(f.relative_to(repo_root)) for f in files
            if "docs/superpowers" not in f.as_posix() and f.name != "test_repo_layout.py"
            and any(s in f.read_text(encoding="utf-8") for s in V1_SUFFIX)]
    assert hits == []
```

- [ ] **Step 2: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/release/test_compose_docker.py makerhub/tests/release/test_repo_layout.py -v`
Expected: FAIL（`compose.yaml` 仍是 v0：服务含 `MAKERHUB_AUTO_VERIFY`、DSN 为 `/makerhub`；`Dockerfile.v1` 仍存在）

- [ ] **Step 3: 改名与修正引用**

```bash
git rm -q Dockerfile compose.yaml requirements.txt
git mv Dockerfile.v1 Dockerfile
git mv compose.v1.yaml compose.yaml
git mv requirements-v1.txt requirements.txt
git mv requirements-v1-dev.txt requirements-dev.txt
grep -rln "Dockerfile.v1\|compose.v1.yaml\|requirements-v1" makerhub webui/src scripts docker .github docs README.md Dockerfile requirements-dev.txt .env.example | grep -v docs/superpowers
```

逐个修正 grep 列出的文件（`.github/` 内的引用留给 Task 4，本步先只改非 CI 文件；Task 4 结束时该测试才全部通过——本任务 Step 4 用 `-k "not no_v1_suffixed"` 跳过它）。`compose.yaml` 若阶段 01 用的是 `:v1-beta` 镜像 tag，改为 `:latest`。`.env.example` 删除 `MAKERHUB_AUTO_VERIFY_3MF`、`MAKERHUB_AUTO_VERIFY_CHALLENGES` 两行及其注释，保留两项必填密钥与「其余默认配置已直接写入 compose.yaml」说明。`.dockerignore`、`.gitignore` 按测试中的集合调整。

- [ ] **Step 4: 运行看通过**

Run: `.venv-v1/bin/pytest makerhub/tests/release/test_compose_docker.py makerhub/tests/release/test_repo_layout.py -v -k "not no_v1_suffixed"`
Expected: PASS
Run: `MAKERHUB_POSTGRES_PASSWORD=x MAKERHUB_CLOAKBROWSER_AUTH_TOKEN=y docker compose -f compose.yaml config --quiet`
Expected: 退出码 0，无输出

- [ ] **Step 5: Commit**

```bash
git add -u
git add Dockerfile compose.yaml requirements.txt requirements-dev.txt makerhub/tests/release/test_compose_docker.py
git commit -m "chore: v1 部署文件改为正式文件名"
```

---

### Task 4: CI 工作流适配 v1

**Files:**
- Modify: `.github/workflows/docker.yml`
- Delete: 阶段 01 若新增了独立的 v1 workflow（如 `.github/workflows/docker-v1.yml`），把其 `:v1-beta` 发布 job 合并进 `docker.yml` 后删除
- Test: `makerhub/tests/release/test_ci_workflow.py`

**Interfaces:**
- Consumes: Task 2 `load_yaml`、`read_text`；Task 3 正式文件名
- Produces: `docker.yml` 中 job 名 `verify`、`beta`、`release`；verify 步骤名（见测试 `VERIFY_STEPS`），Task 10 本地复现同一套命令

- [ ] **Step 1: 写失败测试**（从 v0 `tests/test_release_contract.py` 的 `ReleaseWorkflowContractTest` 移植，`git show 25e3ec3:tests/test_release_contract.py` 可查原文）

```python
# makerhub/tests/release/test_ci_workflow.py
import pytest
from .conftest import load_yaml, read_text

WF = ".github/workflows/docker.yml"
VERIFY_STEPS = ["Checkout", "Set up Python", "Install backend dependencies", "Run backend tests",
                "Set up Node.js", "Install frontend dependencies", "Run frontend tests", "Build frontend",
                "Validate Compose files", "Check release version", "Set up Docker Buildx",
                "Build image", "Smoke test image"]

@pytest.fixture
def wf(repo_root):
    return load_yaml(repo_root, WF)

def step(job, name):
    return next(s for s in job["steps"] if s.get("name") == name)

def test_triggers(wf):
    on = wf.get("on", wf.get(True))          # PyYAML 把裸 on 解析成 True
    assert "pull_request" in on
    assert set(on["push"]["branches"]) == {"main", "v1"}
    assert on["push"]["tags"] == ["v*"]

def test_verify_job_runs_all_gates_in_order(wf):
    v = wf["jobs"]["verify"]
    assert [s.get("name") for s in v["steps"]] == VERIFY_STEPS
    assert step(v, "Set up Python")["with"]["python-version"] == "3.12"
    assert "-r requirements.txt -r requirements-dev.txt" in step(v, "Install backend dependencies")["run"]
    assert "pytest makerhub -q" in step(v, "Run backend tests")["run"]
    assert step(v, "Set up Node.js")["with"]["cache-dependency-path"] == "webui/package-lock.json"
    for name, cmd in (("Install frontend dependencies", "npm ci"), ("Run frontend tests", "npm test"),
                      ("Build frontend", "npm run build")):
        assert step(v, name)["working-directory"] == "webui" and step(v, name)["run"] == cmd
    assert step(v, "Validate Compose files")["run"].strip() == "docker compose -f compose.yaml config --quiet"
    assert "scripts/check_release_version.py" in step(v, "Check release version")["run"]
    assert step(v, "Build image")["with"]["push"] in (False, "false")
    assert step(v, "Build image")["with"]["load"] in (True, "true")

def test_smoke_test_checks_v1_runtime(wf):
    run = step(wf["jobs"]["verify"], "Smoke test image")["run"]
    assert "docker run --rm makerhub:verify" in run
    for needle in ("import makerhub.core.app", "/app/VERSION", "find_spec('cv2') is None",
                   "makerhub/browser/node", "webui/dist/index.html"):
        assert needle in run

def test_beta_job_publishes_only_from_v1_branch(wf):
    beta = wf["jobs"]["beta"]
    assert beta["needs"] == "verify"
    assert "refs/heads/v1" in beta["if"]
    assert "v1-beta" in str(beta)

def test_release_job_contract(wf):
    r = wf["jobs"]["release"]
    names = [s.get("name") for s in r["steps"]]
    assert r["needs"] == "verify" and "refs/tags/v" in r["if"]
    assert 'check_release_version.py --tag "${GITHUB_REF_NAME}"' in step(r, "Check release tag")["run"]
    assert 'merge-base --is-ancestor "${GITHUB_SHA}" "origin/main"' in step(r, "Check release tag")["run"]
    assert names.index("Check version tag availability") < names.index("Build and push image") \
        < names.index("Publish GitHub Release") < names.index("Promote verified release as latest")
    assert "type=raw,value=latest" not in step(r, "Extract image metadata")["with"]["tags"]

def test_no_legacy_references(repo_root):
    text = read_text(repo_root, WF)
    for banned in ("frontend", "app.main", "cv2,", "opencv", "Dockerfile.v1", "compose.v1.yaml",
                   "requirements-v1", "MAKERHUB_TEST_DATABASE_URL"):
        assert banned not in text, banned
```

- [ ] **Step 2: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/release/test_ci_workflow.py -v`
Expected: FAIL（v0 verify：python 3.11、`frontend` 目录、smoke 导入 `app.main` 与 `cv2`）

- [ ] **Step 3: 改 `docker.yml`**

- verify：Python `3.12`；安装 `python -m pip install -r requirements.txt -r requirements-dev.txt`；测试 `python -m pytest makerhub -q`（后端测试用 `pgserver`，删除 `services.postgres` 与 `MAKERHUB_TEST_DATABASE_URL`；若阶段 01 仍依赖外部 Postgres，则保留 service 并把测试里的禁用词去掉——以阶段 01 conftest 为准）；Node 步骤 `working-directory: webui`；Compose 校验 env 保留两个 CI 假密钥。
- Smoke test 单行 `python -c`，断言：`import makerhub.core.app`；`create_app().version == Path('/app/VERSION').read_text().strip()`；`importlib.util.find_spec('cv2') is None`；`Path('/app/makerhub/browser/node').glob('*.mjs')` 非空；`Path('/app/webui/dist/index.html').is_file()`（容器内实际路径以 Dockerfile 为准，测试字符串只要求出现 `makerhub/browser/node` 与 `webui/dist/index.html`）。
- `beta` job：从阶段 01 的 v1-beta 发布逻辑搬入，`needs: verify`，`if: github.ref == 'refs/heads/v1'`，推 `ghcr.io/<owner>/makerhub:v1-beta`。
- `release` job：保持 v0 结构不变（tag 校验、main 祖先校验、不可变 tag 预检、推 `${ref_name}` 与 `sha`、发 Release、最后提升 `latest`）。
- 再跑 Task 3 跳过的 `test_renamed_files_and_no_v1_suffixed_references`。

- [ ] **Step 4: 运行看通过**

Run: `.venv-v1/bin/pytest makerhub/tests/release/test_ci_workflow.py makerhub/tests/release/test_repo_layout.py -v`
Expected: PASS（含 `test_renamed_files_and_no_v1_suffixed_references`）

- [ ] **Step 5: Commit**

```bash
git add -u .github
git add .github/workflows/docker.yml makerhub/tests/release/test_ci_workflow.py
git commit -m "ci: 工作流切换到 v1 后端与 webui"
```

---

### Task 5: 版本检查脚本适配 `webui/`

**Files:**
- Modify: `scripts/check_release_version.py`
- Test: `makerhub/tests/release/test_release_version.py`

**Interfaces:**
- Consumes: Task 2 `repo_root`
- Produces（脚本签名保持，CI 继续调用 `python scripts/check_release_version.py [--tag vX.Y.Z]`）:
  - `def _check_versions(root: Path, tag: str) -> list[str]`：版本源改为 `webui/package.json`、`webui/package-lock.json`（顶层 `version` 与 `packages[""].version`）；错误文案前缀 `webui/...`
  - `def main(argv: list[str] | None = None) -> int`

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/release/test_release_version.py
import importlib.util, json
import pytest

@pytest.fixture
def checker(repo_root):
    spec = importlib.util.spec_from_file_location("check_release_version", repo_root / "scripts/check_release_version.py")
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod

def make_repo(tmp_path, version="1.0.0", pkg="1.0.0", lock="1.0.0"):
    (tmp_path / "VERSION").write_text(version + "\n", encoding="utf-8")
    (tmp_path / "webui").mkdir()
    (tmp_path / "webui/package.json").write_text(json.dumps({"version": pkg}), encoding="utf-8")
    (tmp_path / "webui/package-lock.json").write_text(
        json.dumps({"version": lock, "packages": {"": {"version": lock}}}), encoding="utf-8")
    return tmp_path

def test_consistent_webui_repo_passes_without_frontend_dir(checker, tmp_path):
    assert checker._check_versions(make_repo(tmp_path), "v1.0.0") == []

def test_rejects_webui_package_mismatch(checker, tmp_path):
    errors = checker._check_versions(make_repo(tmp_path, pkg="0.9.0"), "")
    assert "webui/package.json version 0.9.0 does not match VERSION 1.0.0" in errors

def test_rejects_lock_mismatch(checker, tmp_path):
    errors = checker._check_versions(make_repo(tmp_path, lock="0.9.0"), "")
    assert any(e.startswith("webui/package-lock.json") for e in errors)

def test_rejects_non_matching_tag(checker, tmp_path):
    errors = checker._check_versions(make_repo(tmp_path), "v0.23.5")
    assert "release tag v0.23.5 does not match expected tag v1.0.0" in errors

def test_repository_is_consistent(checker, repo_root):
    version = (repo_root / "VERSION").read_text(encoding="utf-8").strip()
    assert checker.main(["--root", str(repo_root), "--tag", f"v{version}"]) == 0
```

- [ ] **Step 2: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/release/test_release_version.py -v`
Expected: FAIL（`frontend/package.json could not be read`）

- [ ] **Step 3: 修改 `_check_versions`**：把 `"frontend"` 目录与文案全部换成 `"webui"`；其余逻辑不变。

- [ ] **Step 4: 运行看通过**

Run: `.venv-v1/bin/pytest makerhub/tests/release/test_release_version.py -v`
Expected: 5 passed（此时 `VERSION` 仍为 `0.23.5`；若 `webui/package.json` 与之不一致，`test_repository_is_consistent` 会失败——那就在本任务把 `webui` 两个文件先对齐到 `VERSION` 当前值，Task 6 再统一升 `1.0.0`）

- [ ] **Step 5: Commit**

```bash
git add scripts/check_release_version.py makerhub/tests/release/test_release_version.py webui/package.json webui/package-lock.json
git commit -m "chore: 版本检查脚本改读 webui"
```

---

### Task 6: 版本升到 1.0.0 并新增 CHANGELOG 条目

**Files:**
- Modify: `VERSION`、`webui/package.json`、`webui/package-lock.json`、`CHANGELOG.md`
- Modify（仅当测试失败时）: `makerhub/core/app.py`（`create_app()` 设置 `FastAPI(version=<VERSION 文件内容>)`）
- Test: `makerhub/tests/release/test_release_version.py`（追加）

**Interfaces:**
- Consumes: `create_app() -> FastAPI`（接口 A）；Task 5 checker 夹具
- Produces: 版本 `1.0.0`；CHANGELOG 顶部条目标题 `## <YYYY-MM-DD> · v1.0.0`（Task 7 README 使用同一日期）

- [ ] **Step 1: 写失败测试**（追加到 `test_release_version.py`）

```python
import re

def test_version_is_1_0_0(repo_root, checker):
    assert (repo_root / "VERSION").read_text(encoding="utf-8").strip() == "1.0.0"
    assert checker.main(["--root", str(repo_root), "--tag", "v1.0.0"]) == 0

def test_app_version_matches_version_file(repo_root):
    from makerhub.core.app import create_app
    assert create_app().version == (repo_root / "VERSION").read_text(encoding="utf-8").strip()

def test_changelog_top_entry_is_v1(repo_root):
    text = (repo_root / "CHANGELOG.md").read_text(encoding="utf-8")
    entries = re.findall(r"^## (\d{4}-\d{2}-\d{2}) · v(\S+)$", text, re.M)
    assert entries[0][1] == "1.0.0"
    assert entries[1][1] == "0.23.5"
    top = text.split("\n## ", 2)[1]
    for needle in ("不兼容", "docs/MIGRATION.md", "网页一键更新", "验证"):
        assert needle in top
```

- [ ] **Step 2: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/release/test_release_version.py -v -k "1_0_0 or app_version or changelog"`
Expected: FAIL（VERSION 为 `0.23.5`；CHANGELOG 顶部为 v0.23.5）

- [ ] **Step 3: 升版本并写条目**

```bash
echo 1.0.0 > VERSION
npm --prefix webui version 1.0.0 --no-git-tag-version --allow-same-version
TZ=Asia/Shanghai date +%F    # 记为 RELEASE_DATE，CHANGELOG 与 README 使用同一日期
```

在 `CHANGELOG.md` 的 `# 更新说明` 下、`## 2026-11-23 · v0.23.5` 之前插入（用户可见文案，按此写）：

```markdown
## <RELEASE_DATE> · v1.0.0

- 不兼容升级：后端、前端、数据库结构与目录规范全部重写，需按 [docs/MIGRATION.md](docs/MIGRATION.md) 执行一次性迁移（先 `--dry-run`，停 v0 后 `migrate`，验收后再 `cleanup`）；v1 镜像检测到旧库或未挂载 `/app/library` 时会拒绝启动。
- 归档、订阅、源端刷新、本地整理改为数据库任务队列，失败原因按代理、网络、登录过期、需要验证、源端已删除、限流分类显示，不再统一提示服务不可用。
- 站点需要验证时，首页「需要你处理」与任务页直接显示 MW 官方验证卡片或 CloakBrowser 窗口，完成后自动复测并恢复队列；不再自动识别或点击验证码。
- 国内站与国际站代理统一在设置页配置，留空即显式直连。
- 移除网页一键更新与 Docker socket 挂载，更新统一使用 `docker compose pull && docker compose up -d --remove-orphans`，可选 Watchtower。
- iOS 快捷指令、分享码与 `POST /api/archive` 等 API Token 接口路径保持不变，旧分享码随迁移保留。
```

运行 `test_app_version_matches_version_file`；若失败，在 `create_app()` 中读取仓库根/镜像内 `VERSION`（`Path(__file__).resolve().parents[2] / "VERSION"`，镜像中即 `/app/VERSION`）并传入 `FastAPI(version=...)`。

- [ ] **Step 4: 运行看通过**

Run: `.venv-v1/bin/pytest makerhub/tests/release/test_release_version.py -v && python scripts/check_release_version.py --tag v1.0.0`
Expected: 全部 PASS；脚本输出 `release version check passed: v1.0.0`

- [ ] **Step 5: Commit**

```bash
git add VERSION webui/package.json webui/package-lock.json CHANGELOG.md makerhub/core/app.py makerhub/tests/release/test_release_version.py
git commit -m "chore: 版本升级到 1.0.0"
```

---

### Task 7: README 重写为 v1（版本、compose 区块、更新方式、更新记录）

**Files:**
- Modify: `README.md`
- Test: `makerhub/tests/release/test_readme_changelog.py`

**Interfaces:**
- Consumes: Task 3 `compose.yaml`；Task 6 CHANGELOG 顶部日期；阶段 09 已写的「## 从 v0.x 升级」章节
- Produces: README 章节标题集合（Task 8 文档链接测试会检查「## 文档」中的链接）

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/release/test_readme_changelog.py
import re
from .conftest import read_text

def section(text, title):
    return text.split(f"\n## {title}\n", 1)[1].split("\n## ", 1)[0]

def test_readme_embeds_canonical_compose(repo_root):
    readme, compose = read_text(repo_root, "README.md"), read_text(repo_root, "compose.yaml").strip()
    block = readme.split("<!-- compose:start -->", 1)[1].split("<!-- compose:end -->", 1)[0].strip()
    assert block.startswith("```yaml\n") and block.endswith("\n```")
    assert block.removeprefix("```yaml\n").removesuffix("\n```") == compose

def test_readme_current_version(repo_root):
    assert "> 当前版本：`v1.0.0`" in read_text(repo_root, "README.md")

def test_readme_history_shows_latest_three(repo_root):
    readme, changelog = read_text(repo_root, "README.md"), read_text(repo_root, "CHANGELOG.md")
    history = section(readme, "更新记录")
    visible, folded = history.split("<details>", 1)
    heads = re.findall(r"^### (\d{4}-\d{2}-\d{2}) · v(\S+)$", visible, re.M)
    assert [v for _, v in heads] == ["1.0.0", "0.23.5", "0.23.4"]
    top_date = re.search(r"^## (\d{4}-\d{2}-\d{2}) · v1\.0\.0$", changelog, re.M).group(1)
    assert heads[0][0] == top_date
    assert "<summary>历史版本</summary>" in folded and "· v0.23.3" in folded

def test_readme_update_section(repo_root):
    upd = section(read_text(repo_root, "README.md"), "更新")
    assert "docker compose pull" in upd and "docker compose up -d --remove-orphans" in upd
    assert "Watchtower" in upd and "docs/MIGRATION.md" in upd

def test_readme_has_v0_upgrade_section(repo_root):
    up = section(read_text(repo_root, "README.md"), "从 v0.x 升级")
    for needle in ("--dry-run", "migrate", "cleanup", "v0.23.5", "docs/MIGRATION.md"):
        assert needle in up

def test_readme_has_no_removed_features(repo_root):
    readme = read_text(repo_root, "README.md")
    for banned in ("网页一键更新", "docker.sock", "MAKERHUB_AUTO_VERIFY", "self_update", "自托管更新",
                   "npm --prefix frontend", "uvicorn app.main", "## 从旧版迁移"):
        assert banned not in readme, banned

def test_readme_dev_commands(repo_root):
    dev = section(read_text(repo_root, "README.md"), "本地开发")
    for needle in ("requirements-dev.txt", "pytest makerhub -q", "npm --prefix webui test",
                   "npm --prefix webui run build", "python -m makerhub"):
        assert needle in dev

def test_env_example_has_no_auto_verify(repo_root):
    env = read_text(repo_root, ".env.example")
    assert "MAKERHUB_POSTGRES_PASSWORD=\n" in env and "MAKERHUB_CLOAKBROWSER_AUTH_TOKEN=\n" in env
    assert "AUTO_VERIFY" not in env and "自动验证" not in env
```

- [ ] **Step 2: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/release/test_readme_changelog.py -v`
Expected: FAIL（compose 区块仍是 v0、当前版本 v0.23.5、存在「网页一键更新」等）

- [ ] **Step 3: 改 README**（不改 logo 区和徽章）

- 「当前版本」改为 `v1.0.0`。
- 「主要能力」：删除「自托管更新」条目；新增「类型化失败原因」「内嵌验证卡片」两条（一句话各一条，内容取自 CHANGELOG v1.0.0）。
- 「架构」：四容器表保留，Postgres 一行改为「配置、任务队列、模型库与业务日志（唯一数据源）」；删除 `meta.json` 运行期依赖描述；数据根说明为 `/app/library`（`makerworld/<site>/<id>/`、`local/<uuid>/`、`inbox/`）。
- `<!-- compose:start -->` 与 `<!-- compose:end -->` 之间整体替换为 `compose.yaml` 原文（```yaml 围栏）。区块后关于 cloakbrowser `/tmp` 的说明若与新 compose 不符则删。
- 「常用配置」：删除自动验证开关段落（含「已有 `.env` 中显式设置的 `false`…」）；列出 `MAKERHUB_LIBRARY_PATH`/数据根挂载、代理在设置页配置。
- 「更新」：保留手动更新两条命令与 `docker compose ps` 检查；删除「网页一键更新」整节；新增「可选：Watchtower」一小段；首段加醒目提示：`v0.x` 实例不能直接 `pull` 升级，必须先按 `docs/MIGRATION.md` 迁移（否则 v1 会拒绝启动）。
- 删除旧「## 从旧版迁移」章节；确认阶段 09 的「## 从 v0.x 升级」章节存在且满足测试（缺项则补：dry-run → 停 v0 → migrate → 启动 v1 → 验收 → cleanup，cleanup 前可回退到 `v0.23.5`）。
- 「本地开发」：`python3.12 -m venv .venv-v1 && .venv-v1/bin/pip install -r requirements-dev.txt`、`npm --prefix webui install`、`npm --prefix webui run build`、`.venv-v1/bin/python -m makerhub app`；测试命令用 Global Constraints 中的三条。
- 「更新记录」：直接展示 v1.0.0（2–4 条，压缩自 CHANGELOG；README 中避免出现「网页一键更新」「docker.sock」字样，写成「更新统一使用 docker compose」）、v0.23.5、v0.23.4；把 v0.23.3 移入 `<details><summary>历史版本</summary>` 顶部。

- [ ] **Step 4: 运行看通过**

Run: `.venv-v1/bin/pytest makerhub/tests/release/test_readme_changelog.py -v`
Expected: 8 passed

- [ ] **Step 5: Commit**

```bash
git add README.md makerhub/tests/release/test_readme_changelog.py
git commit -m "docs: README 切换到 v1.0.0"
```

---

### Task 8: 清理 v0 文档与智能体说明

**Files:**
- Delete: `docs/modules/`（11 个 v0 模块文档，含 `deployment_update.md` 中的网页更新/冻结监控说明）、`docs/NEW_VERSION_DATA_MODEL_AND_MIGRATION.md`（已被设计文档取代）
- Modify: `docs/ARCHITECTURE.md`（重写为 v1：模块表 core/sites/browser/accounts/jobs/library/archive/verification/subscriptions/refresh/local_import/sharing/migration 各一行职责 + 门禁/队列/错误类型链路）、`docs/MODULES.md`（改为指向 `makerhub/<module>/` 的索引）、`docs/UI_DESIGN_SYSTEM.md`（token 路径改为 `webui/src/styles/` 下实际文件）、`AGENTS.md`、`CLAUDE.md`（同上一行路径）、`docs/MIGRATION.md`（补「旧冻结部署：先停用 v0.23.5 的 `scripts/makerhub_monitor.py` 再迁移，该脚本可从 `v0.23.5` tag 获取」一段）、`README.md`「## 文档」链接列表
- Test: `makerhub/tests/release/test_docs.py`

**Interfaces:**
- Consumes: Task 2 `iter_files`、`read_text`
- Produces: 无代码接口

- [ ] **Step 1: 写失败测试**

```python
# makerhub/tests/release/test_docs.py
import re
from .conftest import iter_files, read_text

def doc_files(root):
    files = [f for f in iter_files(root, ("docs",), (".md",)) if "docs/superpowers" not in f.as_posix()]
    return files + [root / "README.md", root / "AGENTS.md", root / "CLAUDE.md"]

def test_v0_docs_removed(repo_root):
    assert not (repo_root / "docs/modules").exists()
    assert not (repo_root / "docs/NEW_VERSION_DATA_MODEL_AND_MIGRATION.md").exists()

def test_docs_have_no_v0_leftovers(repo_root):
    banned = re.compile(r"app/static|app/services|app/api|frontend/src|self_update|网页一键更新|docker\.sock"
                        r"|MAKERHUB_AUTO_VERIFY|runtime_engine|task_state\.py|makerhub_json_state")
    hits = [f"{f.relative_to(repo_root)}:{n}" for f in doc_files(repo_root)
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1)
            if banned.search(line) and f.name != "MIGRATION.md"]
    assert hits == []

def test_backticked_v1_paths_exist(repo_root):
    missing = []
    for f in doc_files(repo_root):
        for p in re.findall(r"`((?:makerhub|webui|scripts|docker)/[\w./-]+)`", f.read_text(encoding="utf-8")):
            if "<" not in p and "*" not in p and not (repo_root / p).exists():
                missing.append(f"{f.relative_to(repo_root)}: {p}")
    assert missing == []

def test_relative_links_resolve(repo_root):
    missing = []
    for f in doc_files(repo_root):
        for target in re.findall(r"(?:\]\(|src=\")([^)\"#:]+)", f.read_text(encoding="utf-8")):
            if not (f.parent / target).exists():
                missing.append(f"{f.relative_to(repo_root)} -> {target}")
    assert missing == []

def test_readme_docs_section_links_v1_docs(repo_root):
    docs = read_text(repo_root, "README.md").split("\n## 文档\n", 1)[1].split("\n## ", 1)[0]
    for link in ("docs/ARCHITECTURE.md", "docs/MODULES.md", "docs/MIGRATION.md", "CHANGELOG.md"):
        assert link in docs
```

`MIGRATION.md` 豁免 v0 关键词扫描（它必须描述 v0 的 `/app/data`、`makerhub_monitor.py` 等）。

- [ ] **Step 2: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/release/test_docs.py -v`
Expected: FAIL（`docs/modules` 存在；AGENTS.md 引用 `app/static/css/app.css`）

- [ ] **Step 3: 删除与改写**

```bash
git rm -r -q docs/modules docs/NEW_VERSION_DATA_MODEL_AND_MIGRATION.md
ls webui/src/styles   # 取实际 token 文件名，替换 AGENTS.md / CLAUDE.md / UI_DESIGN_SYSTEM.md 中的 app/static/css/app.css 与 frontend/src/style.css
```

按 Files 列表改写其余文档；`docs/ARCHITECTURE.md` 控制在 150 行内，只描述模块边界与数据流，不复制代码。

- [ ] **Step 4: 运行看通过**

Run: `.venv-v1/bin/pytest makerhub/tests/release/test_docs.py makerhub/tests/release/test_readme_changelog.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add -u docs AGENTS.md CLAUDE.md README.md
git add makerhub/tests/release/test_docs.py
git commit -m "docs: 清理 v0 文档并更新 v1 架构说明"
```

---

### Task 9: 全分支代码规则守护测试

**Files:**
- Create: `makerhub/tests/release/test_codebase_rules.py`
- Modify: 测试暴露出的违规文件（拆分超长文件、把站点分支移入 `makerhub/sites/profiles.py`），每处修复单独说明在 commit 中

**Interfaces:**
- Consumes: Task 2 `iter_files`
- Produces（测试模块内的纯函数，便于用临时目录自测）:
  - `def oversized_files(root: Path, limit: int = 800) -> list[str]`
  - `def site_branch_hits(root: Path) -> list[str]`
  - `def banned_token_hits(root: Path) -> list[str]`

- [ ] **Step 1: 写失败测试**（先用临时目录证明扫描器能抓到违规，再扫真实仓库）

```python
# makerhub/tests/release/test_codebase_rules.py
import re
from pathlib import Path
from .conftest import iter_files

SRC = ("makerhub", "webui/src", "scripts", "docker")
SITE_BRANCH = re.compile(r"""(site|platform|key|site_key)\s*(==|!=|===|!==)\s*['"](cn|global)['"]""")
BANNED = re.compile(r"cv2|opencv|captcha_vision|solve_click|auto_verify|self_update|makerhub_json_state"
                    r"|turnstile.*click|geetest.*(solve|recogn)", re.I)
ALLOW_SITE = ("makerhub/sites/profiles.py", "makerhub/tests/")          # 测试断言 key == "cn" 属合法
ALLOW_BANNED = ("makerhub/core/deploy_guard.py", "makerhub/migration/",   # 需识别 v0 表
                "makerhub/tests/release/", "makerhub/tests/core/test_deploy_guard.py",
                "makerhub/tests/migration/")

def _rel(root, f): return f.relative_to(root).as_posix()

def oversized_files(root: Path, limit: int = 800) -> list[str]: ...
def site_branch_hits(root: Path) -> list[str]: ...
def banned_token_hits(root: Path) -> list[str]: ...

def test_scanners_detect_violations(tmp_path):
    (tmp_path / "makerhub/x").mkdir(parents=True)
    (tmp_path / "makerhub/x/big.py").write_text("x = 1\n" * 801)
    (tmp_path / "makerhub/x/branch.py").write_text('if site == "cn":\n    pass\n')
    (tmp_path / "makerhub/x/vision.py").write_text("import cv2\n")
    assert oversized_files(tmp_path) == ["makerhub/x/big.py:801"]
    assert site_branch_hits(tmp_path) == ["makerhub/x/branch.py:1"]
    assert banned_token_hits(tmp_path) == ["makerhub/x/vision.py:1"]

def test_no_file_over_800_lines(repo_root):
    assert oversized_files(repo_root) == []

def test_no_site_branches_outside_profiles(repo_root):
    assert site_branch_hits(repo_root) == []

def test_no_auto_verification_or_self_update(repo_root):
    assert banned_token_hits(repo_root) == []
```

扫描范围：`iter_files(root, SRC, (".py", ".mjs", ".js", ".vue", ".sh"))`；`banned_token_hits` 与 `site_branch_hits` 跳过相对路径以各自 ALLOW 前缀开头的文件（`site_branch_hits` 另跳过 `webui/src` 下 `*.test.js` / `*.spec.js`）；返回 `"<rel>:<行号>"`（oversized 返回 `"<rel>:<总行数>"`），按路径排序。

- [ ] **Step 2: 运行看失败**

Run: `.venv-v1/bin/pytest makerhub/tests/release/test_codebase_rules.py -v`
Expected: FAIL，`test_scanners_detect_violations` 因函数体为 `...` 返回 None 失败

- [ ] **Step 3: 实现三个扫描函数**；随后对真实仓库的命中逐条处理：超长文件按职责拆分（不改对外接口 A–F 的名字），站点差异移入 `SiteProfile` 字段；误报（如前端用 `site === 'cn'` 只为显示标签）改为读后端返回的 `label`，不加白名单。

- [ ] **Step 4: 运行看通过**

Run: `.venv-v1/bin/pytest makerhub/tests/release/test_codebase_rules.py -v && .venv-v1/bin/pytest makerhub -q && npm --prefix webui test`
Expected: 4 passed；全量 PASS

- [ ] **Step 5: Commit**

```bash
git add makerhub/tests/release/test_codebase_rules.py   # 加上 Step 3 中修改的文件
git commit -m "test: 增加全分支代码规则守护"
```

---

### Task 10: 全量测试、前端构建、镜像构建与本地四容器冒烟

**Files:**
- 无新增文件；只修复本任务暴露的问题（每个修复单独 commit，`fix: ...`）

**Interfaces:**
- Consumes: 前 9 个任务与阶段 01–09 的全部产物
- Produces: 可发布的本地 `v1` HEAD

- [ ] **Step 1: 后端全量（含之前所有阶段）**

Run: `.venv-v1/bin/pytest makerhub -q`
Expected: 全部 passed，0 failed / 0 error（记录总数）

- [ ] **Step 2: 前端全量与构建**

Run: `npm --prefix webui ci && npm --prefix webui test && npm --prefix webui run build`
Expected: vitest 全部 passed；`webui/dist/index.html` 生成

- [ ] **Step 3: 版本与 compose 校验**

Run: `python scripts/check_release_version.py --tag v1.0.0 && MAKERHUB_POSTGRES_PASSWORD=x MAKERHUB_CLOAKBROWSER_AUTH_TOKEN=y docker compose -f compose.yaml config --quiet`
Expected: `release version check passed: v1.0.0`，compose 校验退出码 0

- [ ] **Step 4: 构建镜像并执行与 CI 相同的冒烟**

```bash
docker build -t makerhub:verify .
# 从 .github/workflows/docker.yml 的 "Smoke test image" 步骤复制同一行命令执行
```
Expected: 构建成功；冒烟命令退出码 0

- [ ] **Step 5: 本地四容器冒烟（空数据，验证启动链路与部署守卫）**

```bash
SMOKE=$(mktemp -d)
cat > "$SMOKE/.env" <<EOF
MAKERHUB_POSTGRES_PASSWORD=smoke-pg
MAKERHUB_CLOAKBROWSER_AUTH_TOKEN=smoke-cb
EOF
sed 's#ghcr.io/s450586793/makerhub:latest#makerhub:verify#' compose.yaml > "$SMOKE/compose.yaml"
# 把 compose 中所有宿主机路径变量指向 $SMOKE 下的子目录（按 compose.yaml 中实际变量名设置），端口若冲突改为 19042
docker compose -p makerhub-cutover-smoke --project-directory "$SMOKE" up -d
docker inspect -f '{{.State.Health.Status}}' makerhub-app     # 轮询至 healthy，上限 120s
docker compose -p makerhub-cutover-smoke --project-directory "$SMOKE" logs makerhub-worker | tail -50
```
Expected: `makerhub-app` 变为 `healthy`；worker 日志无 Traceback；`check-deploy` 通过。若 compose 中 `container_name` 与本机已有实例冲突，在 `$SMOKE/compose.yaml` 中改名，不改仓库文件。

- [ ] **Step 6: 部署守卫反向冒烟（模拟 v0 用户直接 pull）**

```bash
DC="docker compose -p makerhub-cutover-smoke --project-directory $SMOKE"
$DC exec makerhub-postgres psql -U makerhub -d makerhub_v1 -c "CREATE DATABASE guard_probe"
$DC exec makerhub-postgres psql -U makerhub -d guard_probe -c "CREATE TABLE makerhub_json_state (key text primary key, value jsonb)"
$DC run --rm --entrypoint python \
  -e MAKERHUB_DATABASE_URL=postgresql://makerhub:smoke-pg@makerhub-postgres:5432/guard_probe \
  makerhub-app -m makerhub check-deploy; echo "exit=$?"
$DC down -v
```
Expected: `exit=2`，输出含 `deployment_mismatch` 与 `docs/MIGRATION.md`。（postgres 用户名/库名按 `compose.yaml` 实际值替换。）

- [ ] **Step 7: 若有修复则 commit**

```bash
git add -A
git commit -m "fix: <本任务暴露的具体问题>"
```
无修复则跳过本步。

---

### Task 11: 全分支代码评审清单与发版前检查（最后任务）

**Files:**
- Create: `docs/superpowers/reviews/2026-12-10-makerhub-v1-branch-review.md`（逐项记录 ✅/❌、证据命令或文件行号、修复 commit）

**Interfaces:**
- Consumes: 整个 `v1` 分支（`git diff 21c3ce3...v1`）
- Produces: 评审记录；「待用户明确指示」清单

- [ ] **Step 1: 按清单逐项评审**（每项写出证据；❌ 项开 `fix:` commit 修复后回填）

| # | 检查项 | 证据来源 |
|---|---|---|
| 1 | 设计 §2 每个模块（归档/订阅/源端刷新/模型库/本地导入/分享移动端/核心/验证/迁移）都有对应 API、页面与测试 | `makerhub/*/api.py`、`webui/src/pages/`、各模块 tests |
| 2 | 跨阶段接口 A–F 的名字与签名与总计划逐一一致 | 对照 00-master，`grep -n "def \|class " makerhub/{core,sites,browser,accounts,jobs,library}/*.py` |
| 3 | 浏览器错误全链路类型化：Node 脚本只返回 `{ok:false, code, detail}`；API 错误响应都有 `code`；无「服务不可用」类兜底文案 | `grep -rn "不可用\|unavailable" makerhub webui/src` 逐条确认仅 `browser_unavailable` 语义 |
| 4 | 门禁：网络/代理错误不会把门禁判为 `auth_expired`；`three_mf` 与 `browse` 分维度；`mark_ok` 同事务 `unblock` | `makerhub/accounts/`、对应测试名 |
| 5 | 验证卡片：无「去验证」按钮；同站点单会话；10 分钟过期重取；Cloudflare/登录过期用 `viewer_url` iframe，禁止嵌入时降级为链接 | `makerhub/verification/`、`webui/src/components/` |
| 6 | 反目标：Task 9 守护测试通过；`requirements.txt` 无 opencv；无 JSON blob 状态表（`grep -rn "JSONB\|jsonb" makerhub/*/models.py` 逐个确认是 detail/target/payload 等非运行状态） | Task 9、模型文件 |
| 7 | 脱敏：日志与 API 响应经 `redact()`；抽查 Cookie、Token、分享码、签名 URL 查询串、公网地址 | `makerhub/core/redact.py` 测试 + `grep -rn "log_event(" makerhub` 抽查 |
| 8 | 3MF 每日额度、最小间隔、并发节奏保留，worker 重启不重复消耗额度 | `makerhub/archive/quota.py` 测试 |
| 9 | 外部兼容：`POST /api/archive`、`/api/mobile-import*`、`/api/public/shares/*`、`/api/public/share-access/*`、`/api/sharing/*` 路径与参数不变；权限名 `mobile_import`/`archive_write`/`models_read` | `create_app().routes` 列表对照 |
| 10 | 迁移：只复制不移动、sha256 校验、断点续跑、空间预估 +10%、v0 运行中拒绝 migrate、cleanup 必须 `--confirm` 且失败数为 0 | `makerhub/migration/` 测试 |
| 11 | 文件写入：原子替换（`.<name>.tmp-<uuid>` + `fsync` + `os.replace`）；文件名合法、同名加短 hash、不越出模型目录 | `makerhub/library/storage.py` 测试 |
| 12 | 前端：light/dark/auto 三主题；6/8px 圆角；无渐变/玻璃拟态/emoji 图标；各页顶部工具栏一致；每个错误展示类型化原因与建议动作 | 本地 `npm --prefix webui run dev` 逐页查看深浅色 |
| 13 | 部署：compose 四容器、`restart: unless-stopped`、`/app/library` 挂载、旧 `/app/data` 只读、DSN `makerhub_v1`；部署守卫生效 | Task 3、Task 10 |
| 14 | 文档：README（版本、三条更新记录、compose 区块、v0 升级）、CHANGELOG、MIGRATION、ARCHITECTURE 与代码一致 | Task 7、Task 8 |
| 15 | 单文件 ≤ 800 行；无遗留 TODO/FIXME/print 调试 | Task 9；`grep -rn "TODO\|FIXME\|print(" makerhub --include=*.py` |

- [ ] **Step 2: 最终回归（本阶段 + 之前所有阶段）**

Run: `.venv-v1/bin/pytest makerhub -q && npm --prefix webui test && npm --prefix webui run build && python scripts/check_release_version.py --tag v1.0.0 && git status --short`
Expected: 全部 PASS；`git status --short` 无输出（工作区干净）

- [ ] **Step 3: 在评审记录末尾写「发版前检查」与「待用户明确指示」**

发版前检查（本地可完成，逐项打勾）：
- [ ] `v1` HEAD 上 Step 2 全部通过
- [ ] `git log --oneline 21c3ce3..v1` 中每个阶段都有提交，commit 信息为中文 `类型: 描述`
- [ ] 无未跟踪的密钥文件（`git ls-files | grep -E "\.env$|\.pem$|\.key$"` 无输出）

待用户明确指示（本计划**不执行**，逐条等待用户指令）：
1. 在 NAS 真实数据上执行 `docker compose run --rm makerhub-worker python scripts/migrate_from_v0.py migrate --dry-run`，检查 `migration-report.json`（v0 运行中执行）。
2. 停 v0 → 正式 `migrate` → 用新 `compose.yaml` 启动 v1 → 验收（模型数量与报告一致、抽查文件、首页无异常门禁）。
3. 推送 `v1` 分支（产出 `:v1-beta`），观察 Actions verify/beta 通过。
4. 将 `v1` 合并到 `main` 并推送 `main`（release job 要求 tag 提交是 `origin/main` 的祖先）。
5. 创建并推送 annotated tag：`git tag -a v1.0.0 -m "MakerHub v1.0.0"`、`git push origin v1.0.0`；等待 Actions 完成。
6. 校验 GitHub Release `v1.0.0` 存在，`docker buildx imagetools inspect ghcr.io/s450586793/makerhub:v1.0.0` 与 `:latest` 指向同一 digest。
7. 验收稳定后执行 `migrate_from_v0.py cleanup --confirm`（不可回退），并从 compose 移除旧 `/app/data` 挂载。

- [ ] **Step 4: Commit 评审记录**

```bash
git add docs/superpowers/reviews/2026-12-10-makerhub-v1-branch-review.md
git commit -m "docs: 记录 v1 全分支评审与发版前检查"
```

---

## Self-Review

1. **Spec 覆盖**：§5.10 部署（四容器、`/app/library`、旧 `/app/data` 只读、DSN `makerhub_v1`）→ Task 3；镜像 tag `:v1-beta` / `:v1.0.0` / `:latest` → Task 4；非目标「删除网页一键更新，文档化 compose pull + 可选 Watchtower」→ Task 2、7、8；§5.8 文档要求 README「从 v0.x 升级」→ Task 7 校验；§3 发版规则与 §5.10「发版前 NAS dry-run + 完整迁移验收」→ Task 11「待用户明确指示」；反目标与 ≤800 行 → Task 9；总计划阶段 10 交付物（删除 v0、改名、`1.0.0`、CHANGELOG、README、全分支评审）→ Task 2–8、11。用户补充要求（CI、README compose 区块、`check_release_version.py`、`webui/package.json`、README 三条更新记录）→ Task 4、7、5、6、7。无缺口。
2. **步骤扫描**：已把 Task 3 测试中两处含糊的条件断言改成直接断言（Dockerfile 用 `re.search(r"docker/entrypoint\.sh\b")`、requirements 只断言无 `opencv`）；Task 9 扫描器白名单改为路径前缀，避免 release 测试自身和迁移代码中的 v0 关键词误报。阶段 01 未知细节（引擎夹具名、`main` 签名、token 样式文件名、compose 路径变量名）均给出确认命令和默认处理，不留 TBD。
3. **类型一致性**：`assert_v1_deployment(*, library_dir, engine, in_container)` 在 Task 1 定义，Task 10 Step 6 经 `check-deploy` 使用；`repo_root` / `read_text` / `load_yaml` / `iter_files` 在 Task 2 定义，Task 3–9 使用一致；`_check_versions(root, tag)` 与 `main(argv)` 在 Task 5、6 一致；job 名 `verify` / `beta` / `release` 在 Task 4、10、11 一致。
4. **Review Focus**：五条分别有测试落在 Task 1、2/8、5/6/7、7/8、4/10。
5. **比例**：计划以测试断言与命令为主，未转录函数体（扫描器、守卫只给签名与判定规则）。

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-12-10-makerhub-v1-10-cutover.md`. Please review the plan. Does it capture what you want?（执行方式沿用总计划：subagent-driven-development。）
