import asyncio
import time
from datetime import timedelta

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import ChatPermissions, Message

from admins import ADMIN_IDS
from config import config
from db import add_warning, bump, db, get_json, repo_file
from admin import admin_log
from filters import bn_digits, contains_word, duration_label, escalate, is_allowed_url, is_flood
import reactions

PRIORITY = 0  # সবার আগে চলবে
router = Router()
router.message.filter(F.chat.type.in_({"group", "supergroup"}))
router.edited_message.filter(F.chat.type.in_({"group", "supergroup"}))



def load_words() -> list:
    """অ্যাডমিনের সেভ করা তালিকা (ডাটাবেসে), না থাকলে banned_words.txt।"""
    saved = get_json("banned_words", None)
    if isinstance(saved, list):
        return [str(w) for w in saved]
    return [w.strip() for w in repo_file("banned_words.txt").read_text("utf-8").splitlines()
            if w.strip() and not w.startswith("#")]


WORDS = load_words()
_admins: dict = {}
_tasks: set = set()


async def is_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    cached = _admins.get(chat_id)
    if not cached or time.monotonic() - cached[0] > 300:
        members = await bot.get_chat_administrators(chat_id)
        cached = _admins[chat_id] = (time.monotonic(), {m.user.id for m in members})
    return user_id in ADMIN_IDS or user_id in cached[1]


async def violation(message: Message, bot: Bot):
    """সমস্যা থাকলে কারণ ফেরত দেয়, না থাকলে False।"""
    # ম্যানেজার মেনুতে এই চ্যাটের moderation বন্ধ থাকলে কোনো moderation নয়।
    if reactions.feature_enabled(message.chat, "moderation_on") is False:
        return False
    # চ্যানেলের অটো-ফরওয়ার্ড ও বেনামি অ্যাডমিন বাদ
    if message.is_automatic_forward or (
            message.sender_chat and message.sender_chat.id == message.chat.id):
        return False
    user = message.from_user
    if not user or await is_admin(bot, message.chat.id, user.id):
        return False
    text = message.text or message.caption or ""
    reason = None
    for e in message.entities or message.caption_entities or []:
        if e.type in ("url", "text_link"):
            url = e.url or e.extract_from(text)
            if not is_allowed_url(url, config.allowed_domains):
                reason = "অননুমোদিত লিংক"
    if contains_word(text, WORDS):
        reason = "নিষিদ্ধ শব্দ"
    if not message.edit_date and not message.media_group_id:
        if is_flood((message.chat.id, user.id)):
            reason = reason or "স্প্যাম/ফ্লাড"
    return {"reason": reason} if reason else False


async def delete_later(message: Message, delay=20):
    await asyncio.sleep(delay)
    try:
        await message.delete()
    except TelegramAPIError:
        pass


@router.message(violation)
@router.edited_message(violation)
async def moderate(message: Message, bot: Bot, reason: str):
    chat, user = message.chat.id, message.from_user
    original = message.text or message.caption or "(মিডিয়া)"
    try:
        await message.delete()
    except TelegramAPIError as e:
        await admin_log(bot, f"ডিলিট ব্যর্থ ({reason}): {e}")
        return
    bump("deleted")
    # চ্যানেল-পরিচয়ে পাঠানো মেসেজ শুধু ডিলিট হবে
    if message.sender_chat:
        await admin_log(bot, f"ডিলিট: {message.sender_chat.title}\n{reason}\n{original}")
        return
    # ধাপ: সতর্কতা → মিউট (প্রতি ধাপে দ্বিগুণ সময়) → ব্যান
    count = add_warning(chat, user.id)
    step, minutes = escalate(count, config.mute_after, config.ban_after, config.mute_minutes)
    score = f"{bn_digits(count)}/{bn_digits(config.ban_after)}"
    action = f"সতর্কতা {score}"
    try:
        if step == "ban":
            await bot.ban_chat_member(chat, user.id)
            action = f"ব্যান ({score})"
        elif step == "mute":
            await bot.restrict_chat_member(
                chat, user.id, ChatPermissions(can_send_messages=False),
                until_date=timedelta(minutes=minutes))
            action = f"{duration_label(minutes)} মিউট (সতর্কতা {score})"
    except TelegramAPIError as e:
        action = f"শাস্তি ব্যর্থ: {e}"
    await admin_log(bot, f"🛡 {action}\n{user.full_name} ({user.id})\n"
                         f"চ্যাট: {message.chat.title}\nকারণ: {reason}\nমেসেজ: {original}")
    notice = await message.answer(f"⚠️ {user.full_name}: {reason}। {action}")
    task = asyncio.create_task(delete_later(notice))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


@router.message(Command("resetwarn"), F.reply_to_message.from_user)
async def reset_warnings(message: Message, bot: Bot):
    if message.from_user and await is_admin(bot, message.chat.id, message.from_user.id):
        db.execute("DELETE FROM warnings WHERE chat_id=? AND user_id=?",
                   (message.chat.id, message.reply_to_message.from_user.id))
        await message.reply("সতর্কতা মুছে দেওয়া হয়েছে।")


@router.message(Command("warns"), F.reply_to_message.from_user)
async def show_warnings(message: Message, bot: Bot):
    if message.from_user and await is_admin(bot, message.chat.id, message.from_user.id):
        row = db.execute("SELECT count FROM warnings WHERE chat_id=? AND user_id=?",
                         (message.chat.id, message.reply_to_message.from_user.id)).fetchone()
        await message.reply(f"সতর্কতা: {bn_digits(row[0] if row else 0)}/{bn_digits(config.ban_after)}")
