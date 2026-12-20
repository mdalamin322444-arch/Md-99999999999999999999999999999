"""ফ্রি ফিডব্যাক/সাজেশন: ইউজারের মতামত অ্যাডমিনের কাছে যায়, অ্যাডমিন চাইলে উত্তর দিতে পারে।"""
import logging
import time
from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, Message

from admins import ADMIN_IDS
from config import config
from db import db
from filters import bn_digits

router = Router()
ADMIN = F.from_user.id.in_(ADMIN_IDS)
MAX_LEN = 1500


def today_start() -> float:
    now = datetime.now(config.tz)
    return now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


@router.callback_query(F.data == "fb:info")
async def info(query: CallbackQuery):
    await query.answer()
    if query.message:
        await query.message.answer("মতামত বা পরামর্শ পাঠাতে এখানে (প্রাইভেট চ্যাটে) লিখুন:\n"
                                   "/feedback আপনার কথা")


@router.message(Command("feedback", "suggest"))
async def send_feedback(message: Message, command: CommandObject, bot: Bot):
    user = message.from_user
    if not user:
        return
    if message.chat.type != "private":
        return await message.reply("মতামত দিতে বটের প্রাইভেট চ্যাটে /feedback লিখুন।")
    text = (command.args or "").strip()
    if not text:
        return await message.answer("ব্যবহার: /feedback আপনার মতামত বা পরামর্শ")
    if len(text) > MAX_LEN:
        return await message.answer(f"মতামত সর্বোচ্চ {bn_digits(MAX_LEN)} অক্ষরের হতে পারে।")
    used = db.execute("SELECT COUNT(*) FROM feedback WHERE user_id=? AND created>=?",
                      (user.id, today_start())).fetchone()[0]
    if used >= config.feedback_daily:
        return await message.answer("আজকের মতামতের সীমা শেষ। কাল আবার পাঠান।")
    fid = db.execute("INSERT INTO feedback(user_id,name,text,created) VALUES(?,?,?,?)",
                     (user.id, user.full_name, text, time.time())).lastrowid
    handle = f"@{user.username}" if user.username else "ইউজারনেম নেই"
    try:
        await bot.send_message(
            config.admin_id,
            f"💬 নতুন মতামত #{fid}\n{user.full_name} ({handle}) · {user.id}\n\n{text}\n\n"
            f"উত্তর দিতে: /replyfb {fid} আপনার উত্তর")
    except TelegramAPIError as e:  # মতামত তবু সংরক্ষিত থাকে, /feedbacks-এ দেখা যাবে
        logging.warning("ফিডব্যাক অ্যাডমিনকে পাঠানো যায়নি: %s", e)
    await message.answer("✅ ধন্যবাদ! আপনার মতামত অ্যাডমিনের কাছে পাঠানো হয়েছে।")


@router.message(Command("feedbacks"), ADMIN, F.chat.type == "private")
async def list_feedback(message: Message):
    rows = db.execute("SELECT id, name, user_id, text FROM feedback ORDER BY id DESC LIMIT 10")
    lines = [f"#{i} {name} ({uid}): {text[:80]}" for i, name, uid, text in rows]
    await message.answer("\n\n".join(lines) or "এখনো কোনো মতামত আসেনি।")


@router.message(Command("replyfb"), ADMIN, F.chat.type == "private")
async def reply_feedback(message: Message, command: CommandObject, bot: Bot):
    fid, _, answer = (command.args or "").partition(" ")
    row = db.execute("SELECT user_id FROM feedback WHERE id=?", (fid,)).fetchone()
    if not row or not answer.strip():
        return await message.answer("ব্যবহার: /replyfb ID আপনার উত্তর")
    try:
        await bot.send_message(row[0], f"📩 অ্যাডমিনের উত্তর:\n\n{answer.strip()}")
    except TelegramAPIError as e:
        return await message.answer(f"❌ পাঠানো যায়নি (ইউজার হয়তো বট ব্লক করেছে): {e}")
    await message.answer("✅ উত্তর পাঠানো হয়েছে।")
