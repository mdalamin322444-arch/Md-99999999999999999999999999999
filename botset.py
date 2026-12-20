"""বটের সব সেটিং এক জায়গায়: তালিকা (রেজিস্ট্রি), ডাটাবেসে সেভ, মান যাচাই ও চালু বটে প্রয়োগ।

- মেনু (menu_settings.py) এই তালিকা থেকেই বোতাম বানায়; নতুন সেটিং যোগ করতে শুধু এখানে একটি লাইন যোগ করুন।
- মান ডাটাবেসের settings টেবিলে থাকে, তাই /backup ও /restore-এ ঢোকে।
- .env-এর মান হলো ডিফল্ট; মেনুতে বদলালে মেনুর মানই চলে (রিস্টার্টের পরেও)।
- aiogram লাগে না, তাই সহজে টেস্ট হয়।
"""
import importlib
import os
import re
import sys
from dataclasses import dataclass

from config import config
from db import get_setting, set_setting

ON, OFF = "1", "0"

# টেলিগ্রামের বিনামূল্যের রিঅ্যাকশন (Bot API-র তালিকা)। এর বাইরের ইমোজি দিলে টেলিগ্রাম ফেরত দেয়।
ALLOWED_REACTIONS = (
    "👍", "👎", "❤", "🔥", "🥰", "👏", "😁", "🤔", "🤯", "😱", "🤬", "😢", "🎉", "🤩", "🤮", "💩",
    "🙏", "👌", "🕊", "🤡", "🥱", "🥴", "😍", "🐳", "❤‍🔥", "🌚", "🌭", "💯", "🤣", "⚡", "🍌", "🏆",
    "💔", "🤨", "😐", "🍓", "🍾", "💋", "🖕", "😈", "😴", "😭", "🤓", "👻", "👨‍💻", "👀", "🎃", "🙈",
    "😇", "😨", "🤝", "✍", "🤗", "🫡", "🎅", "🎄", "☃", "💅", "🤪", "🗿", "🆒", "💘", "🙉", "🦄",
    "😘", "💊", "🙊", "😎", "👾", "🤷‍♂", "🤷", "🤷‍♀", "😡",
)
DEFAULT_REACTIONS = "👍 ❤ 🔥 🥰 👏 😍 🎉 💯"
_VS16 = "\ufe0f"
_CANON = {e.replace(_VS16, ""): e for e in ALLOWED_REACTIONS}


@dataclass(frozen=True)
class Setting:
    key: str
    section: str
    label: str
    kind: str                      # bool | int | float | text | choice
    default: str = ""
    lo: float = 0
    hi: float = 0
    choices: tuple = ()            # choice: ((মান, লেখা), ...)
    target: tuple = ()             # চালু বটে প্রয়োগের জায়গা (নিচে apply দেখুন)
    help: str = ""
    secret: bool = False           # মেনুতে মান আংশিক দেখায়


_CLAIMS_HUMAN = re.compile(
    r"(?:আমি|আমি\s*তো|i\s*am|i(?:'|’)m)\s*(?:একজন\s*|একটা\s*|a\s*|an\s*)?"
    r"(?:সত্যিকারের\s*|আসল\s*|রক্তমাংসের\s*|real\s*|actual\s*)?(?:মানুষ|মেয়ে মানুষ|human|person)\b(?!\s*(?:না|নই|নয়|not))",
    re.IGNORECASE)


def _b(flag: bool) -> str:
    return ON if flag else OFF


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


SECTIONS = (
    ("promo", "🔁 প্রিসেট অটো-পোস্ট"),
    ("group", "👥 গ্রুপ সেটিংস"),
    ("channel", "📡 চ্যানেল সেটিংস"),
    ("whatsapp", "📱 WhatsApp Settings"),
    ("buttons", "🔗 Button Settings"),
    ("pay", "💳 বিকাশ / নগদ নম্বর"),
    ("sms", "📲 অটো পেমেন্ট (SMS Forwarder)"),
    ("react", "😍 রিঅ্যাকশন"),
    ("reply", "💬 উত্তর (গ্রুপ/কমেন্ট/ইনবক্স)"),
    ("footer", "🔖 ফুটার"),
    ("mod", "🛡 মডারেশন"),
    ("shop", "🛒 শপ ও পেমেন্ট"),
    ("ai", "🤖 এআই"),
    ("content", "❓ FAQ ও কন্টেন্ট"),
    ("data", "📊 রিপোর্ট ও ডেটা"),
    ("post", "📝 পোস্ট ও শিডিউল"),
    ("backup", "💾 ব্যাকআপ ও ৯০ দিনের স্টোরেজ"),
    ("targets", "🔗 গ্রুপ ও চ্যানেল ম্যানেজার"),
    ("admins", "👑 অ্যাডমিন ম্যানেজার"),
)

SETTINGS = (
    # ---- প্রিসেট অটো-পোস্ট (promo.py নিজেই এই কীগুলো পড়ে) ----
    Setting("promo_on", "promo", "অটো-পোস্ট", "bool", ON),
    Setting("promo_minutes", "promo", "কত মিনিট পর পর", "int", str(config.promo_minutes), 2, 1440),
    Setting("promo_target", "promo", "কোথায় যাবে", "choice", "both",
            choices=(("channel", "শুধু চ্যানেল"), ("group", "শুধু গ্রুপ"), ("both", "চ্যানেল+গ্রুপ"))),
    Setting("promo_mode", "promo", "পোস্ট কে বানাবে", "choice", "ai",
            choices=(("ai", "AI নিজে"), ("pool", "তৈরি তালিকা"))),
    Setting("group_id", "group", "গ্রুপের আইডি/@নাম", "text", "",
            help="গ্রুপের আইডি (-100...) বা @ইউজারনেম। ফাঁকা রাখলে .env-এর GROUP_ID চলে।"),
    Setting("channel_id", "channel", "চ্যানেলের আইডি/@নাম", "text", str(config.channel_id or ""),
            target=("chat", "channel_id"), help="চ্যানেলে বটকে অ্যাডমিন করুন; -100... বা @username দিন।"),
    Setting("log_channel_id", "channel", "লগ চ্যানেলের আইডি/@নাম", "text", str(config.log_channel_id or ""),
            target=("chat", "log_channel_id"), help="ঐচ্ছিক। ফাঁকা রাখলে লগ অ্যাডমিনের ইনবক্সে যায়।"),
    # ---- রিঅ্যাকশন ----
    Setting("react_posts_on", "react", "বটের নিজের পোস্টে রিঅ্যাক্ট", "bool", ON,
            help="অটো-পোস্ট, /post, শিডিউল — বট যা পাঠায় তাতে নিজেই ইমোজি দেয়।"),
    Setting("react_channel_on", "react", "চ্যানেলের অন্য পোস্টে রিঅ্যাক্ট", "bool", ON,
            help="আপনি নিজে চ্যানেলে পোস্ট করলেও বট রিঅ্যাক্ট দেবে (বট চ্যানেলের অ্যাডমিন হতে হবে)।"),
    Setting("react_group_on", "react", "গ্রুপ সদস্যদের মেসেজে রিঅ্যাক্ট", "bool", ON),
    Setting("react_comments_on", "react", "চ্যানেলের কমেন্টে রিঅ্যাক্ট", "bool", ON),
    Setting("react_percent", "react", "সদস্যদের মেসেজে কত % বার রিঅ্যাক্ট", "int", "100", 0, 100,
            help="১০০ = প্রতিটি মেসেজে। কম দিলে কিছু মেসেজে দেবে না।"),
    Setting("react_emojis", "react", "রিঅ্যাকশনের ইমোজি", "text", DEFAULT_REACTIONS,
            help="স্পেস দিয়ে লিখুন; প্রতিবার এখান থেকে একটি এলোমেলো বসবে। শুধু টেলিগ্রামের অনুমোদিত ইমোজি চলে।"),
    # ---- উত্তর ----
    Setting("reply_group_on", "reply", "গ্রুপে সদস্যদের উত্তর", "bool", ON),
    Setting("reply_comments_on", "reply", "চ্যানেলের কমেন্টে উত্তর", "bool", ON,
            help="চ্যানেলে সরাসরি কেউ লিখতে পারে না; কমেন্ট আসে চ্যানেলের ডিসকাশন গ্রুপে।"),
    Setting("reply_private_on", "reply", "বটের ইনবক্সে উত্তর", "bool", ON),
    Setting("emoji_reply_on", "reply", "কেউ ইমোজি/স্টিকার দিলে বটও ইমোজি দেবে", "bool", ON,
            help="শুধু ইমোজি বা স্টিকার পাঠালে বট একটি ইমোজি পাঠায় (গ্রুপ, কমেন্ট ও ইনবক্সে; উপরের সংশ্লিষ্ট সুইচ চালু থাকলে)।"),
    Setting("reply_mode", "reply", "কোন মেসেজে উত্তর দেবে", "choice", "all",
            choices=(("all", "সব মেসেজে"), ("question", "শুধু প্রশ্নে"), ("mention", "ট্যাগ/রিপ্লাইয়ে"))),
    Setting("reply_fallback_on", "reply", "এআই না পারলেও ছোট উত্তর দেবে", "bool", ON,
            help="এআই কী নেই/সীমা শেষ/নেটওয়ার্ক সমস্যা হলেও গ্রুপে চুপ না থেকে ছোট বন্ধুত্বপূর্ণ উত্তর দেয়।"),
    Setting("reply_cooldown", "reply", "একজনকে আবার উত্তরের বিরতি (সেকেন্ড)", "int", "3", 0, 3600,
            help="০ দিলে প্রতিটি মেসেজেই উত্তর যায়।"),
    # ---- ফুটার (footer.py নিজেই পড়ে) ----
    Setting("footer_on", "footer", "পোস্টের নিচে ফুটার", "bool", ON),
    Setting("footer_text", "footer", "ফুটারের লেখা", "text", config.footer, help="সর্বোচ্চ ৩০০ অক্ষর।"),
    # ---- মডারেশন ----
    Setting("delete_service", "mod", "join/leave মেসেজ মোছা", "bool", _b(config.delete_service)),
    Setting("captcha_on", "mod", "নতুন সদস্যের ক্যাপচা", "bool", ON),
    Setting("mute_after", "mod", "কত সতর্কতায় মিউট", "int", str(config.mute_after), 1, 50,
            target=("config", "mute_after")),
    Setting("ban_after", "mod", "কত সতর্কতায় ব্যান", "int", str(config.ban_after), 2, 100,
            target=("config", "ban_after")),
    Setting("mute_minutes", "mod", "মিউটের সময় (মিনিট)", "int", str(config.mute_minutes), 1, 100000,
            target=("config", "mute_minutes")),
    Setting("allowed_domains", "mod", "অনুমোদিত লিংকের ডোমেইন", "text", ",".join(config.allowed_domains),
            target=("config", "allowed_domains"), help="কমা দিয়ে, যেমন: youtube.com,t.me"),
    # ---- শপ ও পেমেন্ট ----
    Setting("admin_whatsapp", "whatsapp", "অ্যাডমিনের WhatsApp নম্বর", "text", _env("ADMIN_WHATSAPP", "01752734229"),
            target=("whatsapp",)),
    Setting("btn_wa_on", "whatsapp", "📲 WhatsApp বাটন (পোস্ট ও মেনুতে)", "bool", ON,
            help="বন্ধ করলে কোনো পোস্ট বা মেনুতে WhatsApp বাটন দেখাবে না।"),
    Setting("admin_whatsapp2", "whatsapp", "২য় WhatsApp নম্বর (ঐচ্ছিক)", "text", "",
            help="দ্বিতীয় নম্বর যোগ করুন; মুছতে 🗑 চাপুন বা - লিখুন।"),
    Setting("whatsapp2_button_label", "whatsapp", "২য় WhatsApp বাটনের লেখা", "text", "📲 WhatsApp ২"),
    Setting("whatsapp_button_label", "whatsapp", "WhatsApp বাটনের লেখা", "text", "📲 WhatsApp-এ যোগাযোগ",
            target=("whatsapp_label",), help="পোস্ট ও মেনুর WhatsApp বাটনে এই লেখা দেখাবে।"),
    Setting("bkash_number", "pay", "বিকাশ (bKash) নম্বর", "text", _env("BKASH_NUMBER", "01752734229"),
            target=("payment", "bkash"),
            help="কাস্টমার এই নম্বরে Send Money করবে। নতুন নম্বর লিখলেই সাথে সাথে চালু হয়; - লিখলে .env-এর নম্বরে ফিরবে।"),
    Setting("nagad_number", "pay", "নগদ (Nagad) নম্বর", "text", _env("NAGAD_NUMBER", "01752734229"),
            target=("payment", "nagad"),
            help="কাস্টমার এই নম্বরে Send Money করবে। নতুন নম্বর লিখলেই সাথে সাথে চালু হয়; - লিখলে .env-এর নম্বরে ফিরবে।"),
    Setting("btn_order_on", "buttons", "🛒 অর্ডার নাও বাটন", "bool", ON, help="সবাই বাটনে চেপে বটে গিয়ে অর্ডার করতে পারবে।"),
    Setting("btn_order_label", "buttons", "অর্ডার বাটনের লেখা", "text", "🛒 ORDER NOW"),
    Setting("btn_bot_on", "buttons", "🤖 বটে যাওয়ার বাটন", "bool", ON),
    Setting("btn_bot_label", "buttons", "বট বাটনের লেখা", "text", "🤖 TELEGRAM BOT"),
    Setting("btn_group_on", "buttons", "👥 গ্রুপ বাটন", "bool", ON),
    Setting("btn_group_label", "buttons", "গ্রুপ বাটনের লেখা", "text", "👥 TELEGRAM GROUP"),
    Setting("btn_channel_on", "buttons", "📢 চ্যানেল বাটন", "bool", ON),
    Setting("btn_channel_label", "buttons", "চ্যানেল বাটনের লেখা", "text", "📢 TELEGRAM CHANNEL"),
    Setting("post_button_text", "buttons", "অতিরিক্ত লিংক বাটনের লেখা", "text", "", help="ফাঁকা রাখলে অতিরিক্ত বাটন থাকবে না।"),
    Setting("post_button_url", "buttons", "অতিরিক্ত লিংক বাটনের URL", "text", "", help="শুধু https:// লিংক দিন।"),
    Setting("telegram_group_link", "buttons", "গ্রুপ বাটনের লিংক", "text", _env("TELEGRAM_GROUP_LINK"),
            help="https://t.me/... লিংক। ফাঁকা রাখলে বট নিজে খোঁজে।"),
    Setting("telegram_channel_link", "buttons", "চ্যানেল বাটনের লিংক", "text", _env("TELEGRAM_CHANNEL_LINK"),
            help="https://t.me/... লিংক। ফাঁকা রাখলে বট নিজে খোঁজে।"),
    Setting("post_target", "post", "সাধারণ পোস্টের গন্তব্য", "choice", "channel",
            choices=(("channel", "শুধু চ্যানেল"), ("group", "শুধু গ্রুপ"), ("both", "গ্রুপ ও চ্যানেল"))),
    Setting("protect_files", "shop", "ফাইল ফরওয়ার্ড/সেভ আটকানো", "bool", _b(_env("PROTECT_FILES") == "1"),
            target=("protect",)),
    Setting("max_pending", "shop", "সর্বোচ্চ অপেক্ষমাণ অর্ডার (একজনের)", "int", _env("MAX_PENDING_ORDERS", "3"), 1, 100,
            target=("module", "order_rules", "MAX_PENDING")),
    Setting("expire_hours", "shop", "অর্ডারের মেয়াদ (ঘণ্টা)", "int", _env("ORDER_EXPIRE_HOURS", "24"), 1, 720,
            target=("module", "order_rules", "EXPIRE_HOURS")),
    Setting("pay_timeout_min", "shop", "পেমেন্টের তথ্য দেওয়ার সময়সীমা (মিনিট, ০ = অটো-বাতিল বন্ধ)", "int", "10", 0, 1440,
            help="Transaction ID, নম্বর ও টাকা এই সময়ের মধ্যে না দিলে অর্ডার নিজে থেকে বাতিল হয়।"),
    Setting("point_value", "shop", "১ পয়েন্ট = কত টাকা", "float", _env("POINT_VALUE", "1"), 0, 1000,
            target=("module", "order_rules", "POINT_VALUE")),
    Setting("pw_limit", "shop", "পাসওয়ার্ড আবার নেওয়ার সীমা (বার)", "int", _env("PASSWORD_REQUEST_LIMIT", "3"), 1, 50,
            target=("module", "pw_request", "LIMIT")),
    Setting("pw_hours", "shop", "পাসওয়ার্ড আবার নেওয়ার সময় (ঘণ্টা)", "int", _env("PASSWORD_REQUEST_HOURS", "24"), 1, 720,
            target=("module", "pw_request", "WINDOW_HOURS")),
    Setting("pw_delete_seconds", "shop", "পাসওয়ার্ড-মেসেজ কত সেকেন্ডে মুছবে", "int", _env("PASSWORD_DELETE_SECONDS", "120"),
            10, 86400, target=("module", "pw_cleanup", "TTL_SECONDS")),
    # ---- এআই ও সীমা ----
    Setting("voice_input_on", "ai", "ভয়েস মেসেজ বুঝে উত্তর", "bool", ON, help="Gemini API দিয়ে Telegram voice message-এর বাংলা/ইংরেজি ট্রান্সক্রিপশন করে উত্তর দেয়।"),
    Setting("voice_reply_on", "ai", "ভয়েসে উত্তর পাঠানো", "bool", "0", help="চালু করলে voice input-এর উত্তরের সঙ্গে generated audio-ও পাঠায়; Gemini TTS model উপলভ্য থাকতে হবে।"),
    Setting("voice_max_words", "ai", "ভয়েস উত্তরের সর্বোচ্চ শব্দ", "int", "5000", 100, 5000),
    Setting("gemini_audio_model", "ai", "Gemini Voice Input Model", "text", _env("GEMINI_AUDIO_MODEL", "gemini-3.8-flash")),
    Setting("gemini_tts_model", "ai", "Gemini Voice Output Model", "text", _env("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts")),
    Setting("gemini_input_usd_per_million", "ai", "Gemini Input USD / 1M tokens", "float", _env("GEMINI_INPUT_USD_PER_MILLION", "0"), 0, 100000),
    Setting("gemini_output_usd_per_million", "ai", "Gemini Output USD / 1M tokens", "float", _env("GEMINI_OUTPUT_USD_PER_MILLION", "0"), 0, 100000),
    Setting("groq_input_usd_per_million", "ai", "Groq Input USD / 1M tokens", "float", _env("GROQ_INPUT_USD_PER_MILLION", "0"), 0, 100000),
    Setting("groq_output_usd_per_million", "ai", "Groq Output USD / 1M tokens", "float", _env("GROQ_OUTPUT_USD_PER_MILLION", "0"), 0, 100000),
    Setting("openai_input_usd_per_million", "ai", "OpenAI Input USD / 1M tokens", "float", _env("OPENAI_INPUT_USD_PER_MILLION", "0"), 0, 100000),
    Setting("openai_output_usd_per_million", "ai", "OpenAI Output USD / 1M tokens", "float", _env("OPENAI_OUTPUT_USD_PER_MILLION", "0"), 0, 100000),
    Setting("ai_cost_tracking", "ai", "AI ব্যবহার/খরচের হিসাব", "bool", ON, help="টোকেন আনুমানিক হিসাব করে /ai_usage রিপোর্টে দেখায়। প্রকৃত মূল্য জানতে .env-এ provider rate বসাতে হবে।"),
    Setting("ai_limit", "ai", "একজনের দৈনিক এআই প্রশ্ন", "int", str(config.ai_limit), 1, 100000,
            target=("config", "ai_limit")),
    Setting("feedback_daily", "ai", "একজনের দৈনিক মতামত", "int", str(config.feedback_daily), 1, 1000,
            target=("config", "feedback_daily")),
    Setting("ai_master_on", "ai", "পুরো AI সিস্টেম", "bool", ON,
            help="বন্ধ করলে গ্রুপ, কমেন্ট ও ইনবক্সে কোনো AI উত্তর যাবে না।"),
    Setting("agent_main", "ai", "Main Assistant AI চালু/বন্ধ", "bool", ON, help="সাধারণ প্রশ্ন ও কথোপকথন"),
    Setting("agent_business", "ai", "Business AI চালু/বন্ধ", "bool", ON, help="ব্যবসা পরিকল্পনা ও উন্নয়ন"),
    Setting("agent_sales", "ai", "Sales AI চালু/বন্ধ", "bool", ON, help="বিক্রি, পণ্য ও ক্রেতা"),
    Setting("agent_marketing", "ai", "Marketing AI চালু/বন্ধ", "bool", ON, help="মার্কেটিং ও ক্যাম্পেইন"),
    Setting("agent_social", "ai", "Social Media AI চালু/বন্ধ", "bool", ON, help="সোশ্যাল মিডিয়া কনটেন্ট"),
    Setting("agent_creative", "ai", "Creative AI চালু/বন্ধ", "bool", ON, help="সৃজনশীল আইডিয়া ও ডিজাইন"),
    Setting("agent_photo", "ai", "Photo Editing AI চালু/বন্ধ", "bool", ON, help="ছবি এডিটিং ও Lightroom"),
    Setting("agent_preset", "ai", "Preset Expert AI চালু/বন্ধ", "bool", ON, help="প্রিসেট ও কালার গ্রেডিং"),
    Setting("agent_support", "ai", "Customer Support AI চালু/বন্ধ", "bool", ON, help="গ্রাহক সহায়তা"),
    Setting("agent_payment", "ai", "Payment AI চালু/বন্ধ", "bool", ON, help="পেমেন্ট সংক্রান্ত সহায়তা"),
    Setting("agent_coding", "ai", "Coding AI চালু/বন্ধ", "bool", ON, help="কোডিং ও প্রোগ্রামিং"),
    Setting("agent_security", "ai", "Security AI চালু/বন্ধ", "bool", ON, help="নিরাপত্তা ও ঝুঁকি"),
    Setting("agent_analytics", "ai", "Analytics AI চালু/বন্ধ", "bool", ON, help="ডেটা ও বিক্রির বিশ্লেষণ"),
    Setting("agent_research", "ai", "Research AI চালু/বন্ধ", "bool", ON, help="গবেষণা ও তথ্য"),
    Setting("agent_translator", "ai", "Translator AI চালু/বন্ধ", "bool", ON, help="অনুবাদ ও ভাষা"),
    Setting("agent_teacher", "ai", "Teacher AI চালু/বন্ধ", "bool", ON, help="শিক্ষা ও ব্যাখ্যা"),
    Setting("agent_writer", "ai", "Writer AI চালু/বন্ধ", "bool", ON, help="লেখা ও ক্যাপশন"),
    Setting("agent_automation", "ai", "Automation AI চালু/বন্ধ", "bool", ON, help="অটোমেশন ও ওয়ার্কফ্লো"),
    Setting("agent_group", "ai", "Group Manager AI চালু/বন্ধ", "bool", ON, help="গ্রুপ পরিচালনা"),
    Setting("agent_supervisor", "ai", "Supervisor AI চালু/বন্ধ", "bool", ON, help="কাজ বাছাই ও সমন্বয়"),
    Setting("ai_provider", "ai", "কোন এআই আগে ব্যবহার হবে", "choice", "auto",
            choices=(("auto", "অটো (যেটার কী আছে)"), ("gemini", "Gemini"), ("groq", "Groq"), ("openai", "OpenAI-সামঞ্জস্য"),),
            help="একটি ব্যর্থ হলে বাকিগুলো (যাদের কী দেওয়া আছে) আপনা-আপনি চেষ্টা হয়।"),
    Setting("gemini_key", "ai", "Gemini API কী (সাধারণ AI)", "text", "", secret=True,
            help="Google AI Studio থেকে কী দিন। ফাঁকা থাকলে .env-এর GEMINI_API_KEY চলবে। কী পাঠালে আপনার মেসেজ বট মুছে দেয়।"),
    Setting("groq_key", "ai", "Groq API কী (সাধারণ AI)", "text", "", secret=True,
            help="console.groq.com থেকে gsk_... কী দিন। ফাঁকা থাকলে .env-এর GROQ_API_KEY চলবে। মুছতে - লিখুন।"),
    Setting("groq_model", "ai", "Groq মডেলের নাম", "text", _env("GROQ_MODEL", "llama-3.3-70b-versatile"),
            help="যেমন llama-3.3-70b-versatile। ফাঁকা (-) করলে ডিফল্ট চলে।"),
    Setting("ai_openai_key", "ai", "OpenAI API Key (সাধারণ AI)", "text", "", secret=True,
            help="platform.openai.com থেকে API Key দিন। ফাঁকা থাকলে .env-এর AI_API_KEY চলবে। কী পাঠালে আপনার মেসেজ মুছে ফেলার চেষ্টা করা হয়।"),
    Setting("group_gemini_key", "ai", "Group AI — Gemini API Key", "text", "", secret=True,
            help="শুধু গ্রুপ/চ্যানেল কমেন্টের AI উত্তরের জন্য আলাদা Gemini key। ফাঁকা থাকলে GROUP_GEMINI_API_KEY, তারপর সাধারণ Gemini key চলবে।"),
    Setting("group_groq_key", "ai", "Group AI — Groq API Key", "text", "", secret=True,
            help="শুধু গ্রুপ AI-এর জন্য আলাদা Groq key। ফাঁকা থাকলে GROUP_GROQ_API_KEY, তারপর সাধারণ Groq key চলবে।"),
    Setting("group_ai_openai_key", "ai", "Group AI — OpenAI API Key", "text", "", secret=True,
            help="শুধু গ্রুপ AI-এর জন্য আলাদা OpenAI/OpenAI-compatible key। ফাঁকা থাকলে GROUP_AI_API_KEY, তারপর সাধারণ OpenAI key চলবে।"),
    Setting("ai_openai_base", "ai", "OpenAI Base URL", "text", "https://api.openai.com/v1",
            help="যেমন Groq: https://api.groq.com/openai/v1 · OpenRouter: https://openrouter.ai/api/v1"),
    Setting("ai_openai_model", "ai", "OpenAI Model", "text", "gpt-4o-mini"),
    Setting("gemini_model", "ai", "Gemini মডেলের নাম", "text", _env("GEMINI_MODEL", "gemini-3.5-flash-lite"),
            help="যেমন gemini-3.5-flash-lite। ফাঁকা (-) করলে .env-এর মান/ডিফল্ট চলে।"),
    Setting("ai_reply_language", "ai", "Reply Language", "choice", "bn",
            choices=(("bn", "বাংলা (Bangla)"), ("en", "English")),
            help="সব ব্যবহারকারীর AI উত্তর এই ভাষায় হবে; ব্যবহারকারীর লেখার ভাষা নির্বিশেষে।"),
    Setting("ai_persona_name", "ai", "AI-এর নাম", "text", "",
            help="যেমন: মাস্টার জন। স্বাভাবিক ভাষার নির্দেশ দিয়েও নাম বদলানো যাবে।"),
    Setting("ai_identity_delay", "ai", "পরিচয়ের প্রশ্নে কতবার মজা করে এড়িয়ে তারপর বলবে (০–৬)", "int", "0", 0, 6,
            help="০ = প্রথমবারেই উত্তর দেবে। ৪ = প্রথম ৪ বার 'আরে বাদ দাও না! 😊' বলবে, ৫ম বারে পরিচয়ের উত্তর দেবে। ৫ = ৬ষ্ঠ বারে বলবে। প্রতিজনের জন্য আলাদা গোনা হয়।"),
    Setting("ai_identity_reply", "ai", "কেউ 'তুমি কে/মানুষ নাকি বট' জিজ্ঞেস করলে যা বলবে", "text", "",
            help="যা ইচ্ছে মজার করে লিখুন; নামের জায়গায় {name} লিখলে AI-এর নাম বসবে। ফাঁকা করতে - লিখুন (ডিফল্ট উত্তর চলবে)। নিজেকে মানুষ দাবি করা লেখা নেওয়া হয় না।"),
    Setting("ai_custom_instruction", "ai", "AI-এর অতিরিক্ত নির্দেশনা", "text", "",
            help="AI-এর পরিচয়, ব্যক্তিত্ব, ভাষা, উত্তর দেওয়ার ধরন ও অন্যান্য নিয়ম (সর্বোচ্চ ২০০০ অক্ষর)। ফাঁকা করতে - লিখুন।"),
    # Owner-only upload controls: section registry-তে আছে, কিন্তু সাধারণ Admin-এর UI থেকে filter করা হয়।
    Setting("zip_ai_upload_enabled", "ai", "Owner-only: ZIP AI metadata", "bool", ON, secret=True),
    Setting("zip_ai_filename_enabled", "ai", "Owner-only: AI ZIP filename", "bool", ON, secret=True),
    # ---- রিপোর্ট ----
    Setting("test_mode", "data", "Test Mode (পোস্ট শুধু Owner-এর কাছে)", "bool", "0", help="চালু থাকলে Group/Channel Broadcast ও Schedule আসল চ্যাটে না গিয়ে শুধু Owner-এর কাছে যায়। পরীক্ষা শেষে বন্ধ করুন। দ্রুত: /testmode on|off"),
    Setting("update_check_url", "data", "Update Check URL (ঐচ্ছিক)", "text", "", help="একটি JSON লিংক যেখানে {\"version\":\"20.2\",\"notes\":\"...\"} থাকে। নতুন সংস্করণ এলে Owner-কে জানানো হবে। পরীক্ষা: /update_check"),
    Setting("emergency_stop", "data", "Emergency Stop (সব অটো-পোস্ট বন্ধ)", "bool", "0", help="Owner-only; বন্ধ থাকলে promo, scheduled text ও album queue pause থাকবে।"),
    Setting("report_hour", "data", "দৈনিক রিপোর্ট/ব্যাকআপের ঘণ্টা (০–২৩)", "int", str(config.report_hour), 0, 23,
            target=("config", "report_hour")),
    Setting("backup_retention_days", "backup", "লোকাল ব্যাকআপ কত দিন রাখবে", "int", "90", 1, 3650),
    Setting("backup_on", "backup", "দৈনিক লোকাল ব্যাকআপ", "bool", ON),
    Setting("backup_hours", "backup", "টেলিগ্রামে ব্যাকআপ কত ঘণ্টা পরপর (পিন হয়, নতুন করে চালুতে ডাটা ফেরত আসে)", "int", "6", 1, 168),
    Setting("public_url", "sms", "বটের ওয়েব ঠিকানা (Render-এ নিজে থেকে ধরে; অন্য সার্ভারে লিখুন)", "text", "",
            help="যেমন https://আপনার-ডোমেইন.com (শেষে / দেবেন না)। Render-এ এটা ফাঁকা রাখলেও চলে।"),
    Setting("backup_dir", "backup", "ব্যাকআপ ফোল্ডার", "text", _env("BACKUP_DIR", "backups"),
            help="Persistent disk-এর স্থায়ী ফোল্ডার দিন; যেমন /data/backups।"),
)

BY_KEY = {s.key: s for s in SETTINGS}


# ---------------------------------------------------------------- পড়া/লেখা

def get(key: str) -> str:
    item = BY_KEY[key]
    value = get_setting(key)
    return item.default if value is None else value


def get_bool(key: str) -> bool:
    return get(key) == ON


def get_int(key: str) -> int:
    try:
        return int(float(get(key)))
    except ValueError:
        return int(float(BY_KEY[key].default or 0))


def emojis() -> list:
    """সেভ করা রিঅ্যাকশন-ইমোজির বৈধ তালিকা; ফাঁকা হলে ডিফল্ট।"""
    found = parse_emojis(get("react_emojis"))[0] or parse_emojis(DEFAULT_REACTIONS)[0]
    return found


def parse_emojis(raw: str):
    """(বৈধ তালিকা, বাদ পড়া টুকরো)। টেলিগ্রামের অনুমোদিত তালিকার বাইরেরগুলো বাদ।"""
    good, bad = [], []
    for token in re.split(r"[\s,]+", (raw or "").strip()):
        if not token:
            continue
        canon = _CANON.get(token.replace(_VS16, ""))
        if canon:
            if canon not in good:
                good.append(canon)
        else:
            bad.append(token)
    return good, bad


def parse(item: Setting, raw: str):
    """(ঠিক?, সেভ করার মান, ত্রুটির বার্তা)। বাংলা সংখ্যাও চলে।"""
    raw = (raw or "").strip()
    if item.kind == "bool":
        v = raw.lower()
        if v in ("1", "on", "চালু", "true"):
            return True, ON, ""
        if v in ("0", "off", "বন্ধ", "false"):
            return True, OFF, ""
        return False, "", "চালু বা বন্ধ লিখুন।"
    if item.kind in ("int", "float"):
        raw = raw.translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789"))
        try:
            num = int(raw) if item.kind == "int" else float(raw)
        except ValueError:
            return False, "", "শুধু সংখ্যা লিখুন।"
        if not item.lo <= num <= item.hi:
            return False, "", f"{item.lo:g} থেকে {item.hi:g}-এর মধ্যে লিখুন।"
        return True, str(num), ""
    if item.kind == "choice":
        if raw in dict(item.choices):
            return True, raw, ""
        return False, "", "তালিকার একটি বেছে নিন।"
    # text
    if item.key == "react_emojis":
        good, bad = parse_emojis(raw)
        if not good:
            return False, "", "একটিও অনুমোদিত ইমোজি পাওয়া যায়নি। যেমন: 👍 ❤ 🔥 🥰 👏"
        return True, " ".join(good), (f"বাদ গেছে (টেলিগ্রাম অনুমোদন করে না): {' '.join(bad)}" if bad else "")
    if item.key in ("post_button_text",) and len(raw) > 60:
        return False, "", "বাটনের লেখা সর্বোচ্চ ৬০ অক্ষর।"
    if item.key in ("telegram_group_link", "telegram_channel_link") and raw not in ("", "-") \
            and not raw.startswith("https://"):
        return False, "", "নিরাপত্তার জন্য https:// লিংক দিন (ফাঁকা করতে - লিখুন)।"
    if item.key == "gemini_model" and raw not in ("", "-") and not re.fullmatch(r"[\w.\-]{3,80}", raw):
        return False, "", "মডেলের নাম ঠিকমতো লিখুন, যেমন gemini-3.5-flash-lite।"
    if item.key in ("gemini_key", "ai_openai_key", "groq_key"):
        if raw == "-":
            return True, "", ""
        if not re.fullmatch(r"[\w.\-]{16,300}", raw):
            return False, "", "কী ঠিকমতো পেস্ট করুন (স্পেস ছাড়া, ১৬+ অক্ষর)। মুছতে - লিখুন।"
        return True, raw, ""
    if item.key == "ai_openai_base":
        if raw in ("", "-"):
            return True, "https://api.openai.com/v1", ""
        if not raw.startswith("https://"):
            return False, "", "নিরাপত্তার জন্য https:// ঠিকানা দিন।"
        return True, raw.rstrip("/"), ""
    if item.key in ("ai_openai_model", "groq_model"):
        if raw in ("", "-"):
            return True, item.default, ""
        if not re.fullmatch(r"[\w.:/\-]{2,100}", raw):
            return False, "", "মডেলের নাম ঠিকমতো লিখুন।"
        return True, raw, ""
    if item.key == "ai_persona_name":
        if raw == "-":
            return True, "Max", ""
        if not raw or len(raw) > 60:
            return False, "", "AI-এর নাম ১–৬০ অক্ষরের মধ্যে লিখুন।"
        return True, raw, ""
    if item.key == "ai_custom_instruction":
        return (True, "", "") if raw == "-" else (True, raw[:2000], "")
    if item.key == "ai_identity_reply":
        if raw == "-":
            return True, "", ""
        if len(raw) > 500:
            return False, "", "সর্বোচ্চ ৫০০ অক্ষর।"
        if _CLAIMS_HUMAN.search(raw):
            return False, "", "নিজেকে সত্যিকারের মানুষ বলে দাবি করা লেখা নেওয়া হয় না। মজার ভাষায় অন্যভাবে লিখুন।"
        return True, raw, ""
    if item.key == "post_button_url" and raw not in ("", "-") and not raw.startswith("https://"):
        return False, "", "নিরাপত্তার জন্য https:// URL দিন।"
    if item.key in ("whatsapp_button_label", "whatsapp2_button_label", "btn_order_label", "btn_bot_label",
                    "btn_group_label", "btn_channel_label") and len(raw) > 60:
        return False, "", "বাটনের লেখা সর্বোচ্চ ৬০ অক্ষর।"
    if item.key == "backup_dir" and raw in ("", "-"):
        return False, "", "ব্যাকআপ ফোল্ডারের পাথ ফাঁকা রাখা যাবে না।"
    if item.key == "footer_text" and len(raw) > 300:
        return False, "", "ফুটার সর্বোচ্চ ৩০০ অক্ষর।"
    if item.key in ("group_id", "channel_id", "log_channel_id"):
        if raw in ("", "-"):
            return True, "", ""
        if not (re.fullmatch(r"-?\d+", raw) or re.fullmatch(r"@\w{4,}", raw)):
            return False, "", "-100... আইডি বা @ইউজারনেম লিখুন (ফাঁকা করতে - লিখুন)।"
        return True, raw, ""
    if item.key in ("admin_whatsapp", "admin_whatsapp2", "bkash_number", "nagad_number"):
        raw = raw.translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789"))
        digits = re.sub(r"\D", "", raw)
        if raw in ("-",):
            return True, "", ""
        if not 10 <= len(digits) <= 15:
            return False, "", "সঠিক নম্বর লিখুন, যেমন 017XXXXXXXX।"
        return True, digits, ""
    if item.key == "allowed_domains":
        domains = [d.strip().lower() for d in raw.split(",") if d.strip()] if raw != "-" else []
        return True, ",".join(domains), ""
    if raw == "-":
        return True, "", ""  # ফাঁকা করা
    if len(raw) > 1000:
        return False, "", "লেখা খুব বড়।"
    return True, raw, ""


def save(key: str, value: str):
    """সেভ করে চালু বটে প্রয়োগ করে।"""
    set_setting(key, value)
    apply(BY_KEY[key])


def display(item: Setting) -> str:
    value = get(item.key)
    if item.kind == "bool":
        return "চালু" if value == ON else "বন্ধ"
    if item.kind == "choice":
        return dict(item.choices).get(value, value)
    if item.key == "react_emojis":
        return value or "—"
    if not value:
        return "ফাঁকা (.env-এর মান চলবে)" if item.secret else "ফাঁকা"
    if item.secret:
        return "সেট আছে ✅ (…" + value[-4:] + ")"
    return value if len(value) <= 30 else value[:27] + "…"


# ---------------------------------------------------------------- প্রয়োগ

def _convert(item: Setting, value: str):
    if item.kind == "int":
        return int(float(value))
    if item.kind == "float":
        return float(value)
    return value


def apply(item: Setting):
    """সেভ করা মান চালু বটের কনফিগ/মডিউলে বসায়, যাতে রিস্টার্ট ছাড়াই কাজ করে।"""
    if not item.target:
        return  # মডিউল নিজেই get()/get_setting() দিয়ে পড়ে
    value = get(item.key)
    kind = item.target[0]
    try:
        if kind == "config":
            attr = item.target[1]
            data = tuple(d.strip().lower() for d in value.split(",") if d.strip()) if attr == "allowed_domains" else _convert(item, value)
            object.__setattr__(config, attr, data)  # config frozen, তাই এভাবে
        elif kind == "module":
            _, mod, attr = item.target
            module = sys.modules.get(mod) or importlib.import_module(mod)
            setattr(module, attr, _convert(item, value))
        elif kind == "whatsapp":
            _apply_whatsapp(value)
        elif kind == "whatsapp_label":
            os.environ["WHATSAPP_BUTTON_LABEL"] = value
        elif kind == "chat":
            object.__setattr__(config, item.target[1], __import__("filters").parse_chat(value))
        elif kind == "payment":
            commerce = sys.modules.get("commerce")
            if commerce is not None:
                # ফাঁকা করলে .env-এর নম্বরে ফেরে (পুরনো নম্বর আটকে থাকে না)
                fallback = _env(item.target[1].upper() + "_NUMBER", "01752734229")
                commerce.PAYMENT_NUMBERS[item.target[1]] = value or fallback
        elif kind == "protect":
            commerce = sys.modules.get("commerce")
            if commerce is not None:
                commerce.PROTECT_FILES = value == ON
    except Exception:  # একটি মডিউল না থাকলে বাকিগুলো থামবে না
        import logging
        logging.exception("সেটিং প্রয়োগ হয়নি: %s", item.key)


def _apply_whatsapp(value: str):
    os.environ["ADMIN_WHATSAPP"] = value  # catalog.py ও post_buttons.py কলের সময় env পড়ে
    brain = sys.modules.get("ai_brain")
    if brain is not None:
        brain.ADMIN_WHATSAPP = value
    commerce = sys.modules.get("commerce")
    if commerce is not None:
        number = re.sub(r"\D", "", value)
        if number.startswith("0"):
            number = "880" + number[1:]
        commerce.WA_NUMBER = number
        commerce.WA_LINK = f"https://wa.me/{number}" if number else ""


def apply_all():
    """বট চালুর সময় ও /restore-এর পরে: মেনুতে বদলানো সব মান আবার বসায়।"""
    for item in SETTINGS:
        if item.target and get_setting(item.key) is not None:
            apply(item)


DELETABLE = {"admin_whatsapp", "admin_whatsapp2", "post_button_text", "post_button_url", "telegram_group_link",
             "telegram_channel_link", "log_channel_id", "ai_custom_instruction", "footer_text",
             "gemini_key", "ai_openai_key", "groq_key", "ai_identity_reply"}
