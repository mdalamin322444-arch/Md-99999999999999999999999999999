"""অ্যাডমিন-মেনু থেকে "সব ডাটা মুছুন": শুধু মূল অ্যাডমিন; দুবার নিশ্চিত করতে হয়।

মোছে: ডাটাবেস (সেটিং, এআই কী, অ্যাডমিন তালিকা, পণ্য, অর্ডার, পেমেন্ট, ইউজার সব), লোকাল ব্যাকআপ ফাইল,
এবং টেলিগ্রামে পিন করা ব্যাকআপ (যেন নিজে থেকে ফিরে না আসে)। তারপর বট নিজেই নতুন করে চালু হয়।
মোছে না: Environment-এর মান (BOT_TOKEN, ADMIN_ID ইত্যাদি) এবং চ্যাটে আগে পাঠানো পুরোনো ব্যাকআপ ফাইল।
"""
import asyncio
import logging
import os
import sys
from pathlib import Path

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

import autorestore
from config import config
from db import DB_PATH, db

router = Router()
OWNER_ONLY = F.from_user.id == config.admin_id


def _buttons(*pairs) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d) for t, d in pairs]])


def wipe_files(db_path: str, backup_dir) -> int:
    """ডাটাবেস ফাইল ও লোকাল ব্যাকআপ মোছে, চিহ্ন-ফাইল বসায়। মোছা ফাইলের সংখ্যা ফেরত দেয়।"""
    removed = 0
    for suffix in ("", "-wal", "-shm"):
        try:
            os.remove(db_path + suffix)
            removed += 1
        except OSError:
            pass
    if backup_dir:
        for path in Path(backup_dir).glob("maxbot-backup-*.db"):
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
    Path(autorestore.marker_path(db_path)).write_text("cleared", encoding="utf-8")
    return removed


def _restart() -> None:
    os.execv(sys.executable, [sys.executable] + sys.argv)


@router.message(Command("clear_all_data"), F.chat.type == "private", OWNER_ONLY)
async def ask_clear(message: Message):
    await message.answer(
        "⚠️ সব ডাটা মুছে ফেলতে যাচ্ছেন!\n\nমুছে যাবে: সব সেটিং, এআই কী, অ্যাডমিন তালিকা, পণ্য, অর্ডার, পেমেন্ট, ইউজার তালিকা, "
        "ব্যাকআপ ও টেলিগ্রামে পিন করা ব্যাকআপ।\nমুছবে না: Environment-এর মান (টোকেন, অ্যাডমিন আইডি)।\n\n"
        "মনে রাখবেন, এটা আর ফেরত আনা যাবে না। আগে /backup দিয়ে একটা ফাইল নিজের কাছে রেখে দিতে পারেন।",
        reply_markup=_buttons(("🗑 হ্যাঁ, এগিয়ে যান", "wipe:1"), ("↩️ না", "wipe:no")))


@router.callback_query(F.data.startswith("wipe:"), OWNER_ONLY)
async def wipe_steps(query: CallbackQuery, bot):
    step = query.data.split(":", 1)[1]
    await query.answer()
    if step == "no":
        return await query.message.edit_text("↩️ কিছু মোছা হয়নি।")
    if step == "1":
        return await query.message.edit_text(
            "🛑 শেষবার জিজ্ঞেস করছি: সত্যিই কি সব ডাটা চিরতরে মুছে ফেলবেন?",
            reply_markup=_buttons(("✅ হ্যাঁ, সব মুছে দিন", "wipe:go"), ("❌ না, থাক", "wipe:no")))
    if step != "go":
        return
    await query.message.edit_text("⏳ সব ডাটা মুছে ফেলা হচ্ছে…")
    try:  # টেলিগ্রামের পিন করা ব্যাকআপ সরাই, নইলে নতুন করে চালুতে ডাটা আবার ফিরে আসত
        await bot.unpin_all_chat_messages(config.admin_id)
    except Exception:
        logging.exception("পিন করা ব্যাকআপ সরানো যায়নি")
    try:
        from shop_extra import _backup_dir
        backups = _backup_dir()
    except Exception:
        backups = None
    try:
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except Exception:
        pass
    wipe_files(DB_PATH, backups)
    await query.message.answer("✅ সব ডাটা মুছে ফেলা হয়েছে। বট এখন নতুন করে চালু হচ্ছে… ১০ সেকেন্ড পর /start দিন।\n"
                               "(চ্যাটে আগে পাঠানো পুরোনো ব্যাকআপ ফাইল চাইলে নিজে মুছে ফেলুন।)")
    await asyncio.sleep(1.5)
    _restart()
