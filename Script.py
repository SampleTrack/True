class script(object):
    START_TXT = """𝙷𝙴𝙻𝙻𝙾 {},
𝙼𝚈 𝙽𝙰𝙼𝙴 𝙸𝚂 <a href="https://t.me/{}">{}</a>, 𝙸 𝙲𝙰𝙽 𝙿𝚁𝙾𝚅𝙸𝙳𝙴 𝙼𝙾𝚅𝙸𝙴𝚂, 𝙹𝚄𝚂𝚃 𝙰𝙳𝙳 𝙼𝙴 𝚃𝙾 𝚈𝙾𝚄𝚁 𝙶𝚁𝙾𝚄𝙿 𝙰𝙽𝙳 𝙴𝙽𝙹𝙾𝚈 😍"""

    ADMIN_START_TXT = """<b>👋 Welcome Admin, {mention}!</b>

🤖 <b>Bot:</b> <a href="https://t.me/{username}">{bot_name}</a>
⚡ <b>Build:</b> <code>v{version}</code>
📦 <b>Repo:</b> <code>{repo}</code> (<code>{branch}</code>)
🔖 <b>Commit:</b> <code>{commit}</code>

Use the admin controls below to view live stats, bot settings, database cleanup, and commands."""

    HELP_TXT = """<b>𝙷𝙴𝚈 {}, 𝙷𝙴𝚁𝙴 𝙸𝚂 𝙷𝙾𝚆 𝚃𝙾 𝚄𝚂𝙴 𝙼𝙴:</b>

• <b>Group Search:</b> Simply type any movie or series name in a group where I am added.
• <b>Inline Search:</b> Type <code>@{} movie_name</code> in any chat (use <code>| video</code> or <code>| document</code> to filter).
• <b>/song</b> <i>name</i> (PM) — Download audio/MP3 from YouTube.
• <b>/video</b> <i>name</i> — Download video/MP4 from YouTube.
• <b>/start</b> — Start the bot or open a file link.
• <b>/verification</b> — Check your 12-hour verification status.
• <b>/ping</b> — Check bot latency and status."""

    ABOUT_TXT = """✯ <b>Bot Name:</b> {}
✯ <b>Version:</b> <code>v{}</code>
✯ <b>Purpose:</b> Fast movie &amp; media search bot for groups, PM, and inline queries."""

    ADMIN_CMDS_TXT = """<b>🛠 Admin Commands (v{version})</b>

• <code>/settings</code> — Live CAPS settings, intervals &amp; maintenance
• <code>/stats</code> — Files, users, chats &amp; MongoDB storage
• <code>/dbclean</code> — Size report, non-media &amp; junk clean
• <code>/noaudio [limit|overnight|reset]</code> — Scan &amp; delete no-audio videos
• <code>/index</code> — Index historical channel posts with criteria checks
• <code>/cleanpm</code> — Purge bot PM (up to 48h)
• <code>/cleangroup</code> — Purge group (in-group or <code>/cleangroup &lt;id&gt;</code>)
• <code>/ban</code> / <code>/tban</code> / <code>/unban</code> — Group ban (PM: bot DB ban)
• <code>/mute</code> / <code>/tmute</code> / <code>/unmute</code> — Mute / unmute member
• <code>/pin</code> / <code>/unpin</code> — Pin or unpin replied message
• <code>/inkick</code> / <code>/dkick</code> / <code>/instatus</code> — Inactive &amp; deleted member tools
• <code>/addpromo</code> / <code>/listpromo</code> / <code>/delpromo</code> — Promos
• <code>/broadcast</code> / <code>/pinbroadcast</code> — User broadcast
• <code>/grp_broadcast</code> / <code>/pin_grp_broadcast</code> — Group broadcast
• <code>/disable</code> / <code>/enable</code> — Disable or enable group
• <code>/channel</code> — Indexed channels | <code>/delete</code> — Delete file
• <code>/users</code> / <code>/chats</code> — Export lists
• <code>/invite</code> / <code>/leave</code> — Group access | <code>/logs</code> — Log file"""

    FORCE_SUB_TEXT = (
        "⚠️ **Membership Required**\n\n"
        "Please join our updates channel below to verify your account and access files.\n"
        "After joining, tap **Claim Access** to continue."
    )

    STATUS_TXT = """<b>📊 Bot & Database Stats (Accurate)</b>

★ <b>Total Files:</b> <code>{files:,}</code> (<code>{files_size}</code>)
★ <b>Total Users:</b> <code>{users:,}</code> (Banned: <code>{banned:,}</code>)
★ <b>Today Users:</b> <code>{today_users:,}</code> | <b>Active Today:</b> <code>{active_users:,}</code>
★ <b>Total Chats:</b> <code>{chats:,}</code> (Disabled: <code>{disabled:,}</code> | Today: <code>{today_chats:,}</code>)

<b>💾 MongoDB Storage:</b>
• <b>Data Size:</b> <code>{data_size}</code>
• <b>Index Size:</b> <code>{index_size}</code>
• <b>Disk Used (Storage + Index):</b> <code>{disk_used}</code>
• <b>Free (512 MB Atlas):</b> <code>{free_size}</code>"""

    VERIFY_MSG = """Hey {a} 💕

Your verification token has expired. Please verify once to unlock unlimited access for the next <b>12 hours</b>.

⏳ <b>Validity:</b> 12 hours"""

    VERIFY_SUC = """Congratulations {a}! 🎉

Your verification is complete. You now have unlimited access for the next <b>12 hours</b>."""

    FILE_MSG = """<b>Hey 👋 {}</b> 😍

<b>📫 Your File is Ready</b>

<b>📂 Fɪʟᴇ Nᴀᴍᴇ:</b> <code>{}</code>

<b>⚙️ Fɪʟᴇ Sɪᴢᴇ:</b> <b>{}</b>"""

    CHANNEL_CAP = """<b>Hey 👋 {}</b> 😍

<code>{}</code>

<b>Dᴜᴇ ᴛᴏ ᴄᴏᴘʏʀɪɢʜᴛ, ᴛʜɪs ғɪʟᴇ ᴡɪʟʟ ʙᴇ ᴅᴇʟᴇᴛᴇᴅ ғʀᴏᴍ ʜᴇʀᴇ ɪɴ 10 ᴍɪɴᴜᴛᴇs. Pʟᴇᴀsᴇ ғᴏʀᴡᴀʀᴅ ɪᴛ ᴛᴏ Sᴀᴠᴇᴅ Mᴇssᴀɢᴇs ʙᴇғᴏʀᴇ ᴅᴏᴡɴʟᴏᴀᴅɪɴɢ!</b>

<b>© Powered by {}</b>"""

    LOG_TEXT_G = """#NewGroup 😎

<b>Group:</b> {a}
<b>Group ID:</b> <code>{b}</code>
<b>Group UN:</b> {c}

<b>Total Members:</b> <code>{d:,}</code>
<b>Total Groups:</b> <code>{e:,}</code>
<b>Today Groups:</b> <code>{f:,}</code>

<b>Date:</b> <code>{g}</code>
<b>Time:</b> <code>{h}</code>

<b>Added By:</b> {i}
<b>Bot:</b> @{j}

#{j}"""

    LOG_TEXT_P = """#NewUsers 😀

<b>ID:</b> <code>{a}</code>
<b>Name:</b> {b}
<b>Username:</b> {c}

<b>Total Users:</b> <code>{d}</code>
<b>Today Users:</b> <code>{e}</code>

<b>Date:</b> <code>{f}</code>
<b>Time:</b> <code>{g}</code>

<b>Bot:</b> @{h}"""

    REPORT_TXT = """#Daily_Report

<b>📅 Date:</b> <code>{a}</code>
<b>⏰ Time:</b> <code>{c}</code>

<b>📊 Totals</b>
• Total Users: <code>{d:,}</code>
• Total Chats: <code>{e:,}</code>

<b>🆕 Today ({b})</b>
• New Users: <code>{f:,}</code>
• New Chats: <code>{g:,}</code>

<b>⚡ Daily Active ({b})</b>
• Active Users: <code>{h:,}</code>
• Active Percentage: <code>{i:.2f}%</code>

#{j}"""

    RESTART_TXT = """#Restarted

🔄 <b>Bot Restarted!</b>
🤖 <b>Bot:</b> {bot_name} (@{username})
📅 <b>Date:</b> <code>{date}</code>
⏰ <b>Time:</b> <code>{time}</code> (<code>Asia/Kolkata</code>)
⚡ <b>Build:</b> <code>v{version}</code>
📦 <b>Repo:</b> <code>{repo}</code> (<code>{branch}</code>)
🔖 <b>Commit:</b> <code>{commit}</code>

📊 <b>Live Counts:</b>
• Files: <code>{files:,}</code>
• Users: <code>{users:,}</code>
• Chats: <code>{chats:,}</code>

⚙️ <b>Active Config:</b>
• Verify: <code>{verify}</code> | PM Filter: <code>{pm_filter}</code>
• Caption Filter: <code>{caption_filter}</code> | Protect: <code>{protect}</code>
• Indexed Channels: <code>{channels}</code>

#{username}"""

    CREATOR_REQUIRED = "⚠️ <b>Only group admins or the creator can use this command.</b>"
    ADMIN_REQUIRED = "❌ <b>I need admin permissions (Ban Users) to perform this action.</b>"
    START_KICK = "🔁 <b>Scanning members and kicking matching accounts...</b>"
    INPUT_REQUIRED = (
        "ℹ️ <b>Specify which inactive status(es) to kick:</b>\n"
        "<code>recently</code>, <code>within_week</code>, <code>within_month</code>, <code>long_time_ago</code>"
    )
    KICKED = "✅ <b>Kicked <code>{:,}</code> inactive member(s).</b>"
    DKICK = "✅ <b>Kicked <code>{:,}</code> deleted account(s).</b>"
