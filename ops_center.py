"""V20 Ops Center — নিরীক্ষণ, ত্রুটি-লগ, ডাটাবেস পরীক্ষা/মাইগ্রেশন, সেলস রিপোর্ট,
প্রিসেট আপডেট নোটিফিকেশন, AI Regenerate, Test Mode ও আপডেট-চেক।

শুধু Owner/Admin ব্যবহার করতে পারবে (permissions.py-র নিয়ম মেনে)। পুরোনো কোনো টেবিল/ফিচার বদলানো হয়নি;
শুধু নতুন টেবিল যোগ হয়েছে (additive)।
"""
import asyncio
import logging
import os
import shutil
import sqlite3
import time
from datetime import datetime
from pathlib import Path

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from admins import ADMIN_IDS, is_owner
from config import config
from db import DB_PATH, db, get_setting, set_setting

router = Router()
PRIORITY = 60
STARTED = time.time()
ROOT = Path(__file__).resolve().parent
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip() if (ROOT / "VERSION").exists() else "20.0"

# ---------------------------------------------------------------- schema + migrations
OPS_SCHEMA = """
CREATE TABLE IF NOT EXISTS error_log(
    id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL NOT NULL, level TEXT NOT NULL,
    source TEXT DEFAULT '', message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_error_log_created ON error_log(created);
CREATE TABLE IF NOT EXISTS schema_migrations(
    version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS preset_notice_log(
    id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER NOT NULL, sent INTEGER NOT NULL,
    failed INTEGER NOT NULL, created REAL NOT NULL
);
"""
db.executescript(OPS_SCHEMA)


def reapply() -> list:
    """Restore-এর পরে পুরোনো ব্যাকআপে নতুন টেবিল/কলাম না থাকলে যোগ করে (পুরোনো ডেটা অক্ষত)।"""
    db.executescript(OPS_SCHEMA)
    return run_migrations()


def _has_col(table: str, col: str) -> bool:
    return any(r[1] == col for r in db.execute(f"PRAGMA table_info({table})").fetchall())


def _m1_sales_count():
    if not _has_col("shop_products", "sales_count"):
        db.execute("ALTER TABLE shop_products ADD COLUMN sales_count INTEGER NOT NULL DEFAULT 0")
    # পুরোনো Approved অর্ডার থেকে শুরুর মান হিসাব (শুধু একবার)
    db.execute("""UPDATE shop_products SET sales_count=(SELECT COUNT(*) FROM shop_orders o
                  WHERE o.product_id=shop_products.id AND o.payment_status='Approved')""")


def _m2_usage_columns():
    for col, ddl in (("exact", "INTEGER NOT NULL DEFAULT 0"),):
        if not _has_col("ai_metering", col):
            db.execute(f"ALTER TABLE ai_metering ADD COLUMN {col} {ddl}")


MIGRATIONS = ((1, "products.sales_count", _m1_sales_count), (2, "ai_metering.exact", _m2_usage_columns))


def safe_backup(tag: str = "pre-migration") -> str:
    """মাইগ্রেশন/রিস্টোরের আগে বিদ্যমান ডাটাবেসের কপি রাখে। :memory: হলে বাদ।"""
    if str(DB_PATH) == ":memory:" or not Path(DB_PATH).exists():
        return ""
    folder = Path(DB_PATH).resolve().parent / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{Path(DB_PATH).stem}-{tag}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
    src = sqlite3.connect(DB_PATH)
    try:
        dst = sqlite3.connect(str(target))
        with dst:
            src.backup(dst)
        dst.close()
    finally:
        src.close()
    return str(target)


def run_migrations() -> list:
    done = {r[0] for r in db.execute("SELECT version FROM schema_migrations").fetchall()}
    todo = [m for m in MIGRATIONS if m[0] not in done]
    applied = []
    if todo:
        try:
            safe_backup("pre-migration")
        except Exception:
            logging.exception("মাইগ্রেশনের আগের ব্যাকআপ ব্যর্থ")
    for version, name, fn in todo:
        try:
            fn()
            db.execute("INSERT OR IGNORE INTO schema_migrations(version,name,applied) VALUES(?,?,?)", (version, name, time.time()))
            applied.append(name)
        except Exception:
            logging.exception("মাইগ্রেশন ব্যর্থ: %s", name)
    return applied


APPLIED_NOW = run_migrations()


# ---------------------------------------------------------------- error log handler
class DBErrorHandler(logging.Handler):
    def emit(self, record):
        try:
            if record.levelno < logging.ERROR:
                return
            msg = record.getMessage()
            if record.exc_info:
                msg += " | " + "".join(repr(record.exc_info[1]))
            db.execute("INSERT INTO error_log(created,level,source,message) VALUES(?,?,?,?)",
                       (time.time(), record.levelname, record.name, msg[:1500]))
            db.execute("DELETE FROM error_log WHERE id NOT IN (SELECT id FROM error_log ORDER BY id DESC LIMIT 1000)")
        except Exception:
            pass  # লগ লেখা ব্যর্থ হলে বট যেন না থামে


if not any(isinstance(h, DBErrorHandler) for h in logging.getLogger().handlers):
    logging.getLogger().addHandler(DBErrorHandler())


# ---------------------------------------------------------------- helpers
def _is_admin(m: Message) -> bool:
    return bool(m.from_user and m.from_user.id in ADMIN_IDS)


def _fmt_dur(sec: float) -> str:
    sec = int(sec)
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    return f"{d}d {h}h {r // 60}m"


def system_stats() -> dict:
    """CPU/RAM/ডিস্ক। psutil থাকলে সেটা, না থাকলে (যেমন Termux) /proc ও os.* দিয়ে।"""
    out = {"cpu": None, "ram_used": None, "ram_total": None, "disk_used": None, "disk_total": None, "load": None}
    try:
        import psutil
        out["cpu"] = psutil.cpu_percent(interval=0.3)
        vm = psutil.virtual_memory()
        out["ram_used"], out["ram_total"] = vm.used, vm.total
    except Exception:
        try:
            out["load"] = os.getloadavg()[0]
        except Exception:
            pass
        try:
            info = {}
            for line in Path("/proc/meminfo").read_text().splitlines():
                k, v = line.split(":", 1)
                info[k] = int(v.split()[0]) * 1024
            out["ram_total"] = info.get("MemTotal")
            out["ram_used"] = info["MemTotal"] - info.get("MemAvailable", info.get("MemFree", 0))
        except Exception:
            pass
    try:
        du = shutil.disk_usage(Path(DB_PATH).resolve().parent if str(DB_PATH) != ":memory:" else ROOT)
        out["disk_used"], out["disk_total"] = du.used, du.total
    except Exception:
        pass
    return out


def _gb(v):
    return "N/A" if v is None else f"{v / 1024 ** 3:.2f} GB"


def db_integrity() -> str:
    try:
        return db.execute("PRAGMA integrity_check").fetchone()[0]
    except Exception as exc:
        return f"ত্রুটি: {exc}"


def monitor_text() -> str:
    s = system_stats()
    cpu = f"{s['cpu']:.1f}%" if s["cpu"] is not None else (f"load {s['load']:.2f}" if s["load"] is not None else "N/A")
    ram = "N/A" if s["ram_total"] is None else f"{_gb(s['ram_used'])} / {_gb(s['ram_total'])}"
    disk = "N/A" if s["disk_total"] is None else f"{_gb(s['disk_used'])} / {_gb(s['disk_total'])}"
    dbsize = Path(DB_PATH).stat().st_size / 1024 ** 2 if str(DB_PATH) != ":memory:" and Path(DB_PATH).exists() else 0
    errs = db.execute("SELECT COUNT(*) FROM error_log WHERE created>?", (time.time() - 86400,)).fetchone()[0]
    try:
        import ai_brain
        providers = ", ".join(ai_brain.configured_providers()) or "কোনোটি নয় (লোকাল উত্তর)"
    except Exception:
        providers = "N/A"
    since = time.time() - 86400
    ai_calls = db.execute("SELECT COUNT(*) FROM ai_metering WHERE created>?", (since,)).fetchone()[0]
    q = db.execute("SELECT COUNT(*) FROM target_schedules WHERE enabled=1").fetchone()[0]
    chats = db.execute("SELECT COUNT(*) FROM managed_chats WHERE enabled=1").fetchone()[0]
    stop = "🛑 চালু" if get_setting("emergency_stop", "0") == "1" else "✅ বন্ধ"
    test = "🧪 চালু" if get_setting("test_mode", "0") == "1" else "বন্ধ"
    return (f"🖥 Server & Bot Monitor (v{VERSION})\n"
            f"Uptime: {_fmt_dur(time.time() - STARTED)}\nCPU: {cpu}\nRAM: {ram}\nDisk: {disk}\n"
            f"Database: {dbsize:.2f} MB · integrity: {db_integrity()}\n"
            f"AI Providers: {providers} · ২৪ঘণ্টায় AI কল: {ai_calls}\n"
            f"সক্রিয় Group/Channel: {chats} · সক্রিয় Schedule: {q}\n"
            f"২৪ঘণ্টায় Error: {errs}\nEmergency Stop: {stop} · Test Mode: {test}")


# ---------------------------------------------------------------- commands
@router.message(Command("monitor"))
async def monitor(message: Message):
    if not _is_admin(message):
        return
    await message.answer(monitor_text())


@router.message(Command("errors"))
async def errors(message: Message, command: CommandObject):
    if not _is_admin(message):
        return
    if (command.args or "").strip().lower() == "clear":
        if not is_owner(message.from_user.id):
            return await message.answer("❌ শুধু Owner মুছতে পারবে।")
        db.execute("DELETE FROM error_log")
        return await message.answer("✅ Error Log পরিষ্কার হয়েছে।")
    rows = db.execute("SELECT created,source,message FROM error_log ORDER BY id DESC LIMIT 12").fetchall()
    if not rows:
        return await message.answer("✅ কোনো Error লগ নেই।")
    await message.answer("🚨 সর্বশেষ Error:\n" + "\n".join(
        f"{datetime.fromtimestamp(t).strftime('%m-%d %H:%M')} · {s} · {m[:160]}" for t, s, m in rows)[:3900]
        + "\n\nমুছতে (Owner): /errors clear")


@router.message(Command("dbcheck"))
async def dbcheck(message: Message):
    if not _is_admin(message):
        return
    mig = db.execute("SELECT version,name FROM schema_migrations ORDER BY version").fetchall()
    tables = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
    key_tables = ("users", "shop_orders", "shop_payments", "shop_products", "shop_profiles", "managed_chats")
    counts = []
    for t in key_tables:
        try:
            counts.append(f"{t}: {db.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]}")
        except Exception:
            counts.append(f"{t}: ❌ টেবিল নেই")
    fk = db.execute("PRAGMA foreign_key_check").fetchall()
    await message.answer("🗄 Database Check\n"
                         f"Integrity: {db_integrity()}\nForeign-key সমস্যা: {len(fk)}\n"
                         f"মোট টেবিল: {len(tables)}\nMigration: " + (", ".join(f"v{v}:{n}" for v, n in mig) or "নেই")
                         + "\n" + "\n".join(counts))


@router.message(Command("sales_report"))
async def sales_report(message: Message, command: CommandObject):
    if not _is_admin(message):
        return
    mode = (command.args or "daily").strip().lower()
    if mode not in {"daily", "monthly"}:
        return await message.answer("ব্যবহার: /sales_report daily  অথবা  /sales_report monthly")
    fmt, span = ("%Y-%m-%d", 14) if mode == "daily" else ("%Y-%m", 12)
    # তারিখ সার্ভারের নয়, বটের TIMEZONE (ডিফল্ট Asia/Dhaka) অনুযায়ী ভাগ হয়; Render-এর UTC সার্ভারেও দিন-মাস ঠিক থাকে
    buckets = {}
    for created, amount in db.execute("SELECT created,amount FROM shop_orders WHERE payment_status='Approved'").fetchall():
        key = datetime.fromtimestamp(float(created or 0), config.tz).strftime(fmt)
        n, a_ = buckets.get(key, (0, 0.0))
        buckets[key] = (n + 1, a_ + float(amount or 0))
    rows = [(k, v[0], v[1]) for k, v in sorted(buckets.items(), reverse=True)[:span]]
    if not rows:
        return await message.answer("এখনো কোনো Approved বিক্রি নেই।")
    total_n = sum(r[1] for r in rows)
    total_a = sum(r[2] for r in rows)
    lines = [f"📈 {'দৈনিক' if mode == 'daily' else 'মাসিক'} Sales Report (Approved শুধু)"]
    lines += [f"{d} · {n} অর্ডার · ৳{a:,.2f}" for d, n, a in rows]
    lines.append(f"\nমোট: {total_n} অর্ডার · ৳{total_a:,.2f}")
    await message.answer("\n".join(lines))


@router.message(Command("preset_sales"))
async def preset_sales(message: Message):
    if not _is_admin(message):
        return
    rows = db.execute("""SELECT p.id,p.name,p.price,p.is_free,
        (SELECT COUNT(*) FROM shop_orders o WHERE o.product_id=p.id AND o.payment_status='Approved')
        FROM shop_products p ORDER BY 5 DESC, p.id LIMIT 40""").fetchall()
    if not rows:
        return await message.answer("কোনো প্রিসেট নেই।")
    await message.answer("🏷 Preset Sales Count\n" + "\n".join(
        f"#{i} {n[:28]} · {'Free' if f else 'Premium ৳%g' % pr} · বিক্রি {c}" for i, n, pr, f, c in rows)[:3900])


@router.message(Command("notify_update"))
async def notify_update(message: Message, command: CommandObject):
    """/notify_update PRODUCT_ID আপডেটের বার্তা — আগে কিনেছে (Approved) এমন ক্রেতাদের জানায়।"""
    if not _is_admin(message):
        return
    parts = (command.args or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[0].isdigit():
        return await message.answer("ব্যবহার: /notify_update PRODUCT_ID আপডেটের বার্তা")
    pid, text = int(parts[0]), parts[1].strip()[:900]
    prod = db.execute("SELECT name FROM shop_products WHERE id=?", (pid,)).fetchone()
    if not prod:
        return await message.answer("❌ প্রিসেট পাওয়া যায়নি।")
    buyers = [r[0] for r in db.execute(
        "SELECT DISTINCT user_id FROM shop_orders WHERE product_id=? AND payment_status='Approved'", (pid,)).fetchall()]
    if not buyers:
        return await message.answer("এই প্রিসেটের কোনো Approved ক্রেতা নেই।")
    ok = fail = 0
    for uid in buyers:
        try:
            await message.bot.send_message(uid, f"🔔 {prod[0]} আপডেট\n\n{text}\n\nনতুন ফাইল পেতে /download ব্যবহার করুন।")
            ok += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.05)
    db.execute("INSERT INTO preset_notice_log(product_id,sent,failed,created) VALUES(?,?,?,?)", (pid, ok, fail, time.time()))
    await message.answer(f"✅ আপডেট নোটিফিকেশন শেষ। সফল: {ok} · ব্যর্থ: {fail} (ব্যর্থ = ইউজার বট ব্লক করেছে)")


@router.message(Command("regen"))
async def regen(message: Message):
    """এই চ্যাটের শেষ প্রশ্নের উত্তর আবার নতুন করে তৈরি করে (AI Response Regenerate)।"""
    if not message.from_user:
        return
    row = db.execute("SELECT content FROM ai_memory WHERE chat_id=? AND role='user' ORDER BY created DESC LIMIT 1",
                     (message.chat.id,)).fetchone()
    if not row:
        return await message.answer("আগের কোনো প্রশ্ন পাওয়া যায়নি।")
    import ai_brain
    ai_brain._history.pop(int(message.chat.id), None)  # আগের উত্তর যেন হুবহু না ঘুরে আসে
    answer = await ai_brain.get_ai_reply_async(message.chat.id, row[0], message.from_user.id)
    await message.answer(("🔄 " + answer)[:4000] if answer else "এখন নতুন উত্তর তৈরি করা যাচ্ছে না।")


@router.message(Command("testmode"))
async def testmode(message: Message, command: CommandObject):
    if not message.from_user or not is_owner(message.from_user.id):
        return
    arg = (command.args or "").strip().lower()
    if arg not in {"on", "off"}:
        cur = get_setting("test_mode", "0")
        return await message.answer(f"Test Mode এখন: {'ON' if cur == '1' else 'OFF'}\nব্যবহার: /testmode on|off\n"
                                    "ON থাকলে Group/Channel Broadcast ও Schedule-এর পোস্ট আসল চ্যাটে না গিয়ে শুধু Owner-এর কাছে যায়।")
    set_setting("test_mode", "1" if arg == "on" else "0")
    await message.answer(f"🧪 Test Mode {'চালু' if arg == 'on' else 'বন্ধ'} হয়েছে।")


@router.message(Command("update_check"))
async def update_check(message: Message):
    if not message.from_user or not is_owner(message.from_user.id):
        return
    await message.answer(await check_update(force=True))


async def check_update(force: bool = False) -> str:
    """UPDATE_CHECK_URL (ঐচ্ছিক) থেকে {"version": "...", "notes": "..."} JSON পড়ে বর্তমান সংস্করণের সাথে মেলায়।"""
    url = (os.getenv("UPDATE_CHECK_URL") or get_setting("update_check_url", "") or "").strip()
    if not url:
        return f"বর্তমান সংস্করণ: v{VERSION}\nUpdate URL সেট নেই (ঐচ্ছিক)। .env-এ UPDATE_CHECK_URL দিলে নতুন সংস্করণ এলে জানানো হবে।"
    import aiohttp
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as s:
            async with s.get(url) as r:
                data = await r.json(content_type=None)
        latest = str(data.get("version", "")).strip()
        if latest and latest != VERSION:
            return f"🆕 নতুন সংস্করণ v{latest} পাওয়া গেছে (আপনার v{VERSION})।\n{str(data.get('notes', ''))[:500]}"
        return f"✅ আপনি সর্বশেষ সংস্করণেই আছেন (v{VERSION})।"
    except Exception as exc:
        return f"❌ আপডেট চেক ব্যর্থ: {str(exc)[:150]}"


# ---------------------------------------------------------------- background: health, auto-recovery, update notice
async def background(bot):
    last_update_notice = ""
    ticks = 0
    while True:
        await asyncio.sleep(300)
        ticks += 1
        try:
            if db_integrity() != "ok":
                for admin_id in {config.admin_id}:
                    await bot.send_message(admin_id, "🚨 ডাটাবেস Integrity সমস্যা ধরা পড়েছে। /dbcheck দেখুন এবং সাম্প্রতিক ব্যাকআপ থেকে /restore করুন।")
            s = system_stats()
            if s["ram_total"] and s["ram_used"] / s["ram_total"] > 0.92 and ticks % 12 == 0:
                await bot.send_message(config.admin_id, "⚠️ সার্ভারের RAM ৯২%-এর বেশি ব্যবহার হচ্ছে। /monitor দেখুন।")
            if ticks % 288 == 1:  # প্রায় দিনে একবার
                msg = await check_update()
                if msg.startswith("🆕") and msg != last_update_notice:
                    last_update_notice = msg
                    await bot.send_message(config.admin_id, msg)
        except Exception:
            logging.exception("ops_center background check ব্যর্থ")
