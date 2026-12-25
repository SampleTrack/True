True Telegram File Search Bot 5.1

A Telegram bot that indexes documents, videos and audio from configured channels, searches them in groups, private messages and inline mode, and delivers files directly to users.

What changed in 5.1

• File IDs are no longer stored inside callback data.
• Callback and search sessions use MongoDB TTL collections.
• Verification tokens are cryptographically secure, single-use and restart-safe.
• Search input is Unicode-safe and escaped before regex use.
• User/file text is escaped before Telegram HTML rendering.
• Shortlink requests use verified HTTPS with strict timeouts.
• User and group records use unique indexes and atomic upserts.
• Media is deduplicated by Telegram file_unique_id.
• Source chat/message IDs are stored for stale file-reference recovery.
• Maintenance and manual indexing commands are included.
• Broadcast cancellation is admin-only and stored in MongoDB.
• The project uses stdout logging and real readiness checks.
• The Render deployment model is a web service, not a worker.

Requirements

• Python 3.11 or 3.12
• MongoDB Atlas or self-hosted MongoDB
• Telegram API ID and API hash
• Telegram bot token
• At least one admin user ID
• A log channel where the bot is an admin
• Source channels where the bot can read messages

Installation

git clone -b web-5.0 https://github.com/SampleTrack/True.git
cd True

python -m venv .venv
source .venv/bin/activate

pip install --upgrade pip
pip install -r requirements.txt

# Export required environment variables (API_ID, API_HASH, BOT_TOKEN, DATABASE_URI, ADMINS, LOG_CHANNEL)
python bot.py