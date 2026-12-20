"""পেমেন্টের তথ্য দেওয়ার সময়সীমা ও বাতিল।

- ক্রেতা ধাপে ধাপে (Transaction ID → নম্বর → টাকা) তথ্য দেয়; প্রতি ধাপে "❌ বাতিল" বোতাম থাকে।
- নির্ধারিত সময়ের মধ্যে কিছু না দিলে অর্ডার নিজে থেকে বাতিল হয়, ক্রেতা আবার স্বাভাবিকভাবে মেসেজ করতে পারে।
- সময় অ্যাডমিন নিজে বদলাতে পারেন: /pay_timeout 15   (০ দিলে অটো-বাতিল বন্ধ)
"""
import asyncio
import logging
import time

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

import order_rules
from admins import ADMIN_IDS
from config import config
from db import db

router = Router()
MAX_MINUTES = 1440
ADMIN = F.from_user.id.in_(ADMIN_IDS)


def timeout_minutes() -> int:
    import botset  # সেটিং মেনু: 🛒 শপ ও পেমেন্ট → পেমেন্টের তথ্য দেওয়ার সময়সীমা
    return max(0, min(botset.get_int("pay_timeout_min"), MAX_MINUTES))


def cancel_keyboard(pay_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="❌ বাতিল", callback_data=f"paycancel:{pay_id}")]])


def cancel_payment(pay_id: int, why: str) -> str:
    """তথ্য দেওয়া অসম্পূর্ণ পেমেন্ট ও অর্ডার বাতিল করে। অর্ডার কোড ফেরত দেয় (বাতিল না হলে '')।"""
    row = db.execute("SELECT order_id,user_id,status FROM shop_payments WHERE id=?", (pay_id,)).fetchone()
    if not row or row[2] != "Pending":
        return ""
    order_id, user_id, _ = row
    db.execute("DELETE FROM shop_payment_sessions WHERE user_id=? AND payment_id=?", (user_id, pay_id))
    # Transaction ID/নম্বর মুছে ফেলা হয়, যাতে ক্রেতা নতুন অর্ডারে একই ID আবার দিতে পারে
    db.execute("UPDATE shop_payments SET status='Cancelled',transaction_id=NULL WHERE id=? AND status='Pending'", (pay_id,))
    now = time.time()
    db.execute("UPDATE shop_orders SET status='Cancelled',updated=? WHERE id=? AND status='Pending' "
               "AND payment_status<>'Approved'", (now, order_id))
    order_rules.release(db, order_id)
    db.execute("INSERT INTO shop_order_events(order_id,event,details,created) VALUES(?,?,?,?)",
               (order_id, "payment_cancelled", why[:200], now))
    code = db.execute("SELECT order_code FROM shop_orders WHERE id=?", (order_id,)).fetchone()
    return code[0] if code else ""


def expired_sessions(now: float, minutes: int):
    if minutes <= 0:
        return []
    return db.execute("SELECT user_id,payment_id FROM shop_payment_sessions WHERE created<?",
                      (now - minutes * 60,)).fetchall()


@router.callback_query(F.data.startswith("paycancel:"))
async def cancel_by_user(query: CallbackQuery):
    try:
        pay_id = int(query.data.split(":", 1)[1])
    except ValueError:
        return await query.answer()
    session = db.execute("SELECT 1 FROM shop_payment_sessions WHERE user_id=? AND payment_id=?",
                         (query.from_user.id, pay_id)).fetchone()
    owner = db.execute("SELECT user_id FROM shop_payments WHERE id=?", (pay_id,)).fetchone()
    if not session or not owner or owner[0] != query.from_user.id:
        await query.answer("এই পেমেন্ট আর বাতিল করা যাবে না।", show_alert=True)
        return
    code = cancel_payment(pay_id, f"user={query.from_user.id}")
    await query.answer()
    try:
        await query.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await query.message.answer(f"❌ অর্ডার {code} বাতিল করা হয়েছে। আবার কিনতে চাইলে /start দিয়ে নতুন অর্ডার করুন।"
                               if code else "অর্ডারটি আগেই বাতিল বা নিষ্পত্তি হয়েছে।")


@router.message(Command("pay_timeout"), F.chat.type == "private", ADMIN)
async def set_timeout(message: Message, command: CommandObject):
    arg = (command.args or "").strip()
    if not arg:
        now = timeout_minutes()
        state = "বন্ধ" if now == 0 else f"{now} মিনিট"
        return await message.answer(f"পেমেন্টের তথ্য দেওয়ার সময়সীমা এখন: {state}\n"
                                    "বদলাতে: /pay_timeout মিনিট   (যেমন /pay_timeout 15, বন্ধ করতে /pay_timeout 0)")
    try:
        minutes = int(float(arg))
        if not 0 <= minutes <= MAX_MINUTES:
            raise ValueError
    except ValueError:
        return await message.answer(f"০ থেকে {MAX_MINUTES} এর মধ্যে মিনিট লিখুন, যেমন /pay_timeout 15")
    import botset
    botset.save("pay_timeout_min", str(minutes))
    await message.answer("✅ অটো-বাতিল বন্ধ করা হয়েছে।" if minutes == 0 else
                         f"✅ এখন থেকে {minutes} মিনিটের মধ্যে পেমেন্টের তথ্য না দিলে অর্ডার নিজে থেকে বাতিল হবে।")


async def background(bot):
    while True:
        try:
            for user_id, pay_id in expired_sessions(time.time(), timeout_minutes()):
                minutes = timeout_minutes()
                code = cancel_payment(pay_id, "timeout")
                if not code:
                    db.execute("DELETE FROM shop_payment_sessions WHERE user_id=? AND payment_id=?", (user_id, pay_id))
                    continue
                try:
                    await bot.send_message(
                        user_id, f"⌛ সময় শেষ! {minutes} মিনিটের মধ্যে পেমেন্টের তথ্য না পাওয়ায় অর্ডার {code} বাতিল হয়েছে।\n"
                                 "আবার কিনতে চাইলে /start দিয়ে নতুন অর্ডার করুন। এখন আপনি স্বাভাবিকভাবে মেসেজ করতে পারবেন।")
                except Exception:
                    logging.info("অটো-বাতিলের মেসেজ পাঠানো যায়নি: %s", code)
        except Exception:
            logging.exception("পেমেন্ট সময়সীমা পরীক্ষা ব্যর্থ")
        await asyncio.sleep(20)
