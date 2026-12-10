"""Command-line interface for v0-to-v1 dry-run, migration, and cleanup."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from makerhub.core.config import get_settings
from makerhub.core.errors import ConfigError
from makerhub.migration.cleanup import CleanupOptions, run_cleanup
from makerhub.migration.preflight import PreflightRefused
from makerhub.migration.runner import RunOptions, run_dry_run, run_migrate


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for ``migrate`` subcommands."""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--legacy-root",
        default=None,
        help="旧版 v0 数据目录（默认读取 MAKERHUB_V0_DATA_DIR，否则 /app/data）",
    )
    common.add_argument(
        "--legacy-database-url",
        default=None,
        help="旧版 v0 数据库连接串（默认读取 MAKERHUB_V0_DATABASE_URL）",
    )
    common.add_argument(
        "--library-dir",
        default=None,
        help="新版 v1 库目录（默认读取 get_settings().library_dir）",
    )
    common.add_argument(
        "--report",
        default=None,
        help="输出 JSON 报告路径",
    )

    parser = argparse.ArgumentParser(
        prog="makerhub migrate",
        description="MakerHub v0 到 v1 迁移工具",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser(
        "dry-run",
        parents=[common],
        help="仅扫描并生成迁移预演报告，不修改数据库与文件",
    )

    migrate_parser = subparsers.add_parser(
        "migrate",
        parents=[common],
        help="执行或断点续传 v0 到 v1 迁移",
    )
    migrate_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="等价于 dry-run 子命令，仅预演不写入",
    )
    migrate_parser.add_argument(
        "--skip-item",
        action="append",
        default=[],
        metavar="REL_DIR",
        help="跳过指定旧版模型相对目录（可重复指定）",
    )

    cleanup_parser = subparsers.add_parser(
        "cleanup",
        parents=[common],
        help="清理已验证迁移的旧版目录与旧库",
    )
    cleanup_parser.add_argument(
        "--confirm",
        action="store_true",
        help="确认执行不可回退的清理操作",
    )
    cleanup_parser.add_argument(
        "--v1-url",
        default=None,
        help="v1 服务健康检查地址（默认读取 MAKERHUB_V1_URL，否则 http://makerhub-app:8000）",
    )

    return parser


def _format_preflight_refusal(
    reason: str,
    detail: dict[str, Any],
    message: str = "",
) -> str:
    lines = [f"迁移被拒绝：{reason}"]
    if reason == "v0_running":
        lines.append("请先 docker compose stop 旧版 makerhub-app 与 makerhub-worker")
    elif reason == "insufficient_space":
        req_gib = int(detail.get("required_bytes") or 0) / (1024**3)
        avail_gib = int(detail.get("available_bytes") or 0) / (1024**3)
        lines.append(
            f"目标磁盘空间不足：需要 {req_gib:.2f} GiB，可用 {avail_gib:.2f} GiB，"
            "请清理磁盘空间或更换 --library-dir"
        )
    elif reason == "legacy_root_missing":
        lines.append("请检查 --legacy-root 或环境变量 MAKERHUB_V0_DATA_DIR 是否存在")
    elif reason in ("library_inside_legacy", "legacy_inside_library"):
        lines.append("请确保旧版数据目录与新版库目录互不嵌套")
    elif reason == "library_not_writable":
        lines.append("请检查目标库目录的写入权限")
    elif message:
        lines.append(message)
    return "\n".join(lines)


def _resolve_common_options(
    args: argparse.Namespace,
    *,
    default_report_name: str,
) -> tuple[Path, Path, str, Path]:
    legacy_root_raw = args.legacy_root or os.environ.get("MAKERHUB_V0_DATA_DIR", "").strip()
    legacy_root = Path(legacy_root_raw or "/app/data")

    legacy_url = (
        args.legacy_database_url or os.environ.get("MAKERHUB_V0_DATABASE_URL", "").strip()
    )
    if not legacy_url:
        raise ValueError(
            "参数错误：缺少旧版数据库连接串，请通过 --legacy-database-url 或环境变量 "
            "MAKERHUB_V0_DATABASE_URL 指定。"
        )

    if args.library_dir:
        library_dir = Path(args.library_dir)
    else:
        library_dir = get_settings().library_dir

    report_path = Path(args.report) if args.report else library_dir / default_report_name
    return legacy_root, library_dir, legacy_url, report_path


def main(argv: list[str] | None = None) -> int:
    """Parse migration CLI arguments and execute the selected subcommand."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code in (0, None) else 3

    default_report = (
        "cleanup-report.json" if args.command == "cleanup" else "migration-report.json"
    )
    try:
        legacy_root, library_dir, legacy_url, report_path = _resolve_common_options(
            args,
            default_report_name=default_report,
        )
    except (ValueError, ConfigError) as exc:
        print(str(exc), file=sys.stderr)
        return 3

    if args.command == "cleanup":
        v1_url = (
            args.v1_url
            or os.environ.get("MAKERHUB_V1_URL", "").strip()
            or "http://makerhub-app:8000"
        )
        opts = CleanupOptions(
            legacy_root=legacy_root,
            library_root=library_dir,
            legacy_url=legacy_url,
            v1_url=v1_url,
            confirm=bool(args.confirm),
            report_path=report_path,
        )
        return run_cleanup(opts).exit_code

    run_opts = RunOptions(
        legacy_root=legacy_root,
        library_root=library_dir,
        legacy_url=legacy_url,
        report_path=report_path,
        skip_items=tuple(getattr(args, "skip_item", []) or ()),
    )
    use_dry_run = args.command == "dry-run" or bool(getattr(args, "dry_run", False))
    runner = run_dry_run if use_dry_run else run_migrate

    try:
        result = runner(run_opts)
    except PreflightRefused as exc:
        reason = str(exc.detail.get("reason") or exc.code or "preflight_refused")
        print(_format_preflight_refusal(reason, dict(exc.detail), exc.message), file=sys.stderr)
        return 2

    if result.exit_code == 2 and isinstance(result.report.get("preflight_refused"), dict):
        refused = result.report["preflight_refused"]
        reason = str(refused.get("reason") or refused.get("code") or "preflight_refused")
        detail = dict(refused.get("detail") or {})
        message = str(refused.get("message") or "")
        print(_format_preflight_refusal(reason, detail, message), file=sys.stderr)

    return result.exit_code
