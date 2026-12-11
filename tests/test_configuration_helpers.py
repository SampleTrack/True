from info import telegram_url


def test_full_telegram_url_is_not_prefixed_twice():
    assert (
        telegram_url("https://t.me/example")
        == "https://t.me/example"
    )


def test_username_becomes_url():
    assert telegram_url("@example") == "https://t.me/example"


def test_empty_value_is_none():
    assert telegram_url("") is None