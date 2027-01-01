class script(object):
    START_TXT = """<b>┏━━〔 ✨ 𝗪𝗘𝗟𝗖𝗢𝗠𝗘 〕━━┓</b>
Hey {},

I'm <a href="https://t.me/{}">{}</a> — your fast, smart movie &amp; media search assistant.

🔍 <b>Search:</b> Type any title in a group, PM, or inline.
⚡ <b>Filter:</b> Tap Quality or Language chips to narrow results.
🆕 <b>Explore:</b> Try <code>/recent</code>, <code>/top</code>, or <code>/request</code>.
<b>┗━━━━━━━━━━━━━━━━━━┛</b>"""

    ADMIN_START_TXT = """<b>┏━━〔 ⚡ 𝗔𝗗𝗠𝗜𝗡 𝗛𝗨𝗕 〕━━┓</b>
Welcome back, {mention}!

🤖 <b>Bot:</b> <a href="https://t.me/{username}">{bot_name}</a>
🏷 <b>Build:</b> <code>v{version}</code>
📦 <b>Repo:</b> <code>{repo}</code> (<code>{branch}</code>)
🔖 <b>Commit:</b> <code>{commit}</code>
<b>┗━━━━━━━━━━━━━━━━━━┛</b>

<i>Manage stats, settings, indexing, cleanup, and health below:</i>"""

    HELP_TXT = """<b>┏━━〔 📖 𝗨𝗦𝗘𝗥 𝗚𝗨𝗜𝗗𝗘 〕━━┓</b>
Hey {}, here is everything you can do:

<b>🔍 Searching</b>
• <b>Group / PM Search:</b> Send any movie or series name (typos &amp; noise words are auto-cleaned!).
• <b>Filter Bar:</b> Use <code>Quality</code> / <code>Language</code> buttons under results.
• <b>Inline Mode:</b> Type <code>@{} movie_name</code> in any chat (add <code>| video</code> or <code>| document</code>).

<b>⚡ Quick Commands</b>
• <code>/recent</code> — Latest 10 indexed files
• <code>/top</code> — Most searched titles
• <code>/request &lt;name&gt;</code> — Request a missing movie
• <code>/id</code> — View user, chat &amp; message IDs
• <code>/verification</code> — Check 12-hour access status
• <code>/ping</code> — Latency &amp; uptime check
<b>┗━━━━━━━━━━━━━━━━━━┛</b>"""

    ABOUT_TXT = """<b>┏━━〔 ℹ️ 𝗔𝗕𝗢𝗨𝗧 〕━━┓</b>
• <b>Name:</b> {}
• <b>Version:</b> <code>v{}</code>
• <b>Engine:</b> High-speed ranked search &amp; RAM caching
• <b>Modes:</b> Group · PM · Inline
<b>┗━━━━━━━━━━━━━━━━━━┛</b>"""

    ADMIN_CMDS_TXT = """<b>┏━━〔 🛠 𝗔𝗗𝗠𝗜𝗡 𝗖𝗢𝗠𝗠𝗔𝗡𝗗𝗦 · v{version} 〕━━┓</b>

<b>⚙️ System &amp; Monitoring</b>
• <code>/settings</code> — Live CAPS toggles, intervals &amp; maintenance
• <code>/stats</code> — Accurate files, users, chats &amp; Atlas disk
• <code>/admininfo</code> — RAM, cache hit-rate, uptime &amp; deploy info
• <code>/logs</code> — Download error log file

<b>📥 Indexing &amp; Cleanup</b>
• <code>/index</code> — Index channel posts (with strict checks)
• <code>/delete</code> — Delete replied file from DB
• <code>/dbclean</code> — Size buckets, non-media &amp; junk cleanup
• <code>/noaudio [limit|overnight|reset]</code> — 12h resumable no-audio scan
• <code>/cleanpm</code> — Purge bot PM (up to 48h)

<b>👥 Group Suite (all in one)</b>
• <code>/cleangroup</code> / <code>/purge</code> — Group, PM remote &amp; channel purge
• <code>/ban</code> · <code>/tban</code> · <code>/unban</code> — Group ban (PM: bot DB ban)
• <code>/mute</code> · <code>/tmute</code> · <code>/unmute</code> — Restrict or restore member
• <code>/pin</code> · <code>/unpin</code> — Pin or unpin replied message
• <code>/inkick</code> · <code>/dkick</code> · <code>/instatus</code> — Member cleanup &amp; stats
• <code>/ginfo</code> · <code>/invite</code> · <code>/leave</code> · <code>/chats</code>
• <code>/disable</code> · <code>/enable</code> — Disable or re-enable group

<b>📢 Broadcast &amp; Promos</b>
• <code>/broadcast</code> · <code>/pinbroadcast</code> — Concurrent user broadcast
• <code>/grp_broadcast</code> · <code>/pin_grp_broadcast</code> — Group broadcast
• <code>/addpromo</code> · <code>/listpromo</code> · <code>/delpromo</code> — Custom promos
• <code>/users</code> · <code>/channel</code> — Export users / indexed channels
<b>┗━━━━━━━━━━━━━━━━━━┛</b>"""

    FORCE_SUB_TEXT = (
        "<b>🔒 Membership Required</b>\n\n"
        "Join our updates channel below to unlock file access.\n"
        "After joining, tap <b>✅ Claim Access</b> to continue."
    )

    STATUS_TXT = """<b>┏━━〔 📊 𝗟𝗜𝗩𝗘 𝗦𝗧𝗔𝗧𝗜𝗦𝗧𝗜𝗖𝗦 〕━━┓</b>

<b>📦 Media Index</b>
• <b>Total Files:</b> <code>{files:,}</code> (<code>{files_size}</code>)

<b>👥 Audience</b>
• <b>Users:</b> <code>{users:,}</code> (Banned: <code>{banned:,}</code>)
• <b>Today New:</b> <code>{today_users:,}</code> · <b>Active Today:</b> <code>{active_users:,}</code>
• <b>Groups:</b> <code>{chats:,}</code> (Disabled: <code>{disabled:,}</code> · Today: <code>{today_chats:,}</code>)

<b>💾 MongoDB Atlas (512 MB M0)</b>
• <b>Data:</b> <code>{data_size}</code> · <b>Index:</b> <code>{index_size}</code>
• <b>Disk Used:</b> <code>{disk_used}</code> · <b>Free:</b> <code>{free_size}</code>
<b>┗━━━━━━━━━━━━━━━━━━┛</b>"""

    VERIFY_MSG = """<b>🔐 Quick Verification</b>

Hey {a}, your 12-hour access pass has expired.
Tap <b>Verify</b> below to unlock unlimited downloads.

⏳ <b>Validity:</b> <code>12 hours</code>"""

    VERIFY_SUC = """<b>✅ Verification Complete</b>

Welcome back, {a}!
Unlimited access is now unlocked for the next <b>12 hours</b>. 🎉"""

    FILE_MSG = """<b>┏━━〔 🎬 𝗙𝗜𝗟𝗘 𝗥𝗘𝗔𝗗𝗬 〕━━┓</b>
Hey {}!

📂 <b>Name:</b> <code>{}</code>
💾 <b>Size:</b> <code>{}</code>
<b>┗━━━━━━━━━━━━━━━━━━┛</b>
<i>Tap below to download or save a copy in your PM.</i>"""

    CHANNEL_CAP = """<b>📂 {title}</b>
<b>💾 Size:</b> <code>{size}</code> · <b>Requested by:</b> {mention}

⏳ <b>Auto-deletes in {delay} min</b> — <b>forward</b> this file to <b>Saved Messages</b> to keep the video, or tap <b>Save to Saved Messages</b> to save its link.

<i>© {source}</i>"""

    LOG_TEXT_G = """<b>#NewGroup</b> 🆕

• <b>Group:</b> {a}
• <b>ID:</b> <code>{b}</code> · <b>UN:</b> {c}
• <b>Members:</b> <code>{d:,}</code> · <b>Total Groups:</b> <code>{e:,}</code> (Today: <code>{f:,}</code>)
• <b>Date:</b> <code>{g}</code> · <b>Time:</b> <code>{h}</code>
• <b>Added By:</b> {i} · <b>Bot:</b> @{j}"""

    LOG_TEXT_P = """<b>#NewUser</b> ✨

• <b>ID:</b> <code>{a}</code> · <b>Name:</b> {b} · <b>UN:</b> {c}
• <b>Total Users:</b> <code>{d:,}</code> (Today: <code>{e:,}</code>)
• <b>Date:</b> <code>{f}</code> · <b>Time:</b> <code>{g}</code> · <b>Bot:</b> @{h}"""

    REPORT_TXT = """<b>#Daily_Report</b> 📅

• <b>Date:</b> <code>{a}</code> · <b>Time:</b> <code>{c}</code>
• <b>Total Users:</b> <code>{d:,}</code> · <b>Total Chats:</b> <code>{e:,}</code>
• <b>New Today ({b}):</b> <code>{f:,}</code> users · <code>{g:,}</code> chats
• <b>Active Today:</b> <code>{h:,}</code> (<code>{i:.2f}%</code>)

#{j}"""

    RESTART_TXT = """<b>#Restarted</b> 🔄

• <b>Bot:</b> {bot_name} (@{username})
• <b>Build:</b> <code>v{version}</code>
• <b>Repo:</b> <code>{repo}</code> (<code>{branch}</code>)
• <b>Commit:</b> <code>{commit}</code>
• <b>Time:</b> <code>{date} {time}</code> (<code>IST</code>)

<b>📊 Counts:</b> <code>{files:,}</code> files · <code>{users:,}</code> users · <code>{chats:,}</code> chats
<b>⚙️ Config:</b> Verify <code>{verify}</code> · PM <code>{pm_filter}</code> · Caption <code>{caption_filter}</code> · Protect <code>{protect}</code> · Channels <code>{channels}</code>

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
