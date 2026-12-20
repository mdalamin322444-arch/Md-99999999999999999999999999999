"""গ্রুপের join/leave সার্ভিস মেসেজ অটো-ডিলিট (বটের 'মেসেজ ডিলিট' অনুমতি লাগবে)।"""
import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from admins import ADMIN_IDS
from config import config
from db import get_setting, set_setting

router = Router()
router.message.filter(F.chat.type.in_({"group", "supergroup"}))


def enabled() -> bool:
    return get_setting("delete_service", "1" if config.delete_service else "0") == "1"


@router.message(F.new_chat_members | F.left_chat_member)
async def drop_service(message: Message):
    if not enabled():
        return
    try:
        await message.delete()
    except TelegramAPIError as e:
        logging.warning("সার্ভিস মেসেজ মোছা যায়নি: %s", e)


@router.message(Command("service"), F.from_user.id.in_(ADMIN_IDS))
async def toggle(message: Message, command: CommandObject):
    arg = (command.args or "").strip().lower()
    if arg in ("on", "off"):
        set_setting("delete_service", "1" if arg == "on" else "0")
    await message.reply(f"join/leave মেসেজ অটো-ডিলিট: {'চালু' if enabled() else 'বন্ধ'}\n"
                        "বদলাতে: /service on · /service off")
