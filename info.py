import re
from os import environ

id_pattern = re.compile(r'^-?\d+$')


def is_enabled(value, default):
    if value is None:
        return default
    val = str(value).strip().lower()
    if val in ("true", "yes", "1", "enable", "y"):
        return True
    if val in ("false", "no", "0", "disable", "n"):
        return False
    return default


def get_int(name, default=0):
    raw = environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


SESSION = environ.get('SESSION', 'Media_search')
API_ID = int(environ['API_ID'])
API_HASH = environ['API_HASH']
BOT_TOKEN = environ['BOT_TOKEN']

CACHE_TIME = get_int('CACHE_TIME', 300)
USE_CAPTION_FILTER = is_enabled(environ.get('USE_CAPTION_FILTER'), False)
PICS = (environ.get('PICS', 'https://telegra.ph/file/7e56d907542396289fee4.jpg https://telegra.ph/file/9aa8dd372f4739fe02d85.jpg https://telegra.ph/file/adffc5ce502f5578e2806.jpg https://telegra.ph/file/6937b60bc2617597b92fd.jpg https://telegra.ph/file/09a7abaab340143f9c7e7.jpg https://telegra.ph/file/5a82c4a59bd04d415af1c.jpg https://telegra.ph/file/323986d3bd9c4c1b3cb26.jpg https://telegra.ph/file/b8a82dcb89fb296f92ca0.jpg https://telegra.ph/file/31adab039a85ed88e22b0.jpg https://telegra.ph/file/c0e0f4c3ed53ac8438f34.jpg https://telegra.ph/file/eede835fb3c37e07c9cee.jpg https://telegra.ph/file/e17d2d068f71a9867d554.jpg https://telegra.ph/file/8fb1ae7d995e8735a7c25.jpg https://telegra.ph/file/8fed19586b4aa019ec215.jpg https://telegra.ph/file/8e6c923abd6139083e1de.jpg https://telegra.ph/file/0049d801d29e83d68b001.jpg')).split()
PORT = get_int('PORT', 8080)

ADMINS = [int(admin) if id_pattern.search(admin) else admin for admin in environ.get('ADMINS', '').split()]
CHANNELS = [int(ch) if id_pattern.search(ch) else ch for ch in environ.get('CHANNELS', '').split()]
auth_users = [int(user) if id_pattern.search(user) else user for user in environ.get('AUTH_USERS', '').split()]
AUTH_USERS = (auth_users + ADMINS) if auth_users else []
auth_channel = environ.get('AUTH_CHANNEL', '').strip()
AUTH_CHANNEL = int(auth_channel) if auth_channel and id_pattern.search(auth_channel) else None

DATABASE_URI = environ.get('DATABASE_URI', "")
DATABASE_NAME = environ.get('DATABASE_NAME', "Rajappan")
COLLECTION_NAME = environ.get('COLLECTION_NAME', 'Telegram_files')

IS_VERIFY = is_enabled(environ.get('IS_VERIFY'), True)
HOW_TO_VERIFY = environ.get('HOW_TO_VERIFY', "https://t.me/+IvrcMfPKCMxkNjVl")
VERIFY2_URL = environ.get('VERIFY2_URL', "kingurl.in")
VERIFY2_API = environ.get('VERIFY2_API', "")
SHORTLINK_URL = environ.get('SHORTLINK_URL', 'runurl.in')
SHORTLINK_API = environ.get('SHORTLINK_API', '')

FILE_FORWARD = environ.get('FILE_FORWARD', 'https://t.me/+2IRP8_NC5gM4M2I1')
FILE_CHANNEL = get_int('FILE_CHANNEL', 0)
UPDATE_CHANNEL = environ.get('UPDATE_CHANNEL', 'https://t.me/+sHm14hXPsoA5ZmU1')
SUPPORT_CHAT = environ.get('SUPPORT_CHAT', 'https://t.me/+QC05cUJqWFEyZDJl')
LOG_CHANNEL = get_int('LOG_CHANNEL', 0)
P_TTI_SHOW_OFF = is_enabled(environ.get('P_TTI_SHOW_OFF'), False)
SINGLE_BUTTON = is_enabled(environ.get('SINGLE_BUTTON'), True)
PM_FILTER_ON = is_enabled(environ.get('PM_FILTER_ON'), True)
CUSTOM_FILE_CAPTION = environ.get("CUSTOM_FILE_CAPTION", None)
BATCH_FILE_CAPTION = environ.get("BATCH_FILE_CAPTION", CUSTOM_FILE_CAPTION)
SPELL_CHECK_REPLY = is_enabled(environ.get("SPELL_CHECK_REPLY"), True)
PROTECT_CONTENT = is_enabled(environ.get('PROTECT_CONTENT'), False)
AUTO_DELETE = is_enabled(environ.get('AUTO_DELETE'), False)

BOT_VERSION = "6.2.3"

LOG_STR = f"v{BOT_VERSION} Boot Configurations:\n"
LOG_STR += f"P_TTI_SHOW_OFF={P_TTI_SHOW_OFF} | SINGLE_BUTTON={SINGLE_BUTTON} | PM_FILTER_ON={PM_FILTER_ON}\n"
LOG_STR += f"IS_VERIFY={IS_VERIFY} | USE_CAPTION_FILTER={USE_CAPTION_FILTER} | SPELL_CHECK_REPLY={SPELL_CHECK_REPLY}\n"
LOG_STR += f"PROTECT_CONTENT={PROTECT_CONTENT} | AUTO_DELETE={AUTO_DELETE} | CHANNELS={len(CHANNELS)}"
