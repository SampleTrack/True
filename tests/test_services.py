import importlib

import pytest

from app.config import get_settings
from app.services.access import check_access
from app.services.search import build_pagination_row
from app.state import state


@pytest.mark.parametrize(
    "module_name",
    [
        "app.bot",
        "app.plugins.access_guard",
        "app.plugins.admin",
        "app.plugins.broadcast",
        "app.plugins.channel",
        "app.plugins.commands",
        "app.plugins.filters",
        "app.plugins.group_search",
        "app.plugins.indexing",
        "app.plugins.inline",
        "app.plugins.pm_search",
        "app.plugins.settings",
        "app.web",
        "app.web.routes",
    ],
)
def test_modules_import_without_env_vars(module_name):
    mod = importlib.import_module(module_name)
    assert mod is not None


def test_pagination_row_middle_page():
    row = build_pagination_row(
        prefix="gpage",
        session_id="abc",
        offset=10,
        next_offset=20,
        total=35,
        page_size=10,
    )
    assert [btn.text for btn in row] == ["⏪ Back", "2/4", "Next ⏩"]
    assert row[0].callback_data == "gpage:abc:0"
    assert row[2].callback_data == "gpage:abc:20"


async def test_check_access_handles_bans_and_maintenance(monkeypatch):
    monkeypatch.setenv("API_ID", "12345")
    monkeypatch.setenv("API_HASH", "hash")
    monkeypatch.setenv("BOT_TOKEN", "123:token")
    monkeypatch.setenv("DATABASE_URI", "mongodb://localhost:27017")
    monkeypatch.setenv("ADMINS", "999")
    monkeypatch.setenv("LOG_CHANNEL", "-1001234567890")
    get_settings.cache_clear()

    orig_banned = set(state.banned_users)
    orig_maint = state.maintenance_mode
    try:
        state.banned_users = {100}
        state.maintenance_mode = False

        assert await check_access(None, 999, require_subscription=False) == (True, None)
        assert await check_access(None, 100, require_subscription=False) == (False, "banned")

        state.maintenance_mode = True
        assert await check_access(None, 200, require_subscription=False) == (
            False,
            "maintenance",
        )
        assert await check_access(None, 999, require_subscription=False) == (True, None)
    finally:
        state.banned_users = orig_banned
        state.maintenance_mode = orig_maint
        get_settings.cache_clear()


def test_legacy_file_doc_fallback_to_id():
    from app.db.media import FileDoc

    doc = FileDoc.from_mongo(
        {"_id": "BQACAgUAAxkBAAI", "file_name": "Legacy.mkv", "file_size": 100}
    )
    assert doc.file_unique_id == "BQACAgUAAxkBAAI"
    assert doc.file_id == "BQACAgUAAxkBAAI"

    modern = FileDoc.from_mongo(
        {
            "_id": "AgAD_unique",
            "file_id": "BQAC_file_id",
            "file_name": "Modern.mkv",
            "file_size": 200,
        }
    )
    assert modern.file_unique_id == "AgAD_unique"
    assert modern.file_id == "BQAC_file_id"


def test_memory_log_buffer():
    import logging

    from app.bot import configure_logging, get_recent_logs

    configure_logging()
    logging.getLogger("test_logger").info("hello_log_buffer")
    assert "hello_log_buffer" in get_recent_logs()
