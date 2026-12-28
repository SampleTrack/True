class script(object):
    START_TXT = """𝙷𝙴𝙻𝙻𝙾 {},
𝙼𝚈 𝙽𝙰𝙼𝙴 𝙸𝚂 <a href="https://t.me/{}">{}</a>, 𝙸 𝙲𝙰𝙽 𝙿𝚁𝙾𝚅𝙸𝙳𝙴 𝙼𝙾𝚅𝙸𝙴𝚂, 𝙹𝚄𝚂𝚃 𝙰𝙳𝙳 𝙼𝙴 𝚃𝙾 𝚈𝙾𝚄𝚁 𝙶𝚁𝙾𝚄𝙿 𝙰𝙽𝙳 𝙴𝙽𝙹𝙾𝚈 😍"""

    HELP_TXT = """<b>𝙷𝙴𝚈 {}, 𝙷𝙴𝚁𝙴 𝙸𝚂 𝙷𝙾𝚆 𝚃𝙾 𝚄𝚂𝙴 𝙼𝙴:</b>

• <b>Group Search:</b> Simply type any movie or series name in a group where I am added.
• <b>Inline Search:</b> Type <code>@botname movie_name</code> in any chat.
• <b>/start</b> — Start the bot or open a file link.
• <b>/verification</b> — Check your 12-hour verification status."""

    ABOUT_TXT = """✯ 𝙼𝚈 𝙽𝙰𝙼𝙴: {}
✯ 𝙲𝚁𝙴𝙰𝚃𝙾𝚁: 𝚄𝙽𝙺𝙽𝙾𝚆𝙽
✯ 𝙻𝙸𝙱𝚁𝙰𝚁𝚈: 𝙿𝚈𝚁𝙾𝙵𝙾𝚁𝙺
✯ 𝙻𝙰𝙽𝙶𝚄𝙰𝙶𝙴: 𝙿𝚈𝚃𝙷𝙾𝙽 𝟹
✯ 𝙳𝙰𝚃𝙰 𝙱𝙰𝚂𝙴: 𝙼𝙾𝙽𝙶𝙾 𝙳𝙱
✯ 𝙱𝙾𝚃 𝚂𝙴𝚁𝚅𝙴𝚁: 𝚁𝙴𝙽𝙳𝙴𝚁
✯ 𝙱𝚄𝙸𝙻𝙳 𝚂𝚃𝙰𝚃𝚄𝚂: v5.0"""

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
📅 <b>Date:</b> <code>{a}</code>
⏰ <b>Time:</b> <code>{b}</code>
🌐 <b>Timezone:</b> <code>Asia/Kolkata</code>

#{c}"""
