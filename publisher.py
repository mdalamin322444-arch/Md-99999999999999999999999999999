"""যেকোনো মেসেজ (ছবি, ভিডিও, ফাইল, পোল) চ্যানেলে এখনই বা পরে পোস্ট। অটো-ফুটারসহ।"""
import asyncio
import json
import logging
import time
from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import (InlineKeyboardButton, InlineKeyboardMarkup, Message, MessageEntity,
                            InputMediaPhoto, InputMediaVideo)

from admin import admin_log
from admins import ADMIN_IDS
from config import config
from db import db, get_setting
from filters import add_footer
from footer import footer_text
from ai_brain import generate_post_caption
import post_buttons
import reactions

TEXT_LIMIT, CAPTION_LIMIT = 4096, 1024  # টেলিগ্রামের সীমা
router = Router()
_album_batches = {}  # media_group_id -> {messages, task}
_album_ready = {}    # admin uid -> staged album
_album_wait_caption = set()
_album_wait_schedule = set()
router.message.filter(F.from_user.id.in_(ADMIN_IDS), F.chat.type == "private")


def keyboard(button: str):
    if not button:
        return None
    name, url = button.split(" - ", 1)
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=name.strip(), url=url.strip())]])



async def _finish_album(bot: Bot, group_id: str, admin_id: int):
    """Telegram album-এর আলাদা update একত্র করে admin-কে preview ও approval দেয়।"""
    await asyncio.sleep(1.2)  # Telegram-এর একই album-এর বাকি update আসার সময়
    batch = _album_batches.pop(group_id, None)
    if not batch:
        return
    messages = sorted(batch["messages"], key=lambda m: m.message_id)
    if len(messages) < 2:
        return
    messages = messages[:10]
    items = []
    for msg in messages:
        if msg.photo:
            items.append({"type": "photo", "file_id": msg.photo[-1].file_id})
        elif msg.video:
            items.append({"type": "video", "file_id": msg.video.file_id})
    if len(items) < 2:
        return await bot.send_message(admin_id, "❌ অ্যালবামে অন্তত ২টি ছবি/ভিডিও থাকতে হবে।")
    first = messages[0]
    caption = (first.caption or "").strip()
    if not caption:
        caption = await generate_post_caption("একটি ছবি/ভিডিওর অ্যালবাম")
    _album_ready[admin_id] = {"items": items, "caption": caption, "created": time.time()}
    text = ("🖼️ **অ্যালবাম Preview**\n"
            f"মিডিয়া: {len(items)}টি\n"
            f"ক্যাপশন: {caption or '(ক্যাপশন নেই)'}\n\n"
            "গন্তব্য বেছে নিন। পোস্ট করার আগে অনুমোদন দিতে হবে।")
    keys = _album_keyboard()
    await bot.send_message(admin_id, text.replace("**", ""), reply_markup=keys)


def _album_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ ক্যাপশন যোগ/বদল", callback_data="alb:caption"),
         InlineKeyboardButton(text="🕒 সময় নির্ধারণ", callback_data="alb:schedule")],
        [InlineKeyboardButton(text="শুধু গ্রুপে", callback_data="alb:publish:group"),
         InlineKeyboardButton(text="শুধু চ্যানেলে", callback_data="alb:publish:channel")],
        [InlineKeyboardButton(text="গ্রুপ + চ্যানেল", callback_data="alb:publish:both")],
        [InlineKeyboardButton(text="❌ বাতিল", callback_data="alb:cancel")]])


def _album_caption_filter(message: Message) -> bool:
    return bool(message.from_user and message.from_user.id in _album_wait_caption and message.text
                and not message.text.startswith("/"))


@router.message(F.text, _album_caption_filter)
async def save_album_caption(message: Message):
    _album_wait_caption.discard(message.from_user.id)
    staged = _album_ready.get(message.from_user.id)
    if not staged:
        return await message.answer("অ্যালবামটি আর পাওয়া যাচ্ছে না। আবার পাঠান।")
    staged["caption"] = message.text[:1024]
    await message.answer(
        f"🖼️ Preview আপডেট হয়েছে\nমিডিয়া: {len(staged['items'])}টি\nক্যাপশন: {staged['caption']}",
        reply_markup=_album_keyboard())


def _album_schedule_filter(message: Message) -> bool:
    return bool(message.from_user and message.from_user.id in _album_wait_schedule and message.text
                and not message.text.startswith("/"))


@router.message(F.text, _album_schedule_filter)
async def save_album_schedule(message: Message):
    uid = message.from_user.id
    _album_wait_schedule.discard(uid)
    staged = _album_ready.get(uid)
    if not staged:
        return await message.answer("অ্যালবামটি আর পাওয়া যাচ্ছে না। আবার পাঠান।")
    try:
        when = datetime.strptime(message.text.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=config.tz).timestamp()
        if when <= time.time():
            raise ValueError
    except ValueError:
        return await message.answer("❌ সময় সঠিক নয়। ভবিষ্যতের সময় লিখুন: YYYY-MM-DD HH:MM")
    import botset
    group_row = db.execute("SELECT value FROM settings WHERE key='group_id'").fetchone()
    group_id = group_row[0] if group_row and group_row[0] else config.group_id
    choice = botset.get("post_target")
    targets = []
    if choice in ("group", "both") and group_id:
        targets.append(group_id)
    if choice in ("channel", "both") and config.channel_id:
        targets.append(config.channel_id)
    if not targets or (choice == "both" and len(targets) != 2):
        return await message.answer("❌ নির্বাচিত পোস্টের গন্তব্য সম্পূর্ণ সেট করা নেই। /settings থেকে Group ও Channel ID দিন।")
    cur = db.execute("INSERT INTO album_queue(send_at,targets_json,items_json,caption,created_by) VALUES(?,?,?,?,?)",
                     (when, json.dumps(targets), json.dumps(staged["items"]), staged["caption"], uid))
    _album_ready.pop(uid, None)
    await message.answer(f"✅ অ্যালবাম শিডিউল হয়েছে। ID: {cur.lastrowid} · {datetime.fromtimestamp(when, config.tz):%Y-%m-%d %H:%M}")


def _admin_private_album(message: Message) -> bool:
    """শুধু অ্যাডমিনের ইনবক্সের অ্যালবাম; অন্যের অ্যালবাম আটকায় না, পরের হ্যান্ডলারে (রিপ্লাই/এআই) যায়।"""
    return bool(message.chat.type == "private" and message.from_user and message.from_user.id in ADMIN_IDS)


@router.message(F.media_group_id, _admin_private_album)
async def collect_album(message: Message, bot: Bot):
    """অ্যাডমিন বটে একসঙ্গে ছবি/ভিডিও অ্যালবাম পাঠালে preview workflow শুরু হয়।"""
    group_id = str(message.media_group_id)
    batch = _album_batches.setdefault(group_id, {"messages": [], "task": None})
    batch["messages"].append(message)
    if batch["task"] is None:
        batch["task"] = asyncio.create_task(_finish_album(bot, group_id, message.from_user.id))


@router.callback_query(F.data.startswith("alb:"), F.from_user.id.in_(ADMIN_IDS))
async def album_approval(query, bot: Bot):
    await query.answer()
    action = query.data.split(":", 2)[1:]
    if action[0] == "cancel":
        _album_ready.pop(query.from_user.id, None)
        _album_wait_caption.discard(query.from_user.id)
        return await query.message.edit_text("❌ অ্যালবাম বাতিল করা হয়েছে।")
    if action[0] == "caption":
        _album_wait_caption.add(query.from_user.id)
        return await query.message.answer("নতুন ক্যাপশন লিখে পাঠান (সর্বোচ্চ ১০২৪ অক্ষর)।")
    if action[0] == "schedule":
        _album_wait_schedule.add(query.from_user.id)
        return await query.message.answer("ভবিষ্যতের সময় লিখুন: YYYY-MM-DD HH:MM (বাংলাদেশ সময়)। গন্তব্য `/settings` → Post Settings থেকে নির্বাচন করুন।")
    dest = action[1] if len(action) > 1 else ""
    staged = _album_ready.get(query.from_user.id)
    if not staged:
        return await query.message.answer("অ্যালবাম আর পাওয়া যাচ্ছে না। আবার পাঠান।")
    targets = []
    group = db.execute("SELECT value FROM settings WHERE key='group_id'").fetchone()
    group_id = (group[0] if group and group[0] else config.group_id)
    if dest in ("group", "both") and group_id:
        targets.append(("গ্রুপ", group_id))
    if dest in ("channel", "both") and config.channel_id:
        targets.append(("চ্যানেল", config.channel_id))
    if not targets:
        return await query.message.answer("❌ নির্বাচিত গন্তব্য সেট করা নেই। /settings থেকে গ্রুপ/চ্যানেল ID দিন।")
    caption = staged["caption"]
    if dest == "both" and len(targets) != 2:
        return await query.message.answer("❌ গ্রুপ ও চ্যানেল দুটোই সেট করা নেই। /settings থেকে দুটো ID দিন।")
    result = []
    for label, chat_id in targets:
        try:
            await _send_album_to(bot, chat_id, staged["items"], caption)
            result.append(f"✅ {label}")
        except Exception as exc:
            result.append(f"❌ {label}: {exc}")
    _album_ready.pop(query.from_user.id, None)
    await query.message.edit_text("\n".join(result) + "\n\nঅনুমোদিত অ্যালবাম পোস্টের ফলাফল।")



async def _send_album_to(bot: Bot, chat_id, items, caption: str):
    footer = footer_text()
    final_caption = add_footer(caption, footer, CAPTION_LIMIT) if footer else caption
    footer_separate = bool(footer and final_caption is None)
    if final_caption is None:
        final_caption = caption
    media = []
    for index, item in enumerate(items):
        cap = final_caption if index == 0 and final_caption else None
        if item["type"] == "photo":
            media.append(InputMediaPhoto(media=item["file_id"], caption=cap))
        else:
            media.append(InputMediaVideo(media=item["file_id"], caption=cap))
    sent = await bot.send_media_group(chat_id=chat_id, media=media)
    for sent_item in sent:
        if botset_react_posts():
            await reactions.react_to_post(bot, chat_id, sent_item)
    markup = await post_buttons.markup(bot)
    if markup or footer_separate:
        await bot.send_message(chat_id, footer if footer_separate else "👇", reply_markup=markup)


def botset_react_posts():
    try:
        import botset
        return botset.get_bool("react_posts_on")
    except Exception:
        return False

def describe(message: Message):
    """মেসেজের ধরন, লেখা ও এন্টিটি (বোল্ড/লিংক) ফেরত দেয়, যাতে ফুটার বসানো যায়।"""
    def dump(entities):
        return json.dumps([e.model_dump(exclude_none=True) for e in entities or []])
    if message.text:
        return "text", message.text, dump(message.entities)
    if (message.photo or message.video or message.document or message.animation
            or message.audio or message.voice):
        return "media", message.caption or "", dump(message.caption_entities)
    return "plain", "", "[]"  # স্টিকার, পোল ইত্যাদিতে ক্যাপশন বসে না


def load_entities(raw: str):
    try:
        return [MessageEntity.model_validate(d) for d in json.loads(raw or "[]")] or None
    except (ValueError, TypeError):
        return None


async def send_item(bot: Bot, from_chat: int, msg_id: int, button: str, kind: str,
                    body: str, entities: str, use_footer: bool, chat=None) -> bool:
    """চ্যানেলে পাঠায়। ফুটার চাওয়া হলেও লেখা বেশি লম্বা হলে True ফেরত দেয় (ফুটার বসেনি)।"""
    if chat is None:
        import botset
        group_row = db.execute("SELECT value FROM settings WHERE key='group_id'").fetchone()
        group_id = (group_row[0] if group_row and group_row[0] else config.group_id)
        target = botset.get("post_target")
        targets = []
        if target in ("group", "both") and group_id:
            targets.append(group_id)
        if target in ("channel", "both") and config.channel_id:
            targets.append(config.channel_id)
        if not targets:
            raise RuntimeError("পোস্টের গন্তব্য সেট করা নেই; /settings থেকে Group/Channel ID দিন।")
        skipped = False
        for target_chat in targets:
            skipped = await send_item(bot, from_chat, msg_id, button, kind, body, entities,
                                      use_footer, chat=target_chat) or skipped
        return skipped
    markup = await post_buttons.markup(bot, button)
    footer = footer_text() if use_footer else ""
    ents = load_entities(entities)
    if kind == "text":
        text = add_footer(body, footer, TEXT_LIMIT)
        sent = await bot.send_message(chat, text if text is not None else body,
                                      entities=ents, parse_mode=None, reply_markup=markup)
        await reactions.react_to_post(bot, chat, sent)
        return bool(footer) and text is None
    if kind == "media" and not body.strip():
        body = await generate_post_caption("ছবি বা ভিডিও")
    if kind == "media" and body.strip():
        caption = add_footer(body, footer, CAPTION_LIMIT) if footer else body[:CAPTION_LIMIT]
        if caption is not None:
            sent = await bot.copy_message(chat, from_chat, msg_id, caption=caption,
                                          caption_entities=ents if body != ("" ) else None,
                                          parse_mode=None, reply_markup=markup)
            await reactions.react_to_post(bot, chat, sent)
            return False
        sent = await bot.copy_message(chat, from_chat, msg_id, reply_markup=markup)
        await reactions.react_to_post(bot, chat, sent)
        return True
    if kind == "media" and footer:
        sent = await bot.copy_message(chat, from_chat, msg_id, reply_markup=markup)
        await reactions.react_to_post(bot, chat, sent)
        return True
    sent = await bot.copy_message(chat, from_chat, msg_id, reply_markup=markup)
    await reactions.react_to_post(bot, chat, sent)
    return False


@router.message(Command("post"), F.reply_to_message)
async def post(message: Message, command: CommandObject, bot: Bot):
    # /post [YYYY-MM-DD HH:MM [REPEAT_MINUTES]] [nofooter] [| বোতাম - https://link]
    head, _, button = (command.args or "").partition("|")
    button, tokens = button.strip(), head.split()
    use_footer = "nofooter" not in tokens
    parts = [t for t in tokens if t != "nofooter"]
    try:
        if button and not button.partition(" - ")[2].strip().startswith("https://"):
            raise ValueError
        import botset
        if len(parts) not in (0, 2, 3):
            raise ValueError
        if not parts:
            # তাৎক্ষণিক পোস্টে নির্বাচিত গন্তব্য যাচাই; শিডিউলে execution-এর সময় গন্তব্য পড়া হবে।
            group_row = db.execute("SELECT value FROM settings WHERE key='group_id'").fetchone()
            group_id = group_row[0] if group_row and group_row[0] else config.group_id
            target = botset.get("post_target")
            if not ((target in ("channel", "both") and config.channel_id)
                    or (target in ("group", "both") and group_id)):
                raise ValueError
        when, every = time.time(), 0
        if parts:
            when = datetime.strptime(" ".join(parts[:2]), "%Y-%m-%d %H:%M").replace(
                tzinfo=config.tz).timestamp()
            every = int(parts[2]) if len(parts) == 3 else 0
            if when <= time.time() or every < 0:
                raise ValueError
    except ValueError:
        return await message.answer(
            "ব্যবহার: /post [2026-12-20 18:00 [1440]] [nofooter] [| বোতাম - https://link]\n"
            "/settings → Post Settings থেকে গন্তব্য নির্বাচন করুন; Group/Channel Settings-এ ID দিন।")
    source = message.reply_to_message
    kind, body, entities = describe(source)
    if not parts:
        try:
            skipped = await send_item(bot, message.chat.id, source.message_id, button, kind,
                                      body, entities, use_footer)
        except Exception as e:
            return await message.answer(f"❌ পোস্ট হয়নি: {e}")
        return await message.answer("✅ পোস্ট হয়েছে।" + (
            "\n⚠️ লেখা বেশি লম্বা, তাই ফুটার বসেনি।" if skipped else ""))
    cur = db.execute(
        "INSERT INTO queue(send_at,every_min,from_chat,msg_id,button,kind,body,entities,footer) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (when, every, message.chat.id, source.message_id, button, kind, body, entities,
         int(use_footer)))
    await message.answer(f"শিডিউল হয়েছে, আইডি {cur.lastrowid}। মূল মেসেজটি মুছবেন না।")


@router.message(Command("queue"))
async def show_queue(message: Message):
    rows = db.execute("SELECT id,send_at,every_min,kind,footer FROM queue ORDER BY send_at LIMIT 20")
    await message.answer("\n".join(
        f"#{i} {datetime.fromtimestamp(t, config.tz):%m-%d %H:%M} /{e}m {k}"
        f"{'' if f else ' · ফুটার বন্ধ'}" for i, t, e, k, f in rows) or "খালি।")


@router.message(Command("cancel"))
async def cancel(message: Message, command: CommandObject):
    cur = db.execute("DELETE FROM queue WHERE id=?", (command.args,))
    await message.answer("বাতিল হয়েছে।" if cur.rowcount else "আইডি পাওয়া যায়নি।")


async def background(bot: Bot):
    while True:
        if get_setting("emergency_stop", "0") == "1":
            await asyncio.sleep(5)
            continue
        now = time.time()
        rows = db.execute(
            "SELECT id,send_at,every_min,from_chat,msg_id,button,kind,body,entities,footer "
            "FROM queue WHERE send_at<=?", (now,)).fetchall()
        for aid, send_at, targets_json, items_json, caption in db.execute(
                "SELECT id,send_at,targets_json,items_json,caption FROM album_queue WHERE send_at<=?", (now,)).fetchall():
            try:
                for target_chat in json.loads(targets_json):
                    await _send_album_to(bot, target_chat, json.loads(items_json), caption)
            except Exception as exc:
                logging.exception("অ্যালবাম শিডিউল #%s ব্যর্থ", aid)
                await admin_log(bot, f"অ্যালবাম শিডিউল #{aid} ব্যর্থ: {exc}")
            finally:
                db.execute("DELETE FROM album_queue WHERE id=?", (aid,))
        for pid, send_at, every, chat, msg, button, kind, body, entities, use_footer in rows:
            try:
                if await send_item(bot, chat, msg, button, kind, body, entities, use_footer):
                    await admin_log(bot, f"ℹ️ পোস্ট #{pid}: লেখা বেশি লম্বা, ফুটার বসেনি।")
            except Exception as e:
                logging.exception("পোস্ট ব্যর্থ")
                await admin_log(bot, f"পোস্ট #{pid} ব্যর্থ, বাতিল করা হলো: {e}")
                every = 0
            if every:
                send_at += every * 60 * (int((now - send_at) // (every * 60)) + 1)
                db.execute("UPDATE queue SET send_at=? WHERE id=?", (send_at, pid))
            else:
                db.execute("DELETE FROM queue WHERE id=?", (pid,))
        await asyncio.sleep(20)
