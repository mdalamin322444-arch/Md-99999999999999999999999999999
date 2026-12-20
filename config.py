import os
import sys
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from filters import parse_chat

load_dotenv()


def _required(name: str) -> str:
    value = (os.getenv(name) or "").strip()
    if not value:
        sys.exit(f"❌ {name} সেট করা নেই। .env ফাইলে (বা হোস্টিংয়ের Environment-এ) {name} দিন।")
    return value


@dataclass(frozen=True)
class Config:
    bot_token: str = _required("BOT_TOKEN")
    admin_id: int = int(_required("ADMIN_ID"))
    channel_id: object = parse_chat(os.getenv("CHANNEL_ID") or "@alamineditz123")  # সংখ্যা বা @ইউজারনেম
    group_id: object = parse_chat(os.getenv("GROUP_ID") or "")  # প্রিসেট-পোস্টের গ্রুপ (ঐচ্ছিক)
    promo_minutes: int = int(os.getenv("PROMO_MINUTES") or 10)
    log_channel_id: object = parse_chat(os.getenv("LOG_CHANNEL_ID"))
    tz: ZoneInfo = ZoneInfo(os.getenv("TIMEZONE") or "Asia/Dhaka")
    allowed_domains: tuple = tuple(
        d.strip().lower() for d in (os.getenv("ALLOWED_DOMAINS") or "youtube.com,youtu.be,t.me").split(",") if d.strip())

    # ধাপে ধাপে মডারেশন: সতর্কতা → মিউট (প্রতি ধাপে দ্বিগুণ সময়) → ব্যান
    mute_after: int = int(os.getenv("MUTE_AFTER") or 3)
    ban_after: int = int(os.getenv("BAN_AFTER") or 5)
    mute_minutes: int = int(os.getenv("MUTE_MINUTES") or 60)
    delete_service: bool = os.getenv("DELETE_SERVICE", "1") != "0"  # join/leave মেসেজ মোছা

    ai_limit: int = int(os.getenv("AI_DAILY_LIMIT") or 50)

    report_hour: int = int(os.getenv("REPORT_HOUR") or 23)

    # অটো-ফুটারের ডিফল্ট লেখা (অ্যাডমিন /setfooter দিয়ে বদলালে সেটাই চলবে)
    footer: str = (os.getenv("POST_FOOTER") or "").replace("\\n", "\n").strip()
    feedback_daily: int = int(os.getenv("FEEDBACK_DAILY_LIMIT") or 5)


config = Config()
