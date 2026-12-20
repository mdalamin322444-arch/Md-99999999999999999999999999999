import json

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from admins import ADMIN_IDS
from config import config
from db import get_json, repo_file
from filters import contains_word

PRIORITY = 90  # সাধারণ টেক্সট ধরে, তাই সবার শেষে
router = Router()


def load_faq() -> dict:
    saved = get_json("faq", None)
    if isinstance(saved, dict):
        return saved
    return json.loads(repo_file("faq.json").read_text("utf-8"))


FAQ = load_faq()


def menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=v["title"], callback_data=f"faq:{k}")]
        for k, v in FAQ.items()])


@router.message(Command("faq"))
async def show_menu(message: Message):
    await message.answer("কী জানতে চান?\n/search · /rules · /ask", reply_markup=menu())


@router.callback_query(F.data.startswith("faq:"))
async def answer_button(query: CallbackQuery):
    key = query.data.split(":", 1)[1]
    await query.answer()
    if not query.message:
        return
    if key == "menu":  # মূল মেনুর "প্রশ্নোত্তর" বোতাম
        return await query.message.answer("কী জানতে চান?", reply_markup=menu())
    item = FAQ.get(key)
    if item:
        await query.message.answer(item["answer"])


def match(message: Message):
    """মিল না পেলে False, যাতে মেসেজটি এআই মডিউলে যেতে পারে।"""
    if message.chat.type == "private" and message.chat.id in ADMIN_IDS:
        return False
    for item in FAQ.values():
        if contains_word(message.text, item["keywords"]):
            return {"item": item}
    return False


@router.message(F.text & ~F.text.startswith("/") & ~F.is_automatic_forward, match)
async def keyword(message: Message, item: dict):
    await message.reply(item["answer"])
