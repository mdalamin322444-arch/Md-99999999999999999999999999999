"""অ্যাডমিন প্যানেল, পরিসংখ্যান ও বাড়তি টুল (শুধু অ্যাডমিন)।"""
import asyncio
import logging
import sqlite3
import time
from datetime import timedelta
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import (CallbackQuery, ChatPermissions, FSInputFile,
                           InlineKeyboardButton, InlineKeyboardMarkup, Message)

import botset
from admins import ADMIN_IDS
from config import config
from db import DB_PATH, db, init_db, set_json
from faq import FAQ, load_faq
from moderation import WORDS, load_words

router = Router()
router.message.filter(F.from_user.id.in_(ADMIN_IDS))
router.callback_query.filter(F.from_user.id.in_(ADMIN_IDS))
private = F.chat.type == "private"


@router.message(Command("buttons_preview"), private)
async def buttons_preview(message: Message, bot: Bot):
    """পোস্টের নিচে যে বাটনগুলো যাবে তার নমুনা (শুধু অ্যাডমিন)।"""
    import post_buttons
    markup = await post_buttons.markup(bot)
    if markup is None:
        return await message.answer("এখন কোনো বাটন চালু নেই। মেনু সেটিংস > Button Settings থেকে চালু করুন।")
    await message.answer("👁 পোস্টের নিচে এই বাটনগুলো যাবে:", reply_markup=markup)

HELP = ("⚙️ সব সেটিং ও কাজ: /settings (বোতাম-মেনু)\n\n📚 কন্টেন্ট: /addcat নাম · /delcat নাম · /contents · /delcontent ID\n"
        "/addcontent ক্যাটাগরি | শিরোনাম | বিবরণ | লিংক\n\n"
        "💬 মতামত: /feedbacks · /replyfb ID উত্তর\n\n"
        "📝 পোস্ট: রিপ্লাই দিয়ে /post · /queue · /cancel\n"
        "/schedule · /posts · /unschedule\n"
        "🔁 প্রিসেট-পোস্ট (চ্যানেল+গ্রুপ): /promo · /addpromo · /promos · /delpromo ID\n"
        "/promointerval মিনিট · /promotarget · /promonow · গ্রুপে /setgroup\n"
        "🔖 ফুটার: /footer on|off · /setfooter লেখা\n\n"
        "🛡 মডারেশন: /addword · /delword · /service on|off\n"
        "গ্রুপে রিপ্লাই দিয়ে: /ban · /mute · /resetwarn · /warns\n\n"
        "❓ FAQ: /addfaq শিরোনাম | কিওয়ার্ড,কিওয়ার্ড | উত্তর · /delfaq ID\n"
        "⚙️ অন্যান্য: /broadcast লেখা · /backup · /id · /check\n"
        "♻️ ডেটা ফেরত: ব্যাকআপ ফাইলটি পাঠিয়ে ক্যাপশনে /restore লিখুন")


@router.message(Command("panel"), private)
async def panel(message: Message):
    buttons = [[InlineKeyboardButton(text=t, callback_data=f"panel:{k}")] for k, t in
               (("stats", "📊 পরিসংখ্যান"), ("words", "🚫 নিষিদ্ধ শব্দ"), ("faq", "❓ FAQ"))]
    buttons.insert(0, [InlineKeyboardButton(text="📁 প্রিসেট ফাইল (দেখুন/মুছুন)", callback_data="shop:files")])
    buttons.insert(0, [InlineKeyboardButton(text="⚙️ মেনু সেটিংস (সব সেটিং এক জায়গায়)", callback_data="ms:home")])
    await message.answer(HELP, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@router.callback_query(F.data.startswith("panel:"))
async def show(query: CallbackQuery, bot: Bot):
    key = query.data.split(":")[1]
    if key == "words":
        text = ", ".join(WORDS) or "খালি"
    elif key == "faq":
        text = "\n".join(f"{k}: {v['title']}" for k, v in FAQ.items()) or "খালি"
    else:
        row = db.execute("SELECT n FROM stats WHERE name='deleted'").fetchone()
        users = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        contents = db.execute("SELECT COUNT(*) FROM content").fetchone()[0]
        feedback = db.execute("SELECT COUNT(*) FROM feedback").fetchone()[0]
        text = (f"ডিলিট: {row[0] if row else 0}\nইউজার: {users}\n"
                f"কন্টেন্ট: {contents}\nমতামত: {feedback}")
        if config.channel_id:
            text += f"\nচ্যানেল সদস্য: {await bot.get_chat_member_count(config.channel_id)}"
    await query.answer()
    await query.message.answer(text[:4000])


def save_words():
    set_json("banned_words", WORDS)  # ডাটাবেসে থাকে, তাই ব্যাকআপে ঢোকে


def save_faq():
    set_json("faq", FAQ)


@router.message(Command("addword", "delword"), private)
async def words(message: Message, command: CommandObject):
    word = (command.args or "").strip()
    if not word:
        return await message.answer("শব্দটি লিখুন।")
    if command.command == "addword" and word not in WORDS:
        WORDS.append(word)
    elif command.command == "delword" and word in WORDS:
        WORDS.remove(word)
    save_words()
    await message.answer("আপডেট হয়েছে।")


@router.message(Command("addfaq"), private)
async def add_faq(message: Message, command: CommandObject):
    parts = [p.strip() for p in (command.args or "").split("|", 2)]
    keywords = [k.strip() for k in parts[1].split(",") if k.strip()] if len(parts) == 3 else []
    if not (keywords and parts[0] and parts[2]):
        return await message.answer("ব্যবহার: /addfaq শিরোনাম | কিওয়ার্ড | উত্তর")
    FAQ[f"q{int(time.time())}"] = {"title": parts[0], "keywords": keywords, "answer": parts[2]}
    save_faq()
    await message.answer("যোগ হয়েছে।")


@router.message(Command("delfaq"), private)
async def del_faq(message: Message, command: CommandObject):
    found = FAQ.pop(command.args or "", None)
    save_faq()
    await message.answer("মুছে ফেলা হয়েছে।" if found else "আইডি পাওয়া যায়নি।")


@router.message(Command("broadcast"), private)
async def broadcast(message: Message, command: CommandObject, bot: Bot):
    if not command.args:
        return await message.answer("ব্যবহার: /broadcast লেখা")
    sent = 0  # যারা বটে /start দিয়েছে
    for (uid,) in db.execute("SELECT user_id FROM users").fetchall():
        try:
            await bot.send_message(uid, command.args)
            sent += 1
        except TelegramAPIError:
            pass
        await asyncio.sleep(0.1)  # রেট লিমিট
    await message.answer(f"{sent} জনকে পাঠানো হয়েছে।")


@router.message(Command("backup"), private)
async def backup(message: Message, bot: Bot):
    # একই backup retention ও persistent storage policy মেনে এখনই কপি তৈরি করে।
    from shop_extra import send_backup
    await send_backup(bot)


@router.message(Command("ban", "mute"), F.reply_to_message.from_user,
                F.chat.type.in_({"group", "supergroup"}))
async def punish(message: Message, command: CommandObject, bot: Bot):
    chat, uid = message.chat.id, message.reply_to_message.from_user.id
    try:
        if command.command == "ban":
            await bot.ban_chat_member(chat, uid)
        else:
            await bot.restrict_chat_member(chat, uid, ChatPermissions(can_send_messages=False),
                                           until_date=timedelta(minutes=config.mute_minutes))
    except TelegramAPIError as e:
        return await message.reply(f"❌ হয়নি: {e}")
    await message.reply("সম্পন্ন।")


@router.message(F.document, F.caption.startswith("/restore"), private)
async def restore(message: Message, bot: Bot):
    """ব্যাকআপ ফাইল (bot.db) পাঠিয়ে ক্যাপশনে /restore লিখলে সব ডেটা ফিরে আসে।"""
    doc = message.document
    if doc.file_size and doc.file_size > 20 * 1024 * 1024:
        return await message.answer("❌ ফাইল ২০ এমবির বেশি; টেলিগ্রাম বট এটা নামাতে পারে না।")
    tmp = Path(DB_PATH).resolve().with_name("restore.tmp")
    try:
        await bot.download(doc, destination=tmp)
        src = sqlite3.connect(tmp)
        try:
            healthy = src.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            ours = src.execute("SELECT 1 FROM sqlite_master WHERE name='settings'").fetchone()
            if not (healthy and ours):
                return await message.answer("❌ এটি এই বটের ব্যাকআপ ফাইল নয়, তাই কিছু বদলানো হয়নি।")
            import ops_center
            try:  # Restore-এর আগে বর্তমান ডাটাবেসের নিরাপত্তা-কপি (ভুল ফাইল দিলেও ডেটা ফেরানো যাবে)
                saved = ops_center.safe_backup("pre-restore")
            except Exception as exc:
                logging.exception("pre-restore ব্যাকআপ ব্যর্থ")
                return await message.answer(f"❌ Restore-এর আগের নিরাপত্তা-ব্যাকআপ নেওয়া যায়নি ({exc}); তাই কিছু বদলানো হয়নি।")
            src.backup(db)  # বর্তমান ডাটাবেসের জায়গায় ব্যাকআপ বসে
        finally:
            src.close()
        init_db()  # পুরনো ব্যাকআপে নতুন কলাম/টেবিল না থাকলে যোগ করে
        try:
            import ops_center
            ops_center.reapply()
        except Exception:
            logging.exception("restore-পরবর্তী মাইগ্রেশন ব্যর্থ")
        WORDS[:] = load_words()
        FAQ.clear()
        FAQ.update(load_faq())
        botset.apply_all()  # ব্যাকআপের সেটিং চালু বটে বসে
    except (sqlite3.DatabaseError, TelegramAPIError, OSError) as e:
        logging.exception("রিস্টোর ব্যর্থ")
        return await message.answer(f"❌ রিস্টোর হয়নি: {e}")
    finally:
        tmp.unlink(missing_ok=True)
    await message.answer("✅ ডেটা ফিরিয়ে আনা হয়েছে। মেনু, কন্টেন্ট, শব্দ, FAQ, ফুটার ও কিউ আগের মতো।" + (f"\n🛡 আগের ডাটাবেসের কপি রাখা আছে: backups/ ফোল্ডারে (pre-restore)।" if saved else ""))
