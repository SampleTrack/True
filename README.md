# 🎬 True — Telegram File Search Bot

A Telegram bot that indexes media files from channels and delivers them to users on demand — with inline, group, and PM search, force-subscribe, verification tokens, and admin controls.

---

## ✨ Features

- 🔍 **Inline, group & PM file search** with spell-check fallback
- 📁 **Auto-indexing** of media from configured Telegram channels
- 🔐 **Force-subscribe** gate before users can access files
- 🪙 **Token-based verification** system with 12-hour validity
- 📢 **Broadcast** to all users and groups (with admin cancel support)
- 🚫 **Ban/unban** users and disable/enable groups
- 📊 **Daily stats report** auto-sent to your log channel at 23:59 IST
- 🔒 **Content protection** — optional `protect_content` on sends
- 🗑️ **Auto-delete** bot search results and file-channel posts after 10 minutes
- 🌐 **Aiohttp web server** — keeps the bot alive on platforms like Render

---

## 🚀 Deploy

### Prerequisites
- Python 3.10+
- MongoDB Atlas URI (or self-hosted)
- Telegram Bot Token from [@BotFather](https://t.me/BotFather)
- `API_ID` and `API_HASH` from [my.telegram.org](https://my.telegram.org)

### Install Dependencies
```bash
pip install -r requirements.txt
```

### Run Locally
```bash
python bot.py
```

### Deploy on Render
1. Create a **Web Service** (or Worker if not exposing HTTP)
2. Set build command: `pip install -r requirements.txt`
3. Set start command: `python bot.py`
4. Add all environment variables from the table below

---

## ⚙️ Environment Variables

### Required

| Variable | Description |
|----------|-------------|
| `API_ID` | Telegram API ID from my.telegram.org |
| `API_HASH` | Telegram API Hash from my.telegram.org |
| `BOT_TOKEN` | Bot token from @BotFather |
| `DATABASE_URI` | MongoDB connection URI |
| `LOG_CHANNEL` | Channel/group ID for bot logs (integer) |
| `CHANNELS` | Space-separated IDs of channels to index files from |

### Optional — Bot Behaviour

| Variable | Default | Description |
|----------|---------|-------------|
| `SESSION` | `Media_search` | Pyrogram session name |
| `DATABASE_NAME` | `Rajappan` | MongoDB database name |
| `COLLECTION_NAME` | `Telegram_files` | MongoDB collection name |
| `CACHE_TIME` | `300` | Inline query cache time (seconds) |
| `PORT` | `8080` | Port for the keep-alive web server |
| `PM_FILTER_ON` | `True` | Enable PM file search for admins & authorized users |

### Optional — Access Control

| Variable | Default | Description |
|----------|---------|-------------|
| `ADMINS` | _(empty)_ | Space-separated admin user IDs |
| `AUTH_USERS` | _(empty)_ | Space-separated IDs of extra authorised users |
| `AUTH_CHANNEL` | _(none)_ | Channel ID for force-subscribe gate |
| `AUTH_GROUP` | _(none)_ | Space-separated group IDs |

### Optional — Verification & Shortlinks

| Variable | Default | Description |
|----------|---------|-------------|
| `IS_VERIFY` | `True` | Enable token-based verification |
| `HOW_TO_VERIFY` | _(link)_ | Tutorial link shown in verify prompt |
| `SHORTLINK_URL` | `runurl.in` | Primary shortener domain |
| `SHORTLINK_API` | _(empty)_ | Primary shortener API key |
| `VERIFY2_URL` | `kingurl.in` | Secondary shortener domain |
| `VERIFY2_API` | _(empty)_ | Secondary shortener API key |

### Optional — File & Caption Settings

| Variable | Default | Description |
|----------|---------|-------------|
| `CUSTOM_FILE_CAPTION` | _(none)_ | Caption template: `{file_name}`, `{file_size}`, `{file_caption}` |
| `BATCH_FILE_CAPTION` | _(same as above)_ | Caption template for batch sends |
| `PROTECT_CONTENT` | `False` | Prevent forwarding of sent files |
| `USE_CAPTION_FILTER` | `False` | Also search inside file captions |
| `AUTO_DELETE` | `False` | Auto-delete default group setting |
| `FILE_CHANNEL` | `0` | Channel ID where files are forwarded before sending download link (`0` sends directly in PM) |
| `FILE_FORWARD` | _(link)_ | Fallback link if user can't access file channel |

### Optional — UI & Channels

| Variable | Default | Description |
|----------|---------|-------------|
| `SINGLE_BUTTON` | `True` | Show file name + size in one button |
| `SPELL_CHECK_REPLY` | `True` | Suggest similar titles when nothing found |
| `MAX_LIST_ELM` | _(none)_ | Limit list elements in log summary |
| `MELCOW_NEW_USERS` | `True` | Default welcome setting |
| `PICS` | _(telegra.ph URLs)_ | Space-separated URLs for `/start` photo rotation |
| `MELCOW_PIC` | _(telegra.ph URLs)_ | Space-separated URLs for welcome photos |
| `UPDATE_CHANNEL` | _(link)_ | Your update channel link (shown in buttons) |
| `SUPPORT_CHAT` | _(link)_ | Your support group link |

---

## 🤖 Commands

### User Commands
| Command | Description |
|---------|-------------|
| `/start` | Start the bot / get a file via deep link |
| `/verification` | Check your current verification status |

### Admin Commands
| Command | Description |
|---------|-------------|
| `/broadcast` | Broadcast a message to all users (reply to a message) |
| `/pinbroadcast` | Broadcast and pin the message |
| `/grp_broadcast` | Broadcast to all groups |
| `/pin_grp_broadcast` | Broadcast to all groups and pin |
| `/ban <user_id>` | Ban a user |
| `/unban <user_id>` | Unban a user |
| `/disable <chat_id> [reason]` | Disable a group |
| `/enable <chat_id>` | Re-enable a group |
| `/stats` | Show total files, users, chats and DB size |
| `/invite <chat_id>` | Generate an invite link for a chat |
| `/leave <chat_id>` | Make the bot leave a chat |
| `/users` | List all users in the database |
| `/chats` | List all groups in the database |
| `/channel` | Show all indexed channels |
| `/logs` | Get the bot log file |
| `/delete` | Delete a file from the database (reply to file) |
| `/dbclean` | Inspect size breakdown and clean corrupt/duplicate/<100MB/audio media & corrupt users/groups |
| `/cleangroup` | Delete group messages from 1 (or replied message) to latest |
| `/cleanpm` | Purge bot PM messages (up to 48h Telegram limit) |
| `/settings` | Interactive CAPS bot settings & maintenance mode panel |
| `/addpromo` / `/listpromo` / `/delpromo` | Manage custom group promo texts |

---

## 📂 Project Structure

```
.
├── bot.py                  # Entry point — Bot class, startup, report & automation tasks
├── info.py                 # All config via environment variables
├── utils.py                # Shared helpers, TTLCache, HTTP session, settings & verification
├── Script.py               # All bot message templates
├── requirements.txt        # Python dependencies
├── logging.conf            # Rotating file + console logging configuration
├── database/
│   ├── ia_filterdb.py      # Media indexing and search (MongoDB + umongo)
│   └── users_chats_db.py   # Users, groups, bans, CAPS settings, promo texts, indexes
└── plugins/
    ├── __init__.py         # Aiohttp web server setup
    ├── route.py            # Health-check route
    ├── automation.py       # /settings UI, /cleanpm, auto-promo, new-file notifications
    ├── banned.py           # Banned user/chat filters
    ├── broadcast.py        # Broadcast to users and groups
    ├── channel.py          # Auto-save media from indexed channels
    ├── commands.py         # /start, file delivery, batch/DSTORE, verify, admin utils
    ├── dbclean.py          # /dbclean size breakdown & database cleanup
    ├── gm_filter.py        # Group auto-filter, /cleangroup, callbacks, spell-check
    ├── inline.py           # Inline query handler
    ├── p_ttishow.py        # Group join logging, admin group/user commands
    └── pm_filter.py        # PM auto-filter for admins & authorized users
```

---

## 🛠️ Tech Stack

| Layer | Technology |
|-------|------------|
| Telegram client | [Pyrofork](https://github.com/Mayuri-Chan/pyrofork) (Pyrogram fork) |
| Database | MongoDB via [Motor](https://motor.readthedocs.io/) (async) + [uMongo](https://umongo.readthedocs.io/) |
| Web server | [aiohttp](https://docs.aiohttp.org/) |
| HTML parsing | [BeautifulSoup4](https://www.crummy.com/software/BeautifulSoup/) |
| Hosting | [Render](https://render.com) |

---

## 📄 License

This project is licensed under the [MIT License](LICENSE).
