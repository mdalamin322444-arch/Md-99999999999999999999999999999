"""বটের কমান্ড-তালিকা (Telegram-এর / মেনু)। ভাষা বদলালে i18n স্বয়ংক্রিয়ভাবে বিবরণ অনুবাদ করে।"""
import logging

from aiogram.types import BotCommand, BotCommandScopeChat

from config import config

USER_COMMANDS = (
    ("start", "Max / মেনু"), ("max", "Max Shop"), ("contact", "WhatsApp যোগাযোগ"), ("shop_help", "Admin Shop Help"),
    ("search", "কন্টেন্ট খুঁজুন"), ("feedback", "মতামত পাঠান"),
    ("ask", "এআইকে প্রশ্ন"), ("regen", "🔄 উত্তর আবার তৈরি"), ("faq", "প্রশ্নোত্তর"), ("rules", "নিয়ম"),
    ("preset_search", "Preset খুঁজুন"), ("txid", "Transaction ID জমা"),
    ("download", "কেনা Preset ডাউনলোড"), ("password", "ZIP পাসওয়ার্ড আবার"), ("support", "Support Ticket"),
    ("referral", "Referral Link"), ("promotions", "Promotion Settings"),
    ("about", "বট সম্পর্কে"), ("myid", "আমার আইডি"), ("lang", "ভাষা / Language"),
)

ADMIN_COMMANDS = (
    ("settings", "⚙️ মেনু সেটিংস (সব কিছু)"), ("aitest", "🧪 এআই পরীক্ষা"), ("ai_usage", "📊 AI Usage/Cost"), ("emergency_stop", "🛑 Emergency Stop"), ("emergency_resume", "▶️ Automation Resume"), ("emergency_status", "ℹ️ Automation Status"), ("ai_agents", "🧠 বিশেষজ্ঞ AI নিয়ন্ত্রণ"), ("ai_persona", "🗣️ AI-এর নাম ও পরিচয়"), ("admin", "বোতাম মেনু"),
    ("files", "📁 প্রিসেট ফাইল দেখুন/মুছুন"),
    ("monitor", "🖥 CPU/RAM/Server Monitor"), ("errors", "🚨 Error Log"), ("dbcheck", "🗄 Database Check"),
    ("sales_report", "📈 Daily/Monthly Sales"), ("preset_sales", "🏷 Preset Sales Count"), ("notify_update", "🔔 Preset Update Notice"),
    ("testmode", "🧪 Test Mode"), ("update_check", "🆕 Update Check"), ("panel", "অ্যাডমিন প্যানেল"),
    ("target_add", "গ্রুপ/চ্যানেল যোগ"), ("target_list", "গ্রুপ/চ্যানেল তালিকা"),
    ("target_toggle", "চ্যাট ফিচার চালু/বন্ধ"), ("target_remove", "চ্যাট সরান"),
    ("target_edit", "চ্যাটের নাম বদল"), ("target_enable", "চ্যাট চালু"), ("target_disable", "চ্যাট বন্ধ"),
    ("target_types", "পোস্টের ধরন"), ("target_activity", "চ্যাট Activity Report"),
    ("target_broadcast", "সব চ্যাটে Broadcast"), ("target_schedule", "চ্যাট Schedule তৈরি"),
    ("target_schedules", "Schedule তালিকা"), ("target_schedule_toggle", "Schedule চালু/বন্ধ"), ("target_schedule_delete", "Schedule মুছুন"),
    ("presets", "সব পণ্য"), ("shop_payments", "অপেক্ষমাণ পেমেন্ট"),
    ("shop_help", "Admin কমান্ড"), ("max", "Max Shop"), ("start", "মেনু"),
)


async def apply(bot) -> None:
    """সাধারণ ও অ্যাডমিন কমান্ড-মেনু বসায় (চালুর সময় এবং ভাষা বদলালে)।"""
    from admins import ADMIN_IDS  # দেরিতে import: admins ↔ commands চক্র এড়াতে
    await bot.set_my_commands([BotCommand(command=c, description=d) for c, d in USER_COMMANDS])
    for admin in sorted(ADMIN_IDS):  # মূল ও যোগ করা সব অ্যাডমিনের মেনু
        await apply_admin_scope(bot, admin)


async def apply_admin_scope(bot, user_id: int) -> None:
    try:  # প্রতিটি Admin-এর Telegram command menu তার অনুমতি অনুযায়ী ফিল্টার হয়
        from admins import is_owner, has_section_permission
        from permissions import COMMAND_SECTION, OWNER_ONLY_COMMANDS
        allowed = []
        for command, description in ADMIN_COMMANDS:
            if is_owner(user_id):
                allowed.append((command, description))
                continue
            if command in OWNER_ONLY_COMMANDS:
                continue
            section = COMMAND_SECTION.get(command)
            if section is None or has_section_permission(user_id, section):
                allowed.append((command, description))
        await bot.set_my_commands(
            [BotCommand(command=c, description=d) for c, d in allowed],
            scope=BotCommandScopeChat(chat_id=user_id))
    except Exception:
        logging.warning("অ্যাডমিন মেনু বসানো যায়নি (%s); আগে বটে /start দিন", user_id)


async def clear_admin_scope(bot, user_id: int) -> None:
    try:
        await bot.delete_my_commands(scope=BotCommandScopeChat(chat_id=user_id))
    except Exception:
        logging.info("অ্যাডমিন মেনু সরানো যায়নি: %s", user_id)
