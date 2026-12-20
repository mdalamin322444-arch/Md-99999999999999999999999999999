"""Max preset shop: orders, manual payments, private file delivery and customer tools.

Payment is deliberately manual unless a verified gateway integration is configured.
A submitted transaction ID is never treated as proof of payment.
"""
import os
import re
import html
import asyncio
import time
import secrets
import logging
import sqlite3
from datetime import datetime, timezone
from aiogram import F, Router, Bot
from aiogram.filters import Command, CommandObject
from aiogram.types import (BufferedInputFile, Message, CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, FSInputFile)
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
import pw_cleanup
import pw_request
import order_rules
from secret_key import password_key
from admins import ADMIN_IDS
from config import config
from db import db, get_setting
from admin import admin_log

router = Router()
router.callback_query.filter(F.message.chat.type == "private")
PRIORITY = 70
WA_NUMBER = re.sub(r"\D", "", os.getenv("ADMIN_WHATSAPP", "01752734229"))
if WA_NUMBER.startswith("0"):
    WA_NUMBER = "880" + WA_NUMBER[1:]
WA_LINK = f"https://wa.me/{WA_NUMBER}" if WA_NUMBER else ""
PAYMENT_NUMBERS = {
    "bkash": (os.getenv("BKASH_NUMBER") or "01752734229").strip(),
    "nagad": (os.getenv("NAGAD_NUMBER") or "01752734229").strip(),
}
PAYMENT_LABELS = {"bkash": "bKash", "nagad": "Nagad"}
PROTECT_FILES = os.getenv("PROTECT_FILES") == "1"  # ফরওয়ার্ড ও সেভ দুটোই আটকায়
ADMIN = F.from_user.id.in_(ADMIN_IDS)
PRIVATE = F.chat.type == "private"


def _encrypt_password(value: str) -> str:
    """Encrypt archive passwords at rest; requires a Fernet key in hosting env."""
    from cryptography.fernet import Fernet
    return Fernet(password_key()).encrypt(value.encode()).decode()


def _decrypt_password(value: str) -> str:
    from cryptography.fernet import Fernet
    return Fernet(password_key()).decrypt(value.encode()).decode()


def _audit(admin_id: int, action: str, details: str = ""):
    db.execute("INSERT INTO shop_audit(admin_id,action,details,created) VALUES(?,?,?,?)",
               (admin_id, action, details[:500], time.time()))


def _profile(user):
    db.execute("""INSERT INTO shop_profiles(user_id,username,full_name,joined)
                  VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET
                  username=excluded.username,full_name=excluded.full_name""",
               (user.id, user.username or "", user.full_name, time.time()))
    db.execute("INSERT OR IGNORE INTO users(user_id) VALUES(?)", (user.id,))


def _order_code():
    return "MAX-" + time.strftime("%y%m%d") + "-" + secrets.token_hex(3).upper()


def _order_event(order_id: int, event: str, details: str = ""):
    db.execute("INSERT INTO shop_order_events(order_id,event,details,created) VALUES(?,?,?,?)",
               (order_id, event, details[:500], time.time()))


def _money(v):
    return f"৳{float(v):,.0f}"


def _shop_home(user_id=None):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🛍 Preset Catalog", callback_data="shop:catalog")],
        [InlineKeyboardButton(text="📦 My Orders", callback_data="shop:orders"),
         InlineKeyboardButton(text="👤 My Profile", callback_data="shop:profile")],
        [InlineKeyboardButton(text="🎁 Free Presets", callback_data="shop:free"),
         InlineKeyboardButton(text="🏆 Rewards", callback_data="shop:rewards")],
        [InlineKeyboardButton(text="🎧 Support", callback_data="shop:support"),
         InlineKeyboardButton(text="🌐 Language", callback_data="shop:language")],
    ])
    if user_id in ADMIN_IDS:
        kb.inline_keyboard.extend([[InlineKeyboardButton(text="📤 ZIP আপলোড", callback_data="adm:upload")],
            [InlineKeyboardButton(text="📊 রিপোর্ট", callback_data="rep:show"),
             InlineKeyboardButton(text="⬇️ CSV", callback_data="rep:csv")]])
    return kb


def _catalog():
    rows = db.execute("SELECT id,name,category,price,is_free FROM shop_products WHERE active=1 AND (is_free=1 OR price>0) ORDER BY created DESC LIMIT 40").fetchall()
    keys = []
    for pid, name, cat, price, free in rows:
        price_text = "FREE" if free or price <= 0 else _money(price)
        keys.append([InlineKeyboardButton(text=f"{name[:38]} · {price_text}", callback_data=f"shop:product:{pid}")])
    keys.append([InlineKeyboardButton(text="🏠 Main Menu", callback_data="shop:home")])
    return InlineKeyboardMarkup(inline_keyboard=keys)


REJECT_REASONS = {
    "txn": "Transaction ID মেলেনি বা টাকা আসেনি",
    "amt": "পাঠানো টাকার পরিমাণ অর্ডারের দামের সঙ্গে মিলছে না",
    "num": "প্রেরকের নম্বর মিলছে না",
    "dup": "এই Transaction ID আগেই ব্যবহার হয়েছে",
}
_DELIVERY_LOCKS: dict = {}


def _payment_card(pay_id: int) -> str:
    """অ্যাডমিনকে পাঠানোর পেমেন্ট কার্ড: Telegram ID, অর্ডার নম্বর, Preset, মূল্য, নম্বর, Txn ও টাকা।"""
    row = db.execute("""SELECT p.id,o.order_code,o.user_id,pr.name,o.amount,p.method,p.payer_number,
                               p.transaction_id,p.submitted_amount
                        FROM shop_payments p JOIN shop_orders o ON o.id=p.order_id
                        JOIN shop_products pr ON pr.id=o.product_id WHERE p.id=?""", (pay_id,)).fetchone()
    if not row:
        return f"Payment #{pay_id}"
    _, code, uid, name, price, method, phone, txn, sub = row
    prof = db.execute("SELECT username,full_name FROM shop_profiles WHERE user_id=?", (uid,)).fetchone()
    who = f"{prof[1] or ''} @{prof[0]}".strip() if prof and prof[0] else (prof[1] if prof and prof[1] else "")
    mismatch = ""
    if sub is None:
        mismatch = "\n⚠️ ক্রেতা টাকার পরিমাণ জমা দেননি।"
    elif abs(float(sub) - float(price)) > 0.009:
        mismatch = f"\n⚠️ পরিমাণ মিলছে না! দাম {_money(price)}, পাঠিয়েছেন {_money(sub)}"
    return (f"💳 পেমেন্ট যাচাই প্রয়োজন\n"
            f"Payment #{pay_id}\n"
            f"👤 Telegram ID: {uid} {who}\n"
            f"🧾 অর্ডার নম্বর: {code}\n"
            f"📦 Preset: {name}\n"
            f"💰 নির্ধারিত মূল্য: {_money(price)}\n"
            f"🏦 মাধ্যম: {PAYMENT_LABELS.get(method, method)}\n"
            f"📱 যে নম্বর থেকে পাঠানো: {phone or 'জমা হয়নি'}\n"
            f"🔖 Transaction ID: {txn or 'জমা হয়নি'}\n"
            f"💵 পাঠানো টাকা: {_money(sub) if sub is not None else 'জমা হয়নি'}"
            f"{mismatch}\n\n"
            "আগে bKash/Nagad অ্যাপে Txn ID ও টাকা মিলিয়ে নিন।\n"
            f"Approve: /shop_approve {pay_id}\nReject: /shop_reject {pay_id} কারণ")


def _payment_keyboard(pay_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Approve (পেমেন্ট সঠিক)", callback_data=f"pay:ok:{pay_id}"),
        InlineKeyboardButton(text="❌ Reject (পেমেন্ট ভুল)", callback_data=f"pay:no:{pay_id}")]])


async def _send_payment_to_admin(bot: Bot, pay_id: int):
    for admin in sorted(ADMIN_IDS, key=lambda i: i != config.admin_id):  # মূল অ্যাডমিন আগে, তারপর বাকিরা
        try:
            await bot.send_message(admin, _payment_card(pay_id), reply_markup=_payment_keyboard(pay_id))
        except Exception:
            logging.info("পেমেন্ট কার্ড পাঠানো যায়নি: %s", admin)



async def background(bot: Bot):
    """মেয়াদ-শেষ পাসওয়ার্ড-মেসেজ মুছে ফেলে (বট রিস্টার্ট হলেও তালিকা থেকে চালিয়ে যায়)।"""
    while True:
        for rowid, chat_id, message_id in pw_cleanup.due(db):
            try:
                await bot.delete_message(chat_id, message_id)
            except TelegramAPIError as exc:
                logging.info("পাসওয়ার্ড-মেসেজ মোছা যায়নি (আগেই মোছা বা সীমা পার): %s", exc)
            pw_cleanup.done(db, rowid)
        await asyncio.sleep(10)


async def _send_product_document(bot, user_id: int, file_id: str, file_name: str, **kwargs):
    """AI-generated archive filename-টি ক্রেতার ডাউনলোডেও দেখায়; rename ব্যর্থ হলে Telegram file_id fallback."""
    if file_name and file_name.startswith("AI::"):
        file_name = file_name[4:]
        try:
            downloaded = await bot.download(file_id)
            raw = downloaded.getvalue() if hasattr(downloaded, "getvalue") else downloaded.read()
            if raw:
                return await bot.send_document(user_id, BufferedInputFile(raw, filename=file_name), **kwargs)
        except Exception:
            logging.warning("Renamed ZIP upload failed; sending original Telegram file_id", exc_info=True)
    return await bot.send_document(user_id, file_id, **kwargs)


async def _deliver(bot: Bot, order_id: int, user_id: int, notify=True, force=False, with_password=True) -> bool:
    """একই অর্ডারের ডেলিভারি একসঙ্গে দুইবার চলতে দেয় না (দুই ক্লিক/দুই কমান্ড হলেও একটি ZIP)।"""
    lock = _DELIVERY_LOCKS.setdefault(order_id, asyncio.Lock())
    async with lock:
        return await _deliver_locked(bot, order_id, user_id, notify, force, with_password)


async def _deliver_locked(bot: Bot, order_id: int, user_id: int, notify=True, force=False, with_password=True) -> bool:
    """with_password=False: শুধু ZIP আবার পাঠায় (/download)। পাসওয়ার্ড তখন শুধু "পাসওয়ার্ড" লিখে
    (২৪ ঘণ্টায় ৩ বার সীমার ভেতরে) পাওয়া যায়।"""
    row = db.execute("""SELECT o.order_code,o.status,o.payment_status,p.name,p.file_id,p.file_name,
                              p.is_free,o.delivered_at,o.archive_sent,o.password_sent,p.zip_password
                       FROM shop_orders o JOIN shop_products p ON p.id=o.product_id
                       WHERE o.id=? AND o.user_id=?""", (order_id, user_id)).fetchone()
    if not row:
        return False
    code, status, payment_status, name, file_id, file_name, is_free, delivered_at, archive_sent, password_sent, encrypted_password = row
    if not (is_free or payment_status == "Approved"):
        if notify:
            await bot.send_message(user_id, "এই অর্ডারের পেমেন্ট এখনো যাচাই/অনুমোদন হয়নি।")
        return False
    if not file_id:
        if notify:
            await bot.send_message(user_id, "ফাইলটি এখনো যুক্ত করা হয়নি। অ্যাডমিনকে জানানো হয়েছে।")
        await admin_log(bot, f"⚠️ {code}: প্রোডাক্ট ফাইলে নেই; ডেলিভারি স্থগিত।")
        return False
    try:
        if encrypted_password:
            # পাসওয়ার্ড ZIP ফাইলের ক্যাপশনেই যায়, ক্রেতার নিজের ইনবক্সে (ফ্রি প্রিসেটেও)
            pw_already = db.execute("SELECT password_sent FROM shop_orders WHERE id=?", (order_id,)).fetchone()[0]
            if with_password and (force or not pw_already):
                password = _decrypt_password(encrypted_password)
                await _send_product_document(
                    bot, user_id, file_id, file_name, protect_content=PROTECT_FILES,
                    caption=(f"📦 {html.escape(name)}\nOrder: {code}\n\n"
                             f"🔐 ZIP পাসওয়ার্ড: <code>{html.escape(password)}</code>\n"
                             "(পাসওয়ার্ডে ট্যাপ করলে কপি হবে)"),
                    parse_mode="HTML")
                db.execute("UPDATE shop_orders SET archive_sent=1,password_sent=1,updated=? WHERE id=?",
                           (time.time(), order_id))
                pw_request.mark_first(db, order_id)
            elif force or not archive_sent:
                await _send_product_document(bot, user_id, file_id, file_name, protect_content=PROTECT_FILES, caption=f"📦 {name}\nOrder: {code}\nপাসওয়ার্ড লাগলে লিখুন: পাসওয়ার্ড")
                db.execute("UPDATE shop_orders SET archive_sent=1,updated=? WHERE id=?", (time.time(), order_id))
        elif force or not archive_sent:
            await _send_product_document(bot, user_id, file_id, file_name, protect_content=PROTECT_FILES, caption=f"✅ {name}\nOrder: {code}\nআপনার কেনা ফাইলটি নিরাপদে রাখুন।")
            db.execute("UPDATE shop_orders SET archive_sent=1,updated=? WHERE id=?", (time.time(), order_id))
        else:
            # Legacy/free product already delivered.
            pass
    except Exception:
        logging.exception("Preset delivery failed for %s", code)
        await admin_log(bot, f"❌ {code}: Telegram ফাইল/পাসওয়ার্ড পাঠাতে পারেনি। /shop_redeliver {order_id}")
        return False
    now = time.time()
    db.execute("UPDATE shop_orders SET status='Completed',delivered_at=COALESCE(delivered_at,?),updated=? WHERE id=?",
               (now, now, order_id))
    _order_event(order_id, "delivery_completed", f"user={user_id}")
    if delivered_at is None:
        amount = db.execute("SELECT amount FROM shop_orders WHERE id=?", (order_id,)).fetchone()[0]
        db.execute("UPDATE shop_profiles SET total_spending=total_spending+?,points=points+1 WHERE user_id=?",
                   (amount, user_id))
        ref = db.execute("SELECT referrer_id FROM shop_referrals WHERE referred_id=? AND rewarded=0", (user_id,)).fetchone()
        if ref and amount > 0 and ref[0] != user_id:
            db.execute("UPDATE shop_profiles SET points=points+5 WHERE user_id=?", (ref[0],))
            db.execute("UPDATE shop_referrals SET rewarded=1 WHERE referred_id=?", (user_id,))
            # Track referred sales for affiliate reporting; this records attributed sales,
            # not a payable commission. Commission terms/payout remain admin-controlled.
            db.execute("INSERT OR IGNORE INTO shop_affiliate_earnings(referrer_id,referred_id,order_id,amount,status,created) VALUES(?,?,?,?,?,?)",
                       (ref[0], user_id, order_id, float(amount), "Attributed", now))
    if delivered_at is None:
        order_rules.upgrade_vip(db, user_id)
    if notify:
        extra = "\n\n🔐 পাসওয়ার্ড ফাইলের নিচেই লেখা আছে।" if encrypted_password else ""
        await bot.send_message(user_id, f"🎉 ডেলিভারি সম্পন্ন!\nOrder ID: {code}\nআবার ডাউনলোড: /download {code}{extra}")
    return True


# ---------------------------------------------------------------------------
# পাসওয়ার্ড আবার চাওয়া: যেভাবেই লিখুক ("পাসওয়ার্ড", "password", /password ...) বট বুঝে নেয়।
# আইডি যাচাই: শুধু ওই Telegram আইডির Approved অর্ডারের ZIP-এর পাসওয়ার্ড। এটি বটের নিজের কোড, এআই নয়।
# নিয়ম: প্রথমবার পাওয়ার পর ২৪ ঘণ্টার মধ্যে আরও ৩ বার; তারপর আর নয়। প্রতিটি অনুরোধ লেখা থাকে।
# গ্রুপে চাইলেও পাসওয়ার্ড যায় শুধু ওই ব্যক্তির ইনবক্সে (গ্রুপে সবাই দেখে ফেলত)।
# ---------------------------------------------------------------------------
async def _pw_filter(message: Message) -> bool:
    user = message.from_user
    text = message.text or ""
    if not user or user.is_bot or message.is_automatic_forward:
        return False
    if pw_request.is_password_command(text):
        return True
    if text.startswith("/") or not pw_request.looks_like_request(text):
        return False
    if message.chat.type == "private":
        # অ্যাডমিন নিজের কাজে "password" লিখলে বট ঢুকবে না (যদি তাঁর নিজের কোনো অর্ডার না থাকে)
        return user.id not in ADMIN_IDS or pw_request.has_any_order(db, user.id)
    # গ্রুপে শুধু যাঁর কোনো অর্ডার আছে তাঁর মেসেজে সাড়া দেয়; বাকিদের মেসেজ অন্য মডিউলে চলে যায়
    return message.chat.type in ("group", "supergroup") and pw_request.has_any_order(db, user.id)


async def _grant_password(bot: Bot, user, order_id: int, chat_type: str):
    """পাসওয়ার্ড দেওয়ার চেষ্টা। ফেরত: (অবস্থা, গ্রাহককে দেখানোর লেখা)।
    অবস্থা: sent | expired | limit | blocked | failed | missing। পাসওয়ার্ড সবসময় ওই ব্যক্তির ইনবক্সে যায়।"""
    # আবার ডাটাবেস থেকে পড়া হয়, যাতে গণনা সবসময় সর্বশেষ থাকে (এই অংশে await নেই, তাই দুই অনুরোধ মিলে ঢুকতে পারে না)
    order = next((o for o in pw_request.locked_orders(db, user.id) if o[0] == order_id), None)
    if not order:
        return "missing", "এই অর্ডার আপনার অ্যাকাউন্টে পাওয়া যায়নি।"
    oid, code, name, encrypted, first_at, used = order
    now = time.time()
    uname = user.username or ""
    verdict = pw_request.decide(first_at, used, now)
    if verdict in ("expired", "limit"):
        seen = db.execute("SELECT 1 FROM shop_pw_requests WHERE user_id=? AND order_id=? AND granted=0 AND created>?",
                          (user.id, oid, now - 3600)).fetchone()
        pw_request.record(db, user.id, oid, False, verdict, uname, chat_type, now)
        if not seen:  # একই ব্যক্তি বারবার চাইলেও অ্যাডমিনের লগ ভরে যাবে না
            why = "২৪ ঘণ্টা পার" if verdict == "expired" else "৩ বার শেষ"
            await admin_log(bot, f"⛔ পাসওয়ার্ড আটকানো ({why})\n{user.full_name} (@{uname}) · {user.id}\n"
                                 f"Order {code} · {name}\nদরকার হলে: /shop_redeliver {oid}")
        if verdict == "expired":
            return verdict, (f"⏰ Order {code}: পাসওয়ার্ড পাওয়ার {pw_request.bn(pw_request.WINDOW_HOURS)} ঘণ্টার সময় শেষ হয়ে গেছে, "
                             "তাই আর পাসওয়ার্ড দেওয়া যাবে না। সমস্যা থাকলে /support দিয়ে জানান।")
        return verdict, (f"🚫 Order {code}: {pw_request.bn(pw_request.WINDOW_HOURS)} ঘণ্টার মধ্যে "
                         f"{pw_request.bn(pw_request.LIMIT)} বারই পাসওয়ার্ড নেওয়া হয়ে গেছে, তাই আর দেওয়া যাবে না। "
                         "সমস্যা থাকলে /support দিয়ে জানান।")
    first = verdict == "first"
    rid = pw_request.record(db, user.id, oid, True, "first" if first else "repeat", uname, chat_type, now)
    if first:
        pw_request.mark_first(db, oid, now)
    number = used + (0 if first else 1)
    left = pw_request.LIMIT - number
    if first:
        footer = f"ℹ️ {pw_request.notice_text()}"
    else:
        footer = (f"🔁 এটি আপনার {pw_request.bn(number)}/{pw_request.bn(pw_request.LIMIT)} নম্বর পুনরায় পাওয়া। "
                  f"আর {pw_request.bn(left)} বার বাকি। সময় বাকি: "
                  f"{pw_request.time_left_text(first_at + pw_request.WINDOW_HOURS * 3600 - now)}। এরপর আর পাওয়া যাবে না।")
    try:
        password = _decrypt_password(encrypted)
        sent = await bot.send_message(
            user.id,
            f"🔐 আপনার ZIP-এর পাসওয়ার্ড\nOrder: {code}\n\n<code>{html.escape(password)}</code>\n\n"
            f"⚠️ নিরাপত্তার জন্য এই মেসেজ {pw_cleanup.ttl_text()} পর নিজে থেকে ডিলিট হয়ে যাবে এবং পাসওয়ার্ড আর পাওয়া যাবে না। "
            "এখনই পাসওয়ার্ডটি (ওপরের লেখায় ট্যাপ করলে কপি হবে) কপি করে নিন বা কোথাও লিখে রাখুন।\n\n"
            f"{footer}",
            parse_mode="HTML")
        pw_cleanup.schedule(db, user.id, sent.message_id)
        if first:
            db.execute("UPDATE shop_orders SET password_sent=1 WHERE id=?", (oid,))
    except TelegramForbiddenError:
        pw_request.refund(db, rid, "blocked")  # ইনবক্সে পাঠানো যায়নি: গ্রাহকের বার নষ্ট হয় না
        if first:
            db.execute("UPDATE shop_orders SET password_first_at=NULL WHERE id=? AND password_sent=0", (oid,))
        me = await bot.get_me()
        return "blocked", (f"পাসওয়ার্ড আপনার ইনবক্সে পাঠানো যায়নি। আগে https://t.me/{me.username} খুলে /start দিন, "
                           "তারপর আবার \"পাসওয়ার্ড\" লিখুন। এই চেষ্টা গণনায় ধরা হয়নি।")
    except Exception:
        logging.exception("Password re-send failed for %s", code)
        pw_request.refund(db, rid, "send_failed")
        if first:
            db.execute("UPDATE shop_orders SET password_first_at=NULL WHERE id=? AND password_sent=0", (oid,))
        await admin_log(bot, f"❌ {code}: পাসওয়ার্ড পাঠানো যায়নি ({user.id})। /shop_redeliver {oid}")
        return "failed", "পাসওয়ার্ড এখন পাঠানো যায়নি। এই চেষ্টা গণনায় ধরা হয়নি; একটু পরে আবার লিখুন।"
    _order_event(oid, "password_resent" if not first else "password_first_by_request", f"user={user.id}; chat={chat_type}")
    if not first:
        await admin_log(bot, f"🔁 পাসওয়ার্ড আবার চাওয়া হয়েছে\n{user.full_name} (@{uname}) · {user.id}\n"
                             f"Order {code} · {name}\nএটি {pw_request.bn(number)}/{pw_request.bn(pw_request.LIMIT)} বার · "
                             f"বাকি {pw_request.bn(left)} · চ্যাট: {'ইনবক্স' if chat_type == 'private' else 'গ্রুপ'}")
    return "sent", ""


@router.message(F.text, _pw_filter)
async def password_request(message: Message, bot: Bot):
    user = message.from_user
    in_group = message.chat.type != "private"
    chat_type = "group" if in_group else "private"
    text = message.text or ""
    orders = pw_request.locked_orders(db, user.id)
    code = pw_request.extract_order_code(text)

    if code:
        orders = [o for o in orders if o[1] == code]
        if not orders:
            pw_request.record(db, user.id, None, False, "not_owner", user.username or "", chat_type)
            await admin_log(bot, f"⚠️ অন্যের/ভুল Order ID দিয়ে পাসওয়ার্ড চাওয়া\n{user.full_name} (@{user.username or '-'}) · {user.id}\nদেওয়া ID: {code}")
            return await message.reply("এই Order ID আপনার অ্যাকাউন্টে পাওয়া যায়নি।")
    if not orders:
        if pw_request.has_approved_order(db, user.id):
            return await message.reply("আপনার অর্ডারগুলোর ZIP-এ পাসওয়ার্ড লাগে না।")
        if pw_request.has_any_order(db, user.id):
            return await message.reply("আপনার পেমেন্ট এখনো অনুমোদিত হয়নি। অনুমোদনের পর পাসওয়ার্ড পাবেন।")
        pw_request.record(db, user.id, None, False, "no_order", user.username or "", chat_type)
        return await message.reply("এই আইডিতে কেনা কোনো Preset পাওয়া যায়নি, তাই পাসওয়ার্ড দেওয়া যাচ্ছে না। অর্ডার করতে /max লিখুন।")

    if len(orders) > 1:
        # একাধিক অর্ডার: কোনটির পাসওয়ার্ড তা বোতামে বেছে নেবে (বোতাম ইনবক্সে যায়)
        keys = [[InlineKeyboardButton(text=f"{o[1]} · {o[2][:24]}", callback_data=f"shop:pw:{o[0]}")] for o in orders[:10]]
        try:
            await bot.send_message(user.id, "কোন অর্ডারের পাসওয়ার্ড লাগবে? বেছে নিন:",
                                   reply_markup=InlineKeyboardMarkup(inline_keyboard=keys))
        except TelegramForbiddenError:
            me = await bot.get_me()
            return await message.reply(f"আগে https://t.me/{me.username} খুলে /start দিন, তারপর আবার \"পাসওয়ার্ড\" লিখুন।")
        if in_group:
            await message.reply("✅ কোন অর্ডারের পাসওয়ার্ড তা বেছে নিতে আপনার ইনবক্সে দেখুন।")
        return

    status, note = await _grant_password(bot, user, orders[0][0], chat_type)
    if status == "sent":
        if in_group:
            await message.reply("✅ পাসওয়ার্ড আপনার ইনবক্সে পাঠানো হয়েছে। (গ্রুপে পাসওয়ার্ড দেওয়া হয় না, যাতে অন্যরা দেখতে না পারে)")
    else:
        await message.reply(note)


@router.callback_query(F.data.startswith("shop:pw:"))
async def password_pick(query: CallbackQuery, bot: Bot):
    await query.answer()
    try:
        oid = int(query.data.rsplit(":", 1)[1])
    except ValueError:
        return
    status, note = await _grant_password(bot, query.from_user, oid, "private")
    if status != "sent":
        await query.message.answer(note)


@router.message(Command("pw_log"), ADMIN, PRIVATE)
async def pw_log(message: Message):
    """সর্বশেষ ২৫টি পাসওয়ার্ড-অনুরোধ: কে, কোন অর্ডার, কখন, পেয়েছে না আটকানো।"""
    labels = {"first": "প্রথমবার", "repeat": "আবার", "expired": "২৪ঘ পার", "limit": "৩ বার শেষ",
              "no_order": "অর্ডার নেই", "not_owner": "অন্যের ID", "blocked": "ইনবক্স বন্ধ", "send_failed": "পাঠানো ব্যর্থ"}
    rows = pw_request.recent(db, 25)
    lines = [f"{time.strftime('%d-%m %H:%M', time.localtime(t))} · {uid}{(' @' + un) if un else ''} · {code or '-'} · "
             f"{'✅' if granted else '⛔'} {labels.get(reason, reason)} · {'গ্রুপ' if chat == 'group' else 'ইনবক্স'}"
             for t, uid, un, code, granted, reason, chat in rows]
    await message.answer("🔐 পাসওয়ার্ড অনুরোধের রেকর্ড (সর্বশেষ ২৫):\n" + ("\n".join(lines) or "এখনো কেউ চায়নি।"))


@router.message(Command("contact"), PRIVATE)
async def contact(message: Message):
    import post_buttons
    buttons = post_buttons.whatsapp_buttons()
    if buttons:
        await message.answer("\n".join(f"{label}\n{url}" for label, url in buttons))
    else:
        await message.answer("যোগাযোগের নম্বর এখনো সেট করা হয়নি।")


@router.message(Command("max"), PRIVATE)
async def max_home(message: Message):
    _profile(message.from_user)
    from ai_brain import _persona_name
    await message.answer(f"হ্যালো! আমি {_persona_name()}। Lightroom Preset সম্পর্কে কী খুঁজছেন?", reply_markup=_shop_home(message.from_user.id))


@router.callback_query(F.data == "shop:home")
async def home(query: CallbackQuery):
    await query.answer()
    from ai_brain import _persona_name
    await query.message.answer(f"আমি {_persona_name()}। কীভাবে সাহায্য করতে পারি?", reply_markup=_shop_home(query.from_user.id))


@router.callback_query(F.data.in_({"shop:catalog", "shop:free"}))
async def show_catalog(query: CallbackQuery):
    await query.answer()
    free = query.data == "shop:free"
    if free:
        rows = db.execute("SELECT id,name,category,price,is_free FROM shop_products WHERE active=1 AND is_free=1 ORDER BY created DESC").fetchall()
        keys = [[InlineKeyboardButton(text=f"🎁 {r[1][:42]}", callback_data=f"shop:product:{r[0]}")] for r in rows]
        keys.append([InlineKeyboardButton(text="🏠 Menu", callback_data="shop:home")])
        return await query.message.answer("Free Presets:", reply_markup=InlineKeyboardMarkup(inline_keyboard=keys))
    await query.message.answer("পছন্দের Preset বেছে নিন:", reply_markup=_catalog())


@router.callback_query(F.data.startswith("shop:product:"))
async def product_detail(query: CallbackQuery):
    await query.answer()
    try:
        pid = int(query.data.rsplit(":", 1)[1])
    except ValueError:
        return
    row = db.execute("SELECT category,name,description,price,file_id,is_free FROM shop_products WHERE id=? AND active=1 AND (is_free=1 OR price>0)", (pid,)).fetchone()
    if not row:
        return await query.message.answer("এই Preset এখন পাওয়া যাচ্ছে না।")
    cat, name, desc, price, file_id, free = row
    price_text = "বিনামূল্যে" if free or price <= 0 else _money(price)
    keys = [[InlineKeyboardButton(text="🎁 Collect Free" if free or price <= 0 else "🛒 Order Now", callback_data=f"shop:buy:{pid}")],
            [InlineKeyboardButton(text="⭐ Reviews", callback_data=f"shop:reviews:{pid}"),
             InlineKeyboardButton(text="❤️ Wishlist", callback_data=f"shop:wish:add:{pid}")],
            [InlineKeyboardButton(text="⬅️ Catalog", callback_data="shop:catalog")]]
    preview = db.execute("SELECT preview_file_id,preview_type FROM shop_products WHERE id=?", (pid,)).fetchone()
    caption = f"✨ {name}\nCategory: {cat}\nPrice: {price_text}\n\n{desc[:2500]}"
    markup = InlineKeyboardMarkup(inline_keyboard=keys)
    if preview and preview[0]:
        if preview[1] == "video":
            await query.message.answer_video(preview[0], caption=caption, reply_markup=markup)
        else:
            await query.message.answer_photo(preview[0], caption=caption, reply_markup=markup)
    else:
        await query.message.answer(caption, reply_markup=markup)


@router.callback_query(F.data.startswith("shop:wish:add:"))
async def add_product_wishlist(query: CallbackQuery):
    try:
        pid = int(query.data.rsplit(":", 1)[1])
    except ValueError:
        return await query.answer("ভুল প্রোডাক্ট", show_alert=True)
    product = db.execute("SELECT name FROM shop_products WHERE id=? AND active=1", (pid,)).fetchone()
    if not product:
        return await query.answer("প্রোডাক্ট পাওয়া যায়নি", show_alert=True)
    db.execute("INSERT OR IGNORE INTO shop_wishlist(user_id,product_id,created) VALUES(?,?,?)",
               (query.from_user.id, pid, time.time()))
    await query.answer("Wishlist-এ যোগ হয়েছে ❤️", show_alert=True)


@router.callback_query(F.data.startswith("shop:buy:"))
async def create_order(query: CallbackQuery, bot: Bot):
    await query.answer()
    _profile(query.from_user)
    try:
        pid = int(query.data.rsplit(":", 1)[1])
    except ValueError:
        return
    product = db.execute("SELECT name,price,is_free,file_id FROM shop_products WHERE id=? AND active=1 AND (is_free=1 OR price>0)", (pid,)).fetchone()
    if not product:
        return await query.message.answer("প্রোডাক্টটি পাওয়া যাচ্ছে না।")
    name, price, is_free, file_id = product
    if (is_free or price <= 0) and not file_id:
        return await query.message.answer("এই Free Preset-এর ফাইল এখনো আপলোড করা হয়নি।")
    if price > 0 and not is_free and order_rules.too_many_pending(db, query.from_user.id):
        return await query.message.answer("আপনার কয়েকটি অর্ডার পেমেন্টের অপেক্ষায় আছে। আগে সেগুলো শেষ বা Cancel করুন।")
    code = _order_code()
    now = time.time()
    original_price = 0 if is_free or price <= 0 else float(price)
    coupon_code = None
    coupon = db.execute("""SELECT c.code,c.discount_type,c.discount_value,c.expires,c.max_uses,c.uses,c.product_id
                           FROM shop_user_coupon u JOIN shop_coupon c ON c.code=u.code
                           WHERE u.user_id=? AND c.active=1""", (query.from_user.id,)).fetchone()
    if coupon and (not coupon[3] or coupon[3] >= now) and (not coupon[4] or coupon[5] + order_rules.coupon_reserved(db, coupon[0]) < coupon[4]) and (not coupon[6] or coupon[6] == pid):
        coupon_code = coupon[0]
        discount = original_price * coupon[2] / 100 if coupon[1] == "percent" else coupon[2]
        price = max(0, original_price - discount)
    cur = db.execute("""INSERT INTO shop_orders(order_code,user_id,product_id,amount,status,payment_status,coupon_code,created,updated)
                        VALUES(?,?,?,?,'Pending',?,?,?,?)""",
                     (code, query.from_user.id, pid, price,
                      "Approved" if is_free or price <= 0 else "Pending", coupon_code, now, now))
    if coupon_code:
        db.execute("DELETE FROM shop_user_coupon WHERE user_id=?", (query.from_user.id,))
    oid = cur.lastrowid
    if coupon_code and price <= 0:  # ১০০% কুপন: ব্যবহার এখনই গোনা হয়
        db.execute("INSERT INTO shop_coupon_uses(code,user_id,order_id,used) VALUES(?,?,?,?)",
                   (coupon_code, query.from_user.id, oid, now))
        db.execute("UPDATE shop_coupon SET uses=uses+1 WHERE code=?", (coupon_code,))
    if is_free or price <= 0:
        await query.message.answer(f"🎁 Free order তৈরি হয়েছে: {code}")
        if await _deliver(bot, oid, query.from_user.id):
            await admin_log(bot, f"🎁 Free preset collected: {code} by {query.from_user.id}")
        return
    keys = []
    for method, label in PAYMENT_LABELS.items():
        keys.append([InlineKeyboardButton(text=label, callback_data=f"shop:pay:{oid}:{method}")])
    row = db.execute("SELECT points FROM shop_profiles WHERE user_id=?", (query.from_user.id,)).fetchone()
    if row and row[0] > 0:
        keys.append([InlineKeyboardButton(text=f"🏆 পয়েন্ট ব্যবহার করুন ({row[0]})", callback_data=f"shop:points:{oid}")])
    keys.append([InlineKeyboardButton(text="Cancel", callback_data=f"shop:cancel:{oid}")])
    await query.message.answer(
        f"🧾 Order: {code}\nPreset: {name}\nAmount: {_money(price)}\n\n"
        "পেমেন্ট মাধ্যম নির্বাচন করুন। পেমেন্ট যাচাই না হওয়া পর্যন্ত অর্ডার Confirm হবে না।",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=keys))
    await admin_log(bot, f"🛒 নতুন অর্ডার {code}\n{query.from_user.full_name} · {query.from_user.id}\n{name} · {_money(price)}")


@router.callback_query(F.data.startswith("shop:pay:"))
async def choose_payment(query: CallbackQuery):
    await query.answer()
    try:
        _, _, oid, method = query.data.split(":")
        oid = int(oid)
    except ValueError:
        return
    row = db.execute("SELECT user_id,order_code,amount,payment_status FROM shop_orders WHERE id=?", (oid,)).fetchone()
    if not row or row[0] != query.from_user.id or row[3] != "Pending":
        return await query.message.answer("অর্ডারটি পাওয়া যাচ্ছে না বা আর পেমেন্ট নেওয়া হচ্ছে না।")
    if method not in PAYMENT_LABELS:
        return
    cur = db.execute("INSERT INTO shop_payments(order_id,user_id,method,created) VALUES(?,?,?,?)",
                     (oid, query.from_user.id, method, time.time()))
    _order_event(oid, "payment_method_selected", method)
    receiver = PAYMENT_NUMBERS.get(method) or "অ্যাডমিন এখনো পেমেন্ট নম্বর সেট করেননি"
    preset = db.execute("SELECT p.name FROM shop_orders o JOIN shop_products p ON p.id=o.product_id WHERE o.id=?", (oid,)).fetchone()
    db.execute("INSERT OR REPLACE INTO shop_payment_sessions(user_id,payment_id,stage,created) VALUES(?,?,?,?)",
               (query.from_user.id, cur.lastrowid, "txid", time.time()))
    import pay_timeout
    minutes = pay_timeout.timeout_minutes()
    limit = f"\n⏱ {minutes} মিনিটের মধ্যে তথ্য না দিলে অর্ডার নিজে থেকে বাতিল হবে।" if minutes else ""
    await query.message.answer(
        f"💳 আপনার অর্ডার সম্পন্ন করুন\n"
        f"১. Preset: {preset[0] if preset else '-'}\n   মূল্য: {_money(row[2])}\n"
        f"পেমেন্ট: {PAYMENT_LABELS[method]} · Send Money নম্বর: {receiver}\n"
        f"Payment Ref: #{cur.lastrowid}\n\n"
        f"টাকা পাঠানোর পর আমি তিনটা তথ্য আলাদা আলাদা করে চাইব: ১) Transaction ID  ২) যে নম্বর থেকে পাঠিয়েছেন  ৩) কত টাকা পাঠিয়েছেন।{limit}\n\n"
        "👉 প্রথম ঘর: পেমেন্টের Transaction ID (TrxID) লিখুন।\n"
        "বিকাশ/নগদের SMS-এ এটা থাকে, যেমন: 8N7A6D5E4C",
        reply_markup=pay_timeout.cancel_keyboard(cur.lastrowid))


@router.message(Command("txid"), PRIVATE)
async def submit_txid(message: Message, command: CommandObject, bot: Bot):
    parts = (command.args or "").split(maxsplit=1)
    if len(parts) != 2 or len(parts[1]) < 4 or len(parts[1]) > 100:
        return await message.answer("ব্যবহার: /txid PAYMENT_ID TRANSACTION_ID")
    try:
        pay_id = int(parts[0])
    except ValueError:
        return await message.answer("Payment ID সঠিক নয়।")
    row = db.execute("SELECT order_id,status FROM shop_payments WHERE id=? AND user_id=?",
                     (pay_id, message.from_user.id)).fetchone()
    if not row or row[1] != "Pending":
        return await message.answer("এই Payment Ref পাওয়া যাচ্ছে না বা ইতিমধ্যে নিষ্পত্তি হয়েছে।")
    state = db.execute("SELECT status FROM shop_orders WHERE id=?", (row[0],)).fetchone()
    if not state or state[0] != "Pending":
        return await message.answer("অর্ডারটি বাতিল বা মেয়াদ শেষ। টাকা পাঠিয়ে থাকলে /support দিয়ে জানান।")
    txn = parts[1].strip().upper()
    if not re.fullmatch(r"[A-Z0-9-]{4,100}", txn):
        return await message.answer("Transaction ID সঠিকভাবে লিখুন (শুধু অক্ষর/সংখ্যা)।")
    try:
        db.execute("UPDATE shop_payments SET transaction_id=? WHERE id=?", (txn, pay_id))
    except sqlite3.IntegrityError:
        return await message.answer("এই Transaction ID অন্য একটি Payment-এ জমা হয়েছে। নতুন/সঠিক ID দিন।")
    _order_event(row[0], "transaction_submitted", f"payment={pay_id}; transaction={txn}")
    await _after_details(message, bot, pay_id)


async def _after_details(message: Message, bot: Bot, pay_id: int):
    """যা বাকি আছে (নম্বর/টাকা) চেয়ে নেয়; সব জমা হলে অ্যাডমিনকে কার্ড পাঠায়।"""
    phone, txn, sub = db.execute("SELECT payer_number,transaction_id,submitted_amount FROM shop_payments WHERE id=?",
                                 (pay_id,)).fetchone()
    uid = message.from_user.id
    import pay_timeout
    kb = pay_timeout.cancel_keyboard(pay_id)
    if not phone:
        db.execute("INSERT OR REPLACE INTO shop_payment_sessions(user_id,payment_id,stage,created) VALUES(?,?,?,?)",
                   (uid, pay_id, "phone", time.time()))
        return await message.answer("✅ Transaction ID জমা হয়েছে।\n\n👉 দ্বিতীয় ঘর: যে বিকাশ/নগদ নম্বর থেকে টাকা পাঠিয়েছেন "
                                    "সেই নম্বরটি লিখুন।\nযেমন: 01712345678", reply_markup=kb)
    if sub is None:
        db.execute("INSERT OR REPLACE INTO shop_payment_sessions(user_id,payment_id,stage,created) VALUES(?,?,?,?)",
                   (uid, pay_id, "amount", time.time()))
        price = db.execute("SELECT o.amount FROM shop_payments p JOIN shop_orders o ON o.id=p.order_id WHERE p.id=?",
                           (pay_id,)).fetchone()
        shown = f" (অর্ডারের মূল্য {_money(price[0])})" if price else ""
        return await message.answer(f"✅ নম্বর জমা হয়েছে।\n\n👉 তৃতীয় ঘর: কত টাকা পাঠিয়েছেন সেটি লিখুন{shown}।\n"
                                    "যেমন: 200", reply_markup=kb)
    db.execute("DELETE FROM shop_payment_sessions WHERE user_id=?", (uid,))
    order = db.execute("SELECT o.id,o.order_code FROM shop_payments p JOIN shop_orders o ON o.id=p.order_id WHERE p.id=?",
                       (pay_id,)).fetchone()
    _order_event(order[0], "payment_details_submitted", f"payment={pay_id}")
    await message.answer(f"✅ পেমেন্টের তথ্য জমা হয়েছে।\nPayment #{pay_id} · Order {order[1]}\n"
                         "অ্যাডমিন যাচাই না করা পর্যন্ত ZIP দেওয়া হবে না। ফল এখানেই জানানো হবে।")
    import autopay  # এখানে import: autopay নিজে commerce ব্যবহার করে
    if await autopay.try_approve(bot, pay_id):
        return
    await admin_log(bot, f"💳 পেমেন্ট যাচাই প্রয়োজন · Payment #{pay_id} · Order {order[1]}")
    await _send_payment_to_admin(bot, pay_id)


@router.callback_query(F.data.startswith("shop:cancel:"))
async def cancel_order(query: CallbackQuery):
    await query.answer()
    try:
        oid = int(query.data.rsplit(":", 1)[1])
    except ValueError:
        return
    cur = db.execute("UPDATE shop_orders SET status='Cancelled',updated=? WHERE id=? AND user_id=? AND status='Pending'",
                     (time.time(), oid, query.from_user.id))
    if cur.rowcount:
        order_rules.release(db, oid)
        _order_event(oid, "order_cancelled", f"user={query.from_user.id}")
    await query.message.answer("অর্ডার বাতিল হয়েছে।" if cur.rowcount else "অর্ডার বাতিল করা যায়নি।")


@router.callback_query(F.data == "shop:orders")
async def my_orders(query: CallbackQuery):
    await query.answer()
    rows = db.execute("SELECT order_code,amount,status,payment_status,created FROM shop_orders WHERE user_id=? ORDER BY id DESC LIMIT 15",
                      (query.from_user.id,)).fetchall()
    if not rows:
        return await query.message.answer("এখনো কোনো অর্ডার নেই।")
    text = "\n".join(f"{code} · {_money(amount)} · {status}/{pay}" for code,amount,status,pay,_ in rows)
    await query.message.answer("📦 আপনার অর্ডার:\n"+text+"\n\nডাউনলোড: /download ORDER_ID")


@router.message(Command("order_history"), PRIVATE)
async def order_history(message: Message, command: CommandObject):
    code = (command.args or "").strip().upper()
    row = db.execute("SELECT id FROM shop_orders WHERE order_code=? AND user_id=?", (code, message.from_user.id)).fetchone()
    if not row:
        return await message.answer("এই Order ID আপনার অ্যাকাউন্টে পাওয়া যায়নি।")
    events = db.execute("SELECT event,details,created FROM shop_order_events WHERE order_id=? ORDER BY id",
                        (row[0],)).fetchall()
    text = "\n".join(f"{time.strftime('%Y-%m-%d %H:%M',time.localtime(t))} · {event} · {details}" for event,details,t in events)
    await message.answer(f"Order history {code}:\n{text or 'কোনো history নেই।'}")


@router.message(Command("download"), PRIVATE)
async def download_order(message: Message, command: CommandObject, bot: Bot):
    code = (command.args or "").strip().upper()
    row = db.execute("SELECT id FROM shop_orders WHERE order_code=? AND user_id=?", (code, message.from_user.id)).fetchone()
    if not row:
        return await message.answer("এই Order ID আপনার অ্যাকাউন্টে পাওয়া যায়নি।")
    # /download শুধু ZIP পাঠায়। পাসওয়ার্ড আগে কখনো না গিয়ে থাকলে (ডেলিভারি ব্যর্থ হয়েছিল) প্রথমবার সেটাও যায়;
    # নইলে পাসওয়ার্ড শুধু "পাসওয়ার্ড" লিখে (২৪ ঘণ্টায় ৩ বার সীমায়) পাওয়া যায়।
    pw_done = db.execute("SELECT password_sent FROM shop_orders WHERE id=?", (row[0],)).fetchone()[0]
    if not await _deliver(bot, row[0], message.from_user.id, notify=False, force=True, with_password=not pw_done):
        # Completed orders are still downloadable by their owner.
        pay = db.execute("SELECT payment_status FROM shop_orders WHERE id=?", (row[0],)).fetchone()
        if pay and pay[0] == "Approved":
            return await message.answer("ফাইল পাঠানো যায়নি। অনুগ্রহ করে Support-এ জানান।")
        return await message.answer("পেমেন্ট অনুমোদিত হওয়ার পরই ফাইল ডাউনলোড করা যাবে।")


@router.callback_query(F.data == "shop:profile")
async def profile(query: CallbackQuery):
    await query.answer()
    _profile(query.from_user)
    row = db.execute("SELECT vip_level,points,total_spending FROM shop_profiles WHERE user_id=?", (query.from_user.id,)).fetchone()
    orders = db.execute("SELECT COUNT(*) FROM shop_orders WHERE user_id=?", (query.from_user.id,)).fetchone()[0]
    buys = db.execute("SELECT COUNT(*) FROM shop_orders WHERE user_id=? AND payment_status='Approved'", (query.from_user.id,)).fetchone()[0]
    await query.message.answer(f"👤 {query.from_user.full_name}\nTelegram ID: {query.from_user.id}\n"
                               f"Orders: {orders}\nPurchases: {buys}\nSpending: {_money(row[2])}\n"
                               f"VIP: {row[0]}\nReward Points: {row[1]}")


@router.message(Command("referral"), PRIVATE)
async def referral_link(message: Message, bot: Bot):
    _profile(message.from_user)
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start=ref_{message.from_user.id}"
    count = db.execute("SELECT COUNT(*) FROM shop_referrals WHERE referrer_id=?", (message.from_user.id,)).fetchone()[0]
    await message.answer(f"আপনার Referral Link:\n{link}\nInvites: {count}\nসফল প্রথম কেনাকাটায় ৫ পয়েন্ট।")


@router.message(Command("promotions"), PRIVATE)
async def promo_consent(message: Message, command: CommandObject):
    arg = (command.args or "").strip().lower()
    _profile(message.from_user)
    if arg in ("on", "off"):
        db.execute("UPDATE shop_profiles SET promo_enabled=? WHERE user_id=?", (1 if arg == "on" else 0, message.from_user.id))
    enabled = db.execute("SELECT promo_enabled FROM shop_profiles WHERE user_id=?", (message.from_user.id,)).fetchone()[0]
    await message.answer(f"Promotional notifications: {'ON' if enabled else 'OFF'}\n/promotions on অথবা /promotions off")


@router.callback_query(F.data == "shop:rewards")
async def rewards(query: CallbackQuery):
    await query.answer()
    row = db.execute("SELECT points,vip_level FROM shop_profiles WHERE user_id=?", (query.from_user.id,)).fetchone()
    points, vip = row if row else (0, "Regular")
    await query.message.answer(f"🏆 VIP: {vip}\nReward Points: {points}\nপ্রতি সফল ডেলিভারিতে ১ পয়েন্ট যোগ হয়।")


@router.callback_query(F.data == "shop:language")
async def language(query: CallbackQuery):
    await query.answer()
    import user_lang  # প্রতিজনের নিজের ভাষা (/lang-এর একই বোতাম)
    await query.message.answer("🌐 Choose your language / আপনার ভাষা বেছে নিন",
                               reply_markup=user_lang._keyboard(user_lang.lang_for(query.from_user.id)))


@router.callback_query(F.data.startswith("shop:lang:"))
async def set_language(query: CallbackQuery):
    lang = query.data.rsplit(":", 1)[1]
    if lang not in ("bn", "en"):
        return await query.answer()
    _profile(query.from_user)
    db.execute("UPDATE shop_profiles SET language=? WHERE user_id=?", (lang, query.from_user.id))
    import user_lang
    user_lang.set_lang(query.from_user.id, lang)
    await query.answer("Saved")
    await query.message.answer("ভাষা সংরক্ষণ হয়েছে।")


@router.message(Command("preset_search"), PRIVATE)
async def preset_search(message: Message, command: CommandObject):
    term = (command.args or "").strip()[:80]
    if not term:
        return await message.answer("ব্যবহার: /preset_search নাম বা ক্যাটাগরি")
    rows = db.execute("""SELECT id,name,category,price,is_free FROM shop_products
                         WHERE active=1 AND (is_free=1 OR price>0) AND (name LIKE ? OR category LIKE ? OR description LIKE ?)
                         ORDER BY created DESC LIMIT 15""",
                      (f"%{term}%", f"%{term}%", f"%{term}%")).fetchall()
    if not rows:
        return await message.answer("কোনো Preset পাওয়া যায়নি।")
    keys = [[InlineKeyboardButton(text=f"{name[:35]} · {'FREE' if free else _money(price)}",
                                 callback_data=f"shop:product:{pid}")]
            for pid,name,cat,price,free in rows]
    await message.answer("Search results:", reply_markup=InlineKeyboardMarkup(inline_keyboard=keys))


@router.callback_query(F.data == "shop:support")
async def support_start(query: CallbackQuery):
    await query.answer()
    await query.message.answer("Support Ticket খুলতে লিখুন:\n/support আপনার সমস্যার বিবরণ")


@router.message(Command("support"), PRIVATE)
async def create_ticket(message: Message, command: CommandObject, bot: Bot):
    body = (command.args or "").strip()
    if not body:
        return await message.answer("ব্যবহার: /support আপনার সমস্যার বিবরণ")
    code = "MAX-T" + secrets.token_hex(3).upper()
    now = time.time()
    db.execute("INSERT INTO shop_tickets(ticket_code,user_id,text,created,updated) VALUES(?,?,?,?,?)",
               (code, message.from_user.id, body[:3000], now, now))
    await message.answer(f"আপনার Support Ticket: {code}\nMax-এর টিমকে জানানো হয়েছে।")
    await admin_log(bot, f"🎧 নতুন Ticket {code}\nUser: {message.from_user.id}\n{body[:2000]}")


@router.callback_query(F.data.startswith("shop:reviews:"))
async def reviews(query: CallbackQuery):
    await query.answer()
    try:
        pid = int(query.data.rsplit(":", 1)[1])
    except ValueError:
        return
    row = db.execute("SELECT AVG(rating),COUNT(*) FROM shop_reviews WHERE product_id=?", (pid,)).fetchone()
    reviews = db.execute("SELECT rating,review FROM shop_reviews WHERE product_id=? ORDER BY id DESC LIMIT 5", (pid,)).fetchall()
    text = f"⭐ Average: {row[0] or 0:.1f}/5 ({row[1]} reviews)"
    for rating, review in reviews:
        text += f"\n\n{'⭐'*rating}\n{review}"
    text += f"\n\nReview দিতে: /review {pid} 5 আপনার মতামত"
    await query.message.answer(text)


@router.message(Command("review"), PRIVATE)
async def add_review(message: Message, command: CommandObject):
    parts = (command.args or "").split(maxsplit=2)
    if len(parts) < 2:
        return await message.answer("ব্যবহার: /review PRODUCT_ID 1-5 [মতামত]")
    try:
        pid, rating = int(parts[0]), int(parts[1])
    except ValueError:
        return await message.answer("Product ID বা Rating সঠিক নয়।")
    if rating not in range(1, 6):
        return await message.answer("Rating ১ থেকে ৫ হতে হবে।")
    bought = db.execute("SELECT 1 FROM shop_orders WHERE user_id=? AND product_id=? AND payment_status='Approved' LIMIT 1",
                        (message.from_user.id, pid)).fetchone()
    if not bought:
        return await message.answer("শুধু Verified Purchaser-রা Review দিতে পারবেন।")
    db.execute("""INSERT INTO shop_reviews(product_id,user_id,rating,review,created) VALUES(?,?,?,?,?)
                  ON CONFLICT(product_id,user_id) DO UPDATE SET rating=excluded.rating,review=excluded.review,created=excluded.created""",
               (pid, message.from_user.id, rating, parts[2] if len(parts)>2 else "", time.time()))
    await message.answer("ধন্যবাদ! আপনার Review সংরক্ষণ হয়েছে।")


# Admin commands — all restricted to the configured admin in private chat.
@router.message(Command("preset_add"), ADMIN, PRIVATE)
async def preset_add(message: Message, command: CommandObject, bot: Bot):
    args = (command.args or "").strip().removeprefix("|")  # "/preset_add | ..." also works
    parts = [p.strip() for p in args.split("|", 3)]
    if len(parts) < 4 or not parts[0] or not parts[1]:
        return await message.answer("ব্যবহার:\n/preset_add Category | Name | Price | Description\nFree preset-এর Price 0 দিন।")
    try:
        price = float(parts[2])
        if price < 0:
            raise ValueError
    except ValueError:
        return await message.answer("Price শূন্য বা তার বেশি হতে হবে।")
    cur = db.execute("INSERT INTO shop_products(category,name,description,price,is_free,created) VALUES(?,?,?,?,?,?)",
                     (parts[0][:60], parts[1][:100], parts[3][:2500], price, int(price == 0), time.time()))
    _audit(message.from_user.id, "preset_add", f"id={cur.lastrowid} {parts[1]}")
    await message.answer(f"প্রোডাক্ট তৈরি হয়েছে। ID: {cur.lastrowid}\nফাইল যুক্ত করতে Preset ZIP/XMP/DNG ডকুমেন্টে caption দিন: /preset_file {cur.lastrowid}\nZIP password আলাদাভাবে দিন: /preset_password {cur.lastrowid} PASSWORD")


@router.message(F.document, F.caption.startswith("/preset_file"), ADMIN, PRIVATE)
async def preset_file(message: Message, bot: Bot):
    parts = (message.caption or "").split(maxsplit=2)
    if len(parts) < 2 or not parts[1].isdigit() or (len(parts) == 3 and len(parts[2].strip()) > 200):
        return await message.answer("ক্যাপশন: /preset_file PRODUCT_ID PASSWORD")
    pid = int(parts[1])
    row = db.execute("SELECT id FROM shop_products WHERE id=?", (pid,)).fetchone()
    if not row:
        return await message.answer("Product ID পাওয়া যায়নি।")
    doc = message.document
    db.execute("UPDATE shop_products SET file_id=?,file_name=? WHERE id=?",
               (doc.file_id, doc.file_name or "preset-file", pid))
    _audit(message.from_user.id, "preset_file", f"product={pid} file={doc.file_name}")
    note = ""
    if len(parts) == 3:
        db.execute("UPDATE shop_products SET zip_password=? WHERE id=?", (_encrypt_password(parts[2].strip()), pid))
        note = "\n🔐 পাসওয়ার্ডও সংরক্ষণ হয়েছে।"
    db.execute("UPDATE shop_products SET active=1 WHERE id=?", (pid,))
    await message.answer(f"✅ ফাইল যুক্ত হয়েছে: Product #{pid}\n{doc.file_name or ''}{note}")


@router.message(Command("preset_password"), ADMIN, PRIVATE)
async def preset_password(message: Message, command: CommandObject):
    """Set encrypted ZIP password separately: /preset_password PRODUCT_ID PASSWORD"""
    parts = (command.args or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[0].isdigit() or len(parts[1]) < 1 or len(parts[1]) > 200:
        return await message.answer("ব্যবহার: /preset_password PRODUCT_ID PASSWORD\nএটি শুধু ব্যক্তিগত Admin chat-এ পাঠাবেন।")
    pid, password = int(parts[0]), parts[1].strip()
    if not db.execute("SELECT 1 FROM shop_products WHERE id=?", (pid,)).fetchone():
        return await message.answer("Product ID পাওয়া যায়নি।")
    try:
        encrypted = _encrypt_password(password)
    except Exception as exc:
        logging.exception("Password encryption unavailable")
        return await message.answer("পাসওয়ার্ড সংরক্ষণ করা যায়নি। Hosting Environment-এ PRESET_PASSWORD_KEY সেট করুন।")
    db.execute("UPDATE shop_products SET zip_password=? WHERE id=?", (encrypted, pid))
    _audit(message.from_user.id, "preset_password_set", f"product={pid}")
    await message.answer(f"🔐 Product #{pid}-এর ZIP পাসওয়ার্ড আলাদাভাবে এনক্রিপ্ট করে সংরক্ষণ হয়েছে।")


@router.message((F.photo | F.video), F.caption.startswith("/preset_preview"), ADMIN, PRIVATE)
async def preset_preview(message: Message):
    parts = (message.caption or "").split()
    if len(parts) != 2 or not parts[1].isdigit():
        return await message.answer("ক্যাপশন: /preset_preview PRODUCT_ID")
    pid = int(parts[1])
    if not db.execute("SELECT 1 FROM shop_products WHERE id=?", (pid,)).fetchone():
        return await message.answer("Product ID পাওয়া যায়নি।")
    if message.video:
        fid, typ = message.video.file_id, "video"
    else:
        fid, typ = message.photo[-1].file_id, "photo"
    db.execute("UPDATE shop_products SET preview_file_id=?,preview_type=? WHERE id=?", (fid, typ, pid))
    _audit(message.from_user.id, "preset_preview", f"product={pid}")
    await message.answer("Preview সংরক্ষণ হয়েছে।")


@router.message(F.photo, ADMIN, PRIVATE)
async def ignore_admin_photo(message: Message):
    # Keep photo handling explicit; photos are not mistaken for downloadable preset archives.
    return


@router.message(Command("presets"), ADMIN, PRIVATE)
async def admin_presets(message: Message):
    rows = db.execute("SELECT id,category,name,price,file_name,active FROM shop_products ORDER BY id DESC LIMIT 40").fetchall()
    await message.answer("\n".join(f"#{i} [{c}] {n} · {_money(p)} · {'file ✓' if f else 'file missing'} · {'on' if a else 'off'}"
                                   for i,c,n,p,f,a in rows) or "কোনো প্রোডাক্ট নেই।")


@router.message(Command("preset_hide"), ADMIN, PRIVATE)
async def preset_hide(message: Message, command: CommandObject):
    try:
        pid = int((command.args or "").strip())
    except ValueError:
        return await message.answer("ব্যবহার: /preset_hide PRODUCT_ID")
    cur = db.execute("UPDATE shop_products SET active=0 WHERE id=?", (pid,))
    _audit(message.from_user.id, "preset_hide", str(pid))
    await message.answer("লুকানো হয়েছে।" if cur.rowcount else "ID পাওয়া যায়নি।")


def _files_view():
    rows = db.execute("SELECT id,name,file_name,zip_password FROM shop_products "
                      "WHERE file_id IS NOT NULL ORDER BY id LIMIT 90").fetchall()
    if not rows:
        return "কোনো প্রিসেট ফাইল আপলোড করা নেই।", None
    text = "📁 প্রিসেট ফাইল (মুছতে বোতামে চাপুন):\n" + "\n".join(
        f"#{i} {n[:40]} · {(f[4:] if f and f.startswith('AI::') else (f or ''))[:40]} · {'🔐 পাসওয়ার্ড আছে' if pw else 'পাসওয়ার্ড নেই'}" for i, n, f, pw in rows)
    keys = [[InlineKeyboardButton(text=f"🗑 #{i} {n[:30]}", callback_data=f"shop:del:{i}")] for i, n, _, _ in rows]
    return text[:4000], InlineKeyboardMarkup(inline_keyboard=keys)


@router.message(Command("files"), ADMIN, PRIVATE)
async def admin_files(message: Message):
    text, keyboard = _files_view()
    await message.answer(text, reply_markup=keyboard)


@router.callback_query(F.data == "shop:files", ADMIN)
async def admin_files_button(query: CallbackQuery):
    await query.answer()
    text, keyboard = _files_view()
    await query.message.answer(text, reply_markup=keyboard)


@router.callback_query(F.data.startswith("shop:del:"), ADMIN)
async def delete_ask(query: CallbackQuery):
    await query.answer()
    pid = int(query.data.rsplit(":", 1)[1])
    await query.message.answer(
        f"Product #{pid}-এর ZIP ফাইল ও পাসওয়ার্ড মুছবেন? আগের ক্রেতারাও আর /download করতে পারবে না।",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ হ্যাঁ, মুছুন", callback_data=f"shop:delyes:{pid}"),
            InlineKeyboardButton(text="❌ না", callback_data="shop:files")]]))


@router.callback_query(F.data.startswith("shop:delyes:"), ADMIN)
async def delete_file(query: CallbackQuery):
    await query.answer()
    pid = int(query.data.rsplit(":", 1)[1])
    # অর্ডারের হিসাব ঠিক রাখতে পণ্যের সারি থাকে; ফাইল ও পাসওয়ার্ড মুছে যায়, পণ্য লুকানো হয়
    cur = db.execute("UPDATE shop_products SET file_id=NULL,file_name=NULL,zip_password=NULL,active=0 "
                     "WHERE id=? AND file_id IS NOT NULL", (pid,))
    if cur.rowcount:
        _audit(query.from_user.id, "preset_delete", f"product={pid}")
    await query.message.answer(f"🗑 Product #{pid}-এর ফাইল মুছে ফেলা হয়েছে।" if cur.rowcount else "ফাইলটি আগেই মোছা হয়েছে।")


@router.message(Command("shop_payments"), ADMIN, PRIVATE)
async def pending_payments(message: Message):
    rows = db.execute("""SELECT p.id,o.order_code,p.method,p.transaction_id,o.user_id,o.amount,p.payer_number,p.submitted_amount
                         FROM shop_payments p JOIN shop_orders o ON o.id=p.order_id
                         WHERE p.status='Pending' ORDER BY p.id LIMIT 30""").fetchall()
    text = "\n\n".join(f"Payment #{i} · {code}\n{method} · Txn: {txn or 'জমা হয়নি'}\n"
                       f"প্রেরকের নম্বর: {phone or 'নেই'} · জমা: {_money(submitted) if submitted is not None else 'নেই'}\n"
                       f"User: {uid} · অর্ডার: {_money(amount)}\n/shop_approve {i} অথবা /shop_reject {i}"
                       for i,code,method,txn,uid,amount,phone,submitted in rows)
    await message.answer(text or "Pending payment নেই।")


@router.message(Command("shop_approve"), ADMIN, PRIVATE)
async def approve_payment(message: Message, command: CommandObject, bot: Bot):
    try:
        pay_id = int((command.args or "").strip())
    except ValueError:
        return await message.answer("ব্যবহার: /shop_approve PAYMENT_ID")
    row = db.execute("""SELECT p.order_id,p.user_id,p.transaction_id,o.product_id,o.order_code,o.payment_status,o.status,
                               p.payer_number,p.submitted_amount,o.amount
                        FROM shop_payments p JOIN shop_orders o ON o.id=p.order_id WHERE p.id=? AND p.status='Pending'""",
                     (pay_id,)).fetchone()
    if not row:
        return await message.answer("Pending payment পাওয়া যায়নি (আগেই Approve/Reject হয়ে থাকতে পারে)।")
    oid, uid, txn, pid, code, pay_status, order_status, payer, submitted, price = row
    if order_status == "Cancelled":
        return await message.answer("Cancelled order-এর payment approve করা যাবে না।")
    auto = bool(getattr(command, "auto_verified", False))  # SMS-এ bKash/Nagad-এর আসল রেকর্ড মিলেছে (autopay)
    if not txn:
        return await message.answer("Transaction ID জমা হয়নি; আগে গ্রাহকের কাছ থেকে ID নিন।")
    if not auto and (not payer or submitted is None):
        return await message.answer("ক্রেতা এখনো নম্বর বা টাকার পরিমাণ জমা দেননি; Approve করা যাবে না।")
    if submitted is not None and abs(float(submitted) - float(price)) > 0.009:
        return await message.answer(f"ক্রেতার জমা দেওয়া টাকা ({_money(submitted)}) অর্ডারের দামের ({_money(price)}) সঙ্গে মিলছে না। "
                                    f"Approve করা যাবে না। ভুল হলে: /shop_reject {pay_id} কারণ")
    prod = db.execute("SELECT file_id,file_name,zip_password FROM shop_products WHERE id=?", (pid,)).fetchone()
    if not prod or not prod[0]:
        return await message.answer("Delivery file যুক্ত নেই; ফাইল যোগ না করে payment approve করা যাবে না।")
    if (prod[1] or "").lower().endswith(".zip") and not prod[2]:
        return await message.answer("এই ZIP-এর পাসওয়ার্ড Admin Panel-এ যোগ করা নেই। আগে /preset_password PRODUCT_ID PASSWORD দিন।")
    now = time.time()
    claim = db.execute("UPDATE shop_payments SET status='Approved',verified_by=?,verified_at=? WHERE id=? AND status='Pending'",
                       (message.from_user.id, now, pay_id))
    if not claim.rowcount:  # অন্য ক্লিক/কমান্ড আগেই নিয়ে নিয়েছে
        return await message.answer("এই Payment ইতিমধ্যে নিষ্পত্তি হয়েছে।")
    db.execute("UPDATE shop_orders SET payment_status='Approved',status='Processing',updated=? WHERE id=?", (now, oid))
    _order_event(oid, "payment_approved", f"payment={pay_id}; admin={message.from_user.id}")
    coupon = db.execute("SELECT coupon_code FROM shop_orders WHERE id=?", (oid,)).fetchone()[0]
    if coupon and not db.execute("SELECT 1 FROM shop_coupon_uses WHERE code=? AND order_id=?", (coupon, oid)).fetchone():
        db.execute("INSERT INTO shop_coupon_uses(code,user_id,order_id,used) VALUES(?,?,?,?)", (coupon, uid, oid, now))
        db.execute("UPDATE shop_coupon SET uses=uses+1 WHERE code=?", (coupon,))
    _audit(message.from_user.id, "payment_approved", f"payment={pay_id} order={code}")
    await message.answer(f"Payment #{pay_id} Approved. Delivery শুরু হচ্ছে…")
    await bot.send_message(uid, f"✅ পেমেন্ট যাচাই হয়েছে। Order {code} Confirmed.")
    delivered = await _deliver(bot, oid, uid)
    if delivered:
        await message.answer(f"✅ {code} ডেলিভারি সম্পন্ন।")
    else:
        await message.answer(f"⚠️ পেমেন্ট Approved, কিন্তু Delivery সম্পন্ন হয়নি। ফাইল/যোগাযোগ পরীক্ষা করে /shop_redeliver {oid} চালান।")


@router.message(Command("shop_reject"), ADMIN, PRIVATE)
async def reject_payment(message: Message, command: CommandObject, bot: Bot):
    parts = (command.args or "").strip().split(maxsplit=1)
    try:
        pay_id = int(parts[0])
    except (ValueError, IndexError):
        return await message.answer("ব্যবহার: /shop_reject PAYMENT_ID কারণ")
    reason = (parts[1].strip() if len(parts) > 1 else "")[:300]
    if not reason:
        return await message.answer("Reject করতে কারণ লিখতে হবে (ক্রেতাকে জানানো হবে)।\n"
                                    f"উদাহরণ: /shop_reject {pay_id} Transaction ID মেলেনি")
    row = db.execute("SELECT order_id,user_id FROM shop_payments WHERE id=? AND status='Pending'", (pay_id,)).fetchone()
    if not row:
        return await message.answer("Pending payment পাওয়া যায়নি (আগেই Approve/Reject হয়ে থাকতে পারে)।")
    claim = db.execute("UPDATE shop_payments SET status='Rejected',verified_by=?,verified_at=?,note=? WHERE id=? AND status='Pending'",
                       (message.from_user.id, time.time(), reason, pay_id))
    if not claim.rowcount:
        return await message.answer("এই Payment ইতিমধ্যে নিষ্পত্তি হয়েছে।")
    order_rules.release(db, row[0])
    db.execute("UPDATE shop_orders SET payment_status='Rejected',status='Cancelled',updated=? WHERE id=? AND payment_status<>'Approved'", (time.time(), row[0]))
    code = db.execute("SELECT order_code FROM shop_orders WHERE id=?", (row[0],)).fetchone()[0]
    _order_event(row[0], "payment_rejected", f"payment={pay_id}; admin={message.from_user.id}; reason={reason}")
    _audit(message.from_user.id, "payment_rejected", f"payment={pay_id}; reason={reason}")
    try:
        await bot.send_message(row[1], f"❌ আপনার পেমেন্ট গ্রহণ করা যায়নি।\nOrder: {code} · Payment #{pay_id}\n"
                                       f"কারণ: {reason}\n\nসঠিক তথ্য দিয়ে নতুন অর্ডার করুন, অথবা /support-এ যোগাযোগ করুন।")
    except TelegramAPIError:
        await message.answer("⚠️ ক্রেতাকে মেসেজ পাঠানো যায়নি (বট ব্লক করা থাকতে পারে)।")
    await message.answer(f"Payment #{pay_id} Rejected। কারণ ক্রেতাকে জানানো হয়েছে।")


@router.message(Command("shop_redeliver"), ADMIN, PRIVATE)
async def redeliver(message: Message, command: CommandObject, bot: Bot):
    try:
        oid = int((command.args or "").strip())
    except ValueError:
        return await message.answer("ব্যবহার: /shop_redeliver ORDER_DB_ID")
    row = db.execute("SELECT user_id,payment_status FROM shop_orders WHERE id=?", (oid,)).fetchone()
    if not row or row[1] != "Approved":
        return await message.answer("Paid order পাওয়া যায়নি।")
    ok = await _deliver(bot, oid, row[0], force=True)
    await message.answer("পাঠানো হয়েছে।" if ok else "ডেলিভারি ব্যর্থ; লগ দেখুন।")


@router.message(Command("shop_dashboard"), ADMIN, PRIVATE)
async def dashboard(message: Message):
    customers = db.execute("SELECT COUNT(*) FROM shop_profiles").fetchone()[0]
    orders = db.execute("SELECT COUNT(*) FROM shop_orders").fetchone()[0]
    pending = db.execute("SELECT COUNT(*) FROM shop_orders WHERE status='Pending'").fetchone()[0]
    payments = db.execute("SELECT COUNT(*) FROM shop_payments WHERE status='Pending'").fetchone()[0]
    completed = db.execute("SELECT COUNT(*) FROM shop_orders WHERE status='Completed'").fetchone()[0]
    revenue = db.execute("SELECT COALESCE(SUM(amount),0) FROM shop_orders WHERE payment_status='Approved'").fetchone()[0]
    today = time.strftime("%Y-%m-%d")
    today_sales = db.execute("SELECT COALESCE(SUM(amount),0) FROM shop_orders WHERE payment_status='Approved' AND date(created,'unixepoch','localtime')=?", (today,)).fetchone()[0]
    await message.answer(f"📊 Max Shop Dashboard\nCustomers: {customers}\nOrders: {orders}\nPending Orders: {pending}\nPending Payments: {payments}\nCompleted: {completed}\nTotal Revenue: {_money(revenue)}\nToday's Sales: {_money(today_sales)}")


@router.message(Command("shop_order_status"), ADMIN, PRIVATE)
async def set_order_status(message: Message, command: CommandObject, bot: Bot):
    parts = (command.args or "").split(maxsplit=1)
    if len(parts) != 2 or parts[1] not in ("Processing", "Cancelled"):
        return await message.answer("ব্যবহার: /shop_order_status ORDER_CODE Processing|Cancelled")
    row = db.execute("SELECT id,user_id,payment_status,status FROM shop_orders WHERE order_code=?", (parts[0].upper(),)).fetchone()
    if not row:
        return await message.answer("Order পাওয়া যায়নি।")
    if row[3] == "Completed":
        return await message.answer("Completed order-এর status পরিবর্তন করা যাবে না; re-delivery আলাদা command-এ আছে।")
    if parts[1] == "Processing" and row[2] != "Approved":
        return await message.answer("পেমেন্ট Approved না হলে Paid order Processing করা যাবে না।")
    db.execute("UPDATE shop_orders SET status=?,updated=? WHERE id=?",
               (parts[1], time.time(), row[0]))
    if parts[1] == "Cancelled":
        order_rules.release(db, row[0])
    _order_event(row[0], "status_changed", f"status={parts[1]}; admin={message.from_user.id}")
    _audit(message.from_user.id, "order_status", f"{parts[0]}={parts[1]}")
    await bot.send_message(row[1], f"আপনার Order {parts[0].upper()} status: {parts[1]}")
    await message.answer("Order status আপডেট হয়েছে।")


@router.message(Command("shop_orders"), ADMIN, PRIVATE)
async def admin_orders(message: Message):
    rows = db.execute("SELECT id,order_code,user_id,amount,status,payment_status FROM shop_orders ORDER BY id DESC LIMIT 30").fetchall()
    await message.answer("\n".join(f"#{i} {code} · {uid} · {_money(amount)} · {status}/{pay}" for i,code,uid,amount,status,pay in rows) or "কোনো অর্ডার নেই।")


@router.message(Command("coupon_add"), ADMIN, PRIVATE)
async def coupon_add(message: Message, command: CommandObject, bot: Bot):
    parts = [p.strip() for p in (command.args or "").split("|")]
    if len(parts) not in (4,5) or not parts[0]:
        return await message.answer("ব্যবহার: /coupon_add CODE | percent|fixed | VALUE | YYYY-MM-DD | MAX_USES")
    typ = parts[1].lower()
    if typ not in ("percent","fixed"):
        return await message.answer("Discount type percent অথবা fixed হতে হবে।")
    try:
        val = float(parts[2]); expiry = datetime.strptime(parts[3], "%Y-%m-%d").replace(tzinfo=config.tz).timestamp()
        max_uses = int(parts[4]) if len(parts)==5 else None
        if val <= 0 or (typ=="percent" and val>100) or (max_uses is not None and max_uses<1):
            raise ValueError
    except ValueError:
        return await message.answer("Discount, expiry বা usage limit সঠিক নয়।")
    db.execute("INSERT OR REPLACE INTO shop_coupon(code,discount_type,discount_value,expires,max_uses) VALUES(?,?,?,?,?)",
               (parts[0].upper(),typ,val,expiry,max_uses))
    _audit(message.from_user.id,"coupon_add",parts[0].upper())
    await message.answer("Coupon তৈরি হয়েছে। Customer-রা /coupon_apply CODE দিয়ে ব্যবহার করতে পারবেন।")
    for (uid,) in db.execute("SELECT user_id FROM shop_profiles WHERE promo_enabled=1").fetchall():
        try:
            await bot.send_message(uid, f"🎟 নতুন Coupon: {parts[0].upper()}\nব্যবহার: /coupon_apply {parts[0].upper()}")
        except TelegramAPIError:
            pass


@router.message(Command("coupon_apply"), PRIVATE)
async def coupon_apply(message: Message, command: CommandObject):
    code=(command.args or "").strip().upper()
    row=db.execute("SELECT discount_type,discount_value,expires,max_uses,uses,active FROM shop_coupon WHERE code=?",(code,)).fetchone()
    if not row or not row[5] or (row[2] and row[2]<time.time()) or (row[3] and row[4]>=row[3]):
        return await message.answer("Coupon সঠিক নয়, মেয়াদ শেষ, অথবা ব্যবহারসীমা পূর্ণ।")
    db.execute("INSERT INTO shop_user_coupon(user_id,code) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET code=excluded.code",
               (message.from_user.id, code))
    await message.answer(f"Coupon {code} checkout-এর জন্য প্রয়োগ করা হয়েছে: {row[1]} {'%' if row[0]=='percent' else '৳'} discount.")


@router.message(Command("shop_points"), ADMIN, PRIVATE)
async def adjust_points(message: Message, command: CommandObject):
    parts = (command.args or "").split(maxsplit=2)
    if len(parts) < 2:
        return await message.answer("ব্যবহার: /shop_points USER_ID +/-POINTS [কারণ]")
    try:
        uid, delta = int(parts[0]), int(parts[1])
    except ValueError:
        return await message.answer("USER_ID ও POINTS সংখ্যা হতে হবে।")
    _profile(type("User", (), {"id": uid, "username": "", "full_name": str(uid)})())
    db.execute("UPDATE shop_profiles SET points=MAX(0,points+?) WHERE user_id=?", (delta, uid))
    _audit(message.from_user.id, "points_adjust", f"user={uid} delta={delta} {parts[2] if len(parts)>2 else ''}")
    await message.answer("Reward Points আপডেট হয়েছে।")


@router.message(Command("vip_set"), ADMIN, PRIVATE)
async def set_vip(message: Message, command: CommandObject, bot: Bot):
    parts = (command.args or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[0].isdigit():
        return await message.answer("ব্যবহার: /vip_set USER_ID Regular|Silver|Gold|VIP")
    level = parts[1].strip().title()
    if level not in ("Regular", "Silver", "Gold", "Vip"):
        return await message.answer("Level: Regular, Silver, Gold, VIP")
    _profile(type("User", (), {"id": int(parts[0]), "username": "", "full_name": parts[0]})())
    db.execute("UPDATE shop_profiles SET vip_level=? WHERE user_id=?", (level, int(parts[0])))
    _audit(message.from_user.id, "vip_set", f"user={parts[0]} level={level}")
    await bot.send_message(int(parts[0]), f"🏆 আপনার VIP Level আপডেট হয়েছে: {level}")
    await message.answer("VIP Level আপডেট হয়েছে।")


@router.message(Command("shop_payment_report"), ADMIN, PRIVATE)
async def shop_payment_report(message: Message):
    rows = db.execute("SELECT p.id,o.order_code,p.method,p.transaction_id,p.payer_number,p.submitted_amount,"
                      "p.status,p.verified_by,p.verified_at,o.user_id FROM shop_payments p "
                      "JOIN shop_orders o ON o.id=p.order_id ORDER BY p.id DESC LIMIT 40").fetchall()
    if not rows:
        return await message.answer("এখনো কোনো পেমেন্ট রেকর্ড নেই।")
    lines = ["💳 Payment Report (সর্বশেষ ৪০টি)"]
    for pid,code,method,txn,phone,amount,status,admin,verified,uid in rows:
        lines.append(f"\n#{pid} {code} · {status}\n{method} · Txn: {txn or '-'}\nনম্বর: {phone or '-'} · টাকা: {_money(amount) if amount is not None else '-'}\nক্রেতা: {uid} · যাচাইকারী: {admin or '-'}")
    await message.answer("\n".join(lines)[:4000])


@router.message(Command("shop_analytics"), ADMIN, PRIVATE)
async def shop_analytics(message: Message):
    now = time.time()
    lines = ["📊 Sales Analytics"]
    for label, days in (("আজ", 1), ("৭ দিন", 7), ("৩০ দিন", 30)):
        since = now - days * 86400
        count, revenue = db.execute("SELECT COUNT(*),COALESCE(SUM(amount),0) FROM shop_orders "
                                    "WHERE payment_status='Approved' AND created>=?", (since,)).fetchone()
        lines.append(f"{label}: {count} অর্ডার · ৳{revenue:,.2f}")
    lines.append("\nসেরা বিক্রি:")
    top = db.execute("SELECT p.name,COUNT(*) FROM shop_orders o JOIN shop_products p ON p.id=o.product_id "
                     "WHERE o.payment_status='Approved' GROUP BY p.id ORDER BY COUNT(*) DESC LIMIT 5").fetchall()
    lines.extend([f"• {name}: {count}" for name,count in top] or ["• এখনো বিক্রি নেই"])
    await message.answer("\n".join(lines))


@router.message(Command("vip_list"), ADMIN, PRIVATE)
async def vip_list(message: Message):
    rows = db.execute("SELECT user_id,username,full_name,vip_level,total_spending FROM shop_profiles "
                      "WHERE vip_level<>'Regular' ORDER BY total_spending DESC LIMIT 40").fetchall()
    await message.answer("🏆 VIP Members\n" + "\n".join(
        f"{uid} · @{username or '-'} · {name} · {level} · ৳{spent:,.0f}"
        for uid,username,name,level,spent in rows) if rows else "এখনো VIP সদস্য নেই।")


@router.message(Command("ticket_list"), ADMIN, PRIVATE)
async def ticket_list(message: Message):
    rows = db.execute("SELECT ticket_code,user_id,status,text FROM shop_tickets ORDER BY id DESC LIMIT 20").fetchall()
    await message.answer("\n\n".join(f"{code} · User {uid} · {status}\n{text[:250]}" for code,uid,status,text in rows) or "Ticket নেই।")


@router.message(Command("ticket_reply"), ADMIN, PRIVATE)
async def ticket_reply(message: Message, command: CommandObject, bot: Bot):
    parts = (command.args or "").split(maxsplit=1)
    if len(parts) != 2:
        return await message.answer("ব্যবহার: /ticket_reply TICKET_CODE উত্তর")
    row = db.execute("SELECT id,user_id FROM shop_tickets WHERE ticket_code=?", (parts[0].upper(),)).fetchone()
    if not row:
        return await message.answer("Ticket পাওয়া যায়নি।")
    db.execute("UPDATE shop_tickets SET admin_reply=?,updated=?,status='In Progress' WHERE id=?",
               (parts[1][:3000], time.time(), row[0]))
    await bot.send_message(row[1], f"📩 Max Support ({parts[0].upper()}):\n{parts[1][:3000]}")
    _audit(message.from_user.id, "ticket_reply", parts[0].upper())
    await message.answer("উত্তর পাঠানো হয়েছে।")


@router.message(Command("ticket_status"), ADMIN, PRIVATE)
async def ticket_status(message: Message, command: CommandObject):
    parts = (command.args or "").split()
    if len(parts) != 2 or parts[1] not in ("Open", "In Progress", "Resolved"):
        return await message.answer("ব্যবহার: /ticket_status TICKET_CODE Open|In Progress|Resolved")
    cur = db.execute("UPDATE shop_tickets SET status=?,updated=? WHERE ticket_code=?",
                     (parts[1], time.time(), parts[0].upper()))
    await message.answer("Status আপডেট হয়েছে।" if cur.rowcount else "Ticket পাওয়া যায়নি।")


@router.message(Command("shop_audit"), ADMIN, PRIVATE)
async def audit_log(message: Message):
    rows=db.execute("SELECT action,details,created FROM shop_audit ORDER BY id DESC LIMIT 20").fetchall()
    await message.answer("\n".join(f"{time.strftime('%Y-%m-%d %H:%M',time.localtime(t))} · {a} · {d}" for a,d,t in rows) or "Log খালি।")


@router.message(Command("shop_help"), ADMIN, PRIVATE)
async def shop_help(message: Message):
    await message.answer(
        "Max Shop Admin Commands\n"
        "/preset_add Category | Name | Price | Description\n"
        "Product file: document caption /preset_file PRODUCT_ID\n"
        "/presets · /preset_hide ID\n"
        "/files — আপলোড করা ফাইল দেখুন ও মুছুন\n"
        "/shop_dashboard · /shop_analytics · /shop_orders · /shop_payments\n"
        "/shop_payment_report · /vip_list · /shop_approve PAYMENT_ID · /shop_reject PAYMENT_ID কারণ\n"
        "/shop_redeliver ORDER_DB_ID (২৪ঘ/৩ বারের সীমা ছাড়াই আবার পাঠায়)\n"
        "/pw_log — কে কবে পাসওয়ার্ড আবার চেয়েছে\n"
        "/coupon_add CODE | percent|fixed | VALUE | YYYY-MM-DD | MAX_USES\n"
        "/shop_audit\n"
        "নতুন: /wishlist · /recommend · /invoice ORDER_CODE · /affiliate · /affiliate stats\n"
        "অ্যাডমিন: /crm USER_ID · /campaign_add Name | Cost · /campaign_roi · /cloudbackup · /cloudrestore\n"
        "/pay_timeout মিনিট — পেমেন্টের তথ্য না দিলে কতক্ষণে অর্ডার নিজে বাতিল হবে (০ = বন্ধ)\n\n"
        "Approve-এর জন্য ক্রেতার নম্বর, Txn ID, টাকা (দামের সমান) ও আপলোড করা ZIP লাগে।\nReject-এ কারণ দিতে হয়; কারণ ক্রেতাকে জানানো হয়।")

def _in_payment_session(message: Message) -> bool:
    """শুধু যার পেমেন্টের ফর্ম চলছে তার সাধারণ লেখা ধরে। নইলে মেসেজ পরের হ্যান্ডলারে (এআই, FAQ, /ask, /faq, /about) যেতে দেয়।
    (আগে এই হ্যান্ডলার ইনবক্সের সব লেখা ও কমান্ড আটকে দিত, তাই বট উত্তর দিত না।)"""
    user, text = message.from_user, (message.text or "")
    if not user or text.startswith("/"):
        return False
    return db.execute("SELECT 1 FROM shop_payment_sessions WHERE user_id=?", (user.id,)).fetchone() is not None


@router.message(F.text, PRIVATE, _in_payment_session)
async def collect_payment_details(message: Message, bot: Bot):
    """ক্রেতার কাছ থেকে নম্বর → Transaction ID → টাকার পরিমাণ নেয়; শেষে অ্যাডমিনকে কার্ড পাঠায়।"""
    if (message.text or "").startswith("/"):
        return
    session = db.execute("SELECT payment_id,stage FROM shop_payment_sessions WHERE user_id=?",
                         (message.from_user.id,)).fetchone()
    if not session:
        return
    pay_id, stage = session
    row = db.execute("SELECT p.order_id,p.status,o.amount,o.order_code,p.method FROM shop_payments p "
                     "JOIN shop_orders o ON o.id=p.order_id WHERE p.id=? AND p.user_id=?",
                     (pay_id, message.from_user.id)).fetchone()
    if not row or row[1] != "Pending":
        db.execute("DELETE FROM shop_payment_sessions WHERE user_id=?", (message.from_user.id,))
        return await message.answer("এই পেমেন্টটি আর সক্রিয় নেই। নতুন অর্ডার তৈরি করুন।")
    value = (message.text or "").strip()
    import pay_timeout
    kb = pay_timeout.cancel_keyboard(pay_id)
    if stage == "phone":
        digits = re.sub(r"\D", "", value)
        if digits.startswith("880"):
            digits = "0" + digits[3:]
        if not re.fullmatch(r"01[3-9]\d{8}", digits):
            return await message.answer("সঠিক বাংলাদেশি মোবাইল নম্বর দিন (যেমন 01XXXXXXXXX)।", reply_markup=kb)
        db.execute("UPDATE shop_payments SET payer_number=? WHERE id=?", (digits, pay_id))
        have_txn = db.execute("SELECT transaction_id FROM shop_payments WHERE id=?", (pay_id,)).fetchone()[0]
        if have_txn:  # Transaction ID আগেই দেওয়া হয়েছে
            return await _after_details(message, bot, pay_id)
        db.execute("UPDATE shop_payment_sessions SET stage='txid',created=? WHERE user_id=?",
                   (time.time(), message.from_user.id))
        return await message.answer("👉 এবার পেমেন্টের Transaction ID (TrxID) লিখুন।", reply_markup=kb)
    if stage == "txid":
        txn = value.upper()
        if not 4 <= len(txn) <= 100 or not re.fullmatch(r"[A-Z0-9-]+", txn):
            return await message.answer("Transaction ID সঠিকভাবে লিখুন (শুধু অক্ষর/সংখ্যা)।", reply_markup=kb)
        try:
            db.execute("UPDATE shop_payments SET transaction_id=? WHERE id=?", (txn, pay_id))
        except sqlite3.IntegrityError:
            return await message.answer("এই Transaction ID আগে জমা হয়েছে; একই ID দ্বিতীয়বার নেওয়া যায় না। সঠিক ID লিখুন।",
                                        reply_markup=kb)
        _order_event(row[0], "transaction_submitted", f"payment={pay_id}; transaction={txn}")
        return await _after_details(message, bot, pay_id)
    if stage == "amount":
        try:
            amount = float(value.replace(",", "").replace("৳", "").strip())
            if amount <= 0 or amount > 10000000:
                raise ValueError
        except ValueError:
            return await message.answer("সঠিক টাকার পরিমাণ লিখুন, যেমন 200", reply_markup=kb)
        db.execute("UPDATE shop_payments SET submitted_amount=? WHERE id=?", (amount, pay_id))
        return await _after_details(message, bot, pay_id)
