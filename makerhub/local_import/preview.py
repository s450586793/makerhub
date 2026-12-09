"""Three.js preview rendering and cover image persistence for local models."""

from __future__ import annotations

import base64
import binascii
import os
import re
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from makerhub.core.db import utcnow
from makerhub.core.errors import ValidationFailed
from makerhub.library.models import Model, ModelFile, ModelImage
from makerhub.library.storage import LibraryPaths, atomic_write_stream
from makerhub.local_import.errors import LocalImportError

PreviewRendererFn = Callable[[Path, str], bytes]

_NODE_DIR = Path(__file__).resolve().parent / "node"
_RENDERER_SCRIPT = _NODE_DIR / "local_preview_renderer.mjs"
_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_RENDER_SIZE = 720
_PREVIEWABLE_KINDS = frozenset({"3mf", "obj", "stl"})
_PREVIEWABLE_SUFFIXES = frozenset({".3mf", ".obj", ".stl"})
_DATA_URL_RE = re.compile(
    r"\Adata:image/(?P<subtype>png|jpeg|jpg|webp);base64,(?P<data>[A-Za-z0-9+/=\s]+)\Z",
    re.IGNORECASE,
)
_SUBTYPE_TO_EXT = {
    "png": ".png",
    "jpeg": ".jpg",
    "jpg": ".jpg",
    "webp": ".webp",
}
_SAFE_ENV_KEYS = frozenset(
    {
        "PATH",
        "HOME",
        "TMPDIR",
        "TEMP",
        "TMP",
        "LANG",
        "LC_ALL",
        "NODE_OPTIONS",
        "MAKERHUB_CHROMIUM_PATH",
        "CHROMIUM_PATH",
        "PUPPETEER_EXECUTABLE_PATH",
        "MAKERHUB_NODE_MODULES",
    }
)


def _safe_render_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k in _SAFE_ENV_KEYS}


def _truncate_error(text: str, limit: int = 400) -> str:
    cleaned = str(text or "").strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit]


def render_preview_png_via_node(
    model_file: Path,
    source_name: str,
    *,
    timeout_s: float = 60.0,
) -> bytes:
    """Render a 3D model file to a PNG image using the headless Three.js Node script."""
    if not _RENDERER_SCRIPT.is_file():
        raise RuntimeError("Three.js 预览渲染脚本不存在。")

    with tempfile.TemporaryDirectory(prefix="makerhub-preview-") as tmp_dir:
        output_path = Path(tmp_dir) / "preview.png"
        command = [
            "node",
            _RENDERER_SCRIPT.as_posix(),
            "--input",
            Path(model_file).as_posix(),
            "--output",
            output_path.as_posix(),
            "--name",
            source_name or Path(model_file).name,
            "--size",
            str(_DEFAULT_RENDER_SIZE),
        ]
        try:
            proc = subprocess.run(
                command,
                cwd=_REPO_ROOT.as_posix(),
                env=_safe_render_env(),
                capture_output=True,
                text=True,
                timeout=max(float(timeout_s), 5.0),
                check=False,
            )
        except FileNotFoundError as exc:
            raise RuntimeError("缺少 Node.js 运行时，无法生成 Three.js 预览图。") from exc
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError("Three.js 预览图生成超时。") from exc

        if proc.returncode != 0:
            detail = proc.stderr or proc.stdout or "Three.js 预览图生成失败。"
            raise RuntimeError(_truncate_error(detail))

        try:
            data = output_path.read_bytes()
        except OSError as exc:
            raise RuntimeError("Three.js 未输出有效预览图。") from exc
        if not data:
            raise RuntimeError("Three.js 输出的预览图为空。")
        return data


def mark_preview_failed(session: Session, model: Model, reason: str) -> Model:
    """Mark ``model`` preview generation as failed with a bounded error reason."""
    model.preview_status = "failed"
    model.preview_error = _truncate_error(reason or "预览生成失败。")
    model.updated_at = utcnow()
    session.flush()
    return model


def _upsert_cover_image(
    session: Session,
    paths: LibraryPaths,
    model: Model,
    rel_path: str,
    image_bytes: bytes,
) -> str:
    """Atomically write cover image bytes and record/update ``ModelImage`` and ``Model``."""
    model_dir = paths.abs(model.dir_rel)
    dest = model_dir / rel_path
    size, sha256 = atomic_write_stream(dest, [image_bytes])

    existing = session.scalar(
        select(ModelImage).where(
            ModelImage.model_id == model.id,
            ModelImage.rel_path == rel_path,
        )
    )
    if existing is None:
        session.add(
            ModelImage(
                model_id=model.id,
                kind="cover",
                instance_id=None,
                rel_path=rel_path,
                source_url="",
                position=0,
                size=size,
                sha256=sha256,
            )
        )
    else:
        existing.kind = "cover"
        existing.size = size
        existing.sha256 = sha256

    model.cover_rel = rel_path
    model.preview_status = "ready"
    model.preview_error = None
    model.updated_at = utcnow()
    session.flush()
    return rel_path


def _find_previewable_file(
    session: Session,
    paths: LibraryPaths,
    model: Model,
) -> tuple[ModelFile, Path] | None:
    files = session.scalars(
        select(ModelFile)
        .where(
            ModelFile.model_id == model.id,
            ModelFile.state == "present",
        )
        .order_by(ModelFile.id.asc())
    ).all()
    model_dir = paths.abs(model.dir_rel).resolve()
    for mf in files:
        suffix = Path(mf.rel_path).suffix.lower()
        if mf.kind.lower() not in _PREVIEWABLE_KINDS and suffix not in _PREVIEWABLE_SUFFIXES:
            continue
        candidate = (model_dir / mf.rel_path).resolve(strict=False)
        if not candidate.is_relative_to(model_dir):
            continue
        if candidate.is_file():
            return mf, candidate
    return None


def generate_model_preview(
    session: Session,
    paths: LibraryPaths,
    model: Model,
    *,
    renderer: PreviewRendererFn = render_preview_png_via_node,
) -> str:
    """Generate ``images/preview.png`` for ``model`` unless an image already exists."""
    existing_image = session.scalar(
        select(ModelImage)
        .where(ModelImage.model_id == model.id)
        .order_by(ModelImage.position.asc(), ModelImage.id.asc())
        .limit(1)
    )
    if existing_image is not None:
        if not model.cover_rel:
            model.cover_rel = existing_image.rel_path
        if model.preview_status == "pending":
            model.preview_status = "ready"
        session.flush()
        return model.cover_rel or existing_image.rel_path

    candidate = _find_previewable_file(session, paths, model)
    if candidate is None:
        exc = LocalImportError(
            "未找到可用于生成预览图的 3D 模型文件。",
            code="no_previewable_file",
            detail={"model_id": model.id},
        )
        mark_preview_failed(session, model, str(exc))
        raise exc

    mf, model_file = candidate
    try:
        png_bytes = renderer(model_file, mf.title or model_file.name)
        if not png_bytes:
            raise RuntimeError("渲染器返回了空的预览图。")
    except Exception as exc:
        mark_preview_failed(session, model, str(exc))
        raise

    return _upsert_cover_image(session, paths, model, "images/preview.png", png_bytes)


def save_client_preview_image(
    session: Session,
    paths: LibraryPaths,
    model: Model,
    data_url: str,
) -> str:
    """Decode a client-rendered ``data:image/...;base64,...`` payload and save it as cover."""
    match = _DATA_URL_RE.fullmatch((data_url or "").strip())
    if not match:
        raise ValidationFailed(detail={"field": "data_url"})

    subtype = match.group("subtype").lower()
    ext = _SUBTYPE_TO_EXT[subtype]
    try:
        image_bytes = base64.b64decode(match.group("data"), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValidationFailed(detail={"field": "data_url"}) from exc
    if not image_bytes:
        raise ValidationFailed(detail={"field": "data_url"})

    return _upsert_cover_image(session, paths, model, f"images/preview{ext}", image_bytes)
