import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from config import config


async def admin_log(bot: Bot, text: str):
    try:
        await bot.send_message(config.log_channel_id or config.admin_id, text[:4000])
    except TelegramAPIError as e:
        logging.warning("অ্যাডমিন লগ পাঠানো যায়নি: %s", e)
