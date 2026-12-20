"""Admin controls for the 20 specialist AI agents."""
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, CallbackQuery, Message
from admins import ADMIN_IDS
from ai_agents import AGENTS, enabled
from db import get_setting, set_setting

router = Router()
PRIORITY = 5
_waiting = {}


def _admin_private(obj):
    user = getattr(obj, "from_user", None)
    chat = getattr(obj, "chat", None) or getattr(getattr(obj, "message", None), "chat", None)
    return bool(user and user.id in ADMIN_IDS and chat and chat.type == "private")


def _list_markup():
    rows = []
    for key, title, desc, _ in AGENTS:
        mark = "🟢" if enabled(key) else "⚪"
        rows.append([InlineKeyboardButton(text=f"{mark} {title}", callback_data=f"aag:open:{key}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("ai_agents"))
async def show_agents(message: Message):
    if not _admin_private(message):
        return
    await message.answer("🧠 Multi-AI Control\nবিশেষজ্ঞ নির্বাচন করে চালু/বন্ধ বা আলাদা নির্দেশনা দিন।\nসব AI-এর নাম ও পরিচয় Global AI Settings থেকেই নিয়ন্ত্রিত হবে।", reply_markup=_list_markup())


@router.callback_query(F.data.startswith("aag:"))
async def agent_action(query: CallbackQuery):
    if not _admin_private(query):
        return await query.answer("শুধু Admin ব্যবহার করতে পারবেন।", show_alert=True)
    parts = query.data.split(":")
    if len(parts) != 3:
        return await query.answer()
    action, key = parts[1], parts[2]
    item = next((a for a in AGENTS if a[0] == key), None)
    if not item:
        return await query.answer("AI পাওয়া যায়নি।", show_alert=True)
    if action == "open":
        state = "চালু" if enabled(key) else "বন্ধ"
        instruction_key = "ai_agent_instruction_" + key
        custom = get_setting(instruction_key, "") or "নির্ধারিত নয়"
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="চালু/বন্ধ বদলান", callback_data=f"aag:toggle:{key}")],
            [InlineKeyboardButton(text="✏️ নিজস্ব নির্দেশনা দিন", callback_data=f"aag:teach:{key}")],
            [InlineKeyboardButton(text="🧹 নির্দেশনা মুছুন", callback_data=f"aag:clear:{key}")],
            [InlineKeyboardButton(text="⬅️ তালিকা", callback_data="aag:list:all")],
        ])
        await query.message.edit_text(f"{item[1]}\nকাজ: {item[2]}\nঅবস্থা: {state}\n\nনিজস্ব নির্দেশনা:\n{custom[:1200]}", reply_markup=kb)
    elif action == "toggle":
        setting_key = "agent_" + key
        set_setting(setting_key, "0" if enabled(key) else "1")
        await query.answer("সেটিং সেভ হয়েছে।")
        await agent_action_refresh(query, key)
    elif action == "teach":
        _waiting[query.from_user.id] = key
        await query.message.answer(f"{item[1]}-এর জন্য আলাদা নির্দেশনা পাঠান। আগের নির্দেশনা প্রতিস্থাপিত হবে। মুছতে /cancel_ai_agent অথবা Clear বোতাম ব্যবহার করুন।")
        await query.answer()
    elif action == "clear":
        instruction_key = "ai_agent_instruction_" + key
        set_setting(instruction_key, "")
        await query.answer("নির্দেশনা মুছে দেওয়া হয়েছে।")
        await agent_action_refresh(query, key)
    elif action == "list":
        await query.message.edit_text("🧠 Multi-AI Control — একটি বিশেষজ্ঞ বেছে নিন:", reply_markup=_list_markup())
        await query.answer()


async def agent_action_refresh(query, key):
    item = next(a for a in AGENTS if a[0] == key)
    instruction_key = "ai_agent_instruction_" + key
    custom = get_setting(instruction_key, "") or "নির্ধারিত নয়"
    state = "চালু" if enabled(key) else "বন্ধ"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="চালু/বন্ধ বদলান", callback_data=f"aag:toggle:{key}")],
        [InlineKeyboardButton(text="✏️ নিজস্ব নির্দেশনা দিন", callback_data=f"aag:teach:{key}")],
        [InlineKeyboardButton(text="🧹 নির্দেশনা মুছুন", callback_data=f"aag:clear:{key}")],
        [InlineKeyboardButton(text="⬅️ তালিকা", callback_data="aag:list:all")],
    ])
    await query.message.edit_text(f"{item[1]}\nকাজ: {item[2]}\nঅবস্থা: {state}\n\nনিজস্ব নির্দেশনা:\n{custom[:1200]}", reply_markup=kb)


@router.message(Command("cancel_ai_agent"))
async def cancel_agent(message: Message):
    if _admin_private(message):
        _waiting.pop(message.from_user.id, None)
        await message.answer("বিশেষজ্ঞ AI-এর নির্দেশনা পরিবর্তন বাতিল হয়েছে।")


@router.message(F.text)
async def receive_agent_instruction(message: Message):
    # নির্দেশনার অপেক্ষায় না থাকলে মেসেজ ছেড়ে দিতে হবে (SkipHandler), নইলে /start, /panel ইত্যাদি আটকে যায়
    if not _admin_private(message):
        raise SkipHandler()
    key = _waiting.pop(message.from_user.id, None)
    if not key or message.text.startswith("/"):
        if key:
            _waiting[message.from_user.id] = key
        raise SkipHandler()
    value = message.text.strip()
    if not value or len(value) > 3000:
        _waiting[message.from_user.id] = key
        return await message.answer("নির্দেশনা ১–৩০০০ অক্ষরের মধ্যে দিন।")
    instruction_key = "ai_agent_instruction_" + key
    set_setting(instruction_key, value)
    await message.answer(f"✅ {dict((a[0], a[1]) for a in AGENTS)[key]}-এর নিজস্ব নির্দেশনা সেভ হয়েছে।")
