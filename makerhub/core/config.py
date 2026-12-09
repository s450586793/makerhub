"""Environment configuration, runtime overrides, and version lookup."""

from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache
import math
import os
from pathlib import Path
from typing import Iterator, Literal, Mapping

from pydantic import BaseModel, ConfigDict, Field

from makerhub.core.errors import ConfigError

_REPO_ROOT = Path(__file__).resolve().parents[2]
_override: Settings | None = None


def _env_str(environ: Mapping[str, str], name: str, default: str = "") -> str:
    raw = environ.get(name, "").strip()
    return raw if raw else default


def _env_int(environ: Mapping[str, str], name: str, default: int, *, minimum: int = 1) -> int:
    raw = environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"环境变量 {name} 无效", detail={"env": name}) from exc
    if value < minimum:
        raise ConfigError(f"环境变量 {name} 无效", detail={"env": name})
    return value


def _env_positive_float(environ: Mapping[str, str], name: str, default: float) -> float:
    raw = environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"环境变量 {name} 无效", detail={"env": name}) from exc
    if not math.isfinite(value) or value <= 0:
        raise ConfigError(f"环境变量 {name} 无效", detail={"env": name})
    return value


class Settings(BaseModel):
    """Validated MakerHub runtime settings loaded from environment variables."""

    model_config = ConfigDict(frozen=True)

    database_url: str
    library_dir: Path = Path("/app/library")
    config_dir: Path = Path("/app/config")
    cloakbrowser_url: str = "http://cloakbrowser:8080"
    cloakbrowser_token: str = ""
    cloakbrowser_public_url: str = ""
    cloakbrowser_timeout: float = 30.0
    worker_concurrency: int = 4
    trusted_proxies: list[str] = Field(default_factory=list)
    role: Literal["app", "worker"] = "app"

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> Settings:
        """Build and validate a Settings instance from an environment mapping."""
        database_url = _env_str(environ, "MAKERHUB_DATABASE_URL")
        if not database_url:
            raise ConfigError(
                "环境变量 MAKERHUB_DATABASE_URL 无效",
                detail={"env": "MAKERHUB_DATABASE_URL"},
            )

        role_raw = _env_str(environ, "MAKERHUB_PROCESS_ROLE", "app").lower()
        if role_raw not in ("app", "worker"):
            raise ConfigError(
                "环境变量 MAKERHUB_PROCESS_ROLE 无效",
                detail={"env": "MAKERHUB_PROCESS_ROLE"},
            )

        proxies_raw = _env_str(environ, "MAKERHUB_TRUSTED_PROXIES")
        trusted_proxies = (
            [item.strip() for item in proxies_raw.split(",") if item.strip()]
            if proxies_raw
            else []
        )

        return cls(
            database_url=database_url,
            library_dir=Path(_env_str(environ, "MAKERHUB_LIBRARY_DIR", "/app/library")),
            config_dir=Path(_env_str(environ, "MAKERHUB_CONFIG_DIR", "/app/config")),
            cloakbrowser_url=_env_str(
                environ, "MAKERHUB_CLOAKBROWSER_URL", "http://cloakbrowser:8080"
            ),
            cloakbrowser_token=_env_str(environ, "MAKERHUB_CLOAKBROWSER_AUTH_TOKEN"),
            cloakbrowser_public_url=_env_str(environ, "MAKERHUB_CLOAKBROWSER_PUBLIC_URL"),
            cloakbrowser_timeout=_env_positive_float(
                environ, "MAKERHUB_CLOAKBROWSER_TIMEOUT", 30.0
            ),
            worker_concurrency=_env_int(
                environ, "MAKERHUB_WORKER_CONCURRENCY", 4, minimum=1
            ),
            trusted_proxies=trusted_proxies,
            role=role_raw,  # type: ignore[arg-type]
        )


@lru_cache(maxsize=1)
def _load_settings() -> Settings:
    return Settings.from_env(os.environ)


def get_settings() -> Settings:
    """Return active settings, respecting any active override_settings context."""
    if _override is not None:
        return _override
    return _load_settings()


get_settings.cache_clear = _load_settings.cache_clear  # type: ignore[attr-defined]
get_settings.cache_info = _load_settings.cache_info  # type: ignore[attr-defined]


@contextmanager
def override_settings(**kw: object) -> Iterator[Settings]:
    """Temporarily override fields on the current Settings within a context."""
    global _override
    previous = _override
    updated = get_settings().model_copy(update=kw)
    _override = updated
    try:
        yield updated
    finally:
        _override = previous


def app_version() -> str:
    """Resolve application version from env, repository VERSION file, or dev fallback."""
    env_version = os.environ.get("MAKERHUB_APP_VERSION", "").strip()
    if env_version:
        return env_version
    version_file = _REPO_ROOT / "VERSION"
    if version_file.is_file():
        file_version = version_file.read_text(encoding="utf-8").strip()
        if file_version:
            return file_version
    return "0.0.0-dev"
