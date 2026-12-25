import pytest

from app.config import ConfigError, get_settings, load_settings, telegram_url


def test_full_telegram_url_is_not_prefixed_twice():
    assert telegram_url("https://t.me/example") == "https://t.me/example"


def test_username_becomes_url():
    assert telegram_url("@example") == "https://t.me/example"


def test_empty_value_is_none():
    assert telegram_url("") is None
    assert telegram_url("   ") is None


def test_load_settings_validates_required_fields(monkeypatch):
    for key in ("API_ID", "API_HASH", "BOT_TOKEN", "DATABASE_URI", "ADMINS", "LOG_CHANNEL"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ConfigError) as exc:
        load_settings()
    message = str(exc.value)
    assert "API_ID is required" in message
    assert "DATABASE_URI is required" in message


def test_load_settings_succeeds_with_valid_env(monkeypatch):
    monkeypatch.setenv("API_ID", "12345")
    monkeypatch.setenv("API_HASH", "hash")
    monkeypatch.setenv("BOT_TOKEN", "123:token")
    monkeypatch.setenv("DATABASE_URI", "mongodb://localhost:27017")
    monkeypatch.setenv("ADMINS", "1001, 1002")
    monkeypatch.setenv("LOG_CHANNEL", "-1001234567890")
    monkeypatch.setenv("SUPPORT_CHAT", "@my_support")

    get_settings.cache_clear()
    try:
        cfg = get_settings()
        assert cfg.api_id == 12345
        assert cfg.admins == (1001, 1002)
        assert cfg.support_chat == "https://t.me/my_support"
        assert cfg.port == 8080
    finally:
        get_settings.cache_clear()
