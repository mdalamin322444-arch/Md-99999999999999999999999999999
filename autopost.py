import asyncio
import logging
import time
from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from admins import ADMIN_IDS
from config import config
from db import db, get_setting
from admin import admin_log
from filters import add_footer
import post_buttons
import reactions
from footer import footer_text

router = Router()
router.message.filter(F.from_user.id.in_(ADMIN_IDS), F.chat.type == "private")


@router.message(Command("schedule"))
async def schedule(message: Message, command: CommandObject):
    # /schedule 2026-12-20 18:00 1440 | পোস্টের লেখা
    try:
        head, text = (command.args or "").split("|", 1)
        date, clock, every = head.split()
        when = datetime.strptime(f"{date} {clock}", "%Y-%m-%d %H:%M").replace(tzinfo=config.tz)
        every, text = int(every), text.strip()
        if every < 0 or not text or when.timestamp() <= time.time():
            raise ValueError
    except ValueError:
        return await message.answer(
            "ব্যবহার: /schedule YYYY-MM-DD HH:MM REPEAT_MINUTES | লেখা\n"
            "সময় ভবিষ্যতের হতে হবে; একবার পোস্টের জন্য REPEAT = 0")
    cur = db.execute("INSERT INTO posts(send_at,every_min,text) VALUES(?,?,?)",
                     (when.timestamp(), every, text))
    await message.answer(f"শিডিউল হয়েছে। আইডি: {cur.lastrowid}")


@router.message(Command("posts"))
async def list_posts(message: Message):
    rows = db.execute("SELECT id,send_at,every_min,text FROM posts ORDER BY send_at LIMIT 20")
    lines = [f"#{i} {datetime.fromtimestamp(t, config.tz):%m-%d %H:%M} /{e}m {x[:40]}"
             for i, t, e, x in rows]
    await message.answer("\n".join(lines) or "কোনো পোস্ট নেই।")


@router.message(Command("unschedule"))
async def unschedule(message: Message, command: CommandObject):
    cur = db.execute("DELETE FROM posts WHERE id=?", (command.args,))
    await message.answer("মুছে ফেলা হয়েছে।" if cur.rowcount else "আইডি পাওয়া যায়নি।")


async def background(bot: Bot):
    while True:
        if get_setting("emergency_stop", "0") == "1":
            await asyncio.sleep(5)
            continue
        now = time.time()
        due = db.execute("SELECT id,send_at,every_min,text FROM posts WHERE send_at<=?",
                         (now,)).fetchall()
        for pid, send_at, every, text in due:
            try:
                # ফুটার চালু থাকলে বসাবে; লম্বা হলে ফুটার ছাড়াই যাবে
                footer = footer_text()
                sent = await bot.send_message(config.channel_id, add_footer(text, footer, 4096) or text,
                                              reply_markup=await post_buttons.markup(bot))
                await reactions.react_to_post(bot, config.channel_id, sent)
            except Exception as e:  # একটি ব্যর্থতায় লুপ থামবে না
                logging.exception("অটো-পোস্ট ব্যর্থ")
                await admin_log(bot, f"পোস্ট #{pid} ব্যর্থ: {e}")
                db.execute("UPDATE posts SET send_at=? WHERE id=?", (now + 300, pid))
                continue
            if every:
                step = every * 60
                send_at += step * (int((now - send_at) // step) + 1)
                db.execute("UPDATE posts SET send_at=? WHERE id=?", (send_at, pid))
            else:
                db.execute("DELETE FROM posts WHERE id=?", (pid,))
        await asyncio.sleep(20)
