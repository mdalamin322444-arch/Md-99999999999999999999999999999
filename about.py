"""বটের নির্মাতা সম্পর্কে নির্দিষ্ট উত্তর। এআই চালু না থাকলেও কাজ করে।"""
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

from ai_brain import _wa_number
from filters import contains_word

PRIORITY = 80  # FAQ ও এআইয়ের আগে
router = Router()

CREATOR_BASE = ("আমাকে তৈরি করেছেন ম্যাক্স এডিটর। 😊\n"
                "ওনার আসল নাম আমি জানি না, শুধু এটুকুই জানি।\n"
                "📍 ওনার বাসা চাঁপাইনবাবগঞ্জ সদর, চরবাক ডাঙ্গা।\n\n"
                "Lightroom Preset নিয়ে কিছু জানতে বা কিনতে চাইলে আমাকে জিজ্ঞেস করুন, "
                "অথবা সরাসরি অ্যাডমিনকে WhatsApp-এ মেসেজ করুন।")


def creator_answer() -> str:
    number = _wa_number()
    return CREATOR_BASE + (f"\n📱 WhatsApp: {number}" if number else "")


KEYWORDS = (
    "কে বানিয়েছে", "কে বানিয়েছেন", "কে বানাইছে", "কে বানাইসে", "কে বানাল", "কে বানালো",
    "কে বানালেন", "কে তৈরি করেছে", "কে তৈরি করেছেন", "কে তৈরি করল", "কে তৈরি করলো",
    "কার বানানো", "কার তৈরি", "কে ডিজাইন করেছে", "কে ডিজাইন করেছেন", "তোমার নির্মাতা", "আপনার নির্মাতা", "তোমার মালিক", "আপনার মালিক", "তোমাকে কে", "আপনাকে কে", "নির্মাতা কে", "স্রষ্টা কে", "ডেভেলপার কে", "মালিক কে",
    "who made you", "who created you", "who built you", "who developed you",
    "who made this bot", "who created this bot", "who is your creator",
    "who is your developer", "who is your owner", "your creator", "your developer",
)


def asks_creator(message: Message):
    # গ্রুপে সব মেসেজে সাড়া দিলে বিরক্তিকর, তাই শুধু প্রাইভেটে; গ্রুপে /about
    return message.chat.type == "private" and contains_word(message.text, KEYWORDS)


@router.message(Command("about", "creator"))
@router.message(F.text & ~F.text.startswith("/"), asks_creator)
async def creator(message: Message):
    await message.reply(creator_answer())
