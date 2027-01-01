# 🎬 True (v6.4.3) — Telegram File Search Bot

A high-speed Telegram bot that indexes media files from channels and delivers them on demand — with multi-stage ranked search, collapsible Quality/Language filters, instant inline results, force-subscribe, restart-safe verification tokens, automated promotions, unified group management, and MongoDB cleanup controls.

---

## ✨ Features

- 🔍 **Multi-stage ranked search** — noise-word stripping, glued token splitting (`kgf2` → `kgf 2`), `AND` `$text` + `textScore`, weighted title/year/quality/language re-ranking, unordered lookahead, relaxed core fallback, and zero-network local fuzzy spell-check (no extra Atlas indexes)
- 🎞 **Collapsible filter bar** — filter group & PM results by Quality (`480p`, `720p`, `1080p`, `4K`) or Language (`Hindi`, `English`, `Tamil`, `Telugu`, `Malayalam`, `Kannada`, `Marathi`, `Dual`)
- 📁 **Strict auto & manual indexing (`/index`)** — accepts valid `document`, `video`, and `audio` media; rejects non-media (`.zip`, `.pdf`, images, text, `.apk`), no-audio videos, corrupt, and duplicates
- 📩 **PM submission & `/request` workflows** — admins can index shared files/channel links directly; user file submissions & `/request` titles route to `LOG_CHANNEL` with approval/fulfillment buttons and PM notifications
- 👥 **Unified Group Suite** — all group/channel moderation, lifecycle, info, and purge commands consolidated into `plugins/group/manager.py`
- ⚙️ **Live CAPS `/settings` panel & `/admininfo`** — toggle features, intervals, maintenance mode, and inspect RAM, cache hit-rates, uptime, Atlas M0 disk usage, and deploy commit without restart
- 🔐 **Force-subscribe & restart-safe verification** — cached invite link + 12-hour tokens persisted in MongoDB
- 🧹 **Cleanup suite** — `/dbclean` (size buckets + Clean All Junk), `/noaudio` (12h resumable scan), `/cleangroup`, `/cleanpm`
- 📊 **Accurate `/stats`, `/recent`, `/top` & daily reports** sent to `LOG_CHANNEL` at 23:59 IST
- ⏳ **`FILE_CHANNEL`-only delivery & auto-delete** — indexed files are never sent in bot PM (always routed via `FILE_CHANNEL` with countdown notice and **Why Auto-Delete?** alert popup)
- 🌐 **Aiohttp health server** (`/` and `/health`) — returns live version, repo, branch, commit, and uptime for Render

---

## 🗂 Project Structure

```text
├── bot.py                   # Entry point, web server, startup analytics & daily reports
├── info.py                  # Env configuration & centralized BOT_VERSION ("6.4.3")
├── Script.py                # Modern boxed HTML UI/UX templates
├── utils.py                 # TTLCache, query parser, filters, analytics, settings & helpers
├── requirements.txt         # Lean Python 3.13 / Render-safe dependencies
├── database/
│   ├── __init__.py
│   ├── ia_filterdb.py       # Motor media collection, ranked search, fuzzy spell-check & cleanup
│   └── users_chats_db.py    # Users, groups, bot_settings, promo texts & search analytics
└── plugins/
    ├── __init__.py          # aiohttp web_server bootstrap
    ├── route.py             # / and /health JSON endpoint
    ├── core/
    │   ├── banned.py        # Banned users & disabled group guards
    │   ├── commands.py      # /start, /help, /about, /ping, /id, /recent, /top, /request, /stats, /admininfo, /ban, /unban, /users, /channel, /logs, /delete
    │   └── inline.py        # Instant latest + ranked inline search with Article fallback
    ├── filters/
    │   ├── gm_filter.py     # Group auto-filter, spam guard, filter bar & hub callbacks
    │   └── pm_filter.py     # PM filter, shared fmenu#/fset# filter callbacks & delinfo popup
    ├── group/
    │   └── manager.py       # All group & channel commands in one file
    ├── media/
    │   └── indexing.py      # Auto-index, /index, PM file/link submission & LOG_CHANNEL approval
    └── admin/
        ├── automation.py    # Live /settings panel, auto-promo, new-file notify & /cleanpm
        ├── broadcast.py     # Concurrent user/group broadcasts (prunes deleted accounts)
        ├── dbclean.py       # /dbclean size buckets, previews & junk removal
        └── noaudio.py       # /noaudio header parser & 12h resumable overnight scan
```

---

## 🚀 Deploy

### Prerequisites
- Python 3.10+ (Render tested with Python 3.13)
- MongoDB Atlas URI (M0 512 MB compatible)
- Telegram Bot Token from [@BotFather](https://t.me/BotFather)
- `API_ID` and `API_HASH` from [my.telegram.org](https://my.telegram.org)

### Install & Run
```bash
pip install -r requirements.txt
python bot.py
```

### Deploy on Render
1. Create a **Web Service**
2. Build command: `pip install -r requirements.txt`
3. Start command: `python bot.py`
4. Configure environment variables below

---

## ⚙️ Environment Variables

### Required
| Variable | Description |
|----------|-------------|
| `API_ID` | Telegram API ID from my.telegram.org |
| `API_HASH` | Telegram API Hash from my.telegram.org |
| `BOT_TOKEN` | Bot token from @BotFather |
| `DATABASE_URI` | MongoDB connection URI |
| `LOG_CHANNEL` | Channel/group ID for bot logs & approvals (integer) |
| `CHANNELS` | Space-separated IDs of channels to index files from |

### Optional — Bot Behaviour & Access
| Variable | Default | Description |
|----------|---------|-------------|
| `SESSION` | `Media_search` | Pyrogram session name |
| `DATABASE_NAME` | `Rajappan` | MongoDB database name |
| `COLLECTION_NAME` | `Telegram_files` | MongoDB collection name |
| `CACHE_TIME` | `300` | Inline query cache time (seconds) |
| `PORT` | `8080` | Port for the keep-alive web server |
| `PM_FILTER_ON` | `True` | Default PM file search access |
| `ADMINS` | _(empty)_ | Space-separated admin user IDs |
| `AUTH_USERS` | _(empty)_ | Space-separated extra authorised user IDs |
| `AUTH_CHANNEL` | _(none)_ | Channel ID for force-subscribe gate |

### Optional — Verification & Shortlinks
| Variable | Default | Description |
|----------|---------|-------------|
| `IS_VERIFY` | `True` | Enable token-based verification |
| `HOW_TO_VERIFY` | _(link)_ | Tutorial link shown in verify prompt |
| `SHORTLINK_URL` | `runurl.in` | Primary shortener domain |
| `SHORTLINK_API` | _(empty)_ | Primary shortener API key |
| `VERIFY2_URL` | `kingurl.in` | Secondary shortener domain |
| `VERIFY2_API` | _(empty)_ | Secondary shortener API key |

### Optional — File & UI Settings
| Variable | Default | Description |
|----------|---------|-------------|
| `CUSTOM_FILE_CAPTION` | _(none)_ | Caption template: `{file_name}`, `{file_size}`, `{file_caption}` |
| `PROTECT_CONTENT` | `False` | Prevent forwarding of sent files |
| `USE_CAPTION_FILTER` | `False` | Also search inside file captions |
| `AUTO_DELETE` | `False` | Auto-delete search results & delivered alerts |
| `FILE_CHANNEL` | `0` | Channel ID for indirect download links (`0` sends directly in PM) |
| `FILE_FORWARD` | _(link)_ | Fallback help link shown with file-ready alerts |
| `SINGLE_BUTTON` | `True` | Show file name + size in one button |
| `SPELL_CHECK_REPLY` | `True` | Local DB fuzzy spell-check suggestions when nothing found |
| `PICS` | _(telegra.ph URLs)_ | Space-separated URLs for `/start` photo rotation |
| `UPDATE_CHANNEL` | _(link)_ | Update channel URL |
| `SUPPORT_CHAT` | _(link)_ | Support group URL |

---

## 🤖 Commands

### User Commands
| Command | Description |
|---------|-------------|
| `/start` | Start the bot (separate Admin Hub vs User Home) or open a file deep link |
| `/help` | Show search guide & commands |
| `/about` | Show bot name, version & engine info |
| `/ping` | Check latency, uptime & version |
| `/id` | Show user, chat, replied message & forwarded chat IDs |
| `/recent` | Show latest 10 indexed files |
| `/top` | Show top 10 searched titles |
| `/request <name>` | Request a missing movie (notifies you when admins update) |
| `/verification` | Check your 12-hour verification status |

### Admin & Group Commands
| Command | Description |
|---------|-------------|
| `/settings` | Interactive CAPS bot settings, intervals & maintenance panel (PM) |
| `/stats` | Show total files, sizes, users, chats & MongoDB Atlas storage |
| `/admininfo` | Show RAM RSS, Python version, uptime, cache hit-rates, disk & deploy info |
| `/dbclean` | Size breakdown, Clean All Junk (incl. non-media zip/pdf/images), and previews |
| `/noaudio [limit\|overnight\|reset]` | 12-hour resumable scan & deletion of videos without audio |
| `/index` | Manually index historical channel posts with full criteria checks |
| `/cleangroup` / `/purge` / `/purgegroup` | Delete messages in-group, remotely via PM, or in channels |
| `/cleanpm` / `/purgepm` | Purge bot PM messages (up to 48h Telegram limit) |
| `/ban` / `/tban` / `/unban` | Group ban/unban (in PM: global bot DB ban/unban) |
| `/mute` / `/tmute` / `/unmute` | Mute, temp-mute, or unmute a group member |
| `/pin` / `/unpin` | Pin or unpin replied message in group |
| `/inkick` / `/dkick` / `/instatus` | Kick inactive/deleted accounts & inspect member statuses |
| `/ginfo` | Show group info card & bot admin permissions |
| `/addpromo` / `/listpromo` / `/delpromo` | Manage custom group promo texts |
| `/broadcast` / `/pinbroadcast` | Concurrent user broadcast (prunes deleted accounts) |
| `/grp_broadcast` / `/pin_grp_broadcast` | Concurrent group broadcast |
| `/disable` / `/enable` | Disable or re-enable a group |
| `/invite` / `/leave` / `/chats` | Group invite, leave & list controls |
| `/users` / `/channel` | Export database users / show indexed channels |
| `/delete` | Delete replied file from DB |
| `/logs` | Download the bot log file |

---

## 🛠️ Tech Stack

| Layer | Technology |
|-------|------------|
| Telegram client | [Pyrofork](https://github.com/Mayuri-Chan/pyrofork) |
| Database | MongoDB via [Motor](https://motor.readthedocs.io/) + [PyMongo](https://pymongo.readthedocs.io/) |
| Web server | [aiohttp](https://docs.aiohttp.org/) |
| Timezone | [pytz](https://pythonhosted.org/pytz/) |
| Hosting | [Render](https://render.com) |

---

## 📄 License

This project is licensed under the [MIT License](LICENSE).
