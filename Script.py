class script:
    START_TXT = """<b>Hello {mention}</b>

I am <a href="https://t.me/{username}">{name}</a>.
Add me to your group and send a movie or series name to get files instantly."""

    HELP_TXT = """<b>How to use me</b>

1. Add me to your group and make me admin.
2. Type the exact movie or series name.
3. Tap a result and I will send the file.

<b>Admin commands</b>
/stats - bot statistics
/index - index a channel
/maintenance on|off - freeze the bot for non-admins
/broadcast - reply to a message to broadcast
/ban /unban /disable /enable /leave /invite
/users /chats /logs"""

    ABOUT_TXT = """<b>About</b>

Name: {name}
Library: Pyrofork
Language: Python 3
Database: MongoDB
Version: <code>{version}</code>"""

    FORCE_SUB_TEXT = """<b>One step left</b>

Join our channel to continue using this bot, then tap <b>Claim access</b>."""

    STATUS_TXT = """<b>Bot statistics</b>

Files: <code>{files}</code>
Users: <code>{users}</code>
Chats: <code>{chats}</code>
Database used: <code>{used}</code>
Database free: <code>{free}</code>"""

    VERIFY_MSG = """<b>Verification required</b>

Hey {mention}, your access token has expired.
Verify once to unlock files for the next {hours} hours."""

    VERIFY_SUC = """<b>Verified</b>

Thanks {mention}. You now have access for {hours} hours."""

    FILE_MSG = """<b>Your file is ready</b>

Requested by: {mention}
Name: <code>{file_name}</code>
Size: {file_size}

This link expires in {minutes} minutes. Forward it to Saved Messages."""

    CHANNEL_CAP = """<b>Name:</b> <code>{file_name}</code>
<b>Size:</b> {file_size}
<b>Requested by:</b> {mention}
<b>Group:</b> {chat_title}"""

    LOG_TEXT_P = """#NewUser

ID: <code>{user_id}</code>
Name: {mention}
Username: @{username}
Total users: {total}
Today: {today_count}
Date: {date} {time}"""

    LOG_TEXT_G = """#NewGroup

Title: {title}
ID: <code>{chat_id}</code>
Username: @{username}
Members: {members}
Total groups: {total}
Today: {today_count}
Added by: {added_by}
Date: {date} {time}"""

    DAILY_REPORT = """#DailyReport {date}

New users: <code>{new_users}</code>
New groups: <code>{new_groups}</code>
Total users: <code>{total_users}</code>
Total groups: <code>{total_chats}</code>
Total files: <code>{total_files}</code>
Database used: <code>{used}</code>"""