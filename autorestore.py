"""নতুন করে চালু করলেও আগের সব ডাটা ফেরত আনে।

কীভাবে কাজ করে:
- বট প্রতিবার ব্যাকআপ বানিয়ে অ্যাডমিনের ইনবক্সে পাঠায় এবং সেই মেসেজটি পিন করে রাখে (টেলিগ্রামেই থাকে, সার্ভারে নয়)।
- বট নতুন সার্ভারে/ফাঁকা ডাটাবেসে চালু হলে এই ফাইল সবার আগে (ডাটাবেস খোলার আগে) অ্যাডমিনের ইনবক্সের পিন করা ব্যাকআপ
  নামিয়ে বসিয়ে দেয়। তাই সেটিং, এআই কী, অ্যাডমিন তালিকা, পণ্য, অর্ডার, পেমেন্ট সব ফিরে আসে।
- শর্ত: আগের মতোই BOT_TOKEN ও ADMIN_ID দিতে হবে, আর অ্যাডমিনকে আগে বটে /start দেওয়া থাকতে হবে।
- বন্ধ রাখতে চাইলে Environment-এ AUTO_RESTORE=0 দিন।
- "সব ডাটা মুছুন" দিলে একটি চিহ্ন-ফাইল (.cleared) থাকে, যাতে ডাটা নিজে থেকে আবার ফিরে না আসে।
"""
import json
import logging
import os
import sqlite3
import urllib.parse
import urllib.request

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:  # dotenv না থাকলে শুধু সিস্টেমের Environment ধরা হয়
    pass

# ডাটা ফেরত আনার সময় যেগুলো আসল ডাটা বলে গণ্য হয় না (ভেতরের অবস্থা মাত্র)
INTERNAL_KEYS = ("last_backup", "pinned_backup_msg", "promo_next", "promo_seeded")
REAL_QUERIES = (
    "SELECT COUNT(*) FROM users",
    "SELECT COUNT(*) FROM shop_orders",
    "SELECT COUNT(*) FROM shop_payments",
    "SELECT COUNT(*) FROM settings WHERE key NOT IN (%s)" % ",".join("'%s'" % k for k in INTERNAL_KEYS),
)


def real_data_count(scalar) -> int:
    """scalar(sql) -> সংখ্যা বা None; সব কোয়েরির যোগফল (টেবিল না থাকলে ০)।"""
    total = 0
    for sql in REAL_QUERIES:
        try:
            total += int(scalar(sql) or 0)
        except Exception:
            pass
    return total


def marker_path(db_path: str) -> str:
    return db_path + ".cleared"


def _file_has_data(db_path: str) -> bool:
    if not os.path.exists(db_path):
        return False
    try:
        conn = sqlite3.connect(f"file:{urllib.parse.quote(os.path.abspath(db_path))}?mode=ro", uri=True)
    except sqlite3.Error:
        return False
    try:
        return real_data_count(lambda sql: conn.execute(sql).fetchone()[0]) > 0
    finally:
        conn.close()


def _api(token: str, method: str, params: dict):
    data = urllib.parse.urlencode(params).encode()
    with urllib.request.urlopen(urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}", data=data),
                                timeout=30) as resp:
        payload = json.loads(resp.read().decode())
    if not payload.get("ok"):
        raise RuntimeError(payload.get("description", "Telegram API ত্রুটি"))
    return payload["result"]


def run() -> bool:
    """দরকার হলে ব্যাকআপ ফেরত আনে। ফেরত আনলে True।"""
    if os.getenv("AUTO_RESTORE", "1").strip() == "0":
        return False
    db_path = os.getenv("DB_PATH") or "bot.db"
    token = (os.getenv("BOT_TOKEN") or "").strip()
    admin = (os.getenv("ADMIN_ID") or "").strip()
    if db_path == ":memory:" or not token or not admin:
        return False
    if _file_has_data(db_path):
        try:  # নতুন ডাটা এসে গেছে, তাই "মুছে ফেলা" চিহ্নের আর দরকার নেই
            os.remove(marker_path(db_path))
        except OSError:
            pass
        return False
    if os.path.exists(marker_path(db_path)):
        logging.info("সব ডাটা মুছে ফেলার পর নতুন শুরু, তাই আগের ব্যাকআপ ফেরত আনা হলো না")
        return False
    try:
        pinned = (_api(token, "getChat", {"chat_id": admin}) or {}).get("pinned_message") or {}
        doc = pinned.get("document")
        if not doc:
            logging.info("অ্যাডমিনের ইনবক্সে পিন করা ব্যাকআপ নেই; নতুন ডাটাবেস দিয়ে শুরু হচ্ছে")
            return False
        info = _api(token, "getFile", {"file_id": doc["file_id"]})
        with urllib.request.urlopen(f"https://api.telegram.org/file/bot{token}/{info['file_path']}", timeout=120) as resp:
            blob = resp.read()
        parent = os.path.dirname(os.path.abspath(db_path))
        os.makedirs(parent, exist_ok=True)
        tmp = db_path + ".restore.tmp"
        with open(tmp, "wb") as handle:
            handle.write(blob)
        conn = sqlite3.connect(tmp)
        try:
            healthy = conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            ours = conn.execute("SELECT 1 FROM sqlite_master WHERE name='settings'").fetchone()
        finally:
            conn.close()
        if not (healthy and ours):
            os.remove(tmp)
            logging.warning("পিন করা ফাইলটি এই বটের ব্যাকআপ নয়; ফেরত আনা হলো না")
            return False
        for suffix in ("-wal", "-shm"):
            try:
                os.remove(db_path + suffix)
            except OSError:
                pass
        os.replace(tmp, db_path)
        os.environ["RESTORED_FROM_BACKUP"] = str(pinned.get("date", ""))
        logging.warning("♻️ আগের ডাটা ব্যাকআপ থেকে ফিরিয়ে আনা হয়েছে")
        return True
    except Exception as exc:
        logging.warning("অটো-রিস্টোর হয়নি (%s); নতুন ডাটাবেস দিয়ে শুরু হচ্ছে", exc)
        return False
