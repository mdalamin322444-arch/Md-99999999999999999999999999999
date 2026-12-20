"""প্রতিজন ব্যবহারকারীর নিজের ভাষা: /lang দিয়ে বাংলা বা English বেছে নিলে সেই মুহূর্ত থেকে শুধু তাঁর কাছে বটের সব মেসেজ ও বোতাম ওই ভাষায় যায়।

- যে ব্যবহারকারী কিছু বাছেননি, তাঁর জন্য আগের মতো /settings → 🌐 Reply Language (সবার ডিফল্ট) চলে।
- পছন্দ ডাটাবেসের user_lang টেবিলে থাকে; একজনের পছন্দ অন্যজনকে প্রভাবিত করে না।
- English-এর অনুবাদ চালায় i18n (আপনার এআই কী লাগে); কী না থাকলে বা অনুবাদ ব্যর্থ হলে লেখা বাংলাতেই যায়।
"""
import asyncio
import contextvars
import logging

from aiogram import BaseMiddleware, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from db import db, get_setting

router = Router()
PRIORITY = 5  # অন্য মডিউলের আগে, যেন /lang ও বোতাম সবসময় ধরা পড়ে

CURRENT_USER: contextvars.ContextVar = contextvars.ContextVar("current_user", default=None)
_ready = False


def _init() -> None:
    global _ready
    if not _ready:
        db.execute("CREATE TABLE IF NOT EXISTS user_lang(user_id INTEGER PRIMARY KEY, lang TEXT NOT NULL)")
        _ready = True


def default_lang() -> str:
    try:
        value = (get_setting("ai_reply_language", "bn") or "bn").strip().lower()
    except Exception:
        return "bn"
    return "en" if value == "en" else "bn"


def lang_for(user_id) -> str:
    """ব্যবহারকারীর নিজের ভাষা; না বেছে থাকলে সবার ডিফল্ট।"""
    try:
        _init()
        row = db.execute("SELECT lang FROM user_lang WHERE user_id=?", (int(user_id),)).fetchone()
    except Exception:
        row = None
    return row[0] if row else default_lang()


def set_lang(user_id: int, lang: str) -> None:
    _init()
    db.execute("INSERT INTO user_lang(user_id,lang) VALUES(?,?) "
               "ON CONFLICT(user_id) DO UPDATE SET lang=excluded.lang", (int(user_id), lang))


class UserContextMiddleware(BaseMiddleware):
    """কার আপডেট চলছে মনে রাখে, যাতে চ্যাট-আইডিহীন উত্তরও (যেমন বোতাম চাপার পপআপ) তাঁর ভাষায় যায়।"""

    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        token = CURRENT_USER.set(user.id if user else None)
        try:
            return await handler(event, data)
        finally:
            CURRENT_USER.reset(token)


def _keyboard(current: str) -> InlineKeyboardMarkup:
    # বোতামের লেখায় বাংলা অক্ষর নেই, তাই কখনো অনুবাদ হয়ে বদলে যাবে না
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=("✅ " if current == "bn" else "") + "🇧🇩 Bangla", callback_data="ulang:bn"),
        InlineKeyboardButton(text=("✅ " if current == "en" else "") + "🇬🇧 English", callback_data="ulang:en"),
    ]])


@router.message(Command("lang"), F.chat.type == "private")
async def choose_language(message: Message):
    current = lang_for(message.from_user.id)
    await message.answer("🌐 Choose your language / আপনার ভাষা বেছে নিন", reply_markup=_keyboard(current))


@router.callback_query(F.data.startswith("ulang:"))
async def apply_language(call: CallbackQuery):
    lang = "en" if call.data.endswith(":en") else "bn"
    set_lang(call.from_user.id, lang)
    if lang == "en":
        text = "✅ Language set to English. All my messages to you will now be in English."
    else:
        text = "✅ ভাষা বাংলা করা হয়েছে। এখন থেকে আপনার কাছে সব মেসেজ বাংলায় যাবে।"
    try:
        await call.message.edit_text(text, reply_markup=_keyboard(lang))
    except Exception:
        await call.message.answer(text, reply_markup=_keyboard(lang))
    await call.answer()
    if lang == "en":  # মেনুর লেখা আগেভাগে অনুবাদ হয়ে থাকলে English দ্রুত খোলে
        try:
            import i18n
            if not i18n.warmup_status().get("running"):
                asyncio.create_task(i18n.warmup())
        except Exception:
            logging.exception("English মেনু প্রস্তুতি শুরু করা যায়নি")
