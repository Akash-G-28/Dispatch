from app.core.config import Settings, get_settings


def test_defaults_are_local_demo_mode():
    settings = Settings(_env_file=None)
    assert settings.app_env == "local"
    assert settings.connector_mode == "demo"
    assert settings.database_url == "sqlite:///./workflow.db"
    assert settings.enable_playwright is False
    assert settings.github_token == ""


def test_environment_variables_override_defaults(monkeypatch):
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("APP_PORT", "9001")
    monkeypatch.setenv("CONNECTOR_MODE", "live")
    settings = Settings(_env_file=None)
    assert (settings.app_env, settings.app_port, settings.connector_mode) == (
        "staging",
        9001,
        "live",
    )


def test_empty_enable_docs_uses_local_default(monkeypatch):
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("ENABLE_DOCS", "   ")
    settings = Settings(_env_file=None)
    assert settings.enable_docs is None
    assert settings.docs_visible is True


def test_unknown_environment_variables_are_ignored(monkeypatch):
    monkeypatch.setenv("TOTALLY_UNRELATED_SETTING", "value")
    assert Settings(_env_file=None).app_env == "local"


def test_get_settings_is_cached():
    get_settings.cache_clear()
    try:
        assert get_settings() is get_settings()
    finally:
        get_settings.cache_clear()
