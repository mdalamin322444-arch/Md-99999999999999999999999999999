"""গ্রুপ ও চ্যানেলে রিঅ্যাক্ট: সদস্যদের মেসেজে, চ্যানেলের পোস্টে ও কমেন্টে।
(বটের নিজের পোস্টে রিঅ্যাক্ট reactions.react_to_post দিয়ে পাঠানোর জায়গাতেই হয়।)
সব চালু/বন্ধ ও ইমোজি /settings মেনুর "😍 রিঅ্যাকশন" থেকে।"""
import random

from aiogram import Bot, F, Router
from aiogram.types import Message

import botset
import reactions

PRIORITY = 1  # মডারেশনের (০) পরে: যে মেসেজ মুছে যাবে তাতে রিঅ্যাক্ট নয়
router = Router()
GROUPS = {"group", "supergroup"}
REACTABLE = {"text", "photo", "video", "animation", "document", "audio", "voice", "sticker", "video_note"}


async def _react_member(message: Message, bot: Bot):
    """ফিল্টারের ছদ্মবেশে: রিঅ্যাক্ট দিয়ে সবসময় False ফেরত দেয়, যাতে পরের হ্যান্ডলার (FAQ/এআই উত্তর) চলে।"""
    user = message.from_user
    sender_chat = getattr(message, "sender_chat", None)
    # Send as Group / anonymous admin: Telegram from_user দেয় না,
    # sender_chat-এ বর্তমান গ্রুপের ID দেয়। এটিকেও সদস্যের মেসেজ হিসেবে ধরুন।
    anonymous_group_sender = bool(
        user is None and sender_chat is not None
        and getattr(sender_chat, "id", None) == message.chat.id
    )
    if ((not user and not anonymous_group_sender) or (user and user.is_bot)
            or message.is_automatic_forward or message.content_type not in REACTABLE
            or (message.text or "").startswith("/")):
        return False
    if not reactions.our_group(message.chat):
        return False
    key = "react_comments_on" if reactions.is_comment(message) else "react_group_on"
    if not botset.get_bool(key):
        return False
    if random.uniform(0, 100) >= botset.get_int("react_percent"):
        return False
    await reactions.react(bot, message.chat.id, message.message_id)
    return False


@router.message(F.chat.type.in_(GROUPS), _react_member)
async def _never(message: Message):  # _react_member সবসময় False দেয়; এটি কখনো চলে না
    return None


@router.channel_post()
async def react_channel_post(post: Message, bot: Bot):
    """চ্যানেলে অন্য কেউ (আপনি নিজে) পোস্ট করলে রিঅ্যাক্ট। বট চ্যানেলের অ্যাডমিন হতে হবে।"""
    if botset.get_bool("react_channel_on") and reactions.our_channel(post.chat):
        await reactions.react(bot, post.chat.id, post.message_id)
