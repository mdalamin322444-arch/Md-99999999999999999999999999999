import asyncio
import importlib
import logging
import os

import sys
from pathlib import Path

# Three-Key Setup Wizard: .env/Environment-এ BOT_TOKEN না থাকলে এবং টার্মিনাল থাকলে সরাসরি জিজ্ঞেস করে
if not (os.getenv("BOT_TOKEN") or (Path(__file__).with_name(".env")).exists()) and sys.stdin.isatty():
    import setup_wizard
    if setup_wizard.main() != 0:
        raise SystemExit(1)

import autorestore

autorestore.run()  # ফাঁকা/নতুন ডাটাবেস হলে টেলিগ্রামে পিন করা ব্যাকআপ থেকে সব ডাটা ফেরত আনে (db খোলার আগে)

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.types import ErrorEvent

import botset
import commands
import i18n
import menu_settings
from config import config
from admin import admin_log
from db import db, rename_old_combos, seed_default_products, get_setting


MODULES = (
    "moderation", "social", "target_manager", "voice_ai", "ai_metering", "emergency_control", "menu_settings", "service", "publisher", "autopost", "promo", "footer", "panel", "welcome", "tools",
    "upload_wizard", "catalog", "feedback", "about", "faq", "commerce", "ai", "ai_control", "ai_persona", "ai_agent_settings", "admin_menu", "shop_extra", "autopay", "user_lang", "pay_timeout", "admins", "datawipe", "premium_features", "ops_center",
)


async def health(request):
    try:
        db.execute("SELECT 1 FROM settings LIMIT 1")
    except Exception:
        return web.Response(status=503, text="DB ERROR")
    return web.Response(text="OK")


async def start_web_server(bot):
    # কিছু হোস্টিং Web Service-এর জন্য HTTP port চায়; এটি ২৪/৭ uptime নিশ্চিত করে না।
    app = web.Application()
    app.router.add_get("/", lambda request: web.Response(text="OK"))
    app.router.add_get("/health", health)
    from autopay import webhook
    app.router.add_post("/sms/{key}", webhook(bot))
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT") or 10000)).start()
    return runner


async def supervise(name: str, job, bot: Bot):
    """ব্যাকগ্রাউন্ড কাজ কোনো কারণে থেমে গেলে লগ করে আবার চালু করে।"""
    while True:
        try:
            await job(bot)
            return
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logging.exception("ব্যাকগ্রাউন্ড কাজ থেমে গেছে: %s", name)
            await admin_log(bot, f"⚠️ {name}: {type(e).__name__}: {e}\n৩০ সেকেন্ড পর আবার চালু হবে।")
            await asyncio.sleep(30)


async def main():
    logging.basicConfig(level=logging.INFO)
    seed_default_products()  # প্রথমবার: ৩টি কম্বো প্যাক নিজে থেকে যোগ হয়
    rename_old_combos()
    bot, dp = Bot(config.bot_token), Dispatcher()
    dp.update.outer_middleware(__import__("user_lang").UserContextMiddleware())  # প্রতিজনের নিজের ভাষার জন্য
    from permissions import PermissionMiddleware
    dp.message.outer_middleware(PermissionMiddleware())
    dp.callback_query.outer_middleware(PermissionMiddleware())
    bot.session.middleware(i18n.TranslateMiddleware())  # ভাষা English হলে বটের সব মেসেজ/বোতাম English-এ যায়
    runner = await start_web_server(bot)
    modules = [importlib.import_module(name) for name in MODULES]
    modules.sort(key=lambda m: getattr(m, "PRIORITY", 50))
    botset.apply_all()  # মেনুতে বদলানো সেটিং চালুর সময়ই বসে
    menu_settings.dp = dp  # মেনুর কাজের বোতাম কমান্ড চালাতে এটি লাগে
    tasks = []
    for module in modules:
        dp.include_router(module.router)
        if hasattr(module, "background"):  # ঐচ্ছিক ব্যাকগ্রাউন্ড কাজ
            tasks.append(asyncio.create_task(supervise(module.__name__, module.background, bot)))

    @dp.errors()
    async def on_error(event: ErrorEvent):
        logging.error("হ্যান্ডলার ত্রুটি", exc_info=event.exception)
        await admin_log(bot, f"⚠️ ত্রুটি: {type(event.exception).__name__}: {event.exception}")

    try:
        me = await bot.get_me()  # টোকেন ভুল হলে এখানেই পরিষ্কার ত্রুটি
        logging.info("বট চালু: @%s", me.username)
        await bot.delete_webhook(drop_pending_updates=False)  # আগে ওয়েবহুক থাকলে পোলিং আটকায়
        await commands.apply(bot)  # সাধারণ + অ্যাডমিন কমান্ড-মেনু (বর্তমান ভাষায়)
        await admin_log(bot, f"✅ বট চালু হয়েছে (@{me.username})। মেনু: /panel · পরীক্ষা: /check")
        if os.getenv("RESTORED_FROM_BACKUP") is not None:
            await admin_log(bot, "♻️ নতুন করে চালু হলেও আগের সব ডাটা (সেটিং, এআই কী, অ্যাডমিন, পণ্য, অর্ডার) ফিরে এসেছে।")
        try:  # গ্রুপে রিপ্লাই না আসার দুটি সাধারণ কারণ আগেই জানিয়ে দিই
            import ai_brain
            if not ai_brain.ai_available():
                await admin_log(bot, "ℹ️ কোনো এআই কী সেট নেই, তাই বট শুধু ছোট তৈরি উত্তর দিচ্ছে। "
                                     "/settings → 🤖 এআই থেকে কী দিন (Gemini / Groq / OpenAI)। পরীক্ষা: /aitest")
            if getattr(me, "can_read_all_group_messages", None) is False:
                await admin_log(bot, "⚠️ বটের Group Privacy চালু, তাই বট গ্রুপের সব মেসেজ দেখতে পায় না। "
                                     "বটকে গ্রুপের অ্যাডমিন করুন (তাহলে সব দেখবে), অথবা @BotFather → Bot Settings → Group Privacy → Turn off।")
        except Exception:
            logging.exception("শুরুর পরীক্ষা ব্যর্থ")
        if os.getenv("RENDER") and not os.getenv("DB_PATH"):  # Render-এ ডিস্ক ছাড়া রিস্টার্টে অর্ডার/পেমেন্ট মুছে যায়
            await admin_log(bot, "⚠️ সতর্কতা: DB_PATH সেট নেই। Render-এ Persistent Disk (/data) ও DB_PATH=/data/bot.db না দিলে "
                                 "বট রিস্টার্ট হলে অর্ডার ও পেমেন্টের তথ্য হারাবে।")
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        try:  # বন্ধ হওয়ার আগে শেষবার ব্যাকআপ, যেন নতুন deploy/রিস্টার্টে কিছু না হারায়
            from shop_extra import send_backup
            if get_setting("backup_on", "1") == "1":
                await asyncio.wait_for(send_backup(bot), 20)
        except Exception:
            logging.exception("বন্ধ হওয়ার আগের ব্যাকআপ পাঠানো যায়নি")
        for task in tasks:
            task.cancel()
        await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
