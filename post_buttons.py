"""চ্যানেল/গ্রুপের পোস্টের নিচের ৫টি বোতাম।"""
import logging
import os
import re

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from config import config
from db import get_setting


def _intl(raw: str) -> str:
    """বাংলাদেশি নম্বরকে wa.me-র আন্তর্জাতিক রূপে আনে: 01712345678 → 8801712345678।"""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("0"):
        digits = "880" + digits[1:]
    elif len(digits) == 10 and digits.startswith("1"):
        digits = "880" + digits
    return digits


def _on(key: str) -> bool:
    return get_setting(key, "1") != "0"


def _label(key: str, default: str) -> str:
    return ((get_setting(key) or "").strip() or default)[:60]


def primary_whatsapp() -> str:
    """মেনুতে সেভ করা নম্বর (ফাঁকা সেভ = মুছে ফেলা); সেভ না থাকলে .env/ডিফল্ট।"""
    saved = get_setting("admin_whatsapp")
    return saved if saved is not None else (os.getenv("ADMIN_WHATSAPP") or "01752734229")


def whatsapp_link() -> str:
    digits = _intl(primary_whatsapp())
    return f"https://wa.me/{digits}" if digits else ""


def whatsapp_buttons() -> list:
    """[(লেখা, লিংক)] — প্রথম ও দ্বিতীয় WhatsApp নম্বর; মুছে ফেললে বা বন্ধ করলে বাদ।"""
    if not _on("btn_wa_on"):
        return []
    out = []
    first = _intl(primary_whatsapp())
    if first:
        out.append((_label("whatsapp_button_label", "📲 WhatsApp-এ যোগাযোগ"), f"https://wa.me/{first}"))
    second = _intl(get_setting("admin_whatsapp2") or "")
    if second:
        out.append((_label("whatsapp2_button_label", "📲 WhatsApp ২"), f"https://wa.me/{second}"))
    return out


async def _chat_link(bot, env: str, chat) -> str:
    link = (get_setting(env.lower()) or os.getenv(env) or "").strip()
    if link.startswith("https://"):
        return link
    if not chat:
        return ""
    try:
        info = await bot.get_chat(chat)
        if info.username:
            return f"https://t.me/{info.username}"
        return info.invite_link or ""
    except Exception as exc:  # বট ওই চ্যাটে না থাকলে বোতামটি বাদ যায়
        logging.warning("%s লিংক পাওয়া যায়নি: %s", env, exc)
        return ""


async def markup(bot, custom: str = "", start: str = "shop"):
    """custom: 'নাম - https://লিংক' (থাকলে ওপরে আলাদা সারিতে বসে)।
    প্রতিটি বোতাম মেনু সেটিংস থেকে চালু/বন্ধ ও লেখা বদলানো যায়।"""
    try:
        bot_link = f"https://t.me/{(await bot.get_me()).username}"
    except Exception as exc:
        logging.warning("বটের ইউজারনেম পাওয়া যায়নি: %s", exc)
        bot_link = ""
    was = whatsapp_buttons()
    wa_urls = {u for _, u in was}
    rows = []
    if custom and " - " in custom:
        name, url = (x.strip() for x in custom.split(" - ", 1))
        if url not in wa_urls:
            rows.append([InlineKeyboardButton(text=name[:60], url=url)])
    saved_text = (get_setting("post_button_text") or "").strip()
    saved_url = (get_setting("post_button_url") or "").strip()
    if saved_text and saved_url.startswith("https://"):
        rows.append([InlineKeyboardButton(text=saved_text[:60], url=saved_url)])

    def add(*pairs):
        row = [InlineKeyboardButton(text=t, url=u) for t, u in pairs if u]
        if row:
            rows.append(row)

    if _on("btn_order_on"):
        add((_label("btn_order_label", "🛒 ORDER NOW"), f"{bot_link}?start={start}" if bot_link else (was[0][1] if was else "")))
    if _on("btn_bot_on"):
        add((_label("btn_bot_label", "🤖 TELEGRAM BOT"), bot_link))
    for label, url in was:
        add((label, url))
    pair = []
    if _on("btn_group_on"):
        group = await _chat_link(bot, "TELEGRAM_GROUP_LINK", get_setting("group_id") or config.group_id)
        pair.append((_label("btn_group_label", "👥 TELEGRAM GROUP"), group))
    if _on("btn_channel_on"):
        channel = await _chat_link(bot, "TELEGRAM_CHANNEL_LINK", config.channel_id)
        pair.append((_label("btn_channel_label", "📢 TELEGRAM CHANNEL"), channel))
    if pair:
        add(*pair)
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
