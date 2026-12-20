"""প্রিসেটের অটো-প্রচার: প্রতি ~১০ মিনিটে চ্যানেল ও গ্রুপে আলাদা আলাদা পোস্ট।

- পোস্ট AI (Gemini) নিজে থেকেই বানায়; কাউকে প্রশ্ন বা বিষয় লিখে দিতে হয় না।
- চ্যানেল ও গ্রুপের নিজস্ব বিষয়-ক্রম আছে, তাই একই সময়ে দুই জায়গায় দুই রকম পোস্ট যায়।
- AI না চললে (key নেই/সীমা শেষ/অগ্রহণযোগ্য লেখা) তৈরি পোস্টের তালিকা থেকে যায়, যাতে পোস্ট থামে না।
"""
import asyncio
import logging
import os
import time
from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from admin import admin_log
from admins import ADMIN_IDS
from config import config
from ai_brain import PROMO_ANGLES, _wa_link, generate_promo_post, promo_angle
from db import db, get_json, get_setting, set_json, set_setting
from publisher import describe, keyboard, send_item
import post_buttons
import reactions

router = Router()
router.message.filter(F.from_user.id.in_(ADMIN_IDS))
private = F.chat.type == "private"

TARGETS = ("channel", "group")
LABEL = {"channel": "চ্যানেল", "group": "গ্রুপ"}
MIN_MINUTES, MAX_MINUTES = 2, 1440
_last_error: dict = {}
_last_source: dict = {}

# দাম, অফার বা সংখ্যার কোনো দাবি নেই; শুধু সাধারণ প্রচার। নিজের পোস্ট /addpromo দিয়ে যোগ করুন।
DEFAULT_POSTS = (
    "✨ ছবি এডিট করতে সময় লাগে? এক ট্যাপে প্রিসেট বসিয়ে নিন Lightroom-এ, ছবির লুক বদলে যাবে নিমিষেই।",
    "🎨 পোর্ট্রেট, ট্র্যাভেল, মুডি বা ব্রাইট — আপনার ছবির মেজাজ অনুযায়ী প্রিসেট বেছে নিন।",
    "📲 মোবাইলেই Lightroom প্রিসেট ব্যবহার করুন, কম্পিউটার ছাড়াই প্রফেশনাল লুক।",
    "🔥 একই প্রিসেটে ছবির রঙ ও টোন মিলিয়ে ফেলুন, ইনস্টাগ্রাম ফিড হবে গোছানো ও আকর্ষণীয়।",
    "💡 টিপস: প্রিসেট বসানোর পর এক্সপোজার ও হোয়াইট ব্যালান্সে সামান্য অ্যাডজাস্ট করলে ফল আরও ভালো আসে।",
    "📸 ভালো ছবি আরও সুন্দর হয় ঠিক প্রিসেটে। আমাদের প্রিসেট দেখতে চ্যানেলটি ঘুরে আসুন।",
    "🌅 গোল্ডেন আওয়ারের ছবি, ট্র্যাভেল শট বা ওয়েডিং — প্রতিটির জন্য আলাদা লুকের প্রিসেট আছে।",
    "🤝 প্রিসেট নিয়ে কোনো প্রশ্ন থাকলে বটকে মেসেজ করুন বা /ask লিখে জিজ্ঞেস করুন।",
    "🎯 কীভাবে প্রিসেট ইনস্টল করবেন জানতে বটে গিয়ে /faq দেখুন।",
    "⭐ প্রিসেট ব্যবহার করে কেমন লাগল? /feedback লিখে আপনার মতামত জানান।",
)


def seed_defaults():
    """প্রথমবার চালুর সময় ডিফল্ট পোস্ট বসায়। সব মুছে ফেললে আর ফেরত আসে না।"""
    if get_setting("promo_seeded") == "1":
        return
    if not db.execute("SELECT 1 FROM promo LIMIT 1").fetchone():
        for text in DEFAULT_POSTS:
            db.execute("INSERT INTO promo(kind,body,entities,created) VALUES('text',?,'[]',?)",
                       (text, time.time()))
    set_setting("promo_seeded", "1")


def interval_minutes() -> int:
    try:
        return max(MIN_MINUTES, min(MAX_MINUTES, int(get_setting("promo_minutes") or config.promo_minutes)))
    except ValueError:
        return 10


def enabled() -> bool:
    return get_setting("promo_on", "1") == "1" and get_setting("emergency_stop", "0") != "1"


def targets_mode() -> str:
    mode = get_setting("promo_target", "both")
    return mode if mode in ("channel", "group", "both") else "both"


def target_chat(name: str):
    """নামের জন্য চ্যাট আইডি; সেট না থাকলে 0।"""
    if name == "channel":
        return config.channel_id or 0
    saved = get_setting("group_id")
    if saved:
        return int(saved)
    return config.group_id or 0


def active_targets() -> list:
    """Settings-এ যুক্ত একাধিক গ্রুপ/চ্যানেল থাকলে সেগুলোই নেয়; নইলে পুরোনো single-target আচরণ।"""
    managed = db.execute("SELECT chat_id,chat_type,promo_on,enabled FROM managed_chats ORDER BY added_at").fetchall()
    if managed:
        selected = []
        mode_name = targets_mode()
        for chat_id, chat_type, promo_on, target_enabled in managed:
            kind = "channel" if chat_type == "channel" else "group"
            if target_enabled and promo_on and mode_name in ("both", kind):
                selected.append((f"{kind}:{chat_id}", chat_id))
        return selected
    names = TARGETS if targets_mode() == "both" else (targets_mode(),)
    return [(n, target_chat(n)) for n in names if target_chat(n)]


def next_post(target: str):
    """তৈরি তালিকা (ব্যাকআপ) থেকে এই লক্ষ্যের পরের পোস্ট। গ্রুপের ক্রম এক ধাপ এগিয়ে শুরু হয়।"""
    rows = db.execute("SELECT id,kind,body,entities,from_chat,msg_id,button FROM promo ORDER BY id").fetchall()
    if not rows:
        return None
    key = f"promo_last_{target}"
    last = int(get_setting(key, "0") or 0)
    if last == 0 and target == "group" and len(rows) > 1:
        last = rows[0][0]  # গ্রুপ দ্বিতীয় পোস্ট থেকে শুরু করে
    later = [r for r in rows if r[0] > last]
    return (later or rows)[0]


def ai_available() -> bool:
    return bool((os.getenv("GEMINI_API_KEY") or "").strip())


def mode() -> str:
    return "pool" if get_setting("promo_mode", "ai") == "pool" else "ai"


def order_button() -> str:
    link = _wa_link()
    return f"📩 প্রিসেট নিতে মেসেজ করুন - {link}" if link else ""


def _recent(target: str) -> list:
    saved = get_json(f"promo_recent_{target}", [])
    return [str(x) for x in saved] if isinstance(saved, list) else []


async def ai_text(bot: Bot, target: str) -> str:
    """AI দিয়ে এই লক্ষ্যের জন্য নতুন পোস্ট। না পারলে ''। বিষয় নিজে থেকেই ঘুরে ঘুরে বদলায়।"""
    if mode() != "ai" or not ai_available():
        return ""
    kind = target.split(":", 1)[0]
    start = 0 if kind == "channel" else len(PROMO_ANGLES) // 2  # গ্রুপ অন্য বিষয় থেকে শুরু করে
    idx = int(get_setting(f"promo_angle_{target}", str(start)) or start)
    set_setting(f"promo_angle_{target}", str(idx + 1))  # ব্যর্থ হলেও এগোয়
    other = "group" if kind == "channel" else "channel"
    avoid = _recent(target)[-4:] + _recent(other)[-2:]
    try:
        text = await generate_promo_post(promo_angle(idx), avoid)
    except Exception as e:  # সীমা শেষ, নেটওয়ার্ক বা ভুল মডেল নাম: তৈরি পোস্টে ফিরে যাবে
        logging.warning("AI পোস্ট তৈরি ব্যর্থ: %s", e)
        text = ""
        prev = _last_error.get("ai")
        if not prev or time.time() - prev[1] > 3600:
            _last_error["ai"] = (str(e), time.time())
            await admin_log(bot, f"⚠️ AI পোস্ট তৈরি হয়নি, আপাতত তৈরি পোস্ট যাচ্ছে।\n{e}")
    if text and text in avoid:
        text = ""
    if text:
        set_json(f"promo_recent_{target}", (_recent(target) + [text])[-6:])
    return text


async def send_to(bot: Bot, target: str, chat) -> bool:
    text = await ai_text(bot, target)
    if text:
        pid, source = 0, "ai"
        kind, body, entities, from_chat, msg_id, button = "text", text, "[]", 0, 0, ""
    else:
        post = next_post(target)
        if not post:
            return False
        pid, kind, body, entities, from_chat, msg_id, button = post
        source = "pool"
        set_setting(f"promo_last_{target}", str(pid))  # ব্যর্থ হলেও এগোয়, যাতে নষ্ট পোস্ট আটকে না রাখে
    try:
        # Prefer an Admin-uploaded product preview image when available; never fabricate a product image.
        preview = db.execute("SELECT id,name,preview_file_id FROM shop_products WHERE active=1 AND preview_file_id IS NOT NULL ORDER BY id").fetchall()
        if preview and (source == "ai" or kind == "text"):
            cursor = int(get_setting(f"promo_preview_{target}", "0") or 0)
            candidates = [r for r in preview if r[0] > cursor] or preview
            product_id, product_name, preview_id = candidates[0]
            caption = (text if source == "ai" else body).strip()
            caption = f"{caption}\n\n📸 Preset: {product_name}\nঅর্ডার/বিস্তারিত জানতে Max-কে মেসেজ করুন।"
            if len(caption) > 1024:
                caption = caption[:1018] + "…"
            sent = await bot.send_photo(chat, preview_id, caption=caption,
                                        reply_markup=await post_buttons.markup(bot))
            await reactions.react_to_post(bot, chat, sent)
            set_setting(f"promo_preview_{target}", str(product_id))
        else:
            await send_item(bot, from_chat, msg_id, button or order_button(), kind, body, entities, True, chat=chat)
        _last_error.pop(target, None)
        _last_source[target] = source
        return True
    except (TelegramAPIError, ValueError) as e:
        err = f"{type(e).__name__}: {e}"
        prev = _last_error.get(target)
        if not prev or prev[0] != err or time.time() - prev[1] > 3600:  # একই ত্রুটি ঘণ্টায় একবার জানাবে
            _last_error[target] = (err, time.time())
            await admin_log(bot, f"⚠️ প্রিসেট-পোস্ট {LABEL.get(target.split(':', 1)[0], 'গ্রুপ/চ্যানেল')}-এ যায়নি: {e}")
        return False


async def run_round(bot: Bot) -> dict:
    """চালু লক্ষ্যগুলোতে একটি করে আলাদা পোস্ট পাঠায়। ফলাফল: {লক্ষ্য: সফল?}"""
    results = {}
    for i, (name, chat) in enumerate(active_targets()):
        if i:
            await asyncio.sleep(2)  # দুই জায়গায় আলাদা সময়ে যায়
        results[name] = await send_to(bot, name, chat)
    return results


@router.message(Command("addpromo"), private)
async def add_promo(message: Message, command: CommandObject):
    # লেখা দিয়ে: /addpromo লেখা   |   ছবি/ভিডিওতে রিপ্লাই দিয়ে: /addpromo [| বোতাম - https://লিংক]
    source = message.reply_to_message
    args = (command.args or "").strip()
    if source:
        button = args.partition("|")[2].strip()
        try:
            keyboard(button)
            if button and not button.partition(" - ")[2].strip().startswith("https://"):
                raise ValueError
        except ValueError:
            return await message.answer("ব্যবহার: রিপ্লাই দিয়ে /addpromo | বোতাম - https://লিংক")
        kind, body, entities = describe(source)
        cur = db.execute(
            "INSERT INTO promo(kind,body,entities,from_chat,msg_id,button,created) VALUES(?,?,?,?,?,?,?)",
            (kind, body, entities, message.chat.id, source.message_id, button, time.time()))
        return await message.answer(f"✅ যোগ হয়েছে, আইডি {cur.lastrowid}। মূল মেসেজটি মুছবেন না।")
    if not args:
        return await message.answer("ব্যবহার: /addpromo পোস্টের লেখা\nছবি/ভিডিও হলে সেই মেসেজে রিপ্লাই দিয়ে /addpromo")
    if len(args) > 3500:
        return await message.answer("লেখা বেশি লম্বা (সর্বোচ্চ ৩৫০০ অক্ষর)।")
    cur = db.execute("INSERT INTO promo(kind,body,entities,created) VALUES('text',?,'[]',?)",
                     (args, time.time()))
    await message.answer(f"✅ যোগ হয়েছে, আইডি {cur.lastrowid}।")


@router.message(Command("promos"), private)
async def list_promos(message: Message):
    rows = db.execute("SELECT id,kind,body FROM promo ORDER BY id").fetchall()
    lines = [f"#{i} [{k}] {(b or '(ক্যাপশন নেই)')[:45]}" for i, k, b in rows]
    await message.answer("\n".join(lines)[:4000] or "তালিকা খালি। /addpromo দিয়ে যোগ করুন।")


@router.message(Command("delpromo"), private)
async def del_promo(message: Message, command: CommandObject):
    arg = (command.args or "").strip()
    cur = db.execute("DELETE FROM promo WHERE id=?", (int(arg),)) if arg.isdigit() else None
    await message.answer("মুছে ফেলা হয়েছে।" if cur and cur.rowcount else "আইডি পাওয়া যায়নি।")


@router.message(Command("promo"), private)
async def promo_status(message: Message, command: CommandObject):
    arg = (command.args or "").strip().lower()
    if arg in ("on", "off"):
        set_setting("promo_on", "1" if arg == "on" else "0")
        if arg == "on":
            set_setting("promo_next", str(time.time() + 30))  # চালু করার ৩০ সেকেন্ড পর প্রথম পোস্ট
    count = db.execute("SELECT COUNT(*) FROM promo").fetchone()[0]
    nxt = float(get_setting("promo_next", "0") or 0)
    lines = [f"🔁 প্রিসেট-পোস্ট: {'চালু' if enabled() else 'বন্ধ'}",
             f"⏱ প্রতি {interval_minutes()} মিনিট পর পর",
             f"🤖 পোস্ট তৈরি: {'AI নিজে বানায়' if mode() == 'ai' and ai_available() else 'তৈরি তালিকা থেকে'}"
             + ("" if ai_available() else " (GEMINI_API_KEY নেই)"),
             f"📚 ব্যাকআপ তালিকায় পোস্ট: {count}"]
    managed = db.execute("SELECT chat_id,title,chat_type,promo_on,enabled FROM managed_chats ORDER BY added_at").fetchall()
    if managed:
        for chat_id, title, chat_type, promo_on, target_enabled in managed:
            kind = "channel" if chat_type == "channel" else "group"
            used = bool(target_enabled) and targets_mode() in ("both", kind) and bool(promo_on)
            lines.append(f"{'✅' if used else '➖'} {title}: {chat_id}")
    else:
        for name in TARGETS:
            chat = target_chat(name)
            used = targets_mode() in ("both", name)
            lines.append(f"{'✅' if chat and used else '➖'} {LABEL[name]}: "
                         f"{chat if chat else 'সেট করা নেই'}{'' if used else ' (বন্ধ)'}")
    if enabled() and nxt:
        lines.append(f"পরের পোস্ট: {datetime.fromtimestamp(nxt, config.tz):%H:%M:%S}")
    lines.append("\nচালু/বন্ধ: /promo on · /promo off\nসময়: /promointerval ১০\n"
                 "কোথায়: /promotarget channel|group|both\nতৈরি: /promomode ai|pool\n"
                 "AI নমুনা দেখা: /promotest · এখনই পোস্ট: /promonow\n"
                 "গ্রুপ সেট: গ্রুপে গিয়ে /setgroup")
    await message.answer("\n".join(lines))


@router.message(Command("promointerval"), private)
async def set_interval(message: Message, command: CommandObject):
    arg = (command.args or "").strip().translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789"))
    if not arg.isdigit() or not MIN_MINUTES <= int(arg) <= MAX_MINUTES:
        return await message.answer(f"ব্যবহার: /promointerval মিনিট ({MIN_MINUTES}–{MAX_MINUTES})")
    set_setting("promo_minutes", arg)
    set_setting("promo_next", str(time.time() + int(arg) * 60))
    await message.answer(f"✅ এখন থেকে প্রতি {arg} মিনিট পর পর পোস্ট যাবে।")


@router.message(Command("promotarget"), private)
async def set_target(message: Message, command: CommandObject):
    arg = (command.args or "").strip().lower()
    if arg not in ("channel", "group", "both"):
        return await message.answer("ব্যবহার: /promotarget channel · group · both")
    set_setting("promo_target", arg)
    await message.answer(f"✅ লক্ষ্য: {arg}")


@router.message(Command("promomode"), private)
async def set_mode(message: Message, command: CommandObject):
    arg = (command.args or "").strip().lower()
    if arg not in ("ai", "pool"):
        return await message.answer("ব্যবহার: /promomode ai (AI নিজে বানায়) · /promomode pool (তৈরি তালিকা থেকে)")
    set_setting("promo_mode", arg)
    note = "" if arg == "pool" or ai_available() else "\n⚠️ GEMINI_API_KEY নেই, তাই আপাতত তৈরি তালিকা থেকেই যাবে।"
    await message.answer(f"✅ পোস্ট তৈরি: {arg}{note}")


@router.message(Command("promotest"), private)
async def promo_test(message: Message):
    """শুধু আপনাকে একটি AI-বানানো নমুনা দেখায়; চ্যানেল/গ্রুপে যায় না।"""
    if not ai_available():
        return await message.answer("❌ GEMINI_API_KEY বসানো নেই (aistudio.google.com থেকে ফ্রি key নিন)।")
    try:
        text = await generate_promo_post(promo_angle(int(time.time()) // 600), _recent("channel")[-2:])
    except Exception as e:
        return await message.answer(f"❌ AI পোস্ট বানাতে পারেনি: {e}")
    await message.answer(text or "❌ AI-র লেখা নিয়ম মানেনি (দাম/অফার ইত্যাদি ছিল)। আবার চেষ্টা করুন।")


@router.message(Command("setgroup"), F.chat.type.in_({"group", "supergroup"}))
async def set_group(message: Message):
    set_setting("group_id", str(message.chat.id))
    await message.reply(f"✅ এই গ্রুপে প্রিসেট-পোস্ট যাবে। (আইডি {message.chat.id})\n"
                        "বটকে এই গ্রুপে মেসেজ পাঠানোর অনুমতি দিন।")


@router.message(Command("promonow"), private)
async def promo_now(message: Message, bot: Bot):
    if not active_targets():
        return await message.answer("❌ কোনো লক্ষ্য সেট নেই। CHANNEL_ID দিন বা গ্রুপে /setgroup লিখুন।")
    if not db.execute("SELECT 1 FROM promo LIMIT 1").fetchone():
        return await message.answer("❌ পোস্টের তালিকা খালি। /addpromo দিয়ে যোগ করুন।")
    results = await run_round(bot)
    src = {"ai": " (AI-র নিজে বানানো)", "pool": " (তৈরি পোস্ট)"}
    await message.answer("\n".join(f"{'✅' if ok else '❌'} {LABEL.get(n.split(':', 1)[0], 'গ্রুপ/চ্যানেল')}{src.get(_last_source.get(n), '') if ok else ''}"
                                   for n, ok in results.items())
                         + ("" if all(results.values()) else "\n❌ হলে /check দিয়ে বটের অনুমতি দেখুন।"))


async def background(bot: Bot):
    seed_defaults()
    while True:
        now = time.time()
        if enabled():
            nxt = float(get_setting("promo_next", "0") or 0)
            if not nxt:
                set_setting("promo_next", str(now + 60))  # প্রথমবার: ১ মিনিট পর
            elif now >= nxt:
                set_setting("promo_next", str(now + interval_minutes() * 60))  # আগে সময় ঠিক, তাই রিস্টার্টে দ্বিগুণ যায় না
                try:
                    await run_round(bot)
                except Exception:  # একটি ভুলে লুপ থামবে না
                    logging.exception("প্রিসেট-পোস্ট ব্যর্থ")
        await asyncio.sleep(15)
