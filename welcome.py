"""স্বাগত বার্তা ও ক্যাপচা।"""
import asyncio
import logging
import time

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import JOIN_TRANSITION, ChatMemberUpdatedFilter, Command
from aiogram.types import (CallbackQuery, ChatMemberUpdated, ChatPermissions,
                           InlineKeyboardButton, InlineKeyboardMarkup, Message)

import botset
from admin import admin_log
from db import db

router = Router()
RULES = "📜 নিয়ম:\n১. ভদ্র থাকুন\n২. স্প্যাম করবেন না\n৩. অনুমতি ছাড়া লিংক দেবেন না"


@router.chat_member(ChatMemberUpdatedFilter(JOIN_TRANSITION))
async def join(event: ChatMemberUpdated, bot: Bot):
    member, chat = event.new_chat_member, event.chat.id
    user = member.user
    # restricted মানে আগে থেকেই মিউট; ক্যাপচা দিয়ে সেটা খোলা যাবে না
    if event.chat.type != "supergroup" or user.is_bot or member.status == "restricted":
        return
    if not botset.get_bool("captcha_on"):  # মেনুতে ক্যাপচা বন্ধ থাকলে সরাসরি ঢুকবে
        return
    try:
        await bot.restrict_chat_member(chat, user.id, ChatPermissions(can_send_messages=False))
    except TelegramAPIError as e:
        await admin_log(bot, f"⚠️ ক্যাপচা চালু করা যায়নি (বটকে 'সদস্য সীমিত করা' অনুমতি দিন): {e}")
        return
    button = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text="✅ আমি মানুষ", callback_data=f"captcha:{user.id}")]])
    msg = await event.answer(
        f"👋 স্বাগতম, {user.full_name}!\n\n{RULES}\n\n২ মিনিটের মধ্যে বোতাম চাপুন।",
        reply_markup=button)
    db.execute("INSERT OR REPLACE INTO pending VALUES(?,?,?,?)",
               (chat, user.id, msg.message_id, time.time() + 120))


@router.callback_query(F.data.startswith("captcha:"))
async def verify(query: CallbackQuery, bot: Bot):
    if query.data != f"captcha:{query.from_user.id}":
        return await query.answer("এই বোতাম আপনার জন্য নয়।", show_alert=True)
    chat = query.message.chat.id
    full = await bot.get_chat(chat)  # গ্রুপের ডিফল্ট অনুমতি ফিরিয়ে দিই
    try:
        await bot.restrict_chat_member(chat, query.from_user.id, full.permissions)
    except TelegramAPIError as e:
        await admin_log(bot, f"⚠️ ক্যাপচা যাচাইয়ের পর মিউট খোলা যায়নি: {e}")
        return await query.answer("কিছু একটা সমস্যা হয়েছে, অ্যাডমিনকে জানান।", show_alert=True)
    db.execute("DELETE FROM pending WHERE chat_id=? AND user_id=?", (chat, query.from_user.id))
    await query.answer("যাচাই সম্পন্ন!")
    await query.message.edit_reply_markup(reply_markup=None)


@router.message(Command("rules"))
async def rules(message: Message):
    await message.answer(RULES)


async def background(bot: Bot):
    while True:  # সময় পার হলে কিক (আবার যোগ দিতে পারবে)
        rows = db.execute("SELECT chat_id,user_id,msg_id FROM pending WHERE deadline<?",
                          (time.time(),)).fetchall()
        for chat, user, msg in rows:
            db.execute("DELETE FROM pending WHERE chat_id=? AND user_id=?", (chat, user))
            try:
                await bot.ban_chat_member(chat, user)
                await bot.unban_chat_member(chat, user)
                await bot.delete_message(chat, msg)
            except TelegramAPIError as e:
                logging.warning("ক্যাপচা কিক ব্যর্থ: %s", e)
        await asyncio.sleep(15)
