import pytest
from pathlib import Path
from makerhub.core.config import Settings, get_settings, override_settings, app_version
from makerhub.core.errors import ConfigError, MakerHubError

BASE = {"MAKERHUB_DATABASE_URL": "postgresql://u:p@db:5432/makerhub_v1"}


def test_from_env_defaults():
    s = Settings.from_env(BASE)
    assert s.database_url == BASE["MAKERHUB_DATABASE_URL"]
    assert s.library_dir == Path("/app/library")
    assert s.config_dir == Path("/app/config")
    assert s.cloakbrowser_url == "http://cloakbrowser:8080"
    assert s.cloakbrowser_timeout == 30
    assert s.worker_concurrency == 4
    assert s.trusted_proxies == []
    assert s.role == "app"


def test_from_env_parses_all_fields():
    s = Settings.from_env({
        **BASE,
        "MAKERHUB_LIBRARY_DIR": "/data/lib",
        "MAKERHUB_CONFIG_DIR": "/data/cfg",
        "MAKERHUB_CLOAKBROWSER_AUTH_TOKEN": "tok",
        "MAKERHUB_CLOAKBROWSER_PUBLIC_URL": "https://nas:9050",
        "MAKERHUB_CLOAKBROWSER_TIMEOUT": "12.5",
        "MAKERHUB_WORKER_CONCURRENCY": "2",
        "MAKERHUB_TRUSTED_PROXIES": " 10.0.0.0/8, 172.16.0.1 ,",
        "MAKERHUB_PROCESS_ROLE": "Worker",
    })
    assert s.library_dir == Path("/data/lib") and s.config_dir == Path("/data/cfg")
    assert s.cloakbrowser_token == "tok" and s.cloakbrowser_public_url == "https://nas:9050"
    assert s.cloakbrowser_timeout == 12.5 and s.worker_concurrency == 2
    assert s.trusted_proxies == ["10.0.0.0/8", "172.16.0.1"]
    assert s.role == "worker"


def test_missing_database_url_raises_config_error():
    with pytest.raises(ConfigError) as exc:
        Settings.from_env({})
    assert exc.value.code == "config_invalid"
    assert exc.value.detail == {"env": "MAKERHUB_DATABASE_URL"}


@pytest.mark.parametrize("env,value", [
    ("MAKERHUB_WORKER_CONCURRENCY", "0"),
    ("MAKERHUB_WORKER_CONCURRENCY", "abc"),
    ("MAKERHUB_CLOAKBROWSER_TIMEOUT", "-1"),
    ("MAKERHUB_PROCESS_ROLE", "legacy"),
])
def test_invalid_values_name_the_env(env, value):
    with pytest.raises(ConfigError) as exc:
        Settings.from_env({**BASE, env: value})
    assert exc.value.detail == {"env": env}


def test_override_settings_restores(monkeypatch):
    monkeypatch.setenv("MAKERHUB_DATABASE_URL", "postgresql://a/b")
    get_settings.cache_clear()
    with override_settings(worker_concurrency=9) as s:
        assert s.worker_concurrency == 9
        assert get_settings().worker_concurrency == 9
    assert get_settings().worker_concurrency == 4
    get_settings.cache_clear()


def test_app_version_env_wins(monkeypatch):
    monkeypatch.setenv("MAKERHUB_APP_VERSION", "v1-beta+abc123")
    assert app_version() == "v1-beta+abc123"


def test_app_version_reads_version_file(monkeypatch):
    monkeypatch.delenv("MAKERHUB_APP_VERSION", raising=False)
    version_file = Path(__file__).resolve().parents[3] / "VERSION"
    expected = version_file.read_text(encoding="utf-8").strip()
    assert app_version() == expected


def test_empty_optional_env_uses_defaults():
    s = Settings.from_env({
        **BASE,
        "MAKERHUB_LIBRARY_DIR": " ",
        "MAKERHUB_CLOAKBROWSER_URL": "",
        "MAKERHUB_CLOAKBROWSER_TIMEOUT": "",
        "MAKERHUB_WORKER_CONCURRENCY": "",
        "MAKERHUB_TRUSTED_PROXIES": " , ",
        "MAKERHUB_PROCESS_ROLE": "",
    })
    assert s.library_dir == Path("/app/library")
    assert s.cloakbrowser_url == "http://cloakbrowser:8080"
    assert s.cloakbrowser_timeout == 30.0
    assert s.worker_concurrency == 4
    assert s.trusted_proxies == []
    assert s.role == "app"


@pytest.mark.parametrize("value", ["0", "-0.5", "nan", "inf", "nope"])
def test_invalid_timeout_values(value):
    with pytest.raises(ConfigError) as exc:
        Settings.from_env({**BASE, "MAKERHUB_CLOAKBROWSER_TIMEOUT": value})
    assert exc.value.detail == {"env": "MAKERHUB_CLOAKBROWSER_TIMEOUT"}


def test_override_settings_when_already_cached_and_nested(monkeypatch):
    monkeypatch.setenv("MAKERHUB_DATABASE_URL", "postgresql://a/b")
    get_settings.cache_clear()
    assert get_settings().worker_concurrency == 4
    with override_settings(worker_concurrency=8):
        assert get_settings().worker_concurrency == 8
        with override_settings(role="worker"):
            current = get_settings()
            assert current.worker_concurrency == 8
            assert current.role == "worker"
        assert get_settings().role == "app"
        assert get_settings().worker_concurrency == 8
    assert get_settings().worker_concurrency == 4
    get_settings.cache_clear()


def test_makerhub_error_and_config_error_to_dict():
    err = MakerHubError()
    assert err.code == "makerhub_error"
    assert err.http_status == 400
    assert err.to_dict() == {"code": "makerhub_error", "message": "操作失败。", "detail": {}}

    cfg_err = ConfigError("bad env", detail={"env": "X"})
    assert cfg_err.code == "config_invalid"
    assert cfg_err.http_status == 500
    assert cfg_err.to_dict() == {"code": "config_invalid", "message": "bad env", "detail": {"env": "X"}}
