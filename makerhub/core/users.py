"""User accounts, password hashing, admin bootstrap, sessions, and login throttling."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import hmac
import math
import os
from pathlib import Path
import secrets
from typing import Literal

from sqlalchemy import DateTime, ForeignKey, Integer, Text, case, delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Mapped, Session, mapped_column

from makerhub.core.db import Base, utcnow
from makerhub.core.errors import InvalidCredentials, ValidationFailed

PBKDF2_ITERATIONS = 390000
MIN_PASSWORD_LENGTH = 12
SESSION_TTL = timedelta(days=14)
SESSION_TOUCH_INTERVAL = timedelta(seconds=60)
LOGIN_FAILURE_LIMIT = 5
LOGIN_FAILURE_WINDOW = timedelta(minutes=15)
LOGIN_LOCK = timedelta(minutes=5)
BOOTSTRAP_FILENAME = "admin-bootstrap-password"


class User(Base):
    """ORM model for the ``users`` table."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False, server_default="", default="")
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    password_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class UserSession(Base):
    """ORM model for the ``user_sessions`` table (stores SHA-256 token hashes only)."""

    __tablename__ = "user_sessions"

    id_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class LoginFailure(Base):
    """ORM model for the ``login_failures`` rate-limiting table."""

    __tablename__ = "login_failures"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    failures: Mapped[int] = mapped_column(Integer, nullable=False)
    window_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


@dataclass(frozen=True)
class BootstrapResult:
    """Outcome of ensuring the initial admin account exists and is secured."""

    created: bool
    rotated: bool
    source: Literal["existing", "environment", "generated"]
    bootstrap_path: Path


def hash_password(password: str, salt: str | None = None) -> str:
    """Hash ``password`` using PBKDF2-HMAC-SHA256 in v0-compatible format."""
    secret = str(password or "")
    salt_value = salt or secrets.token_hex(16)
    iterations = PBKDF2_ITERATIONS
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        secret.encode("utf-8"),
        salt_value.encode("utf-8"),
        iterations,
    ).hex()
    return f"pbkdf2_sha256${iterations}${salt_value}${digest}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify ``password`` against a ``pbkdf2_sha256$<iter>$<salt>$<hex>`` hash."""
    raw_hash = str(stored_hash or "").strip()
    if not raw_hash:
        return False

    try:
        algorithm, iteration_raw, salt_value, digest = raw_hash.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        iterations = int(iteration_raw)
    except ValueError:
        return False

    if iterations <= 0:
        return False

    calculated = hashlib.pbkdf2_hmac(
        "sha256",
        str(password or "").encode("utf-8"),
        salt_value.encode("utf-8"),
        iterations,
    ).hex()
    return hmac.compare_digest(calculated, digest)


def _write_bootstrap_password(path: Path, password: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(8)}.tmp")
    descriptor = os.open(temporary_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            descriptor = -1
            handle.write(f"{password}\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temporary_path, path)
        path.chmod(0o600)
        directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        temporary_path.unlink(missing_ok=True)


def _prepare_generated_bootstrap_password(path: Path, candidate: str) -> str:
    try:
        _write_bootstrap_password(path, candidate)
        return candidate
    except FileExistsError:
        existing = path.read_text(encoding="utf-8").strip()
        if len(existing) < MIN_PASSWORD_LENGTH:
            raise RuntimeError(f"管理员 bootstrap 密码文件无效：{path}")
        path.chmod(0o600)
        return existing


def _resolve_bootstrap_password(
    bootstrap_path: Path,
    env_password: str | None,
) -> tuple[str, Literal["environment", "generated"]]:
    env_pw = (env_password or "").strip()
    if len(env_pw) >= MIN_PASSWORD_LENGTH:
        bootstrap_path.unlink(missing_ok=True)
        return env_pw, "environment"
    generated = _prepare_generated_bootstrap_password(bootstrap_path, secrets.token_urlsafe(24))
    return generated, "generated"


def ensure_admin(
    session: Session,
    *,
    config_dir: Path,
    env_password: str | None,
) -> BootstrapResult:
    """Ensure an admin user exists and rotate any default ``admin`` password."""
    bootstrap_path = config_dir / BOOTSTRAP_FILENAME
    has_users = session.execute(select(User.id).limit(1)).first() is not None

    if not has_users:
        password, source = _resolve_bootstrap_password(bootstrap_path, env_password)
        admin = User(
            username="admin",
            display_name="admin",
            password_hash=hash_password(password),
        )
        session.add(admin)
        session.flush()
        return BootstrapResult(
            created=True,
            rotated=False,
            source=source,
            bootstrap_path=bootstrap_path,
        )

    admin = session.execute(
        select(User).where(func.lower(User.username) == "admin")
    ).scalar_one_or_none()
    if admin is not None and verify_password("admin", admin.password_hash):
        password, source = _resolve_bootstrap_password(bootstrap_path, env_password)
        admin.password_hash = hash_password(password)
        admin.password_changed_at = utcnow()
        session.execute(delete(UserSession).where(UserSession.user_id == admin.id))
        session.flush()
        return BootstrapResult(
            created=False,
            rotated=True,
            source=source,
            bootstrap_path=bootstrap_path,
        )

    return BootstrapResult(
        created=False,
        rotated=False,
        source="existing",
        bootstrap_path=bootstrap_path,
    )


def authenticate(session: Session, username: str, password: str) -> User | None:
    """Authenticate a user by case-insensitive username and password."""
    clean_username = str(username or "").strip().lower()
    if not clean_username:
        return None
    user = session.execute(
        select(User).where(func.lower(User.username) == clean_username)
    ).scalar_one_or_none()
    if user is None or not verify_password(password, user.password_hash):
        return None
    return user


def _hash_session_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def create_session(session: Session, user: User) -> str:
    """Create a persistent session for ``user`` and return the raw cookie token."""
    raw = secrets.token_urlsafe(32)
    now = utcnow()
    row = UserSession(
        id_hash=_hash_session_token(raw),
        user_id=user.id,
        created_at=now,
        last_seen_at=now,
        expires_at=now + SESSION_TTL,
    )
    session.add(row)
    session.flush()
    return raw


def resolve_session(session: Session, raw: str) -> User | None:
    """Resolve a raw session token to its ``User``, pruning expired sessions."""
    if not raw:
        return None
    row = session.get(UserSession, _hash_session_token(raw))
    if row is None:
        return None
    now = utcnow()
    if row.expires_at <= now:
        session.delete(row)
        session.flush()
        return None
    if now - row.last_seen_at >= SESSION_TOUCH_INTERVAL:
        row.last_seen_at = now
        row.expires_at = now + SESSION_TTL
        session.flush()
    return session.get(User, row.user_id)


def delete_session(session: Session, raw: str) -> None:
    """Delete a session by its raw token."""
    if not raw:
        return
    session.execute(delete(UserSession).where(UserSession.id_hash == _hash_session_token(raw)))


def change_password(
    session: Session,
    user: User,
    current: str,
    new: str,
    *,
    config_dir: Path,
) -> None:
    """Verify current password, validate new password length, and invalidate sessions."""
    if not verify_password(current, user.password_hash):
        raise InvalidCredentials()
    if len(new) < MIN_PASSWORD_LENGTH:
        raise ValidationFailed(
            detail={
                "field": "new_password",
                "reason": "too_short",
                "min_length": MIN_PASSWORD_LENGTH,
            }
        )
    user.password_hash = hash_password(new)
    user.password_changed_at = utcnow()
    session.execute(delete(UserSession).where(UserSession.user_id == user.id))
    session.flush()
    (config_dir / BOOTSTRAP_FILENAME).unlink(missing_ok=True)


def login_retry_after(
    session: Session,
    key: str,
    *,
    now: datetime | None = None,
) -> int:
    """Return remaining lock seconds (rounded up), or 0 if login is allowed."""
    current_time = now or utcnow()
    locked_until = session.execute(
        select(LoginFailure.locked_until).where(LoginFailure.key == key)
    ).scalar_one_or_none()
    if locked_until is None:
        return 0
    remaining = (locked_until - current_time).total_seconds()
    if remaining <= 0:
        return 0
    return math.ceil(remaining)


def record_login_failure(
    session: Session,
    key: str,
    *,
    now: datetime | None = None,
) -> None:
    """Atomically record a failed login attempt and lock after ``LOGIN_FAILURE_LIMIT``."""
    current_time = now or utcnow()
    window_cutoff = current_time - LOGIN_FAILURE_WINDOW
    window_expired = LoginFailure.window_started_at <= window_cutoff
    next_failures = case((window_expired, 1), else_=LoginFailure.failures + 1)

    stmt = pg_insert(LoginFailure).values(
        key=key,
        failures=1,
        window_started_at=current_time,
        locked_until=None,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[LoginFailure.key],
        set_={
            "failures": next_failures,
            "window_started_at": case(
                (window_expired, current_time),
                else_=LoginFailure.window_started_at,
            ),
            "locked_until": case(
                (window_expired, None),
                (LoginFailure.failures + 1 >= LOGIN_FAILURE_LIMIT, current_time + LOGIN_LOCK),
                else_=LoginFailure.locked_until,
            ),
        },
    )
    session.execute(stmt)


def clear_login_failures(session: Session, key: str) -> None:
    """Remove any recorded login failures for ``key``."""
    session.execute(delete(LoginFailure).where(LoginFailure.key == key))
