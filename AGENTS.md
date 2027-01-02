# Repository Guidelines (`SampleTrack/True`)

## Versioning & Release Workflow (`MAJOR.MINOR.PATCH`)
- **Patch (`6.0.1`, `6.0.2`, ...):** Use for bug fixes, speed optimizations, or adding a single small function/tweak.
- **Minor (`6.1.0`, `6.2.0`, ...):** Use for major updates or new feature sets (reset patch back to `0`).
- **Major (`7.0.0`, ...):** Only for full architecture rewrites or breaking changes.
- Keep normal updates on the active release branch (`v6.0`), keep version displays synced across `info.py`, `Script.py`, `utils.py`, `plugins/core/commands.py`, `plugins/route.py`, and `README.md` (centralize `BOT_VERSION` in `info.py` when convenient), always record every release in `README.md` (`## 📜 Changelog`), tag each release (`v6.0.1`, `v6.1.0`), and push commits + tags.

## File Delivery Rule (Strict)
- **NEVER send indexed media files directly into bot PM at any cost.**
- All indexed media delivery (`start()`, group filter, PM filter) MUST route through `deliver_to_file_channel()` in `utils.py` (`chat_id=FILE_CHANNEL`). If `FILE_CHANNEL` is unset, refuse delivery with a clear notice — never fall back to `chat_id=user_id`.
- Do NOT add "Save to My PM" or "Save to Saved Messages" buttons to delivered media posts or alerts.

## Multi-Bot & Database Constraints
- Same codebase runs on 4 separate bots with separate MongoDB databases (512 MB Atlas M0 tier).
- Maintain schema backward compatibility with existing `Telegram_files`, `users`, `groups`, and `bot_settings` documents.
- Avoid bloated MongoDB indexes (such as indexing `caption` in `$text`) that could exceed 512 MB on ~790k-document databases.
- Preserve existing Python 3.13 Render compatibility (`pymongo==4.11.1`, `dnspython==2.4.2`, `motor==3.7.0` without `umongo`/`marshmallow`).
