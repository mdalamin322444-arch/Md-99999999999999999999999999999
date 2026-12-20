"""একাধিক অ্যাডমিন: মূল অ্যাডমিন (ADMIN_ID) বটের মেনু/কমান্ড থেকেই যে কাউকে অ্যাডমিন করতে বা সরাতে পারেন।

- মূল অ্যাডমিনকে কখনো সরানো যায় না; শুধু তিনিই নতুন অ্যাডমিন যোগ/বাদ করতে পারেন।
- যোগ করা অ্যাডমিনরা বাকি সব অ্যাডমিন-কাজ (সেটিংস, অর্ডার/পেমেন্ট যাচাই, পোস্ট ইত্যাদি) করতে পারেন।
- তালিকা ডাটাবেসের bot_admins টেবিলে থাকে; ADMIN_IDS একটি লাইভ সেট, যা সব মডিউল পড়ে।
"""
import logging
import time

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from config import config
from db import db

router = Router()
ADMIN_IDS: set = {config.admin_id}


def is_owner(user_id: int | None) -> bool:
    """শুধু নির্ধারিত মূল Owner; সহ-অ্যাডমিন কখনো Owner নয়।"""
    return user_id is not None and int(user_id) == int(config.admin_id)


def is_admin(user_id: int | None) -> bool:
    """Owner এবং সক্রিয় সহ-অ্যাডমিন—দুজনেই সাধারণ অ্যাডমিন কাজ করতে পারেন।"""
    return user_id is not None and int(user_id) in ADMIN_IDS


def _owner_filter(event) -> bool:
    user = getattr(event, "from_user", None)
    return is_owner(getattr(user, "id", None))


OWNER = _owner_filter

db.execute("CREATE TABLE IF NOT EXISTS bot_admins(user_id INTEGER PRIMARY KEY, added_by INTEGER, created REAL)")
# Per-admin, per-section grants. Missing rows use the safe compatibility default below.
db.execute("CREATE TABLE IF NOT EXISTS admin_permissions(user_id INTEGER NOT NULL, section TEXT NOT NULL, allowed INTEGER NOT NULL DEFAULT 0, updated_by INTEGER, updated REAL, PRIMARY KEY(user_id,section))")

# Critical owner-only sections. Other sections remain available to existing admins unless Owner narrows them.
OWNER_ONLY_SECTIONS = {"admins", "backup", "pay", "sms", "data", "security"}
OWNER_ONLY_SETTING_KEYS = {
    "zip_ai_upload_enabled", "zip_ai_filename_enabled", "gemini_key", "groq_key", "ai_openai_key", "ai_openai_base",
    "group_gemini_key", "group_groq_key", "group_ai_openai_key",
    "groq_model", "ai_openai_model", "gemini_model", "ai_provider", "ai_reply_language", "ai_persona_name",
    "ai_identity_delay", "ai_identity_reply", "ai_custom_instruction", "ai_master_on", "ai_limit",
    "agent_main", "agent_business", "agent_sales", "agent_marketing", "agent_social", "agent_creative",
    "agent_photo", "agent_preset", "agent_support", "agent_payment", "agent_coding", "agent_security",
    "agent_analytics", "agent_research", "agent_translator", "agent_teacher", "agent_writer",
    "agent_automation", "agent_group", "agent_supervisor", "backup_dir", "public_url",
}
VALID_SECTIONS = {"promo", "group", "channel", "whatsapp", "buttons", "pay", "sms", "react", "reply", "footer", "mod", "shop", "ai", "content", "data", "post", "backup", "targets", "admins", "security"}

def has_section_permission(user_id: int | None, section: str) -> bool:
    if user_id is None:
        return False
    if is_owner(user_id):
        return True
    if int(user_id) not in ADMIN_IDS or section not in VALID_SECTIONS or section in OWNER_ONLY_SECTIONS:
        return False
    row = db.execute("SELECT allowed FROM admin_permissions WHERE user_id=? AND section=?", (int(user_id), section)).fetchone()
    return bool(row[0]) if row else True

def set_section_permission(user_id: int, section: str, allowed: bool, by: int) -> bool:
    if not is_owner(by) or user_id not in ADMIN_IDS or section not in VALID_SECTIONS or section in OWNER_ONLY_SECTIONS:
        return False
    db.execute("INSERT INTO admin_permissions(user_id,section,allowed,updated_by,updated) VALUES(?,?,?,?,?) "
               "ON CONFLICT(user_id,section) DO UPDATE SET allowed=excluded.allowed,updated_by=excluded.updated_by,updated=excluded.updated",
               (int(user_id), section, int(bool(allowed)), int(by), time.time()))
    return True

def permission_overrides(user_id: int) -> dict:
    return {r[0]: bool(r[1]) for r in db.execute("SELECT section,allowed FROM admin_permissions WHERE user_id=?", (int(user_id),)).fetchall()}

for _row in db.execute("SELECT user_id FROM bot_admins").fetchall():
    ADMIN_IDS.add(int(_row[0]))


def extra_admins() -> list:
    return sorted(i for i in ADMIN_IDS if i != config.admin_id)


def add_admin(user_id: int, by: int) -> bool:
    if user_id in ADMIN_IDS:
        return False
    db.execute("INSERT OR IGNORE INTO bot_admins(user_id,added_by,created) VALUES(?,?,?)", (user_id, by, time.time()))
    ADMIN_IDS.add(user_id)
    return True


def remove_admin(user_id: int) -> bool:
    if user_id == config.admin_id or user_id not in ADMIN_IDS:
        return False
    db.execute("DELETE FROM bot_admins WHERE user_id=?", (user_id,))
    db.execute("DELETE FROM admin_permissions WHERE user_id=?", (user_id,))
    ADMIN_IDS.discard(user_id)
    return True


def _parse_id(command: CommandObject):
    text = (command.args or "").strip().split()
    if len(text) != 1 or not text[0].lstrip("-").isdigit():
        return None
    value = int(text[0])
    return value if value > 0 else None


@router.message(Command("admin_add"), F.chat.type == "private", OWNER)
async def admin_add(message: Message, command: CommandObject, bot):
    uid = _parse_id(command)
    if uid is None:
        return await message.answer("নতুন অ্যাডমিনের Telegram ইউজার আইডি (শুধু সংখ্যা) লিখুন, যেমন: /admin_add 123456789\n"
                                    "আইডি জানতে তাঁকে বটে /myid লিখতে বলুন।")
    if not add_admin(uid, message.from_user.id):
        return await message.answer("এই আইডি আগে থেকেই অ্যাডমিন।")
    from commands import apply_admin_scope
    await apply_admin_scope(bot, uid)
    await message.answer(f"✅ {uid} এখন অ্যাডমিন। তাঁকে বটে /panel লিখতে বলুন।")
    try:
        await bot.send_message(uid, "👑 আপনাকে এই বটের অ্যাডমিন করা হয়েছে। মেনু খুলতে /panel বা /settings লিখুন।")
    except Exception:
        logging.info("নতুন অ্যাডমিনকে মেসেজ পাঠানো যায়নি (তিনি আগে বটে /start দেননি): %s", uid)
        await message.answer("(তিনি এখনো বটে /start দেননি, তাই তাঁকে মেসেজ যায়নি। /start দিতে বলুন।)")


@router.message(Command("admin_remove"), F.chat.type == "private", OWNER)
async def admin_remove(message: Message, command: CommandObject, bot):
    uid = _parse_id(command)
    if uid is None:
        return await message.answer("যাঁকে সরাবেন তাঁর আইডি লিখুন, যেমন: /admin_remove 123456789")
    if uid == config.admin_id:
        return await message.answer("মূল অ্যাডমিনকে সরানো যায় না।")
    if not remove_admin(uid):
        return await message.answer("এই আইডি অ্যাডমিন তালিকায় নেই।")
    from commands import clear_admin_scope
    await clear_admin_scope(bot, uid)
    await message.answer(f"✅ {uid} আর অ্যাডমিন নন।")


@router.message(Command("admin_permissions"), F.chat.type == "private", OWNER)
async def admin_permissions(message: Message, command: CommandObject):
    parts = (command.args or "").split()
    if len(parts) != 3 or not parts[0].isdigit() or parts[1] not in VALID_SECTIONS or parts[2].lower() not in {"on", "off"}:
        return await message.answer("ব্যবহার: /admin_permissions ADMIN_ID SECTION on|off\nউদাহরণ: /admin_permissions 123456789 shop off\nOwner-only বিভাগ Admin-কে দেওয়া যায় না।")
    uid, section, state = int(parts[0]), parts[1], parts[2].lower()
    if not set_section_permission(uid, section, state == "on", message.from_user.id):
        return await message.answer("❌ Admin ID বা বিভাগটি যাচাই করুন। Owner-only বিভাগ পরিবর্তনযোগ্য নয়।")
    await message.answer(f"✅ Admin {uid}: {section} permission {'চালু' if state == 'on' else 'বন্ধ'}।")


@router.message(Command("admin_list"), F.chat.type == "private", OWNER)
async def admin_list(message: Message):
    others = extra_admins()
    lines = [f"👑 মূল অ্যাডমিন: {config.admin_id}"] + [f"• {i}" for i in others]
    if not others:
        lines.append("আর কোনো অ্যাডমিন নেই। যোগ করতে: /admin_add আইডি")
    await message.answer("\n".join(lines))
