"""Admin-only natural-language AI persona/settings editor."""
import re

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, CallbackQuery, Message

from admins import ADMIN_IDS
from config import config
from db import get_setting, set_setting

router = Router()
PRIORITY = 4
_waiting = set()
_pending = {}

def _admin_private(message: Message) -> bool:
    return bool(message.from_user and message.from_user.id in ADMIN_IDS
                and message.chat and message.chat.type == "private")

def _extract_name(text: str):
    """বাংলা/ইংরেজি কথ্য নির্দেশ থেকে AI-এর নাম বের করার চেষ্টা করে।"""
    value = (text or "").strip()
    if not value or len(value) > 500:
        return None
    # প্রশ্নের শেষে উদাহরণ: "তোমার নাম কী হবে জানো? মাস্টার জন"
    if "?" in value or "？" in value:
        before, tail = re.split(r"[?？]", value, maxsplit=1)
        if re.search(r"নাম|name", before, re.IGNORECASE):
            candidate = tail.strip(" \\t\\r\\n.!。'\"“”‘’")
            return candidate if 1 <= len(candidate) <= 60 else None
        value = tail.strip()
    patterns = (
        r"(?:আজ\s*থেকে|এখন\s*থেকে)\s*(?:তোমার\s*)?নাম\s*(?:হবে|হলো|হল|রাখো|করো|দাও|:|=)?\s*(.+)$",
        r"(?:তোমার|তোমাদের|নিজের)\s*নাম\s*(?:পরিবর্তন\s*করে|বদলে|বদলিয়ে|হবে|হলো|হল|রাখো|করো|দাও|:|=)\s*(.+)$",
        r"(?:নাম)\s*(?:পরিবর্তন\s*করে|বদলে|বদলাও|হবে|রাখো|করো|:|=)\s*(.+)$",
        r"(?:তোমার|তোমাদের|নিজের)?\s*নাম\s+(.+)$",
        r"(?:তোমাকে|আপনাকে)\s*(.+?)\s*বলে\s*(?:ডাকব|ডাকবো|ডাকবে|ডাকতে চাই)$",
        r"(?:call\s+you)\s+(.+?)(?:\s+from\s+now)?$",
        r"(?:change\s+your\s+name\s+to|your\s+name\s+is|call\s+yourself|set\s+your\s+name\s+to)\s+(.+)$",
    )
    for pattern in patterns:
        match = re.search(pattern, value, re.IGNORECASE)
        if match:
            name = match.group(1).strip(" \t\r\n.!。'\"“”‘’")
            name = re.sub(r"^(?:হবে|হলো|হল|জানো)\s*", "", name, flags=re.I).strip()
            name = re.sub(r"\s+(?:রাখো|করো|দাও|বলো|নাম দাও)$", "", name, flags=re.I).strip()
            if 1 <= len(name) <= 60 and not re.search(r"[\r\n]", name):
                return name
    return None

@router.message(Command("ai_persona"))
async def start_persona(message: Message):
    if not _admin_private(message):
        return
    _waiting.add(message.from_user.id)
    current_name = get_setting("ai_persona_name", "") or "এখনো নির্ধারণ করা হয়নি"
    current_instruction = get_setting("ai_custom_instruction", "") or "কোনো অতিরিক্ত নির্দেশনা নেই"
    language_kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🌐 Reply Language বদলান", callback_data="ms:lang")
    ]])
    await message.answer(
        "🗣️ AI-এর সেটিংস স্বাভাবিক ভাষায় লিখুন।\n\n"
        f"বর্তমান নাম: {current_name}\n"
        f"অতিরিক্ত নির্দেশনা: {current_instruction[:500]}\n\n"
        "উদাহরণ:\n"
        "• আজ থেকে তোমার নাম মাস্টার জন\n"
        "• এখন থেকে সংক্ষেপে বাংলায় উত্তর দেবে\n"
        "• তোমার ব্যক্তিত্ব হবে বন্ধুত্বপূর্ণ ও পেশাদার\n"
        "• ব্যবহারকারী ইংরেজিতে লিখলে ইংরেজিতে উত্তর দেবে\n\n"
        "আপনার নির্দেশ একবারে একটি মেসেজে পাঠান। বাতিল: /cancel_ai_settings",
        reply_markup=language_kb,
    )

@router.message(Command("cancel_ai_settings"))
async def cancel_persona(message: Message):
    if not _admin_private(message):
        return
    _waiting.discard(message.from_user.id)
    _pending.pop(message.from_user.id, None)
    await message.answer("AI সেটিংস পরিবর্তন বাতিল করা হয়েছে।")

@router.message(F.text, lambda m: _admin_private(m) and m.from_user.id in _waiting)
async def receive_persona(message: Message):
    uid = message.from_user.id
    text = (message.text or "").strip()
    if not text or text.startswith("/"):
        return
    _waiting.discard(uid)
    from ai_brain import understand_admin_setting
    summary = None
    name = None
    parsed = await understand_admin_setting(text)  # এলোমেলো লেখাও এআই বুঝে নেয়; না পারলে নিচের আগের নিয়ম
    if parsed and parsed["name"] and parsed["only_name"]:
        name = parsed["name"]
    elif parsed and parsed["name"]:
        name = None
        old_inst = get_setting("ai_custom_instruction", "") or ""
        merged = (old_inst + "\n" + text).strip() if old_inst else text
        if len(merged) > 2000:
            await message.answer("নির্দেশনা ২০০০ অক্ষরের বেশি হয়ে যাচ্ছে। Settings → AI নির্দেশনা থেকে পুরোনো নির্দেশনা কমিয়ে আবার দিন।")
            return
        _pending[uid] = ("both", (parsed["name"], merged))
        summary = (f"AI-এর নাম হবে **{parsed['name']}**, এবং আপনার পুরো লেখাটি AI-এর "
                   "অতিরিক্ত নির্দেশনায় সর্বোচ্চ অগ্রাধিকারে যুক্ত হবে:\n\n" + text[:1200])
    else:
        name = _extract_name(text)
    if summary is not None:
        pass  # এআই নাম ও নির্দেশনা দুটোই ধরেছে
    elif name:
        _pending[uid] = ("name", name)
        summary = f"AI-এর নাম পরিবর্তন করে **{name}** করা হবে।"
    else:
        old = get_setting("ai_custom_instruction", "") or ""
        merged = (old + "\n" + text).strip() if old else text
        if len(merged) > 2000:
            await message.answer("নির্দেশনা ২০০০ অক্ষরের বেশি হয়ে যাচ্ছে। Settings → AI নির্দেশনা থেকে পুরোনো নির্দেশনা কমিয়ে আবার দিন।")
            return
        # লম্বা নির্দেশনার শুরুতে "তোমার নাম ..." থাকলে নামটিও আলাদাভাবে সেট হবে (শুধু নির্দেশনা হিসেবে পড়ে থাকবে না)
        from ai_brain import name_from_text
        lead_name = name_from_text(text)
        if lead_name:
            _pending[uid] = ("both", (lead_name, merged))
            summary = (f"AI-এর নাম হবে **{lead_name}**, এবং আপনার পুরো লেখাটি AI-এর "
                       "অতিরিক্ত নির্দেশনায় সর্বোচ্চ অগ্রাধিকারে যুক্ত হবে:\n\n" + text[:1200])
        else:
            _pending[uid] = ("instruction", merged)
            summary = "AI-এর অতিরিক্ত নির্দেশনায় আপনার লেখা যুক্ত হবে:\n\n" + text[:1200]
    markup = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ নিশ্চিত করে সেভ", callback_data="aip:save"),
        InlineKeyboardButton(text="❌ বাতিল", callback_data="aip:cancel"),
    ], [InlineKeyboardButton(text="🌐 Reply Language বদলান", callback_data="ms:lang")]])
    await message.answer("পরিবর্তনটি পরীক্ষা করুন:\n\n" + summary + "\n\nসেভ করার আগে নিশ্চিত করুন।", reply_markup=markup)

@router.callback_query(F.data.startswith("aip:"), lambda q: q.from_user.id in ADMIN_IDS)
async def confirm_persona(query: CallbackQuery):
    await query.answer()
    uid = query.from_user.id
    action = query.data.split(":", 1)[1]
    pending = _pending.pop(uid, None)
    if action == "cancel":
        return await query.message.edit_text("❌ পরিবর্তন বাতিল করা হয়েছে।")
    if not pending:
        return await query.message.edit_text("এই পরিবর্তনের অনুরোধের মেয়াদ শেষ হয়েছে। /settings থেকে আবার শুরু করুন।")
    key, value = pending
    if key == "name":
        # নাম ও পরিচয় বদলাবে, কিন্তু আগের ৯০ দিনের কথোপকথনের মেমোরি অক্ষত থাকবে।
        set_setting("ai_persona_name", value)
        result = f"AI-এর নতুন নাম: {value}"
    elif key == "both":
        new_name, instruction = value
        set_setting("ai_persona_name", new_name)
        set_setting("ai_custom_instruction", instruction)
        result = f"AI-এর নতুন নাম: {new_name}\nঅতিরিক্ত নির্দেশনাও সংরক্ষণ করা হয়েছে।"
    else:
        set_setting("ai_custom_instruction", value)
        result = "AI-এর অতিরিক্ত নির্দেশনা সংরক্ষণ করা হয়েছে।"
    await query.message.edit_text("✅ সেভ হয়েছে।\n" + result + "\n\nপরিবর্তনটি পরবর্তী AI উত্তরে কার্যকর হবে।")
