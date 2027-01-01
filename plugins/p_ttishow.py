import html
import os

from pyrogram import Client, enums, filters
from pyrogram.errors import ChatAdminRequired
from pyrogram.errors.exceptions.bad_request_400 import MessageTooLong, PeerIdInvalid
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from Script import script
from database.users_chats_db import db, ist_now
from info import ADMINS, LOG_CHANNEL, SUPPORT_CHAT
from utils import STATS_CACHE, build_live_stats_text, temp


@Client.on_message(filters.new_chat_members & filters.group)
async def save_group(bot, message):
    new_members = [member.id for member in message.new_chat_members]

    # Run only when the bot itself is added
    if temp.ME not in new_members:
        return

    if not await db.is_chat_exist(message.chat.id):
        await db.add_chat(
            message.chat.id,
            message.chat.title,
            message.chat.username,
        )
        STATS_CACHE.clear()

        now = ist_now()
        current_time = now.strftime("%I:%M:%S %p")
        today = now.date()

        try:
            total_members = await bot.get_chat_members_count(message.chat.id)
        except Exception:
            total_members = 0
        total_chats = await db.total_chat_count()
        daily_chats = await db.daily_chats_count(today)

        referrer = message.from_user.mention if message.from_user else "Anonymous"

        if LOG_CHANNEL:
            try:
                await bot.send_message(
                    LOG_CHANNEL,
                    script.LOG_TEXT_G.format(
                        a=html.escape(message.chat.title or "Group"),
                        b=message.chat.id,
                        c=f"@{message.chat.username}" if message.chat.username else "N/A",
                        d=total_members,
                        e=total_chats,
                        f=daily_chats,
                        g=str(today),
                        h=current_time,
                        i=referrer,
                        j=temp.U_NAME,
                    ),
                    parse_mode=enums.ParseMode.HTML,
                )
            except Exception:
                pass

    # Leave banned groups
    if message.chat.id in temp.BANNED_CHATS:
        buttons = InlineKeyboardMarkup([[InlineKeyboardButton("Support", url=SUPPORT_CHAT)]])
        sent = await message.reply(
            "<b>CHAT NOT ALLOWED 🐞\n\n"
            "My admins have restricted me from working here! "
            "Contact support for more information.</b>",
            reply_markup=buttons,
            parse_mode=enums.ParseMode.HTML,
        )
        try:
            await sent.pin()
        except Exception:
            pass
        await bot.leave_chat(message.chat.id)


@Client.on_message(filters.command('leave') & filters.user(ADMINS))
async def leave_a_chat(bot, message):
    if len(message.command) == 1:
        return await message.reply('Give me a chat id')
    chat = message.command[1]
    try:
        chat = int(chat)
    except ValueError:
        pass
    try:
        buttons = [[InlineKeyboardButton('Support', url=SUPPORT_CHAT)]]
        await bot.send_message(
            chat_id=chat,
            text='<b>Hello Friends, \nMy admin has told me to leave from group so i go! If you wanna add me again contact my support group.</b>',
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=enums.ParseMode.HTML,
        )
        await bot.leave_chat(chat)
        await message.reply(f"Left the chat <code>{chat}</code>", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await message.reply(f'Error - {e}')


@Client.on_message(filters.command('disable') & filters.user(ADMINS))
async def disable_chat(bot, message):
    if len(message.command) == 1:
        return await message.reply('Give me a chat id')
    r = message.text.split(None, 2)
    chat = r[1]
    reason = r[2] if len(r) > 2 else "No reason Provided"
    try:
        chat_ = int(chat)
    except ValueError:
        return await message.reply('Give Me A Valid Chat ID')
    cha_t = await db.get_chat(chat_)
    if not cha_t:
        return await message.reply("Chat Not Found In DB")
    if cha_t['is_disabled']:
        return await message.reply(f"This chat is already disabled:\nReason-<code> {html.escape(str(cha_t['reason']))} </code>", parse_mode=enums.ParseMode.HTML)
    await db.disable_chat(chat_, reason)
    temp.BANNED_CHATS.add(chat_)
    STATS_CACHE.clear()
    await message.reply('Chat Successfully Disabled')
    try:
        buttons = [[InlineKeyboardButton('Support', url=SUPPORT_CHAT)]]
        await bot.send_message(
            chat_id=chat_,
            text=f'<b>Hello Friends, \nMy admin has told me to leave from group so i go! If you wanna add me again contact my support group.</b> \nReason : <code>{html.escape(reason)}</code>',
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=enums.ParseMode.HTML,
        )
        await bot.leave_chat(chat_)
    except Exception as e:
        await message.reply(f"Error - {e}")


@Client.on_message(filters.command('enable') & filters.user(ADMINS))
async def re_enable_chat(bot, message):
    if len(message.command) == 1:
        return await message.reply('Give me a chat id')
    try:
        chat_ = int(message.command[1])
    except ValueError:
        return await message.reply('Give Me A Valid Chat ID')
    sts = await db.get_chat(chat_)
    if not sts:
        return await message.reply("Chat Not Found In DB !")
    if not sts.get('is_disabled'):
        return await message.reply('This chat is not yet disabled.')
    await db.re_enable_chat(chat_)
    temp.BANNED_CHATS.discard(chat_)
    STATS_CACHE.clear()
    await message.reply("Chat Successfully re-enabled")


@Client.on_message(filters.command('stats') & filters.user(ADMINS))
async def get_ststs(bot, message):
    rju = await message.reply('Fetching stats...')
    text = await build_live_stats_text(force_refresh=True)
    await rju.edit(text, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command('invite') & filters.user(ADMINS))
async def gen_invite(bot, message):
    if len(message.command) == 1:
        return await message.reply('Give me a chat id')
    try:
        chat = int(message.command[1])
    except ValueError:
        return await message.reply('Give Me A Valid Chat ID')
    try:
        link = await bot.create_chat_invite_link(chat)
    except ChatAdminRequired:
        return await message.reply("Invite Link Generation Failed, Iam Not Having Sufficient Rights")
    except Exception as e:
        return await message.reply(f'Error {e}')
    await message.reply(f'Here is your Invite Link {link.invite_link}')


@Client.on_message(filters.command('ban') & filters.private & filters.user(ADMINS))
async def ban_a_user(bot, message):
    if len(message.command) == 1:
        return await message.reply('Give me a user id / username')
    r = message.text.split(None, 2)
    chat = r[1]
    reason = r[2] if len(r) > 2 else "No reason Provided"
    try:
        chat = int(chat)
    except ValueError:
        pass
    try:
        k = await bot.get_users(chat)
    except PeerIdInvalid:
        return await message.reply("This is an invalid user, make sure i have met him before.")
    except IndexError:
        return await message.reply("This might be a channel, make sure its a user.")
    except Exception as e:
        return await message.reply(f'Error - {e}')
    jar = await db.get_ban_status(k.id)
    if jar['is_banned']:
        return await message.reply(f"{k.mention} is already banned\nReason: {jar['ban_reason']}")
    await db.ban_user(k.id, reason)
    temp.BANNED_USERS.add(k.id)
    STATS_CACHE.clear()
    await message.reply(f"Successfully banned {k.mention}")


@Client.on_message(filters.command('unban') & filters.private & filters.user(ADMINS))
async def unban_a_user(bot, message):
    if len(message.command) == 1:
        return await message.reply('Give me a user id / username')
    r = message.text.split(None, 2)
    chat = r[1]
    try:
        chat = int(chat)
    except ValueError:
        pass
    try:
        k = await bot.get_users(chat)
    except PeerIdInvalid:
        return await message.reply("This is an invalid user, make sure i have met him before.")
    except IndexError:
        return await message.reply("This might be a channel, make sure its a user.")
    except Exception as e:
        return await message.reply(f'Error - {e}')
    jar = await db.get_ban_status(k.id)
    if not jar['is_banned']:
        return await message.reply(f"{k.mention} is not yet banned.")
    await db.remove_ban(k.id)
    temp.BANNED_USERS.discard(k.id)
    STATS_CACHE.clear()
    await message.reply(f"Successfully unbanned {k.mention}")


@Client.on_message(filters.command('users') & filters.user(ADMINS))
async def list_users(bot, message):
    raju = await message.reply('Getting List Of Users...')
    users = await db.get_all_users()
    out = "<b>Users Saved In DB:</b>\n\n"
    plain_lines = ["Users Saved In DB:\n"]
    async for user in users:
        uid = user.get('id')
        name = html.escape(str(user.get('name', 'User')))
        banned_tag = " (Banned)" if user.get('ban_status', {}).get('is_banned') else ""
        out += f"<a href='tg://user?id={uid}'>{name}</a>{banned_tag}\n"
        plain_lines.append(f"{user.get('name', 'User')} [{uid}]{banned_tag}\n")
    try:
        await raju.edit_text(out, parse_mode=enums.ParseMode.HTML)
    except MessageTooLong:
        path = 'users.txt'
        try:
            with open(path, 'w+', encoding='utf-8') as outfile:
                outfile.writelines(plain_lines)
            await message.reply_document(path, caption="List Of Users")
        finally:
            if os.path.exists(path):
                os.remove(path)


@Client.on_message(filters.command('chats') & filters.user(ADMINS))
async def list_chats(bot, message):
    raju = await message.reply('Getting List Of Chats...')
    chats = await db.get_all_chats()
    out = "<b>Chats Saved In DB:</b>\n\n"
    plain_lines = ["Chats Saved In DB:\n"]
    async for chat in chats:
        cid = chat.get('id')
        title = html.escape(str(chat.get('title', 'Unknown')))
        dis_tag = " (Disabled)" if chat.get('chat_status', {}).get('is_disabled') else ""
        out += f"<b>Title:</b> <code>{title}</code> | <b>ID:</b> <code>{cid}</code>{dis_tag}\n"
        plain_lines.append(f"{chat.get('title', 'Unknown')} [{cid}]{dis_tag}\n")
    try:
        await raju.edit_text(out, parse_mode=enums.ParseMode.HTML)
    except MessageTooLong:
        path = 'chats.txt'
        try:
            with open(path, 'w+', encoding='utf-8') as outfile:
                outfile.writelines(plain_lines)
            await message.reply_document(path, caption="List Of Chats")
        finally:
            if os.path.exists(path):
                os.remove(path)
