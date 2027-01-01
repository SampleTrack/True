# 🎬 True (v6.3.0) — Telegram File Search Bot

A high-speed Telegram bot that indexes media files from channels and delivers them on demand — with ranked inline, group, and PM search, force-subscribe, restart-safe verification tokens, automated promotions, and MongoDB cleanup controls.

---

## ✨ Features

- 🔍 **Ranked inline, group & PM search** (`AND` `$text` + `textScore` ranking, 0-sec latest inline query, and cached spell-check)
- 📁 **Strict auto & manual indexing (`/index`)** — accepts `document`, `video`, and `audio` media; rejects non-media (`.zip`, `.pdf`, images, text), no-audio videos, corrupt, & duplicates
- 📩 **PM submission & approval** — admins can index shared files/channel links directly; non-admin submissions go to `LOG_CHANNEL` for admin approval with user notifications
- ⚙️ **Live CAPS `/settings` panel** — toggle features, promo/notify intervals, maintenance mode, and group auto-clean without restart
- 🔐 **Force-subscribe** gate with cached invite link generation
- 🪙 **Restart-safe verification** — 12-hour tokens persisted across restarts
- 📢 **Concurrent broadcasts** — parallel delivery with automatic pruning of deleted Telegram user accounts
- 🧹 **Cleanup suite** — `/dbclean` (size buckets + one-click Clean All Junk), `/cleangroup` (in-group & remote PM), `/cleanpm`
- 📊 **Cached `/stats` & daily reports** sent to `LOG_CHANNEL` at 23:59 IST
- 🌐 **Aiohttp health server** (`/` and `/health`) — keeps the bot alive on platforms like Render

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
4. Add environment variables from the table below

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
| `PM_FILTER_ON` | `True` | Default PM file search access |

### Optional — Access Control

| Variable | Default | Description |
|----------|---------|-------------|
| `ADMINS` | _(empty)_ | Space-separated admin user IDs |
| `AUTH_USERS` | _(empty)_ | Space-separated IDs of extra authorised users |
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
| `BATCH_FILE_CAPTION` | _(same as above)_ | Caption template for batch sends |
| `PROTECT_CONTENT` | `False` | Prevent forwarding of sent files |
| `USE_CAPTION_FILTER` | `False` | Also search inside file captions |
| `AUTO_DELETE` | `False` | Auto-delete search results & delivered alerts |
| `FILE_CHANNEL` | `0` | Channel ID for indirect download links (`0` sends directly in PM) |
| `FILE_FORWARD` | _(link)_ | Fallback link if user can't access file channel |
| `SINGLE_BUTTON` | `True` | Show file name + size in one button |
| `SPELL_CHECK_REPLY` | `True` | Suggest similar titles when nothing found |
| `PICS` | _(telegra.ph URLs)_ | Space-separated URLs for `/start` photo rotation |
| `UPDATE_CHANNEL` | _(link)_ | Update channel URL |
| `SUPPORT_CHAT` | _(link)_ | Support group URL |

---

## 🤖 Commands

### User Commands
| Command | Description |
|---------|-------------|
| `/start` | Start the bot / open a file deep link |
| `/help` | Show how to search & use the bot |
| `/about` | Show bot info & version |
| `/ping` | Check latency, uptime & version |
| `/verification` | Check your 12-hour verification status |
| `/song` / `/mp3` | Download audio/MP3 from YouTube (PM) |
| `/video` / `/mp4` | Download video/MP4 from YouTube |

### Admin Commands
| Command | Description |
|---------|-------------|
| `/settings` | Interactive CAPS bot settings, intervals & maintenance panel |
| `/stats` | Show total files, sizes, users, chats & MongoDB storage |
| `/dbclean` | Size breakdown, Clean All Junk (incl. non-media zip/pdf/images), and DB cleanup |
| `/noaudio [limit\|overnight\|reset]` | 12-hour resumable scan & deletion of videos without audio |
| `/index` | Manually index historical channel posts with full criteria checks |
| `/cleangroup` | Delete group messages (in-group or `/cleangroup <group_id>`) |
| `/cleanpm` | Purge bot PM messages (up to 48h Telegram limit) |
| `/ban` / `/tban` / `/unban` | Group ban/unban (in PM: global bot DB ban/unban) |
| `/mute` / `/tmute` / `/unmute` | Mute, temp-mute, or unmute a group member |
| `/pin` / `/unpin` | Pin or unpin replied message in group |
| `/inkick` / `/dkick` / `/instatus` | Kick inactive/deleted accounts & inspect member statuses |
| `/addpromo` / `/listpromo` / `/delpromo` | Manage custom group promo texts |
| `/broadcast` / `/pinbroadcast` | Concurrent user broadcast (prunes deleted accounts) |
| `/grp_broadcast` / `/pin_grp_broadcast` | Concurrent group broadcast |
| `/disable` / `/enable` | Disable or enable a group |
| `/invite` / `/leave` | Group invite or leave controls |
| `/users` / `/chats` | Export database user/chat lists |
| `/channel` | Show indexed channels |
| `/delete` | Delete replied file from DB |
| `/logs` | Download the bot log file |

---

## 🛠️ Tech Stack

| Layer | Technology |
|-------|------------|
| Telegram client | [Pyrofork](https://github.com/Mayuri-Chan/pyrofork) (Pyrogram fork) |
| Database | MongoDB via [Motor](https://motor.readthedocs.io/) + [PyMongo](https://pymongo.readthedocs.io/) |
| Media downloads | [yt-dlp](https://github.com/yt-dlp/yt-dlp) |
| Web server | [aiohttp](https://docs.aiohttp.org/) |
| HTML parsing | [BeautifulSoup4](https://www.crummy.com/software/BeautifulSoup/) |
| Hosting | [Render](https://render.com) |

---

## 📄 License

This project is licensed under the [MIT License](LICENSE).
