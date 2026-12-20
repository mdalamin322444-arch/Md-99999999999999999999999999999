"""⚙️ মেনু সেটিংস (/settings): বটের সব সেটিং ও সব কাজ বোতাম-মেনুতে (শুধু অ্যাডমিন, ইনবক্সে)।

- সেটিং-বোতাম: botset.SETTINGS তালিকা থেকে নিজে বানায়। চালু/বন্ধ = এক চাপ, তালিকার মান = চাপলে পরেরটা,
  সংখ্যা/লেখা = চাপলে বট জিজ্ঞেস করে, আপনি লিখে পাঠান।
- কাজের বোতাম (ACTIONS): আগের কমান্ডগুলো মেনু থেকেই চলে; আর্গুমেন্ট লাগলে বট জিজ্ঞেস করে।
- কমান্ড মুখস্থ রাখতে হয় না, কিন্তু আগের সব কমান্ডও আগের মতো কাজ করে।
"""
import asyncio
import logging
import time
from datetime import datetime, timezone

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import (CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message,
                           MessageEntity, Update)

import botset
from admins import ADMIN_IDS, is_owner, has_section_permission, OWNER_ONLY_SETTING_KEYS
from config import config
from db import set_setting, get_setting

PRIORITY = 5  # সাধারণ টেক্সট হ্যান্ডলারের আগে, যাতে লেখা-ইনপুট অন্য কোথাও না যায়
router = Router()
ADMIN = F.from_user.id.in_(ADMIN_IDS)
PRIVATE = F.chat.type == "private"
dp = None  # main.py বসায়; মেনুর কাজের বোতাম এর মধ্য দিয়ে কমান্ড চালায়
_waiting: dict = {}  # admin_id -> ("set", key) | ("cmd", "/কমান্ড", প্রম্পট)

# (সেকশন, লেখা, ধরন, মান, প্রম্পট)
#   cmd  : কমান্ডটি এখনই চালায়          ask : আর্গুমেন্ট জিজ্ঞেস করে চালায়
#   cb   : আগের বোতামের callback          info: শুধু ব্যাখ্যা দেখায়
ACTIONS = (
    ("buttons", "👁 পোস্টের বাটন প্রিভিউ", "cmd", "/buttons_preview", ""),
    ("whatsapp", "👁 পোস্টের বাটন প্রিভিউ", "cmd", "/buttons_preview", ""),
    ("whatsapp", "ℹ️ নম্বর যোগ/বদল/মুছা", "info", "",
     "নম্বরের বোতামে চেপে নতুন নম্বর লিখুন (যোগ/বদল), 🗑 চেপে মুছুন। মুছলে সেই WhatsApp বাটন সব পোস্ট ও মেনু থেকে সরে যায়। ২য় নম্বরও একইভাবে।"),
    ("pay", "ℹ️ নম্বর কীভাবে বদলাবেন", "info", "",
     "নম্বরের বোতামে চেপে নতুন নম্বর লিখে পাঠান (যেমন 017XXXXXXXX)। সাথে সাথে সব নতুন অর্ডারে এই নম্বর দেখাবে, রিস্টার্ট লাগে না। বাংলা সংখ্যাও চলে। - লিখলে .env-এর নম্বরে ফিরবে।"),
    ("buttons", "ℹ️ বাটন কীভাবে কাজ করে", "info", "",
     "অটো-পোস্ট, AI পোস্ট, /post ও অ্যালবাম — সবার নিচে এই বাটনগুলো যায়: অর্ডার নাও, বট, WhatsApp, গ্রুপ, চ্যানেল। প্রতিটি আলাদা চালু/বন্ধ করা যায় ও লেখা বদলানো যায়। শুধু অ্যাডমিন বদলাতে পারে।"),
    ("promo", "📋 অবস্থা দেখুন", "cmd", "/promo", ""),
    ("promo", "🚀 এখনই একটি করে পোস্ট", "cmd", "/promonow", ""),
    ("promo", "🧪 AI-র নমুনা দেখুন", "cmd", "/promotest", ""),
    ("promo", "📚 ব্যাকআপ পোস্টের তালিকা", "cmd", "/promos", ""),
    ("promo", "➕ ব্যাকআপ পোস্ট যোগ", "ask", "/addpromo", "পোস্টের লেখা পাঠান।"),
    ("promo", "🗑 ব্যাকআপ পোস্ট মুছুন", "ask", "/delpromo", "মোছার পোস্টের আইডি পাঠান।"),
    ("promo", "ℹ️ গ্রুপ কীভাবে সেট হবে", "info", "",
     "গ্রুপ সেট করতে: ওপরের \"গ্রুপের আইডি\" বোতামে আইডি/@নাম দিন, অথবা গ্রুপে গিয়ে অ্যাডমিন হিসেবে /setgroup লিখুন।"),
    ("react", "ℹ️ রিঅ্যাক্ট কীভাবে কাজ করে", "info", "",
     "• বট গ্রুপ ও চ্যানেল দুটোতেই অ্যাডমিন হতে হবে।\n"
     "• বটের নিজের পোস্টে পোস্ট পাঠানোর সাথে সাথেই রিঅ্যাক্ট পড়ে।\n"
     "• চ্যানেলে আপনার নিজের পোস্টেও দেয়; কমেন্ট ও গ্রুপের মেসেজে সদস্যদের লেখাতেও দেয়।\n"
     "• ইমোজি টেলিগ্রামের অনুমোদিত তালিকা থেকেই হতে হবে।"),
    ("reply", "ℹ️ উত্তর কীভাবে কাজ করে", "info", "",
     "• গ্রুপের সদস্য কিছু লিখলে বট রিপ্লাই করে উত্তর দেয় (\"কোন মেসেজে উত্তর দেবে\" থেকে বদলান)।\n"
     "• চ্যানেলে সরাসরি কেউ লিখতে পারে না; চ্যানেলের পোস্টের নিচের কমেন্ট আসে ডিসকাশন গ্রুপে, বট সেখানে উত্তর দেয়।\n"
     "• চ্যানেলে কমেন্ট চাইলে চ্যানেলে একটি ডিসকাশন গ্রুপ যুক্ত করুন এবং বটকে সেই গ্রুপে অ্যাডমিন করুন।\n"
     "• দৈনিক এআই সীমা (\"🤖 এআই\" অংশ) শেষ হলে গ্রুপে চুপ থাকে।"),
    ("mod", "🚫 নিষিদ্ধ শব্দ দেখুন", "cb", "panel:words", ""),
    ("mod", "➕ নিষিদ্ধ শব্দ যোগ", "ask", "/addword", "যে শব্দটি নিষিদ্ধ করবেন সেটি লিখুন।"),
    ("mod", "➖ নিষিদ্ধ শব্দ মুছুন", "ask", "/delword", "যে শব্দটি আবার অনুমোদন করবেন সেটি লিখুন।"),
    ("mod", "ℹ️ গ্রুপে ban/mute", "info", "",
     "গ্রুপে কারও মেসেজে রিপ্লাই দিয়ে লিখুন: /ban · /mute · /warns · /resetwarn"),
    ("shop", "📤 ZIP/পাসওয়ার্ড মেনু", "cmd", "/admin", ""),
    ("shop", "📦 সব পণ্য", "cmd", "/presets", ""),
    ("shop", "📁 প্রিসেট ফাইল", "cb", "shop:files", ""),
    ("shop", "➕ নতুন প্রিসেট", "ask", "/preset_add", "লিখুন: Category | Name | Price | Description\n(ফ্রি হলে Price 0)"),
    ("shop", "🔐 প্রিসেটের ZIP পাসওয়ার্ড", "ask", "/preset_password", "লিখুন: PRODUCT_ID পাসওয়ার্ড"),
    ("shop", "🙈 পণ্য লুকান", "ask", "/preset_hide", "পণ্যের আইডি (PRODUCT_ID) পাঠান।"),
    ("shop", "💳 অপেক্ষমাণ পেমেন্ট", "cmd", "/shop_payments", ""),
    ("shop", "✅ পেমেন্ট অনুমোদন", "ask", "/shop_approve", "পেমেন্ট আইডি (PAYMENT_ID) পাঠান।"),
    ("shop", "❌ পেমেন্ট বাতিল", "ask", "/shop_reject", "পেমেন্ট আইডি (PAYMENT_ID) পাঠান।"),
    ("shop", "🔁 আবার ডেলিভারি", "ask", "/shop_redeliver", "অর্ডারের ডাটাবেস আইডি (ORDER_DB_ID) পাঠান।"),
    ("shop", "🧾 সব অর্ডার", "cmd", "/shop_orders", ""),
    ("shop", "🔄 অর্ডারের অবস্থা বদল", "ask", "/shop_order_status", "লিখুন: ORDER_CODE Processing   (বা Cancelled)"),
    ("shop", "📊 শপ ড্যাশবোর্ড", "cmd", "/shop_dashboard", ""),
    ("admins", "➕ অ্যাডমিন যোগ করুন", "ask", "/admin_add", "নতুন অ্যাডমিনের Telegram ইউজার আইডি (সংখ্যা) লিখুন।\nআইডি জানতে তাঁকে বটে /myid লিখতে বলুন।"),
    ("admins", "➖ অ্যাডমিন সরান", "ask", "/admin_remove", "যাঁকে সরাবেন তাঁর ইউজার আইডি লিখুন।"),
    ("admins", "📋 অ্যাডমিন তালিকা", "cmd", "/admin_list", ""),
    ("admins", "🔐 Admin Permission নির্ধারণ", "ask", "/admin_permissions", "লিখুন: ADMIN_ID SECTION on|off\nযেমন: 123456789 shop off"),
    ("shop", "⏱ পেমেন্ট সময়সীমা", "ask", "/pay_timeout", "কত মিনিট লিখুন (যেমন 15)। অটো-বাতিল বন্ধ করতে 0 লিখুন।"),
    ("shop", "🎟 কুপন তৈরি", "ask", "/coupon_add", "লিখুন: CODE | percent|fixed | VALUE | YYYY-MM-DD | MAX_USES"),
    ("shop", "🏆 পয়েন্ট দিন/কাটুন", "ask", "/shop_points", "লিখুন: USER_ID +50 কারণ   (কাটতে -50)"),
    ("shop", "⭐ VIP লেভেল", "ask", "/vip_set", "লিখুন: USER_ID Regular|Silver|Gold|VIP"),
    ("shop", "🎫 সাপোর্ট টিকিট", "cmd", "/ticket_list", ""),
    ("shop", "💬 টিকিটে উত্তর", "ask", "/ticket_reply", "লিখুন: TICKET_CODE আপনার উত্তর"),
    ("shop", "🔧 টিকিটের অবস্থা", "ask", "/ticket_status", "লিখুন: TICKET_CODE Open|In Progress|Resolved"),
    ("shop", "🕵️ অডিট লগ", "cmd", "/shop_audit", ""),
    ("shop", "🔑 পাসওয়ার্ড লগ", "cmd", "/pw_log", ""),
    ("sms", "🔗 আমার Webhook লিংক ও অ্যাপ সেটআপ", "cmd", "/smssetup", ""),
    ("sms", "📥 SMS বটে পৌঁছাচ্ছে কি না দেখুন", "cmd", "/smsstatus", ""),
    ("sms", "📖 ধাপে ধাপে গাইড", "info", "",
     "১) ফোনে (যে ফোনে বিকাশ/নগদের টাকা আসে) SMS Forwarder অ্যাপ খুলুন, SMS পড়ার অনুমতি দিন।\n"
     "২) নতুন নিয়ম/ফরওয়ার্ডিং: ধরন Webhook (HTTP POST)। URL বসান: '🔗 আমার Webhook লিংক' বোতামের লিংকটি।\n"
     "৩) Body বসান: {\"from\":\"%from%\",\"text\":\"%text%\"}\n"
     "৪) Sender: শুধু bKash, আর আলাদা নিয়মে NAGAD। বাকি সব SMS বাদ।\n"
     "৫) অ্যাপের ব্যাটারি সেভার বন্ধ রাখুন, নইলে ফোন SMS পাঠানো থামিয়ে দেবে।\n"
     "৬) নিজের নম্বরে ছোট টাকা পাঠিয়ে '📥 SMS বটে পৌঁছাচ্ছে কি না' দেখুন।"),
    ("shop", "📈 বিক্রি ও অ্যানালিটিক্স", "cmd", "/shop_analytics", ""),
    ("data", "🩺 System Health পরীক্ষা", "cmd", "/check", ""),
    ("shop", "🧾 পেমেন্ট রিপোর্ট", "cmd", "/shop_payment_report", ""),
    ("shop", "📄 পেমেন্ট CSV ফাইল", "cmd", "/shop_payment_csv", ""),
    ("shop", "👑 VIP সদস্য তালিকা", "cmd", "/vip_list", ""),
    ("shop", "📖 শপ কমান্ডের সাহায্য", "cmd", "/shop_help", ""),
    ("ai", "🗣️ স্বাভাবিক ভাষায় AI সেটিংস বদল", "cmd", "/ai_persona", ""),
    ("ai", "🧠 ২০টি বিশেষজ্ঞ AI নিয়ন্ত্রণ", "cmd", "/ai_agents", "প্রতিটি বিশেষজ্ঞ চালু/বন্ধ করুন এবং তার নিজস্ব নির্দেশনা শেখান। সবার নাম ও পরিচয় এক জায়গা থেকে /ai_persona-তে বদলান।"),
    ("ai", "🩺 বটের অবস্থা পরীক্ষা (/check)", "cmd", "/check", ""),
    ("ai", "🧪 এআই পরীক্ষা (কোনটা চলছে)", "cmd", "/aitest", ""),
    ("ai", "📚 শেখানো তথ্যের তালিকা", "cmd", "/ai_knowledge", ""),
    ("ai", "➕ AI-কে নতুন তথ্য শেখান", "ask", "/ai_train", "লিখুন: প্রশ্ন | উত্তর  (সব গ্রুপে; নির্দিষ্ট গ্রুপে: /ai_train CHAT_ID প্রশ্ন | উত্তর)"),
    ("ai", "🗑 শেখানো তথ্য নিষ্ক্রিয়", "ask", "/ai_forget", "তথ্যের ID পাঠান।"),
    ("ai", "✏️ AI নির্দেশনা বদল", "ask", "/ai_instruction", "AI-এর জন্য নতুন নির্দেশনা লিখুন।"),
    ("ai", "🌐 সব AI চালু/বন্ধ", "ask", "/ai_master", "on অথবা off লিখুন।"),
    ("ai", "👥 নির্দিষ্ট গ্রুপে AI চালু/বন্ধ", "ask", "/ai_group", "লিখুন: CHAT_ID on  (বা off)"),
    ("ai", "ℹ️ এআই কী দিয়ে চলে", "info", "",
     "এআই উত্তর Gemini, OpenAI-সামঞ্জস্য সেবা (Groq/OpenRouter/OpenAI) দিয়ে হয়। যার কী দেওয়া আছে সেটি আগে, ব্যর্থ হলে পরেরটি।\n"
     "কী ওপরের বোতামে পেস্ট করুন (আপনার মেসেজটি বট মুছে দেয়) অথবা .env/Environment-এ দিন। কোনোটাই না থাকলে বট ছোট তৈরি উত্তর দেয়।\n"
     "কোনটা চলছে দেখতে নিচের \"🧪 এআই পরীক্ষা\" চাপুন।"),
    ("content", "❓ FAQ তালিকা", "cb", "panel:faq", ""),
    ("content", "➕ FAQ যোগ", "ask", "/addfaq", "লিখুন: শিরোনাম | কিওয়ার্ড,কিওয়ার্ড | উত্তর"),
    ("content", "➖ FAQ মুছুন", "ask", "/delfaq", "FAQ-এর আইডি পাঠান (তালিকায় দেখুন)।"),
    ("content", "📚 কন্টেন্ট তালিকা", "cmd", "/contents", ""),
    ("content", "➕ ক্যাটাগরি", "ask", "/addcat", "ক্যাটাগরির নাম পাঠান।"),
    ("content", "➖ ক্যাটাগরি মুছুন", "ask", "/delcat", "ক্যাটাগরির নাম পাঠান।"),
    ("content", "➕ কন্টেন্ট", "ask", "/addcontent", "লিখুন: ক্যাটাগরি | শিরোনাম | বিবরণ | https://লিংক"),
    ("content", "➖ কন্টেন্ট মুছুন", "ask", "/delcontent", "কন্টেন্টের আইডি পাঠান।"),
    ("content", "💬 মতামতের তালিকা", "cmd", "/feedbacks", ""),
    ("content", "↩️ মতামতে উত্তর", "ask", "/replyfb", "লিখুন: ID আপনার উত্তর"),
    ("data", "📊 পরিসংখ্যান", "cb", "panel:stats", ""),
    ("data", "💾 ব্যাকআপ (bot.db)", "cmd", "/backup", ""),
    ("data", "📣 সবাইকে ব্রডকাস্ট", "ask", "/broadcast", "ইনবক্সে /start দেওয়া সবাইকে যে লেখা পাঠাবেন সেটি লিখুন।"),
    ("data", "🆔 চ্যাট আইডি (/id)", "cmd", "/id", ""),
    ("data", "🧰 অ্যাডমিন প্যানেল", "cmd", "/panel", ""),
    ("data", "ℹ️ ডেটা ফেরত আনা", "info", "",
     "ব্যাকআপ ফাইলটি (bot.db) বটে পাঠিয়ে ক্যাপশনে /restore লিখুন। মেনুতে বদলানো সেটিংসহ সব ফিরে আসে।"),
    ("backup", "💾 এখনই ব্যাকআপ তৈরি", "cmd", "/backup", ""),
    ("backup", "🗑 সব ডাটা মুছুন", "cmd", "/clear_all_data", ""),
    ("backup", "ℹ️ ৯০ দিনের ব্যাকআপ নীতি", "info", "",
     "দৈনিক ব্যাকআপ লোকাল Persistent Storage-এ এবং অ্যাডমিনের Telegram-এ পাঠানো হয়। retention দিনের বেশি পুরোনো লোকাল কপি মুছে যায়। সার্ভার/ডিস্ক সম্পূর্ণ মুছে গেলে লোকাল কপি থাকবে না; তাই Render Persistent Disk বা অন্য স্থায়ী storage আবশ্যক।"),
    ("data", "🛑 Emergency Stop — সব অটো-পোস্ট থামান", "cmd", "/emergency_stop", ""),
    ("data", "▶️ Automation Resume", "cmd", "/emergency_resume", ""),
    ("data", "ℹ️ Automation অবস্থা", "cmd", "/emergency_status", ""),
    ("ai", "📊 AI Token/Cost Usage রিপোর্ট", "cmd", "/ai_usage", "আনুমানিক token ও configured rate অনুযায়ী খরচ দেখায়।"),
    ("targets", "➕ গ্রুপ/চ্যানেল লিংক যোগ", "ask", "/target_add", "পাবলিক গ্রুপ/চ্যানেলের @username বা https://t.me/username পাঠান। প্রাইভেট ইনভাইট লিংক হলে আগে বটকে ওই চ্যাটে যুক্ত করুন।"),
    ("targets", "📋 যুক্ত গ্রুপ/চ্যানেল তালিকা", "cmd", "/target_list", ""),
    ("targets", "⚙️ আলাদা চ্যাট সেটিং বদল", "ask", "/target_toggle", "লিখুন: CHAT_ID promo|reply|reaction|moderation on|off"),
    ("targets", "🗑 গ্রুপ/চ্যানেল সরান", "ask", "/target_remove", "তালিকার CHAT_ID পাঠান।"),
    ("targets", "✏️ গ্রুপ/চ্যানেলের নাম বদল", "ask", "/target_edit", "লিখুন: CHAT_ID নতুন_নাম"),
    ("targets", "✅ Target চালু", "ask", "/target_enable", "CHAT_ID পাঠান।"),
    ("targets", "⛔ Target বন্ধ", "ask", "/target_disable", "CHAT_ID পাঠান।"),
    ("targets", "🧩 পোস্টের ধরন নির্ধারণ", "ask", "/target_types", "লিখুন: CHAT_ID text,photo,video,document"),
    ("targets", "📊 Target Activity Report", "ask", "/target_activity", "CHAT_ID পাঠান।"),
    ("targets", "📣 সব Target-এ Broadcast", "ask", "/target_broadcast", "সব সক্রিয় গ্রুপ/চ্যানেলে পাঠানোর লেখা লিখুন।"),
    ("targets", "🗓 Target Schedule তৈরি", "ask", "/target_schedule", "লিখুন: CHAT_ID YYYY-MM-DD HH:MM once|daily|weekly|monthly | পোস্টের লেখা"),
    ("targets", "📋 Target Schedule তালিকা", "cmd", "/target_schedules", ""),
    ("targets", "⏯ Schedule চালু/বন্ধ", "ask", "/target_schedule_toggle", "লিখুন: SCHEDULE_ID on|off"),
    ("targets", "🗑 Schedule মুছুন", "ask", "/target_schedule_delete", "লিখুন: SCHEDULE_ID"),
    ("post", "🗓 শিডিউলের তালিকা (/queue)", "cmd", "/queue", ""),
    ("post", "🕒 লেখা-শিডিউলের তালিকা (/posts)", "cmd", "/posts", ""),
    ("post", "➕ লেখা-পোস্ট শিডিউল", "ask", "/schedule", "লিখুন: 2026-12-20 18:00 1440 | পোস্টের লেখা\n(1440 = প্রতিদিন; একবার হলে 0)"),
    ("post", "🗑 শিডিউল বাতিল (/queue)", "ask", "/cancel", "বাতিলের আইডি পাঠান।"),
    ("post", "🗑 লেখা-শিডিউল বাতিল", "ask", "/unschedule", "বাতিলের আইডি পাঠান।"),
    ("post", "ℹ️ ছবি/ভিডিও পোস্ট কীভাবে", "info", "",
     "বটের ইনবক্সে একসঙ্গে ২–১০টি ছবি/ভিডিও Album হিসেবে পাঠালে Preview আসবে; গ্রুপ/চ্যানেল/দুটো বেছে অনুমোদন দিন।\n"
     "একটি ছবি/ভিডিওর জন্য মেসেজে রিপ্লাই দিয়ে /post লিখুন।\n"
     "/post → এখনই চ্যানেলে\n/post 2026-12-20 18:00 → সময় ধরে\n/post 2026-12-20 18:00 1440 → প্রতিদিন\n"
     "বোতাম যোগ: শেষে | বোতামের নাম - https://লিংক\nফুটার ছাড়া: nofooter লিখুন।"),
)


# ---------------------------------------------------------------- দৃশ্য বানানো

def _btn(text, data):
    return InlineKeyboardButton(text=text[:60], callback_data=data)


def _language_shortcut(back="ms:home"):
    """মেনু সেটিংসের প্রতিটি সহায়ক/সাবস্ক্রিনে ভাষা বদলের শর্টকাট।"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [_btn("🌐 Reply Language বদলান", "ms:lang")],
        [_btn("⬅️ মেনু সেটিংস", back)],
    ])


def _rows(buttons, per_row=1):
    return [buttons[i:i + per_row] for i in range(0, len(buttons), per_row)]


def home_view(owner: bool = False, user_id: int | None = None):
    sec_btns = [_btn(label, f"ms:s:{key}") for key, label in botset.SECTIONS if owner or user_id is None or has_section_permission(user_id, key)]
    rows = _rows(sec_btns, 2)
    rows.append([_btn("🔎 সেটিংস খুঁজুন", "ms:search")])
    rows.append([_btn("🌐 Reply Language বদলান", "ms:lang")])
    if owner:
        rows.append([_btn("📋 সব সেটিং একনজরে", "ms:all")])
    rows.append([_btn("📖 সব কমান্ডের তালিকা", "ms:help")])
    if owner:
        rows.append([_btn("👑 Owner গোপন সেটিংস", "ms:owner")])
    status = ("⚙️ মেনু সেটিংস\n"
              "বটের সব সেটিং ও সব কাজ এখানে। অংশ বেছে নিন।\n\n"
              f"🔁 অটো-পোস্ট: {'চালু' if botset.get_bool('promo_on') else 'বন্ধ'} · প্রতি {botset.get('promo_minutes')} মিনিট\n"
              f"😍 রিঅ্যাকশন: নিজের পোস্টে {_onoff('react_posts_on')} · চ্যানেলে {_onoff('react_channel_on')} · "
              f"গ্রুপে {_onoff('react_group_on')}\n"
              f"💳 বিকাশ: {botset.get('bkash_number')} · নগদ: {botset.get('nagad_number')}\n"
              f"💬 উত্তর: গ্রুপে {_onoff('reply_group_on')} · কমেন্টে {_onoff('reply_comments_on')} · ইনবক্সে {_onoff('reply_private_on')}")
    return status, InlineKeyboardMarkup(inline_keyboard=rows)


def _onoff(key) -> str:
    return "✅" if botset.get_bool(key) else "⛔"


def _section_title(sec: str) -> str:
    return dict(botset.SECTIONS).get(sec, sec)


def section_view(sec: str, owner: bool = False, user_id: int | None = None):
    if not owner and user_id is not None and not has_section_permission(user_id, sec):
        return "⛔ এই বিভাগের অনুমতি আপনার নেই।", InlineKeyboardMarkup(inline_keyboard=[[_btn("⬅️ মেনু সেটিংস", "ms:home")]])
    owner_keys = {"zip_ai_upload_enabled", "zip_ai_filename_enabled", "gemini_key", "groq_key", "ai_openai_key", "ai_openai_base", "backup_dir", "public_url"}
    items = [s for s in botset.SETTINGS if s.section == sec and (owner or s.key not in {"zip_ai_upload_enabled", "zip_ai_filename_enabled"}) and (owner or user_id is None or s.key not in OWNER_ONLY_SETTING_KEYS)]
    lines = [_section_title(sec), "চাপ দিলে বদলায়:"]
    buttons = []
    for item in items:
        value = botset.display(item)
        # AI নামের জন্য আলাদা, সহজে খুঁজে পাওয়া যায় এমন সরাসরি সেটআপ বোতাম।
        # সেটিংটি একই ai_persona_name DB key-তেই সেভ হয়; পুরোনো ডেটা/ফিচার বদলায় না।
        if sec == "ai" and item.key == "ai_persona_name":
            lines.append(f"• বর্তমান AI-এর নাম: {value}")
            buttons.append(_btn("✏️ AI-এর নাম পরিবর্তন করুন", "ms:i:ai_persona_name"))
            continue
        if item.kind == "bool":
            on = botset.get_bool(item.key)
            buttons.append(_btn(f"{'✅' if on else '⛔'} {item.label}: {value}", f"ms:t:{item.key}"))
        elif item.kind == "choice":
            buttons.append(_btn(f"🔀 {item.label}: {value}", f"ms:c:{item.key}"))
        else:
            buttons.append(_btn(f"✏️ {item.label}: {value}", f"ms:i:{item.key}"))
            if item.key in botset.DELETABLE and botset.get(item.key):
                buttons.append(_btn(f"🗑 {item.label} মুছুন", f"ms:d:{item.key}"))
        if item.help:
            lines.append(f"• {item.label}: {item.help}")
    rows = _rows(buttons)
    if sec == "ai" and owner:
        rows.append([_btn("🧹 AI কথোপকথনের মেমোরি পরিষ্কার", "ms:memask")])
    acts = [(i, a) for i, a in enumerate(ACTIONS) if a[0] == sec and (owner or a[3] not in {"/ai_persona", "/ai_agents", "/ai_instruction", "/ai_master", "/ai_group"})]
    if acts:
        rows.append([_btn("— কাজ —", "ms:noop")])
        act_btns = [_btn(a[1], a[3] if a[2] == "cb" else f"ms:x:{i}") for i, a in acts]
        rows += _rows(act_btns, 2)
    rows.append([_btn("🌐 Reply Language বদলান", "ms:lang")])
    rows.append([_btn("⬅️ মেনু সেটিংস", "ms:home")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


def all_text() -> list:
    """সব সেটিংয়ের বর্তমান মান; ৪০০০ অক্ষর পার হলে ভাগ করে।"""
    chunks, cur = [], ""
    for key, label in botset.SECTIONS:
        block = f"\n{label}\n" + "".join(
            f"• {s.label}: {botset.display(s)}\n" for s in botset.SETTINGS
            if s.section == key and s.key not in {"zip_ai_upload_enabled", "zip_ai_filename_enabled"})
        if len(cur) + len(block) > 3800:
            chunks.append(cur)
            cur = ""
        cur += block
    return chunks + [cur] if cur else chunks


# ---------------------------------------------------------------- কমান্ড চালানো

async def run_command(bot: Bot, chat, user, text: str, reply_id: int | None = None) -> bool:
    """মেনু থেকে একটি কমান্ড অ্যাডমিনের নিজের লেখার মতো চালায়। না পারলে False।

    reply_id: চ্যাটে সত্যিই থাকা একটি মেসেজের আইডি (মেনুর বার্তা বা অ্যাডমিনের নিজের লেখা)। কমান্ডের message.reply()
    এই মেসেজেই যায়; বানানো আইডি দিলে টেলিগ্রাম "message to be replied not found" বলে কমান্ড ব্যর্থ হতো।"""
    if dp is None:
        return False
    try:
        cmd = text.split()[0]
        msg = Message(message_id=int(reply_id or int(time.time()) % 2_000_000_000), date=datetime.now(timezone.utc),
                      chat=chat, from_user=user, text=text,
                      entities=[MessageEntity(type="bot_command", offset=0, length=len(cmd))]).as_(bot)
        await dp.feed_update(bot, Update(update_id=int(time.time() * 1000) % 2_000_000_000, message=msg))
        return True
    except Exception:
        logging.exception("মেনু থেকে কমান্ড চালানো যায়নি: %s", text)
        return False


async def _edit(query: CallbackQuery, text: str, markup):
    try:
        await query.message.edit_text(text, reply_markup=markup)
    except (TelegramAPIError, AttributeError) as e:
        if "not modified" in str(e).lower():
            return
        await query.message.answer(text, reply_markup=markup)


def _clear_waiting(uid: int):
    _waiting.pop(uid, None)


# ---------------------------------------------------------------- হ্যান্ডলার

@router.message(Command("settings", "menu_settings"), ADMIN, PRIVATE)
async def open_menu(message: Message):
    _clear_waiting(message.from_user.id)
    text, markup = home_view(is_owner(message.from_user.id), message.from_user.id)
    await message.answer(text, reply_markup=markup)

@router.message(Command("settings", "menu_settings"), PRIVATE)
async def user_settings(message: Message):
    uid = message.from_user.id
    if uid in ADMIN_IDS:
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [_btn("👤 আমার প্রোফাইল", "ms:user:profile"), _btn("📦 আমার অর্ডার", "ms:user:orders")],
        [_btn("🌐 ভাষা", "ms:user:language"), _btn("🔔 নোটিফিকেশন", "ms:user:notify")],
        [_btn("🤖 AI Assistant", "ms:user:ai")],
    ])
    await message.answer("⚙️ আপনার ব্যক্তিগত সেটিংস\nশুধু নিজের অ্যাকাউন্ট ও অর্ডারের তথ্য এখানে দেখতে পারবেন।", reply_markup=kb)



def _after_change(key: str):
    """কিছু সেটিং বদলালে সময়সূচিও ঠিক করতে হয় (/promo, /promointerval-এর মতো)।"""
    if key == "promo_on" and botset.get_bool("promo_on"):
        set_setting("promo_next", str(time.time() + 30))
    elif key == "promo_minutes":
        set_setting("promo_next", str(time.time() + botset.get_int("promo_minutes") * 60))


async def _language_changed(bot, uid: int, lang: str):
    """ভাষা বদলের পর: কমান্ড-মেনু নতুন ভাষায় বসে; English হলে মেনুর লেখা ব্যাকগ্রাউন্ডে অনুবাদ শুরু হয়।
    English হলে অ্যাডমিনকে দেখানোর নোট ফেরত দেয় (বাংলায় None)।"""
    try:
        import commands
        await commands.apply(bot)
    except Exception:
        logging.warning("কমান্ড-মেনুর ভাষা বদলানো যায়নি", exc_info=True)
    if lang != "en":
        return None
    import ai_brain
    import i18n
    asyncio.create_task(i18n.warmup(bot, uid))  # শেষে অ্যাডমিনকে জানাবে
    note = ("✅ Language: English\nAll bot menus, the admin panel, buttons and AI replies now use English "
            "(groups, inbox and admin panel).\nPreparing the English menus in the background; I will tell you when done.")
    if not ai_brain.ai_available():
        note += ("\n\n⚠️ No AI key is set, so menus cannot be translated yet. "
                 "Add one in /settings → AI; until then menus stay in Bangla.")
    return note


@router.callback_query(F.data.startswith("ms:user:"), PRIVATE)
async def user_settings_click(query: CallbackQuery):
    await query.answer()
    uid = query.from_user.id
    if uid in ADMIN_IDS:
        return
    action = query.data.split(":", 2)[2]
    if action == "profile":
        row = __import__("db").db.execute("SELECT username,full_name,language,vip_level,points FROM shop_profiles WHERE user_id=?", (uid,)).fetchone()
        if row:
            text = f"👤 আমার প্রোফাইল\nনাম: {row[1] or '—'}\nUsername: @{row[0] or '—'}\nভাষা: {row[2] or 'bn'}\nVIP: {row[3] or 'Regular'}\nপয়েন্ট: {row[4] or 0}"
        else:
            text = f"👤 Telegram ID: {uid}\nপ্রোফাইল তথ্য এখনো তৈরি হয়নি।"
        return await query.message.answer(text)
    if action == "orders":
        rows = __import__("db").db.execute("SELECT order_code,status,amount,created FROM shop_orders WHERE user_id=? ORDER BY id DESC LIMIT 15", (uid,)).fetchall()
        text = "📦 আপনার অর্ডার\n" + ("\n".join(f"{r[0]} · {r[1]} · ৳{r[2]:g}" for r in rows) if rows else "এখনো কোনো অর্ডার নেই।")
        return await query.message.answer(text)
    if action == "language":
        return await query.message.answer("🌐 ভাষা পরিবর্তন করতে /lang ব্যবহার করুন।")
    if action == "notify":
        row = __import__("db").db.execute("SELECT promo_enabled FROM shop_profiles WHERE user_id=?", (uid,)).fetchone()
        current = bool(row[0]) if row else True
        __import__("db").db.execute("INSERT INTO shop_profiles(user_id,language,vip_level,promo_enabled,joined) VALUES(?,?,?,?,strftime('%s','now')) ON CONFLICT(user_id) DO UPDATE SET promo_enabled=?", (uid,"bn","Regular",int(not current),int(not current)))
        return await query.message.answer("🔔 আপনার প্রমোশন নোটিফিকেশন " + ("চালু" if not current else "বন্ধ") + " করা হয়েছে।")
    if action == "ai":
        return await query.message.answer("🤖 AI Assistant ব্যবহার করতে /ask লিখুন অথবা বটকে সরাসরি প্রশ্ন করুন।")

@router.callback_query(F.data.startswith("ms:"), ADMIN)
async def click(query: CallbackQuery, bot: Bot):
    await query.answer()
    uid = query.from_user.id
    parts = query.data.split(":", 2)
    action, arg = parts[1], (parts[2] if len(parts) > 2 else "")
    if action == "noop":
        return
    if action in ("owner", "ot"):
        if not is_owner(uid):
            return await query.message.answer("⛔ এই সেটিংস শুধু Owner দেখতে পারবেন।")
        if action == "ot":
            key = arg
            if key not in ("zip_ai_upload_enabled", "zip_ai_filename_enabled"):
                return
            current = get_setting(key, "1") or "1"
            set_setting(key, "0" if current == "1" else "1")
        ai_on = (get_setting("zip_ai_upload_enabled", "1") or "1") == "1"
        name_on = (get_setting("zip_ai_filename_enabled", "1") or "1") == "1"
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [_btn(("✅ " if ai_on else "⛔ ") + "ZIP আপলোডে AI নাম/ক্যাপশন অপশন", "ms:ot:zip_ai_upload_enabled")],
            [_btn(("✅ " if name_on else "⛔ ") + "AI দিয়ে ZIP ফাইলের নাম তৈরি", "ms:ot:zip_ai_filename_enabled")],
            [_btn("⬅️ মেনু সেটিংস", "ms:home")],
        ])
        return await _edit(query, "👑 Owner গোপন সেটিংস\n\nএই অংশ শুধু মূল Owner দেখতে ও পরিবর্তন করতে পারবেন।\n"
                           "সহ-অ্যাডমিনদের মেনুতে এই অপশন দেখানো হয় না।", kb)
    _clear_waiting(uid)
    if action == "s" and arg in dict(botset.SECTIONS) and not (is_owner(uid) or has_section_permission(uid, arg)):
        return await query.message.answer("⛔ এই বিভাগের অনুমতি আপনার নেই।")
    if action in ("t", "c", "i", "d"):
        protected = botset.BY_KEY.get(arg)
        if protected and not (is_owner(uid) or has_section_permission(uid, protected.section)):
            return await query.message.answer("⛔ এই সেটিংস ব্যবহারের অনুমতি আপনার নেই।")
    if action == "x":
        try:
            _sec = ACTIONS[int(arg)][0]
        except (ValueError, IndexError):
            _sec = None
        if _sec and not (is_owner(uid) or has_section_permission(uid, _sec)):
            return await query.message.answer("⛔ এই কাজের অনুমতি আপনার নেই।")
    if action == "search":
        _waiting[uid] = ("search",)
        return await query.message.answer("🔎 যে সেটিংস খুঁজছেন তার নাম/কিওয়ার্ড লিখুন।\nউদাহরণ: AI, payment, group, backup", reply_markup=_language_shortcut())
    if action == "lang":
        current = get_setting("ai_reply_language", "bn") or "bn"
        label = "English" if current == "en" else "বাংলা"
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [_btn(("✅ " if current == "bn" else "") + "বাংলা (Bangla)", "ms:setlang:bn")],
            [_btn(("✅ " if current == "en" else "") + "English", "ms:setlang:en")],
            [_btn("⬅️ মেনু সেটিংস", "ms:home")],
        ])
        return await query.message.answer(f"বর্তমান Reply Language: {label}\nযে ভাষায় বটের উত্তর চান সেটি নির্বাচন করুন:", reply_markup=kb)
    if action == "setlang":
        if arg not in ("bn", "en"):
            return
        set_setting("ai_reply_language", arg)
        note = await _language_changed(bot, uid, arg)
        if note:
            return await query.message.answer(note, reply_markup=_language_shortcut())
        return await query.message.answer("✅ Reply Language: বাংলা\nবটের সব মেনু, অ্যাডমিন প্যানেল, বোতাম ও AI উত্তর এখন বাংলায়।", reply_markup=_language_shortcut())
    if action == "memask":
        if not is_owner(uid):
            return await query.message.answer("⛔ AI Memory নিয়ন্ত্রণ শুধু Owner করতে পারবেন।")
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [_btn("✅ মেমোরি পরিষ্কার করুন", "ms:memclear"), _btn("❌ বাতিল", "ms:s:ai")],
            [_btn("🌐 Reply Language বদলান", "ms:lang")],
        ])
        return await query.message.answer("শুধু AI-এর কথোপকথনের মেমোরি মুছবে। গ্রাহক, অর্ডার, পণ্য, পেমেন্ট বা অন্য ডেটা মুছবে না। নিশ্চিত?", reply_markup=kb)
    if action == "memclear":
        if not is_owner(uid):
            return await query.message.answer("⛔ AI Memory নিয়ন্ত্রণ শুধু Owner করতে পারবেন।")
        from ai_brain import clear_persona_memory
        clear_persona_memory()
        return await query.message.answer("✅ AI কথোপকথনের মেমোরি পরিষ্কার করা হয়েছে। গ্রাহক, অর্ডার, পণ্য ও পেমেন্টের ডেটা অক্ষত আছে।", reply_markup=_language_shortcut("ms:s:ai"))
    if action == "home":
        text, markup = home_view(is_owner(uid), uid)
        return await _edit(query, text, markup)
    if action == "s":
        if arg not in dict(botset.SECTIONS):
            return
        text, markup = section_view(arg, is_owner(uid), uid)
        return await _edit(query, text, markup)
    if action == "all":
        if not is_owner(uid):
            return await query.message.answer("⛔ সম্পূর্ণ সেটিংস তালিকা শুধু Owner দেখতে পারবেন।")
        for chunk in all_text():
            await query.message.answer("📋 সব সেটিং" + chunk, reply_markup=_language_shortcut())
        return
    if action == "help":
        from panel import HELP
        return await query.message.answer(HELP, reply_markup=_language_shortcut())
    if action == "d":
        item = botset.BY_KEY.get(arg)
        if not item or item.key not in botset.DELETABLE:
            return
        botset.save(item.key, "")
        _after_change(item.key)
        text, markup = section_view(item.section, is_owner(uid), uid)
        return await _edit(query, text, markup)
    if action in ("t", "c", "i", "d") and arg in OWNER_ONLY_SETTING_KEYS and not is_owner(uid):
        return await query.message.answer("⛔ এই সেটিংস শুধু Owner পরিবর্তন করতে পারবেন।")
    if action in ("t", "c", "i"):
        item = botset.BY_KEY.get(arg)
        if not item:
            return
        if action == "t":
            botset.save(item.key, botset.OFF if botset.get_bool(item.key) else botset.ON)
            _after_change(item.key)
        elif action == "c":
            values = [v for v, _ in item.choices]
            now = botset.get(item.key)
            nxt = values[(values.index(now) + 1) % len(values)] if now in values else values[0]
            botset.save(item.key, nxt)
            _after_change(item.key)
            if item.key == "ai_reply_language":
                note = await _language_changed(bot, uid, nxt)
                if note:
                    await query.message.answer(note)
        else:
            return await _ask_value(query, item)
        text, markup = section_view(item.section, is_owner(uid), uid)
        return await _edit(query, text, markup)
    if action == "x":
        try:
            sec, label, kind, value, prompt = ACTIONS[int(arg)]
        except (ValueError, IndexError):
            return
        if kind == "info":
            return await query.message.answer(f"{label}\n\n{prompt}", reply_markup=_language_shortcut())
        if kind == "cmd":
            ok = await run_command(bot, query.message.chat, query.from_user, value, reply_id=query.message.message_id)
            if not ok:
                await query.message.answer(f"কমান্ডটি হাতে লিখুন: {value}")
            return
        if kind == "ask":
            _waiting[uid] = ("cmd", value, prompt)
            return await query.message.answer(f"{label}\n{prompt}\n\nবাতিল করতে /settings", reply_markup=_language_shortcut())


async def _ask_value(query: CallbackQuery, item):
    _waiting[query.from_user.id] = ("set", item.key)
    lines = [f"✏️ {item.label}", f"এখন: {botset.display(item)}"]
    if item.key == "ai_persona_name":
        lines.extend([
            "Telegram থেকেই নতুন AI নাম লিখে পাঠান।",
            "নামটি ১–৬০ অক্ষরের হতে পারে; বাংলা বা English দুটোই চলবে।",
            "সেভ হলে পরবর্তী AI উত্তর থেকেই নতুন নাম ব্যবহার হবে এবং বট Restart হলেও থাকবে।",
            "এটি AI-এর কথোপকথনের নাম; Telegram bot-এর @username বা BotFather-এর নাম বদলায় না।",
        ])
    elif item.help:
        lines.append(item.help)
    if item.kind in ("int", "float"):
        lines.append(f"সংখ্যা লিখুন ({item.lo:g}–{item.hi:g})।")
    if item.key == "react_emojis":
        lines.append("অনুমোদিত ইমোজি: " + " ".join(botset.ALLOWED_REACTIONS))
    if item.kind == "text" and item.key not in ("react_emojis",):
        lines.append("ফাঁকা করতে - লিখুন।")
    lines.append("\nনতুন মান লিখে পাঠান। বাতিল করতে /settings")
    await query.message.answer("\n".join(lines), reply_markup=_language_shortcut())


def _blocked_by_other_wizard(uid: int) -> bool:
    """ZIP/পাসওয়ার্ড মেনু (admin_menu) অপেক্ষায় থাকলে তার লেখা আমরা নিই না; তাতে পাসওয়ার্ড সেটিংয়ে ঢুকবে না।"""
    try:
        import admin_menu
        return bool(admin_menu._waiting.get(uid))
    except Exception:
        return False


def _is_waiting_text(message: Message) -> bool:
    uid = message.from_user.id
    if uid not in _waiting or not message.text or message.text.startswith("/"):
        return False
    if _blocked_by_other_wizard(uid):
        _waiting.pop(uid, None)
        return False
    return True


@router.message(F.text, ADMIN, PRIVATE, _is_waiting_text)
async def take_input(message: Message, bot: Bot):
    uid = message.from_user.id
    state = _waiting[uid]
    if state[0] == "search":
        _waiting.pop(uid, None)
        term = message.text.strip().casefold()
        matches = []
        for item in botset.SETTINGS:
            if not (is_owner(uid) or has_section_permission(uid, item.section)):
                continue
            if not is_owner(uid) and item.key in OWNER_ONLY_SETTING_KEYS:
                continue
            section_name = dict(botset.SECTIONS).get(item.section, "")
            if term in item.label.casefold() or term in item.key.casefold() or term in section_name.casefold() or term in item.help.casefold():
                matches.append(item)
        if not matches:
            return await message.answer("কোনো অনুমোদিত সেটিংস মেলেনি। আবার /settings → 🔎 সেটিংস খুঁজুন চেষ্টা করুন।")
        rows = [[_btn(f"{item.label[:38]} · {item.section}", f"ms:s:{item.section}")] for item in matches[:25]]
        rows.append([_btn("⬅️ মেনু সেটিংস", "ms:home")])
        return await message.answer(f"🔎 '{message.text.strip()}' — {len(matches)}টি ফলাফল", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    if state[0] == "cmd":
        _waiting.pop(uid, None)
        value = message.text.strip()

        # /ai_master is a one-word On/Off setting. Do not feed a synthetic
        # Message into ai_control.master_control: its reply() would target a
        # message_id that Telegram never received, causing
        # "message to be replied not found". Update the setting directly and
        # answer the real admin message instead.
        if state[1] == "/ai_master":
            normalized = value.casefold()
            if normalized not in {"on", "off"}:
                current = get_setting("ai_master_on", "1") == "1"
                return await message.answer(
                    f"❌ শুধু On অথবা Off লিখুন।\\nবর্তমান AI Master: "
                    f"{'চালু' if current else 'বন্ধ'}"
                )
            set_setting("ai_master_on", "1" if normalized == "on" else "0")
            return await message.answer(
                f"✅ পুরো AI সিস্টেম {'চালু' if normalized == 'on' else 'বন্ধ'} হয়েছে।"
            )

        cmd = f"{state[1]} {value}"
        if not await run_command(bot, message.chat, message.from_user, cmd, reply_id=message.message_id):
            await message.answer(f"কমান্ডটি হাতে লিখুন: {cmd}")
        return
    item = botset.BY_KEY.get(state[1])
    if not item:
        _waiting.pop(uid, None)
        return
    ok, value, note = botset.parse(item, message.text)
    if not ok:  # ভুল হলে আবার লেখার সুযোগ; বাতিল করতে /settings
        return await message.answer(f"❌ {note}\nআবার লিখুন, বা বাতিল করতে /settings")
    _waiting.pop(uid, None)
    botset.save(item.key, value)
    _after_change(item.key)
    if item.secret:  # গোপন কী চ্যাটে পড়ে না থাকুক
        try:
            await message.delete()
        except TelegramAPIError:
            pass
    text, markup = section_view(item.section, is_owner(uid), uid)
    success = (f"✅ AI-এর নাম সফলভাবে পরিবর্তন করা হয়েছে: {botset.display(item)}"
               if item.key == "ai_persona_name"
               else f"✅ সেভ হয়েছে: {item.label} = {botset.display(item)}")
    await message.answer(success + (f"\n⚠️ {note}" if note else "")
                         + "\n\n" + text, reply_markup=markup)
