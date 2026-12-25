# True Telegram File Search Bot (v6.0)

A fast, modular Telegram bot (Pyrofork + Motor + aiohttp) that indexes documents, videos, and audio from configured channels, searches them in groups, private messages, and inline mode, and delivers files directly to users.

## Architecture

```text
app/
├── __init__.py          # Package version
├── __main__.py          # `python -m app` entrypoint
├── bot.py               # Bot lifecycle, daily report worker, HTTP server
├── config.py            # Lazy-loaded, validated Settings dataclass
├── state.py             # In-memory runtime state
├── texts.py             # HTML message templates
├── db/                  # MongoDB client, index helpers, media, sessions, users
├── services/            # Access control, deletion worker, delivery, formatting, HTTP, search, verification
├── plugins/             # Pyrogram handlers (commands, search, inline, indexing, broadcast, admin, settings)
└── web/                 # aiohttp health & readiness endpoints (`/`, `/health/live`, `/health/ready`)
```

## Key Features

- **Channel Indexing**: Automatic indexing for `CHANNELS` plus `/index <chat_id> <first_id> <last_id>` with `FloodWait` handling and `file_unique_id` deduplication.
- **Search Everywhere**: Group search, private message search, and inline mode (`@bot query | video`) with pagination and spell-check suggestions.
- **Safe Callback & Session State**: Short-lived MongoDB TTL collections for callback refs, search sessions, and single-use SHA-256 verification tokens.
- **Group Moderation & Settings**: Per-group `/settings` toggles for button layout, protected content, spell check, auto-delete, link deletion, forwarded message deletion, and media deletion.
- **Admin & Broadcast Tools**: `/broadcast`, `/groupbroadcast`, `/pinbroadcast` with distributed MongoDB locks and cancellation; `/ban`, `/unban`, `/disable`, `/enable`, `/maintenance`, `/stats`, `/users`, `/chats`.
- **Health Checks**: `/health/live` and `/health/ready` (verifies Telegram connection and MongoDB ping).

## Quick Start

```bash
python -m venv .venv
source .venv/bin/activate
pip install --upgrade pip && pip install -r requirements.txt
cp .env.example .env
# Edit .env with your credentials, then:
python -m app
```

## Development & Checks

```bash
python -m compileall -q app main.py tests
ruff check .
ruff format --check .
pytest -q
```