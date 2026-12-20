"""Max Preset Bot add-on: wishlist, recommendations, invoices, CRM, affiliate and cloud backup.
Optional cloud backup uses an S3-compatible bucket when credentials are configured.
"""
import asyncio
import logging
import os
import sqlite3
import tempfile
import time
from datetime import datetime
from pathlib import Path

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message, BufferedInputFile

from admins import ADMIN_IDS
from db import db, DB_PATH

router = Router()
ADMIN = lambda m: m.from_user and m.from_user.id in ADMIN_IDS

# Additive migrations only; existing tables and data remain untouched.
db.executescript("""
CREATE TABLE IF NOT EXISTS shop_wishlist(
 user_id INTEGER NOT NULL, product_id INTEGER NOT NULL, created REAL NOT NULL,
 PRIMARY KEY(user_id,product_id));
CREATE TABLE IF NOT EXISTS shop_abandoned_notices(
 order_id INTEGER PRIMARY KEY, sent REAL NOT NULL);
CREATE TABLE IF NOT EXISTS shop_affiliate_earnings(
 id INTEGER PRIMARY KEY AUTOINCREMENT, referrer_id INTEGER NOT NULL,
 referred_id INTEGER NOT NULL, order_id INTEGER NOT NULL UNIQUE,
 amount REAL NOT NULL, status TEXT NOT NULL DEFAULT 'Pending', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS shop_campaigns(
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, cost REAL NOT NULL DEFAULT 0,
 attributed_revenue REAL NOT NULL DEFAULT 0, created REAL NOT NULL);
""")


def _money(v):
    return f"৳{float(v or 0):,.2f}"


@router.message(Command("wishlist"))
async def wishlist(message: Message, command: CommandObject):
    args = (command.args or "").strip().split()
    uid = message.from_user.id
    if args and args[0].lower() in {"add", "যোগ"}:
        if len(args) < 2 or not args[1].isdigit():
            return await message.answer("ব্যবহার: /wishlist add PRODUCT_ID")
        pid = int(args[1])
        product = db.execute("SELECT name FROM shop_products WHERE id=? AND active=1", (pid,)).fetchone()
        if not product:
            return await message.answer("প্রোডাক্টটি পাওয়া যায়নি।")
        db.execute("INSERT OR IGNORE INTO shop_wishlist(user_id,product_id,created) VALUES(?,?,?)", (uid,pid,time.time()))
        return await message.answer(f"❤️ {product[0]} আপনার Wishlist-এ যোগ হয়েছে।")
    if args and args[0].lower() in {"remove", "del", "বাদ"}:
        if len(args) < 2 or not args[1].isdigit():
            return await message.answer("ব্যবহার: /wishlist remove PRODUCT_ID")
        db.execute("DELETE FROM shop_wishlist WHERE user_id=? AND product_id=?", (uid,int(args[1])))
        return await message.answer("Wishlist আপডেট হয়েছে।")
    rows = db.execute("SELECT p.id,p.name,p.price,p.is_free FROM shop_wishlist w JOIN shop_products p ON p.id=w.product_id WHERE w.user_id=? AND p.active=1 ORDER BY w.created DESC", (uid,)).fetchall()
    if not rows:
        return await message.answer("আপনার Wishlist খালি। যোগ করতে: /wishlist add PRODUCT_ID")
    lines = [f"{pid}. {name} — {'ফ্রি' if free else _money(price)}" for pid,name,price,free in rows]
    await message.answer("❤️ আপনার Wishlist\n" + "\n".join(lines) + "\n\nবাদ দিতে: /wishlist remove PRODUCT_ID")


@router.message(Command("recommend"))
async def recommend(message: Message, command: CommandObject):
    term = (command.args or "").strip()[:60]
    rows = db.execute("""SELECT p.id,p.name,p.category,p.price,p.is_free,COALESCE(AVG(r.rating),0) rating
      FROM shop_products p LEFT JOIN shop_reviews r ON r.product_id=p.id
      WHERE p.active=1 AND (p.is_free=1 OR p.price>0) AND (?='' OR p.category LIKE ? OR p.name LIKE ? OR p.description LIKE ?)
      GROUP BY p.id ORDER BY rating DESC,p.created DESC LIMIT 8""", (term,f"%{term}%",f"%{term}%",f"%{term}%")).fetchall()
    if not rows:
        return await message.answer("এখন সাজেস্ট করার মতো প্রিসেট পাওয়া যায়নি। /preset_search দিয়ে খুঁজুন।")
    lines = [f"{pid}. {name} ({cat}) — {'ফ্রি' if free else _money(price)} · ⭐ {rating:.1f}" for pid,name,cat,price,free,rating in rows]
    await message.answer("✨ আপনার জন্য প্রিসেট সাজেশন\n" + "\n".join(lines) + "\n\nপণ্য দেখতে: /preset_search নাম বা ক্যাটাগরি")


@router.message(Command("invoice"))
async def invoice(message: Message, command: CommandObject):
    code = (command.args or "").strip().upper()
    if not code:
        return await message.answer("ব্যবহার: /invoice ORDER_CODE")
    row = db.execute("""SELECT o.order_code,o.user_id,p.name,o.amount,o.status,o.payment_status,
      o.created,o.delivered_at FROM shop_orders o JOIN shop_products p ON p.id=o.product_id
      WHERE o.order_code=? AND o.user_id=?""", (code,message.from_user.id)).fetchone()
    if not row:
        return await message.answer("এই অর্ডারটি আপনার অ্যাকাউন্টে পাওয়া যায়নি।")
    order,user_id,name,amount,status,payment,created,delivered = row
    invoice_text = ("MAX PRESET BOT — PAYMENT INVOICE\n" + "="*34 + f"\nOrder: {order}\nCustomer Telegram ID: {user_id}\nProduct: {name}\nAmount: {_money(amount)}\nPayment: {payment}\nOrder status: {status}\nCreated: {datetime.fromtimestamp(created).strftime('%Y-%m-%d %H:%M')}\nDelivered: {datetime.fromtimestamp(delivered).strftime('%Y-%m-%d %H:%M') if delivered else 'Pending'}\n\nThis is a system-generated order receipt. It is not proof of payment unless payment status is Approved.\n")
    await message.answer_document(BufferedInputFile(invoice_text.encode(), filename=f"{order}-invoice.txt"), caption=f"🧾 আপনার অর্ডারের রসিদ: {order}")


@router.message(Command("crm"))
async def crm(message: Message, command: CommandObject):
    if not ADMIN(message):
        return
    args = (command.args or "").strip().split()
    if not args or not args[0].isdigit():
        return await message.answer("ব্যবহার: /crm TELEGRAM_USER_ID")
    uid = int(args[0])
    profile = db.execute("SELECT username,full_name,vip_level,points,total_spending,joined FROM shop_profiles WHERE user_id=?", (uid,)).fetchone()
    if not profile:
        return await message.answer("এই ক্রেতার প্রোফাইল পাওয়া যায়নি।")
    orders = db.execute("SELECT COUNT(*),SUM(CASE WHEN payment_status='Approved' THEN 1 ELSE 0 END),COALESCE(SUM(CASE WHEN payment_status='Approved' THEN amount ELSE 0 END),0) FROM shop_orders WHERE user_id=?", (uid,)).fetchone()
    tickets = db.execute("SELECT COUNT(*) FROM shop_tickets WHERE user_id=?", (uid,)).fetchone()[0]
    await message.answer(f"👤 Customer CRM\nনাম: {profile[1]}\nUsername: @{profile[0] or 'N/A'}\nID: {uid}\nVIP: {profile[2]}\nপয়েন্ট: {profile[3]}\nমোট খরচ: {_money(profile[4])}\nঅর্ডার: {orders[0]} · অনুমোদিত: {orders[1]}\nঅনুমোদিত বিক্রি: {_money(orders[2])}\nSupport Ticket: {tickets}")


@router.message(Command("affiliate"))
async def affiliate(message: Message, command: CommandObject):
    args = (command.args or "").strip().split()
    uid = message.from_user.id
    if args and args[0].lower() == "stats":
        invites = db.execute("SELECT COUNT(*) FROM shop_referrals WHERE referrer_id=?", (uid,)).fetchone()[0]
        earned = db.execute("SELECT COALESCE(SUM(amount),0),COUNT(*) FROM shop_affiliate_earnings WHERE referrer_id=?", (uid,)).fetchone()
        return await message.answer(f"🤝 Affiliate রিপোর্ট\nরেফারেল: {invites}\nঅ্যাট্রিবিউটেড বিক্রি: {earned[1]}\nবিক্রির পরিমাণ: {_money(earned[0])}\n\nকমিশন অ্যাডমিনের অনুমোদন ও নীতিমালা অনুযায়ী প্রদানযোগ্য।")
    from aiogram import Bot
    bot = message.bot
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start=ref_{uid}"
    await message.answer(f"🤝 আপনার Affiliate/Referral Link:\n{link}\n\nরিপোর্ট: /affiliate stats")


@router.message(Command("campaign_add"))
async def campaign_add(message: Message, command: CommandObject):
    if not ADMIN(message):
        return
    raw = (command.args or "").split("|",1)
    if len(raw) != 2:
        return await message.answer("ব্যবহার: /campaign_add Campaign Name | Cost")
    try: cost = float(raw[1].strip())
    except ValueError: return await message.answer("Cost সংখ্যা হতে হবে।")
    if cost < 0: return await message.answer("Cost ঋণাত্মক হতে পারবে না।")
    db.execute("INSERT INTO shop_campaigns(name,cost,created) VALUES(?,?,?)", (raw[0].strip()[:100],cost,time.time()))
    await message.answer("Campaign সংরক্ষণ হয়েছে। বিক্রির attribution আলাদাভাবে রেকর্ড করতে হবে; রিপোর্টে এখন খরচ ও ROI-র জন্য প্রস্তুত কাঠামো আছে।")


@router.message(Command("campaign_roi"))
async def campaign_roi(message: Message):
    if not ADMIN(message): return
    rows = db.execute("SELECT id,name,cost,attributed_revenue FROM shop_campaigns ORDER BY id DESC LIMIT 20").fetchall()
    if not rows: return await message.answer("কোনো campaign নেই। /campaign_add Name | Cost")
    lines=[]
    for cid,name,cost,revenue in rows:
        roi=((revenue-cost)/cost*100) if cost else 0
        lines.append(f"#{cid} {name}\nখরচ: {_money(cost)} · নির্ধারিত আয়: {_money(revenue)} · ROI: {roi:.1f}%")
    await message.answer("📈 Campaign ROI\n"+"\n\n".join(lines))


async def cloud_backup(bot):
    """Upload consistent SQLite snapshot to S3-compatible storage; no-op if not configured."""
    bucket = (os.getenv("S3_BUCKET") or "").strip()
    if not bucket: return False
    if DB_PATH == ":memory:":
        logging.warning("Cloud backup skipped: DB_PATH is :memory:")
        return False
    try:
        import boto3
        endpoint = (os.getenv("S3_ENDPOINT_URL") or "").strip() or None
        region = (os.getenv("S3_REGION") or "auto").strip()
        key = (os.getenv("S3_ACCESS_KEY_ID") or "").strip()
        secret = (os.getenv("S3_SECRET_ACCESS_KEY") or "").strip()
        if not key or not secret:
            logging.warning("Cloud backup skipped: S3 credentials missing")
            return False
        source = Path(DB_PATH)
        source.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as td:
            snapshot = Path(td) / "maxbot-backup.sqlite3"
            src = sqlite3.connect(str(source), timeout=20)
            dst = sqlite3.connect(str(snapshot))
            try: src.backup(dst)
            finally: dst.close(); src.close()
            client = boto3.client("s3", endpoint_url=endpoint, region_name=region,
                                  aws_access_key_id=key, aws_secret_access_key=secret)
            prefix = (os.getenv("S3_PREFIX") or "max-preset-bot/").strip("/")
            object_key = f"{prefix + '/' if prefix else ''}backup-{time.strftime('%Y%m%d-%H%M%S')}.sqlite3"
            await asyncio.to_thread(client.upload_file, str(snapshot), bucket, object_key)
        logging.info("Cloud backup uploaded: s3://%s/%s", bucket, object_key)
        return True
    except Exception:
        logging.exception("Cloud backup failed")
        return False


async def cloud_restore_latest():
    """Restore latest S3 snapshot to DB_PATH; restart process immediately after command."""
    bucket = (os.getenv("S3_BUCKET") or "").strip()
    if not bucket or DB_PATH == ":memory:": return False, "ক্লাউড/ডেটাবেস কনফিগারেশন নেই।"
    try:
        import boto3
        client = boto3.client("s3", endpoint_url=(os.getenv("S3_ENDPOINT_URL") or "").strip() or None,
                              region_name=(os.getenv("S3_REGION") or "auto").strip(),
                              aws_access_key_id=(os.getenv("S3_ACCESS_KEY_ID") or "").strip(),
                              aws_secret_access_key=(os.getenv("S3_SECRET_ACCESS_KEY") or "").strip())
        prefix = (os.getenv("S3_PREFIX") or "max-preset-bot/").strip("/")
        prefix = f"{prefix}/" if prefix else ""
        def _find_latest():
            paginator = client.get_paginator("list_objects_v2")
            objects = []
            for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
                objects.extend(o for o in page.get("Contents", []) if o["Key"].endswith(".sqlite3"))
            return max(objects, key=lambda o: o["LastModified"]) if objects else None
        latest = await asyncio.to_thread(_find_latest)
        if not latest: return False, "ক্লাউডে কোনো ব্যাকআপ পাওয়া যায়নি।"
        target = Path(DB_PATH)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix="max-restore-", suffix=".sqlite3", dir=str(target.parent))
        os.close(fd)
        try:
            await asyncio.to_thread(client.download_file, bucket, latest["Key"], tmp_name)
            check = sqlite3.connect(f"file:{tmp_name}?mode=ro", uri=True)
            try:
                integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
                if integrity != "ok": return False, f"ব্যাকআপ অক্ষত নয়: {integrity}"
            finally: check.close()
            os.replace(tmp_name, target)
        finally:
            if os.path.exists(tmp_name): os.unlink(tmp_name)
        return True, f"সর্বশেষ ব্যাকআপ ({latest['Key']}) ডাউনলোড হয়েছে। এখনই বট প্রসেস Restart করুন; Restart না হওয়া পর্যন্ত চলমান প্রসেস পুরোনো DB সংযোগ ব্যবহার করবে।"
    except Exception:
        logging.exception("Cloud restore failed")
        return False, "ক্লাউড Restore ব্যর্থ। credentials, bucket permission ও লগ পরীক্ষা করুন।"


@router.message(Command("cloudrestore"))
async def cloudrestore_command(message: Message):
    if not ADMIN(message): return
    ok, detail = await cloud_restore_latest()
    await message.answer(("✅ " if ok else "❌ ") + detail)


@router.message(Command("cloudbackup"))
async def cloudbackup_command(message: Message):
    if not ADMIN(message): return
    if not os.getenv("S3_BUCKET"):
        return await message.answer("ক্লাউড ব্যাকআপ সেট করা নেই। .env-এ S3_BUCKET, S3_ENDPOINT_URL, S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY ও S3_REGION দিন।")
    ok = await cloud_backup(message.bot)
    await message.answer("✅ ক্লাউড ব্যাকআপ আপলোড হয়েছে।" if ok else "❌ ক্লাউড ব্যাকআপ ব্যর্থ। লগ ও .env কনফিগারেশন পরীক্ষা করুন।")


async def background(bot):
    """Send one reminder for old pending orders and daily optional S3 backup."""
    last_cloud_day = None
    while True:
        now = time.time()
        try:
            rows = db.execute("""SELECT id,user_id,order_code FROM shop_orders
                WHERE payment_status='Pending' AND status='Pending' AND created<?
                AND id NOT IN (SELECT order_id FROM shop_abandoned_notices) LIMIT 30""", (now-6*3600,)).fetchall()
            for oid,uid,code in rows:
                try:
                    await bot.send_message(uid, f"আপনার {code} অর্ডারটি এখনো অসম্পূর্ণ। কিনতে না চাইলে উপেক্ষা করুন; পেমেন্ট করার আগে অর্ডারের মূল্য ও নম্বর যাচাই করুন।")
                    db.execute("INSERT OR IGNORE INTO shop_abandoned_notices(order_id,sent) VALUES(?,?)", (oid,now))
                except Exception as exc:
                    logging.info("Abandoned-order reminder skipped for %s: %s", oid, exc)
            today = time.strftime("%Y-%m-%d")
            if os.getenv("S3_BUCKET") and last_cloud_day != today and time.localtime().tm_hour >= int(os.getenv("CLOUD_BACKUP_HOUR", "3")):
                if await cloud_backup(bot): last_cloud_day = today
        except Exception:
            logging.exception("Premium feature background task failed")
        await asyncio.sleep(1800)
