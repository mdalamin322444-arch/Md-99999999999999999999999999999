"""পয়েন্ট ডিসকাউন্ট, অর্ডার অটো-এক্সপায়ার ও দৈনিক অটো-ব্যাকআপ।"""
import asyncio
import csv
import io
import logging
import sqlite3
import time
from pathlib import Path
import os
import shutil
from types import SimpleNamespace

from aiogram import F, Router, Bot
from aiogram.filters import Command
from aiogram.types import (CallbackQuery, FSInputFile, BufferedInputFile,
                           InlineKeyboardButton, InlineKeyboardMarkup)

import order_rules
import commerce
from admins import ADMIN_IDS
from config import config
from db import db, get_setting, set_setting

router = Router()
router.callback_query.filter(F.message.chat.type == "private")


@router.callback_query(F.data.startswith("shop:points:"))
async def pay_with_points(query: CallbackQuery):
    await query.answer()
    try:
        oid = int(query.data.rsplit(":", 1)[1])
    except ValueError:
        return
    used = order_rules.use_points(db, oid, query.from_user.id)
    if not used:
        return await query.message.answer("এই অর্ডারে পয়েন্ট ব্যবহার করা যাবে না।")
    amount = db.execute("SELECT amount FROM shop_orders WHERE id=?", (oid,)).fetchone()[0]
    await query.message.answer(f"🏆 {used} পয়েন্ট ব্যবহার হয়েছে। এখন দিতে হবে ৳{amount:,.0f}।\n"
                               "ওপরের বোতাম থেকে পেমেন্ট মাধ্যম বেছে নিন।")


ADMIN = F.from_user.id.in_(ADMIN_IDS)


@router.callback_query(F.data.startswith("pay:"), ADMIN)
async def decide_payment(query: CallbackQuery, bot: Bot):
    """pay:ok:ID = Approve · pay:no:ID = Reject (কারণ বাছাই) · pay:rs:ID:কী = কারণসহ Reject।"""
    await query.answer()
    parts = query.data.split(":")
    action, pay_id = parts[1], parts[2]
    shim = SimpleNamespace(from_user=query.from_user, answer=query.message.answer)
    if action == "no":
        keys = [[InlineKeyboardButton(text=text, callback_data=f"pay:rs:{pay_id}:{key}")]
                for key, text in commerce.REJECT_REASONS.items()]
        keys.append([InlineKeyboardButton(text="↩️ ফিরে যান", callback_data=f"pay:back:{pay_id}")])
        return await query.message.answer(
            f"Payment #{pay_id} Reject করার কারণ বাছুন (ক্রেতাকে জানানো হবে)।\n"
            f"অন্য কারণ হলে লিখুন: /shop_reject {pay_id} আপনার কারণ",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=keys))
    if action == "back":
        return await query.message.delete()
    if action == "ok":
        await _close_buttons(query)
        return await commerce.approve_payment(shim, SimpleNamespace(args=pay_id), bot)
    if action == "rs":
        reason = commerce.REJECT_REASONS.get(parts[3] if len(parts) > 3 else "")
        if not reason:
            return
        await _close_buttons(query)
        return await commerce.reject_payment(shim, SimpleNamespace(args=f"{pay_id} {reason}"), bot)


async def _close_buttons(query: CallbackQuery):
    """একবার সিদ্ধান্ত নিলে বোতাম সরে যায়, যাতে দুইবার চাপা না যায়।"""
    try:
        await query.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


@router.callback_query(F.data == "rep:show", ADMIN)
async def show_report(query: CallbackQuery):
    await query.answer()
    await query.message.answer(order_rules.report(db))


def _safe(value):
    """Excel-এ ফর্মুলা হিসেবে চালু হওয়া ঠেকায়।"""
    text = str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@")) else text


@router.message(Command("shop_payment_csv"), ADMIN, F.chat.type == "private")
async def export_payment_csv(message):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["payment_id", "order", "user_id", "method", "payer_number", "transaction_id",
                     "submitted_amount", "order_amount", "status", "verified_by", "verified_at"])
    rows = db.execute("SELECT p.id,o.order_code,o.user_id,p.method,p.payer_number,p.transaction_id,"
                      "p.submitted_amount,o.amount,p.status,p.verified_by,p.verified_at "
                      "FROM shop_payments p JOIN shop_orders o ON o.id=p.order_id ORDER BY p.id DESC")
    for row in rows:
        writer.writerow([_safe(v) if v is not None else "" for v in row])
    await message.answer_document(BufferedInputFile(out.getvalue().encode("utf-8-sig"), "payment-report.csv"))


@router.callback_query(F.data == "rep:csv", ADMIN)
async def export_csv(query: CallbackQuery):
    await query.answer()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["order", "user_id", "product", "amount", "status", "payment", "created"])
    for row in db.execute("SELECT o.order_code,o.user_id,p.name,o.amount,o.status,o.payment_status,"
                          "datetime(o.created,'unixepoch','+6 hours') FROM shop_orders o "
                          "JOIN shop_products p ON p.id=o.product_id ORDER BY o.id"):
        writer.writerow([_safe(v) for v in row])
    await query.message.answer_document(BufferedInputFile(out.getvalue().encode("utf-8-sig"), "orders.csv"))


def _backup_dir() -> Path:
    raw = get_setting("backup_dir") or os.getenv("BACKUP_DIR") or "backups"
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = Path(__file__).resolve().parent / path
    path.mkdir(parents=True, exist_ok=True)
    return path


def prune_backups() -> int:
    """নির্ধারিত দিনের চেয়ে পুরোনো লোকাল SQLite ব্যাকআপ সরায়; মূল DB স্পর্শ করে না।"""
    keep_days = max(1, int(get_setting("backup_retention_days", "90") or 90))
    cutoff = time.time() - keep_days * 86400
    removed = 0
    for path in _backup_dir().glob("maxbot-backup-*.db"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:
            logging.exception("পুরোনো ব্যাকআপ পরিষ্কার করা যায়নি: %s", path)
    return removed


async def send_backup(bot: Bot):
    path = _backup_dir() / f"maxbot-backup-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000:03d}.db"
    copy = sqlite3.connect(path)
    try:
        db.backup(copy)
    finally:
        copy.close()
    prune_backups()
    sent = await bot.send_document(config.admin_id, FSInputFile(path),
                                   caption="💾 ডাটাবেস ব্যাকআপ। লোকাল Persistent Storage-এও কপি রাখা হয়েছে। ফিরিয়ে আনতে ফাইলটি /restore ক্যাপশনে পাঠান।")
    await _pin_backup(bot, sent.message_id)


async def _pin_backup(bot: Bot, message_id: int):
    """ব্যাকআপ মেসেজ পিন করে রাখে; নতুন করে চালুতে বট এটা থেকেই সব ডাটা ফেরত আনে। ফাঁকা ডাটাবেস পিন হয় না।"""
    import autorestore
    if autorestore.real_data_count(lambda sql: db.execute(sql).fetchone()[0]) == 0:
        return
    try:
        await bot.pin_chat_message(config.admin_id, message_id, disable_notification=True)
        old = get_setting("pinned_backup_msg")
        set_setting("pinned_backup_msg", str(message_id))
        if old and old != str(message_id):
            try:
                await bot.unpin_chat_message(config.admin_id, int(old))
            except Exception:
                pass
    except Exception:
        logging.exception("ব্যাকআপ পিন করা যায়নি")


def _backup_hours() -> int:
    try:
        return max(1, min(int(float(get_setting("backup_hours", "6") or 6)), 168))
    except (TypeError, ValueError):
        return 6


async def background(bot: Bot):
    while True:
        order_rules.expire(db)
        for oid, uid, code in order_rules.to_remind(db):
            db.execute("INSERT INTO shop_order_events(order_id,event,created) VALUES(?,'reminded',?)", (oid, time.time()))
            try:
                await bot.send_message(uid, f"⏳ Order {code}-এর পেমেন্ট বাকি আছে। টাকা পাঠিয়ে থাকলে /txid দিয়ে ID জমা দিন।")
            except Exception:
                logging.info("রিমাইন্ডার পাঠানো যায়নি: %s", code)
        if get_setting("backup_on", "1") == "1" and time.time() - float(get_setting("last_backup", 0)) >= _backup_hours() * 3600:
            try:
                await send_backup(bot)
                set_setting("last_backup", str(time.time()))
            except Exception:
                logging.exception("অটো-ব্যাকআপ পাঠানো যায়নি")
        else:
            try:
                prune_backups()
            except Exception:
                logging.exception("ব্যাকআপ retention cleanup ব্যর্থ")
        await asyncio.sleep(600)
