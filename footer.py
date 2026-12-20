"""অটো-ফুটার: চ্যানেলে যাওয়া পোস্টের নিচে নির্দিষ্ট লেখা বসায় (শুধু অ্যাডমিন বদলাতে পারে)।"""
from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from admins import ADMIN_IDS
from config import config
from db import get_setting, set_setting

router = Router()
router.message.filter(F.from_user.id.in_(ADMIN_IDS), F.chat.type == "private")
MAX_FOOTER = 300


def footer_text() -> str:
    """চালু থাকলে বর্তমান ফুটার, নইলে খালি লেখা।"""
    if get_setting("footer_on", "1") != "1":
        return ""
    return (get_setting("footer_text", config.footer) or "").strip()


@router.message(Command("setfooter"))
async def set_footer(message: Message, command: CommandObject):
    text = (command.args or "").strip()
    if not text:
        return await message.answer("ব্যবহার: /setfooter আপনার লেখা\nবন্ধ করতে: /footer off")
    if len(text) > MAX_FOOTER:
        return await message.answer(f"ফুটার সর্বোচ্চ {MAX_FOOTER} অক্ষরের হতে পারে।")
    set_setting("footer_text", text)
    set_setting("footer_on", "1")
    await message.answer(f"✅ ফুটার সেট হয়েছে:\n\n{text}")


@router.message(Command("footer"))
async def footer(message: Message, command: CommandObject):
    arg = (command.args or "").strip().lower()
    if arg in ("on", "off"):
        set_setting("footer_on", "1" if arg == "on" else "0")
    state = "চালু" if get_setting("footer_on", "1") == "1" else "বন্ধ"
    current = (get_setting("footer_text", config.footer) or "").strip()
    await message.answer(
        f"ফুটার: {state}\n\n{current or '(কোনো লেখা নেই, /setfooter দিয়ে সেট করুন)'}\n\n"
        "চালু/বন্ধ: /footer on · /footer off\n"
        "একটি পোস্টে ফুটার না চাইলে: /post ... nofooter")
