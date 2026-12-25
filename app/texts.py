"""HTML message templates for Telegram responses and logs."""


class Templates:
    START_TXT = (
        "<b>Hello {mention}</b>\n\n"
        'I am <a href="https://t.me/{username}">{name}</a>.\n'
        "Add me to your group and send a movie or series name to get files instantly."
    )

    HELP_TXT = (
        "<b>How to use me</b>\n\n"
        "1. Add me to your group and make me admin.\n"
        "2. Type the exact movie or series name.\n"
        "3. Tap a result and I will send the file.\n\n"
        "<b>Admin commands</b>\n"
        "/stats - bot statistics\n"
        "/index - index a channel\n"
        "/maintenance on|off - freeze the bot for non-admins\n"
        "/broadcast - reply to a message to broadcast\n"
        "/groupbroadcast - broadcast to groups\n"
        "/pinbroadcast - broadcast and pin in groups\n"
        "/ban /unban /disable /enable /leave /invite\n"
        "/users /chats /logs"
    )

    ABOUT_TXT = (
        "<b>About</b>\n\n"
        "Name: {name}\n"
        "Library: Pyrofork\n"
        "Language: Python 3\n"
        "Database: MongoDB\n"
        "Version: <code>{version}</code>"
    )

    FORCE_SUB_TEXT = (
        "<b>One step left</b>\n\n"
        "Join our channel to continue using this bot, then tap <b>Claim access</b>."
    )

    STATUS_TXT = (
        "<b>Bot statistics</b>\n\n"
        "Files: <code>{files}</code>\n"
        "Users: <code>{users}</code>\n"
        "Chats: <code>{chats}</code>\n"
        "Database used: <code>{used}</code>\n"
        "Database free: <code>{free}</code>"
    )

    VERIFY_MSG = (
        "<b>Verification required</b>\n\n"
        "Hey {mention}, your access token has expired.\n"
        "Verify once to unlock files for the next {hours} hours."
    )

    VERIFY_SUC = "<b>Verified</b>\n\nThanks {mention}. You now have access for {hours} hours."

    FILE_MSG = (
        "<b>Your file is ready</b>\n\n"
        "Requested by: {mention}\n"
        "Name: <code>{file_name}</code>\n"
        "Size: <code>{file_size}</code>\n\n"
        "This link expires in {minutes} minutes. Forward it to Saved Messages."
    )

    CHANNEL_CAP = (
        "<b>Name:</b> <code>{file_name}</code>\n"
        "<b>Size:</b> {file_size}\n"
        "<b>Requested by:</b> {mention}\n"
        "<b>Group:</b> {chat_title}"
    )

    LOG_TEXT_P = (
        "#NewUser\n\n"
        "ID: <code>{user_id}</code>\n"
        "Name: {mention}\n"
        "Username: @{username}\n"
        "Total users: {total}\n"
        "Today: {today_count}\n"
        "Date: {date} {time}"
    )

    LOG_TEXT_G = (
        "#NewGroup\n\n"
        "Title: {title}\n"
        "ID: <code>{chat_id}</code>\n"
        "Username: @{username}\n"
        "Members: {members}\n"
        "Total groups: {total}\n"
        "Today: {today_count}\n"
        "Added by: {added_by}\n"
        "Date: {date} {time}"
    )

    DAILY_REPORT = (
        "#DailyReport {date}\n\n"
        "New users: <code>{new_users}</code>\n"
        "New groups: <code>{new_groups}</code>\n"
        "Total users: <code>{total_users}</code>\n"
        "Total groups: <code>{total_chats}</code>\n"
        "Total files: <code>{total_files}</code>\n"
        "Database used: <code>{used}</code>"
    )
