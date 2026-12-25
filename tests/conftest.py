import os

_TEST_DEFAULTS = {
    "API_ID": "123456",
    "API_HASH": "0123456789abcdef0123456789abcdef",
    "BOT_TOKEN": "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
    "DATABASE_URI": "mongodb://localhost:27017",
    "ADMINS": "123456789",
    "LOG_CHANNEL": "-1001234567890",
}

for _key, _val in _TEST_DEFAULTS.items():
    os.environ.setdefault(_key, _val)
