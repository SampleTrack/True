class script(object):
    START_TXT = """<b>Welcome, {0}</b>

<blockquote>Search movies, series &amp; audio across <a href="https://t.me/{1}">{2}</a> — instant results in PM, groups, or inline via <code>@{1}</code>.</blockquote>

<i>Tap an option below or send any title to search:</i>"""

    ADMIN_START_TXT = """<b>Admin Hub · <a href="https://t.me/{username}">{bot_name}</a></b>

<blockquote>🏷 <b>Build:</b> <code>v{version}</code> · <code>{commit}</code>
📦 <b>Repo:</b> <code>{repo}</code> (<code>{branch}</code>)</blockquote>

<i>Manage live stats, settings, indexing, and safe moderation below:</i>"""

    HELP_TXT = """<b>User Guide · @{1}</b>
Hey {0}, here is how to find media fast:

<blockquote>🔍 <b>Search Anywhere</b>
• <b>Group / PM:</b> Send any movie or series name (typos are auto-cleaned)
• <b>Filters:</b> Tap <code>Quality</code>, <code>Size</code> or <code>Language</code> below results
• <b>Inline:</b> Type <code>@{1} title</code> in any chat (optional: <code>| video</code> / <code>| document</code>)</blockquote>

<blockquote expandable>⚡ <b>Commands</b>
• <code>/recent</code> — Latest 10 indexed files
• <code>/top</code> — Most searched titles
• <code>/request &lt;name&gt;</code> — Request missing media
• <code>/verification</code> — Check 12-hour access pass
• <code>/id</code> — View user, chat &amp; message IDs
• <code>/ping</code> — Latency &amp; uptime check</blockquote>"""

    ABOUT_TXT = """<b>About {0}</b>

<blockquote>🏷 <b>Version:</b> <code>v{1}</code>
⚡ <b>Engine:</b> Ranked search &amp; RAM cache
📦 <b>Delivery:</b> Channel-routed media index
🌐 <b>Modes:</b> Group · Private · Inline</blockquote>"""

    ADMIN_CMDS_TXT = """<b>🛠 Admin Commands · <code>v{version}</code></b>

<blockquote><b>⚙️ System &amp; Monitoring</b>
• <code>/settings</code> — Tabbed toggles, intervals &amp; maintenance
• <code>/stats</code> — Accurate files, users, chats &amp; Atlas disk
• <code>/admininfo</code> — RAM, cache hit-rate, uptime &amp; deploy info
• <code>/logs</code> — Download error log file</blockquote>

<blockquote><b>📥 Indexing &amp; Cleanup</b>
• <code>/index</code> — Index channel posts (with media checks)
• <code>/delete</code> — Delete replied file from DB
• <code>/deleteall</code> — Safe multi-step wipe of all indexed media</blockquote>

<blockquote><b>👥 Group &amp; Channel Suite</b>
• <code>/purge [chat_id]</code> — Unified safe purge (PM, Groups, Channels; skips admin &amp; pinned)
• <code>/ban</code> · <code>/tban</code> · <code>/unban</code> — Group ban (PM: bot DB ban)
• <code>/mute</code> · <code>/tmute</code> · <code>/unmute</code> — Restrict or restore member
• <code>/pin</code> · <code>/unpin</code> — Pin or unpin replied message
• <code>/inkick</code> · <code>/dkick</code> · <code>/instatus</code> — Member cleanup &amp; stats
• <code>/ginfo</code> · <code>/invite</code> · <code>/leave</code> · <code>/chats</code>
• <code>/disable</code> · <code>/enable</code> — Disable or re-enable group</blockquote>

<blockquote><b>📢 Broadcast &amp; Promos</b>
• <code>/broadcast</code> · <code>/pinbroadcast</code> — Live user broadcast (modes, recovery &amp; ETA)
• <code>/grp_broadcast</code> · <code>/pin_grp_broadcast</code> — Live group broadcast
• <code>/addpromo</code> · <code>/listpromo</code> · <code>/delpromo</code> — Custom promos
• <code>/users</code> · <code>/channel</code> — Export users / indexed channels</blockquote>"""

    FORCE_SUB_TEXT = (
        "<b>🔒 Channel Membership Required</b>\n\n"
        "<blockquote>Join our updates channel below to unlock file access and inline search.</blockquote>\n\n"
        "<i>After joining, tap <b>✅ Claim Access</b> to continue automatically.</i>"
    )

    STATUS_TXT = """<b>📊 Live Statistics</b>

<blockquote><b>📦 Media Index</b>
• <b>Total Files:</b> <code>{files:,}</code> (<code>{files_size}</code>)</blockquote>

<blockquote><b>👥 Audience</b>
• <b>Users:</b> <code>{users:,}</code> · <b>Banned:</b> <code>{banned:,}</code>
• <b>New Today:</b> <code>{today_users:,}</code> · <b>Active Today:</b> <code>{active_users:,}</code>
• <b>Groups:</b> <code>{chats:,}</code> · <b>Disabled:</b> <code>{disabled:,}</code> · <b>Today:</b> <code>{today_chats:,}</code></blockquote>

<blockquote><b>💾 MongoDB Atlas (512 MB M0)</b>
• <b>Data:</b> <code>{data_size}</code> · <b>Index:</b> <code>{index_size}</code>
• <b>Used:</b> <code>{disk_used}</code> · <b>Free:</b> <code>{free_size}</code></blockquote>"""

    VERIFY_MSG = """<b>🔐 Access Verification</b>

<blockquote>Hey {a}, your 12-hour access pass has expired.
Complete a quick verify step to unlock unlimited downloads for <b>12 hours</b>.</blockquote>"""

    VERIFY_SUC = """<b>✅ Verification Complete</b>

<blockquote>Welcome back, {a}! Unlimited access is unlocked for the next <b>12 hours</b>.</blockquote>"""

    FILE_MSG = """<b>🎬 Ready in File Channel</b>

<blockquote>Hey {} — your requested file is ready:
📂 <b>File:</b> <code>{}</code>
💾 <b>Size:</b> <code>{}</code></blockquote>

<i>Tap <b>Open File in Channel</b> below before auto-delete runs.</i>"""

    CHANNEL_CAP = """<b>🎬 {title}</b>

<blockquote>💾 <b>Size:</b> <code>{size}</code>
👤 <b>Requested by:</b> {mention}
⏳ <b>Auto-Delete:</b> In <code>{delay} min</code></blockquote>

<i>Stream or download directly in this channel before auto-delete.</i>"""

    LOG_TEXT_G = """<b>🆕 #NewGroup</b>

<blockquote>• <b>Group:</b> {a}
• <b>ID:</b> <code>{b}</code> · <b>Username:</b> {c}
• <b>Members:</b> <code>{d:,}</code> · <b>Total Groups:</b> <code>{e:,}</code> (Today: <code>{f:,}</code>)
• <b>Added By:</b> {i} · <b>Bot:</b> @{j}
• <b>Time:</b> <code>{g} {h}</code></blockquote>"""

    LOG_TEXT_P = """<b>✨ #NewUser</b>

<blockquote>• <b>User:</b> {b} (<code>{a}</code>) · <b>Username:</b> {c}
• <b>Total Users:</b> <code>{d:,}</code> (Today: <code>{e:,}</code>)
• <b>Bot:</b> @{h} · <b>Time:</b> <code>{f} {g}</code></blockquote>"""

    REPORT_TXT = """<b>📅 #Daily_Report</b>

<blockquote>• <b>Date:</b> <code>{a}</code> · <b>Time:</b> <code>{c}</code>
• <b>Total Users:</b> <code>{d:,}</code> · <b>Total Chats:</b> <code>{e:,}</code>
• <b>New Today ({b}):</b> <code>{f:,}</code> users · <code>{g:,}</code> chats
• <b>Active Today:</b> <code>{h:,}</code> (<code>{i:.2f}%</code>)</blockquote>

#{j}"""

    RESTART_TXT = """<b>🔄 #Restarted</b>

<blockquote>• <b>Bot:</b> {bot_name} (@{username})
• <b>Build:</b> <code>v{version}</code> · <code>{commit}</code>
• <b>Repo:</b> <code>{repo}</code> (<code>{branch}</code>)
• <b>Time:</b> <code>{date} {time}</code> (<code>IST</code>)</blockquote>

<blockquote>• <b>Index &amp; Users:</b> <code>{files:,}</code> files · <code>{users:,}</code> users · <code>{chats:,}</code> chats
• <b>Runtime:</b> Verify <code>{verify}</code> · PM <code>{pm_filter}</code> · Caption <code>{caption_filter}</code> · Protect <code>{protect}</code> · Channels <code>{channels}</code></blockquote>

#{username}"""

    CREATOR_REQUIRED = "⚠️ <b>Only group admins or the creator can use this command.</b>"
    ADMIN_REQUIRED = "❌ <b>I need admin permissions (Ban Users) to perform this action.</b>"
    START_KICK = "🔁 <b>Scanning members and removing matching accounts...</b>"
    INPUT_REQUIRED = (
        "ℹ️ <b>Specify inactive status(es) to remove:</b>\n"
        "<code>recently</code>, <code>within_week</code>, <code>within_month</code>, <code>long_time_ago</code>"
    )
    KICKED = "✅ <b>Removed <code>{:,}</code> inactive member(s).</b>"
    DKICK = "✅ <b>Removed <code>{:,}</code> deleted account(s).</b>"
