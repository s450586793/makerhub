import os
import stat
from datetime import timedelta

import pytest

from makerhub.core import users
from makerhub.core.db import utcnow
from makerhub.core.errors import InvalidCredentials, ValidationFailed


def test_hash_format_and_verify():
    h = users.hash_password("correct horse battery", salt="abc")
    assert h.startswith("pbkdf2_sha256$1000$abc$")
    assert users.verify_password("correct horse battery", h)
    assert not users.verify_password("wrong", h)
    assert not users.verify_password("x", "md5$1$a$b")


def test_ensure_admin_generated_writes_0600_file(db_session, tmp_path):
    r = users.ensure_admin(db_session, config_dir=tmp_path, env_password=None)
    assert (r.created, r.source) == (True, "generated")
    pw = r.bootstrap_path.read_text().strip()
    assert len(pw) >= 12 and stat.S_IMODE(os.stat(r.bootstrap_path).st_mode) == 0o600
    assert users.authenticate(db_session, "ADMIN", pw) is not None
    again = users.ensure_admin(db_session, config_dir=tmp_path, env_password=None)
    assert (again.created, again.rotated, again.source) == (False, False, "existing")


def test_ensure_admin_env_password_and_short_env_ignored(db_session, tmp_path):
    r = users.ensure_admin(db_session, config_dir=tmp_path, env_password="short")
    assert r.source == "generated"
    db_session.query(users.User).delete()
    r2 = users.ensure_admin(db_session, config_dir=tmp_path, env_password="env-password-123")
    assert r2.source == "environment" and not r2.bootstrap_path.exists()
    assert users.authenticate(db_session, "admin", "env-password-123")


def test_ensure_admin_rotates_default_admin_password(db_session, tmp_path):
    db_session.add(users.User(username="admin", password_hash=users.hash_password("admin")))
    db_session.flush()
    r = users.ensure_admin(db_session, config_dir=tmp_path, env_password="env-password-123")
    assert r.rotated is True
    assert users.authenticate(db_session, "admin", "admin") is None


def test_session_lifecycle_and_expiry(db_session, tmp_path):
    users.ensure_admin(db_session, config_dir=tmp_path, env_password="env-password-123")
    user = users.authenticate(db_session, "admin", "env-password-123")
    raw = users.create_session(db_session, user)
    assert users.resolve_session(db_session, raw).id == user.id
    assert db_session.get(users.UserSession, raw) is None  # 只存哈希
    row = db_session.query(users.UserSession).one()
    row.expires_at = utcnow() - timedelta(seconds=1)
    db_session.flush()
    assert users.resolve_session(db_session, raw) is None
    assert db_session.query(users.UserSession).count() == 0


def test_change_password_rules(db_session, tmp_path):
    r = users.ensure_admin(db_session, config_dir=tmp_path, env_password=None)
    pw = r.bootstrap_path.read_text().strip()
    user = users.authenticate(db_session, "admin", pw)
    users.create_session(db_session, user)
    with pytest.raises(InvalidCredentials):
        users.change_password(db_session, user, "nope", "new-password-123", config_dir=tmp_path)
    with pytest.raises(ValidationFailed) as exc:
        users.change_password(db_session, user, pw, "short", config_dir=tmp_path)
    assert exc.value.detail["min_length"] == 12
    users.change_password(db_session, user, pw, "new-password-123", config_dir=tmp_path)
    assert db_session.query(users.UserSession).count() == 0
    assert not r.bootstrap_path.exists()


def test_login_throttle_locks_after_five_failures(db_session):
    t0 = utcnow()
    for i in range(4):
        users.record_login_failure(db_session, "1.2.3.4|admin", now=t0 + timedelta(seconds=i))
    assert users.login_retry_after(db_session, "1.2.3.4|admin", now=t0 + timedelta(seconds=5)) == 0
    users.record_login_failure(db_session, "1.2.3.4|admin", now=t0 + timedelta(seconds=5))
    assert users.login_retry_after(db_session, "1.2.3.4|admin", now=t0 + timedelta(seconds=5)) == 300
    assert users.login_retry_after(db_session, "1.2.3.4|admin", now=t0 + timedelta(seconds=306)) == 0
    users.clear_login_failures(db_session, "1.2.3.4|admin")
    assert users.login_retry_after(db_session, "1.2.3.4|admin", now=t0) == 0


def test_login_failure_window_resets(db_session):
    t0 = utcnow()
    for i in range(4):
        users.record_login_failure(db_session, "k", now=t0)
    users.record_login_failure(db_session, "k", now=t0 + timedelta(minutes=16))
    assert users.login_retry_after(db_session, "k", now=t0 + timedelta(minutes=16)) == 0
