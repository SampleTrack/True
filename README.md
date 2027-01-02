# 🎬 True (v6.10.0) — Telegram File Search Bot

A high-speed Telegram bot that indexes media files from channels and delivers them on demand — with multi-stage ranked search, microsecond RAM candidate pooling, Option B tag-first buttons, instant `Prev`/`Next` paging, strict Article inline cards, conversion-first force-subscribe, restart-safe verification tokens, 4-tab live `/settings`, automated promotions, advanced mode-based `/broadcast`, multi-step safe `/deleteall`, unified group/channel moderation, PM auto-clean, and safe-mode chat purging.

---

## ✨ Features

- 🔍 **Ultra-fast ranked search & RAM Pool Engine** — noise-word stripping, glued token splitting (`kgf2` → `kgf 2`), `AND` `$text` + `textScore`, fast `$text` core fallback before regex scans, punctuation-normalized exact/prefix ranking, trailer/sample demotion, `POOL_CACHE` (`200` candidates), and zero-network local fuzzy spell-check (no extra Atlas indexes)
- 🎞 **Clean Option B buttons & instant `‹ Prev` / `Next ›` paging** — shows `[Size · Quality · Lang] Title` per file with zero filter-bar clutter, RAM-cached microsecond paging, concurrent markup edit + callback answer, and `✕ Close`
- 🪪 **Strict Article inline mode (`Option A`)** — returns clean metadata cards linking straight through Force-Sub and `FILE_CHANNEL` without exposing raw cached files or `DOCUMENT_INVALID` errors
- 📢 **Advanced `/broadcast` & `/pinbroadcast`** — interactive pre-flight mode picker (`Active Only`, `Full Retry (All)`, `Blocked Only`), bulk `is_blocked` tracking & recovery detection, deactivated-account cleanup, live progress bar, send speed (`msg/s`), and ETA
- 🗑 **Safe `/deleteall` index wipe** — 3-step PM-only safeguard (`Warning Card` → `Continue` → time-limited `WIPE-XXXXXX` code), blocks wipes during `/index`, drops & recreates `Telegram_files` indexes in `< 1s`, preserves users/groups/settings, and logs audit events
- 📁 **Admin-only indexing (`/index` & PM)** — accepts valid `document`, `video`, and `audio` media from channels or admins; rejects non-media (`.zip`, `.pdf`, images, text, `.apk`), corrupt, and duplicates
- 🧹 **PM auto-clean guard (non-admin)** — instant-deletes any media sent by normal users in bot PM, keeps `/start` permanent, and auto-deletes all other PM commands/searches/text after the timer (plus `/request` titles routed to `LOG_CHANNEL`)
- 👥 **Unified Group & Channel Suite** — all moderation, lifecycle, info, and purge commands consolidated into `plugins/group/manager.py`
- ⚙️ **4-Tab live CAPS `/settings` panel & `/admininfo`** — categorized controls (`Search`, `Delivery`, `Access`, `System`), intervals, maintenance lock, and live RAM, cache hit-rates, uptime, Atlas disk & commit telemetry
- 🔐 **Conversion-first force-sub & restart-safe verification** — cached invite links, live membership re-check on `Claim Access` & `?start=subscribe`, plus 12-hour verification tokens persisted in MongoDB
- 🧹 **Single Unified `/purge` Command** — Day 1 → Now live-preview confirmation, Safe Mode (preserves admins/owners & pinned messages), FloodWait protection, and real error reporting across PM, Groups, and Channels
- 📊 **Accurate `/stats`, `/recent`, `/top` & daily reports** sent to `LOG_CHANNEL` at 23:59 IST
- ⏳ **`FILE_CHANNEL`-only delivery & auto-delete** — indexed files are never sent in bot PM (always routed via `FILE_CHANNEL` with countdown notice and `Auto-Delete Info` popup)
- 🌐 **Aiohttp health server** (`/` and `/health`) — returns live version, repo, branch, commit, and uptime for Render

---

## 🗂 Project Structure

```text
├── bot.py                   # Entry point, web server, startup analytics & daily reports
├── info.py                  # Env configuration & centralized BOT_VERSION ("6.10.0")
├── Script.py                # Native Telegram HTML blockquote UI/UX templates
├── utils.py                 # TTLCache, query parser, Option B UI builders, delivery guardrail & settings
├── requirements.txt         # Lean Python 3.13 / Render-safe dependencies
├── database/
│   ├── __init__.py
│   ├── ia_filterdb.py       # Motor media collection, fast RAM pooled search, spell-check & wipe_all_media()
│   └── users_chats_db.py    # Users (with is_blocked state), groups, bot_settings, promo texts & search analytics
└── plugins/
    ├── __init__.py          # aiohttp web_server bootstrap
    ├── route.py             # / and /health JSON endpoint
    ├── core/
    │   ├── banned.py        # Banned users & disabled group guards
    │   ├── commands.py      # /start (preserved), user commands, safe /deleteall, admin tools & unhandled cmd guard
    │   └── inline.py        # Strict Article inline search (Option A) routing via Force-Sub & FILE_CHANNEL
    ├── filters/
    │   ├── gm_filter.py     # Group auto-filter, spam guard, Force-Sub recovery, fast Prev/Next & hub callbacks
    │   └── pm_filter.py     # PM filter, fast Prev/Next paging, auto-clean & delinfo popup
    ├── group/
    │   └── manager.py       # All group/channel moderation & unified /purge safe-mode command
    ├── media/
    │   └── indexing.py      # Auto-index, /index, admin-only PM media/link indexing & instant-delete non-admin PM media
    └── admin/
        ├── automation.py    # 4-tab live /settings panel, auto-promo & new-file notifications
        └── broadcast.py     # Mode-based user/group broadcasts with live progress, ETA, recovery & bulk cleanup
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
| `FILE_CHANNEL` | Channel ID for all indexed media deliveries (never sends files in bot PM) |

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
| `FILE_FORWARD` | _(link)_ | File channel button link shown with ready notices |
| `SINGLE_BUTTON` | `True` | Show tag-first metadata + title in a single button |
| `SPELL_CHECK_REPLY` | `True` | Local DB fuzzy spell-check suggestions when nothing found |
| `PICS` | _(telegra.ph URLs)_ | Space-separated URLs for `/start` banner photo rotation |
| `UPDATE_CHANNEL` | _(link)_ | Update channel URL |
| `SUPPORT_CHAT` | _(link)_ | Support group URL |

---

## 🤖 Commands

### User Commands
| Command | Description |
|---------|-------------|
| `/start` | Start the bot (banner `/start` with Admin Hub vs User Home) or open a file deep link |
| `/help` | Show search guide & commands |
| `/about` | Show bot name, version & engine info |
| `/ping` | Check latency, uptime & version |
| `/id` | Show user, chat, replied message & forwarded chat IDs |
| `/recent` | Show latest 10 indexed files |
| `/top` | Show top 10 searched titles |
| `/request <name>` | Request a missing movie (notifies you when admins update) |
| `/verification` | Check your 12-hour verification status |

### Admin, Group & Channel Commands
| Command | Description |
|---------|-------------|
| `/settings` | Interactive 4-tab CAPS bot settings panel (PM) |
| `/stats` | Show total files, sizes, users, chats & MongoDB Atlas storage |
| `/admininfo` | Show RAM RSS, Python version, uptime, cache hit-rates, disk & deploy info |
| `/index` | Manually index historical channel posts with strict criteria checks |
| `/purge [chat_id\|@user\|link]` | Unified Safe Purge (PM, Groups, Channels; Day 1 → Now with live confirm card, Safe Mode skipping admins/pinned, and exact error reporting) |
| `/ban` / `/tban` / `/unban` | Group ban/unban (in PM: global bot DB ban/unban) |
| `/mute` / `/tmute` / `/unmute` | Mute, temp-mute, or unmute a group member |
| `/pin` / `/unpin` | Pin or unpin replied message in group |
| `/inkick` / `/dkick` / `/instatus` | Kick inactive/deleted accounts & inspect member statuses |
| `/ginfo` | Show group info card & bot admin permissions |
| `/addpromo` / `/listpromo` / `/delpromo` | Manage custom group promo texts |
| `/broadcast` / `/pinbroadcast` | Interactive user broadcast (`Active Only`, `Full Retry`, `Blocked Only`) with live progress & recovery tracking |
| `/grp_broadcast` / `/pin_grp_broadcast` | Concurrent group broadcast with live progress, speed & ETA |
| `/disable` / `/enable` | Disable or re-enable a group |
| `/invite` / `/leave` / `/chats` | Group invite, leave & list controls |
| `/users` / `/channel` | Export database users / show indexed channels |
| `/delete` | Delete replied file from DB |
| `/deleteall` | Safe 3-step PM-only wipe of all indexed media (code confirmation + index rebuild) |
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

## 📜 Changelog

- **v6.10.0** — Removed Quality, Size, and Language filter buttons/submenus (`fmenu#`/`fset#`/`build_filter_rows`) for a clutter-free results card with Option B file buttons + fast `‹ Prev` / `Next ›` + `✕ Close`; reordered search fallback so fast `$text` core-terms runs before regex collection scans; set `POOL_LIMIT = 200` for lighter Atlas M0 reads with instant microsecond RAM pagination; and made `Prev`/`Next` edit markup and answer Telegram callbacks concurrently (`asyncio.gather`).
- **v6.9.0** — Added `💾 Size` search filters (`< 500 MB`, `500M–1G`, `1G–2G`, `2 GB+`), built the `POOL_CACHE` / `SUB_POOL_CACHE` in-RAM candidate pooling engine (making Quality, Size, Language, Reset, and pagination execute in microseconds with 0 DB round-trips for cached pools), made `fmenu#` menu toggles 100% zero-DB while preserving page offset, improved underscore/dubbed Language/Quality matching accuracy, enhanced `_rank_results` (punctuation normalization, word-boundary prefix boost, trailer/sample demotion), eliminated redundant `count_documents` queries on small result sets, and added `Pools` cache telemetry to `/admininfo`.
- **v6.8.0** — Upgraded `/broadcast` & `/pinbroadcast` with pre-flight target modes (`Active Only`, `Full Retry`, `Blocked Only`), bulk `is_blocked` / recovery tracking, bulk deactivated pruning, progress bar, speed & ETA; upgraded `/grp_broadcast` live stats; and added multi-step PM-only Safe `/deleteall` (`Warning` → `Continue` → 60s `WIPE-XXXXXX` code, instant index-preserving drop, `/index` lock protection & `LOG_CHANNEL` audit log).
- **v6.7.0** — Restricted file & channel-link indexing strictly to `ADMINS`, removed non-admin `LOG_CHANNEL` submissions, added instant deletion for non-admin PM media, preserved `/start` permanently, and enabled PM auto-clean across all other non-admin commands, searches, follow-up cards, and stray text.
- **v6.6.1** — Synced `README.md` version header & feature docs, added complete `Changelog` history, and enforced mandatory `README.md` updates on every release in `AGENTS.md` and release workflow.
- **v6.6.0** — Complete UI & UX overhaul: Option B tag-first search/recent buttons, Option B `/start` banner photo with native HTML `<blockquote>` cards, Option A strict `Article` inline search (`FILE_CHANNEL`-only), live `Claim Access` & `?start=subscribe` Force-Sub funnel, 4-tab `/settings` console (`Search`, `Delivery`, `Access`, `System`), and command button parity.
- **v6.5.1** — Unified all purge actions into a single safe-mode `/purge` command (PM, Groups, Channels) with live confirm card, Day 1 → Now scan, admin/pinned protection, and verified deletion reporting.
- **v6.5.0** — Rewrote purge suite (`/purge`, `/purgechat`, `/purgepm`, `/purgechannel`) and removed legacy `/cleangroup`, `/cleanpm`, `/dbclean`, `/noaudio`.
- **v6.4.3** — Enforced strict `FILE_CHANNEL`-only delivery (blocked direct bot PM indexed media sends).
- **v6.4.2** — Removed Save to PM / Saved Messages buttons and cleaned delivery alerts.
- **v6.4.1** — Fixed `MEDIA_CAPTION_TOO_LONG` via `safe_edit_or_replace()` for photo-to-text transitions.
- **v6.4.0** — Removed YouTube downloader & legacy code, consolidated group commands into `plugins/group/manager.py`, restructured plugins, added collapsible Quality/Language filters, `/recent`, `/top`, `/request`, and ranked search.
- **v6.3.0** — Added media tools & updated group moderation suite.
- **v6.2.0 – v6.2.3** — Added PM file/link share approval workflow in `LOG_CHANNEL` and refined document/video/audio indexing criteria.
- **v6.1.0** — Added `/index` channel indexer and strict pre-save media filtering.
- **v6.0.1** — Added repo/commit deploy info to `#Restarted` log & Admin Hub, plus centralized `BOT_VERSION`.
- **v6.0.0** — Core architecture rewrite replacing uMongo with direct Motor, RAM `TTLCache`, fast `$text` ranked search, concurrency broadcasts, and live `/settings`.

---

## 📄 License

This project is licensed under the [MIT License](LICENSE).
