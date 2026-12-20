"""রিঅ্যাকশন দেওয়ার সহায়ক: বটের নিজের পোস্টে, চ্যানেল পোস্টে, গ্রুপ/কমেন্টে। (aiogram-এর শুধু API কল লাগে)

বট যে চ্যাটে রিঅ্যাক্ট দেবে সেখানে অ্যাডমিন থাকতে হবে। কোনো ত্রুটিতে বটের মূল কাজ থামে না।
"""
import logging
import random
import time
from collections import OrderedDict

from aiogram.types import ReactionTypeEmoji

import botset
from config import config
from db import get_setting, db

_seen: "OrderedDict[tuple, float]" = OrderedDict()  # একই মেসেজে দুবার নয়
_warned: dict = {}


def _fresh(chat_id, message_id) -> bool:
    key = (str(chat_id), int(message_id))
    if key in _seen:
        return False
    _seen[key] = time.monotonic()
    while len(_seen) > 2000:
        _seen.popitem(last=False)
    return True


def pick() -> str:
    return random.choice(botset.emojis())


async def react(bot, chat_id, message_id) -> bool:
    """একটি এলোমেলো ইমোজি বসায়। ব্যর্থ হলে লগ করে False; ঘণ্টায় একই ত্রুটি একবারের বেশি লগ করে না।"""
    if not message_id or not _fresh(chat_id, message_id):
        return False
    try:
        await bot.set_message_reaction(chat_id=chat_id, message_id=int(message_id),
                                       reaction=[ReactionTypeEmoji(emoji=pick())])
        return True
    except Exception as e:  # অনুমতি নেই, মেসেজ মুছে গেছে, রেট লিমিট ইত্যাদি
        err = f"{type(e).__name__}: {e}"
        last = _warned.get(str(chat_id))
        if not last or last[0] != err or time.monotonic() - last[1] > 3600:
            _warned[str(chat_id)] = (err, time.monotonic())
            logging.warning("রিঅ্যাকশন দেওয়া যায়নি (%s): %s", chat_id, err)
        return False


async def react_to_post(bot, chat_id, sent) -> bool:
    """বট নিজে যা পাঠাল (Message বা MessageId) তাতে রিঅ্যাক্ট, যদি মেনুতে চালু থাকে।"""
    message_id = getattr(sent, "message_id", None)
    if not message_id or not botset.get_bool("react_posts_on"):
        return False
    return await react(bot, chat_id, message_id)


def _same(chat, saved) -> bool:
    if not saved:
        return False
    saved = str(saved).strip()
    if saved.lstrip("-").isdigit():
        return int(saved) == chat.id
    return bool(getattr(chat, "username", None)) and saved.lstrip("@").lower() == chat.username.lower()


def feature_enabled(chat, flag: str) -> bool | None:
    """ম্যানেজারে নিবন্ধিত চ্যাটের ফিচার-সুইচ; নিবন্ধিত না হলে None (পুরোনো আচরণ)।"""
    try:
        row = db.execute(f"SELECT {flag} FROM managed_chats WHERE chat_id=?", (chat.id,)).fetchone()
        return bool(row[0]) if row is not None else None
    except Exception:
        return None


def our_channel(chat) -> bool:
    managed = feature_enabled(chat, "reaction_on")
    return managed if managed is not None else _same(chat, config.channel_id)


def our_group(chat, feature: str = "reaction_on") -> bool:
    """ম্যানেজারে নিবন্ধিত গ্রুপের নির্দিষ্ট ফিচার; নইলে আগের আচরণ।"""
    managed = feature_enabled(chat, feature)
    if managed is not None:
        return managed
    saved = get_setting("group_id") or config.group_id
    return True if not saved else _same(chat, saved)


def is_comment(message) -> bool:
    """চ্যানেলের পোস্টের নিচে কমেন্ট? (ডিসকাশন গ্রুপে চ্যানেল-পোস্টের অটো-ফরওয়ার্ডের রিপ্লাই/থ্রেড)"""
    reply = getattr(message, "reply_to_message", None)
    if reply is not None and getattr(reply, "is_automatic_forward", None):
        return True
    return bool(getattr(message, "message_thread_id", None) and reply is not None
                and getattr(message, "is_topic_message", None) is not True
                and getattr(reply, "sender_chat", None) is not None
                and getattr(reply.sender_chat, "type", "") == "channel")
