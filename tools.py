"""সেটআপ সহায়ক ও দৈনিক রিপোর্ট + ব্যাকআপ।"""
import asyncio
import logging
import os
import time
from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import FSInputFile, Message

from admins import ADMIN_IDS
from config import config
from db import DB_PATH, db, get_setting

router = Router()
router.message.filter(F.from_user.id.in_(ADMIN_IDS))


@router.message(Command("id"))
async def chat_id(message: Message):
    # চ্যানেলের আইডি: চ্যানেলের পোস্ট বটে ফরওয়ার্ড করে তাতে রিপ্লাই দিয়ে /id
    origin = getattr(message.reply_to_message, "forward_origin", None)
    chat = getattr(origin, "chat", None) or message.chat
    await message.answer(f"{chat.title or 'আপনি'}: {chat.id}")


@router.message(Command("check"))
async def check(message: Message, bot: Bot):
    """Admin system-health snapshot: Telegram access, AI, SQLite and backup state."""
    lines = ["🩺 Max Preset Bot — System Health"]
    try:
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        lines.append("✅ Database: OK" if integrity == "ok" else f"❌ Database: {integrity}")
    except Exception as exc:
        lines.append(f"❌ Database: {type(exc).__name__}")
    for name, cid in (("চ্যানেল", config.channel_id), ("লগ", config.log_channel_id)):
        if not cid:
            lines.append(f"➖ {name}: সেট করা নেই")
            continue
        try:
            me = await bot.get_chat_member(cid, bot.id)
            ok = me.status == "administrator"
            if ok and name == "চ্যানেল" and not getattr(me, "can_post_messages", True):
                lines.append(f"❌ {name}: অ্যাডমিন, কিন্তু পোস্ট করার অনুমতি নেই")
            else:
                lines.append(f"{'✅' if ok else '❌'} {name}: {'অ্যাডমিন' if ok else 'অ্যাডমিন নয়'} ({cid})")
        except TelegramAPIError as exc:
            lines.append(f"❌ {name}: {str(exc)[:120]}")
    try:
        import ai_brain
        providers = ai_brain.configured_providers()
        lines.append("✅ AI: " + (", ".join(providers) if providers else "কোনো API key সেট নেই"))
    except Exception as exc:
        lines.append(f"❌ AI module: {type(exc).__name__}")
    try:
        last = get_setting("last_backup") or ""
        lines.append("✅ Backup: সর্বশেষ ব্যাকআপ রেকর্ড আছে" if last else "➖ Backup: এখনো last-backup রেকর্ড নেই")
        lines.append(f"📦 DB path: {DB_PATH}")
    except Exception as exc:
        lines.append(f"❌ Backup status: {type(exc).__name__}")
    lines.append(f"{'✅' if config.allowed_domains else '➖'} অনুমোদিত লিংক: "
                 f"{', '.join(config.allowed_domains) or 'নেই (গ্রুপে সব লিংক মোছা হবে)'}")
    await message.answer("\n".join(lines))


async def background(bot: Bot):
    while True:
        now = datetime.now(config.tz)
        key = f"report:{now:%Y-%m-%d}"
        if now.hour >= config.report_hour and not db.execute(
                "SELECT 1 FROM stats WHERE name=?", (key,)).fetchone():
            try:
                users = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                feedback = db.execute("SELECT COUNT(*) FROM feedback WHERE created>?",
                                      (time.time() - 86400,)).fetchone()[0]
                text = f"📊 দৈনিক রিপোর্ট\nইউজার: {users}\nনতুন মতামত (২৪ ঘণ্টা): {feedback}"
                if config.channel_id:
                    try:
                        text += f"\nসদস্য: {await bot.get_chat_member_count(config.channel_id)}"
                    except TelegramAPIError:
                        pass  # সদস্য-সংখ্যা না পেলেও রিপোর্ট/ব্যাকআপ যাবে
                await bot.send_document(config.admin_id, FSInputFile(DB_PATH), caption=text)
                db.execute("INSERT INTO stats VALUES(?,1)", (key,))
            except TelegramAPIError as e:
                logging.warning("রিপোর্ট ব্যর্থ: %s", e)
        await asyncio.sleep(600)
