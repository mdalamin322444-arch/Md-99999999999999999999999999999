"""SMS দিয়ে অটো পেমেন্ট যাচাই: ফোনের SMS-ফরওয়ার্ডার অ্যাপ bKash/Nagad-এর SMS এখানে পাঠায়।"""
import hashlib
import hmac
import json
import logging
import os
import re
import time
from types import SimpleNamespace

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message
from aiohttp import web

import commerce
from admins import ADMIN_IDS
from config import config
from db import db

router = Router()
SENDERS = {"bkash": "bkash", "nagad": "nagad"}  # SMS যে নামে আসে → পেমেন্ট মাধ্যম
_AMOUNT = r"Tk\.?\s*([\d,]+(?:\.\d+)?)"
# শুধু "টাকা পেয়েছেন" ধরনের SMS; পাঠানো/ক্যাশআউটের SMS ধরা হয় না
_FORMATS = {
    "bkash": (rf"^You have received (?:payment )?{_AMOUNT} from ", r"TrxID\s+([A-Z0-9]{8,12})\b"),
    "nagad": (rf"^Money Received\.?\s+Amount:\s*{_AMOUNT}", r"TxnID:\s*([A-Z0-9]{8,12})\b"),
}


def secret() -> str:
    return hashlib.sha256(("sms|" + config.bot_token).encode()).hexdigest()[:32]


def parse_sms(sender: str, text: str):
    """ফেরত: (মাধ্যম, টাকা, TrxID) অথবা None।"""
    method = SENDERS.get((sender or "").strip().lower())
    if not method:
        return None
    head, trx = _FORMATS[method]
    text = (text or "").strip()
    amount, code = re.search(head, text, re.I), re.search(trx, text, re.I)
    if not amount or not code:
        return None
    return method, float(amount.group(1).replace(",", "")), code.group(1).upper()


async def try_approve(bot, pay_id: int) -> bool:
    row = db.execute(
        "SELECT s.trxid,s.amount,o.amount FROM shop_payments p JOIN shop_orders o ON o.id=p.order_id "
        "JOIN shop_sms s ON s.trxid=UPPER(p.transaction_id) AND s.method=p.method "
        "WHERE p.id=? AND p.status='Pending' AND o.status='Pending' AND s.used_payment IS NULL AND s.created>?",
        (pay_id, time.time() - 72 * 3600)).fetchone()
    if not row:
        return False
    trxid, paid, price = row
    if paid + 0.01 < price:
        await bot.send_message(config.admin_id, f"⚠️ Payment #{pay_id}: টাকা কম এসেছে (৳{paid:,.0f}/৳{price:,.0f})। নিজে দেখুন।")
        return False

    async def tell_admin(text, **kwargs):
        await bot.send_message(config.admin_id, "🤖 " + text, **kwargs)

    shim = SimpleNamespace(from_user=SimpleNamespace(id=config.admin_id), answer=tell_admin)
    db.execute("UPDATE shop_sms SET used_payment=? WHERE trxid=?", (pay_id, trxid))  # একটি SMS একবারই
    try:
        await commerce.approve_payment(shim, SimpleNamespace(args=str(pay_id), auto_verified=True), bot)
    finally:
        status = db.execute("SELECT status FROM shop_payments WHERE id=?", (pay_id,)).fetchone()[0]
        if status != "Approved":
            db.execute("UPDATE shop_sms SET used_payment=NULL WHERE trxid=?", (trxid,))
    return status == "Approved"


async def handle_sms(bot, sender: str, text: str) -> bool:
    parsed = parse_sms(sender, text)
    if not parsed:
        return False
    method, amount, trxid = parsed
    db.execute("INSERT OR IGNORE INTO shop_sms(trxid,method,amount,created) VALUES(?,?,?,?)",
               (trxid, method, amount, time.time()))
    row = db.execute("SELECT id FROM shop_payments WHERE UPPER(transaction_id)=? AND status='Pending'", (trxid,)).fetchone()
    if row:
        await try_approve(bot, row[0])
    return True


def webhook(bot):
    async def receive(request):
        if not hmac.compare_digest(request.match_info["key"].encode(), secret().encode()):
            return web.Response(status=403)
        try:
            data = json.loads(await request.text(), strict=False)
            ok = await handle_sms(bot, str(data.get("from", "")), str(data.get("text", "")))
        except (ValueError, AttributeError):
            return web.Response(status=400)
        except Exception:
            logging.exception("SMS প্রক্রিয়া করা যায়নি")
            return web.Response(status=500)
        return web.Response(text="OK" if ok else "IGNORED")
    return receive


def public_base() -> str:
    """বটের পাবলিক ঠিকানা: মেনুতে দেওয়া → Render-এর নিজের → না পেলে ফাঁকা (তখন বলে দেওয়া হয় কী করতে হবে)।"""
    import botset
    return (botset.get("public_url") or os.getenv("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")


@router.message(Command("smssetup"), F.from_user.id.in_(ADMIN_IDS), F.chat.type == "private")
async def setup_help(message: Message):
    base = public_base()
    if not base:
        return await message.answer(
            "এই বটের পাবলিক ওয়েব ঠিকানা এখনো জানা নেই, তাই লিংক বানাতে পারছি না।\n\n"
            "সমাধান: /settings → 📲 অটো পেমেন্ট → 'বটের ওয়েব ঠিকানা' ঘরে আপনার সার্ভারের ঠিকানা দিন "
            "(যেমন https://আপনার-নাম.onrender.com)। তারপর আবার এই বোতাম চাপুন।")
    await message.answer(
        "📲 SMS Forwarder অ্যাপে এই তিনটি বসান:\n\n"
        f"1️⃣ Webhook URL (চেপে কপি করুন):\n<code>{base}/sms/{secret()}</code>\n\n"
        "2️⃣ Body:\n<code>{\"from\":\"%from%\",\"text\":\"%text%\"}</code>\n\n"
        "3️⃣ Sender ফিল্টার: শুধু bKash আর NAGAD (দুটি আলাদা নিয়ম)।\n\n"
        "⚠️ এই URL কাউকে দেবেন না। সাজানো শেষে /smsstatus দিয়ে দেখুন SMS বটে পৌঁছাচ্ছে কি না।",
        parse_mode="HTML")


@router.message(Command("smsstatus"), F.from_user.id.in_(ADMIN_IDS), F.chat.type == "private")
async def sms_status(message: Message):
    total = db.execute("SELECT COUNT(*) FROM shop_sms").fetchone()[0]
    rows = db.execute("SELECT trxid,method,amount,created,used_payment FROM shop_sms ORDER BY created DESC LIMIT 5").fetchall()
    if not total:
        return await message.answer("📭 এখনো কোনো SMS বটে পৌঁছায়নি। /smssetup-এর ধাপগুলো আবার মিলিয়ে দেখুন, "
                                    "তারপর নিজের নম্বরে ছোট টাকা পাঠিয়ে পরীক্ষা করুন।")
    lines = [f"📥 এ পর্যন্ত {total}টি টাকা-পাওয়ার SMS এসেছে। সর্বশেষ কয়টি:"]
    for trxid, method, amount, created, used in rows:
        when = time.strftime("%d %b, %I:%M %p", time.localtime(created))
        lines.append(f"• {when} · {method} · ৳{amount:,.0f} · {trxid} · " + ("✅ অর্ডারে ব্যবহৃত" if used else "অপেক্ষায়"))
    await message.answer("\n".join(lines))
