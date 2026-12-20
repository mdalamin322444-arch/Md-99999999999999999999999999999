"""অ্যাডমিন মেনু (/admin): বোতাম দিয়ে ZIP আপলোড, পাসওয়ার্ড দেওয়া/পরীক্ষা, ZIP ও প্রোডাক্ট ডিলিট।"""
import html
import time

from aiogram import F, Router, Bot
from aiogram.filters import Command
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (Message, CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup)

from commerce import _audit, _encrypt_password, _decrypt_password
from admins import ADMIN_IDS, is_admin
from config import config
from db import db

router = Router()
PRIORITY = 10  # সাধারণ টেক্সট হ্যান্ডলারের আগে, যাতে পাসওয়ার্ড অন্য কোথাও না যায়
ADMIN = lambda event: is_admin(getattr(getattr(event, "from_user", None), "id", None))
PRIVATE = F.chat.type == "private"
_waiting = {}  # admin_id -> ("pw" | "zip", product_id)


def _kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows])


def password_state(encrypted) -> str:
    if not encrypted:
        return "❌ দেওয়া নেই"
    try:
        _decrypt_password(encrypted)
        return "✅ সেভ আছে"
    except Exception:
        return "⚠️ খোলা যাচ্ছে না, আবার দিন"


def _list_view():
    rows = db.execute("SELECT id,name,file_id,zip_password FROM shop_products "
                      "WHERE active=1 ORDER BY id DESC LIMIT 40").fetchall()
    keys = []
    for pid, name, file_id, pw in rows:
        ok = file_id and password_state(pw).startswith("✅")
        keys.append([(f"{'✅' if ok else '⚠️'} #{pid} {name[:35]}", f"adm:view:{pid}")])
    keys.append([("⚙️ মেনু সেটিংস", "ms:home")])
    text = "🛠 অ্যাডমিন মেনু\nপ্রোডাক্ট বেছে নিন। ⚠️ মানে ZIP বা পাসওয়ার্ড বাকি।"
    if not rows:
        text = "কোনো প্রোডাক্ট নেই। যোগ করতে:\n/preset_add Category | Name | Price | Description"
    return text, _kb(keys)


def _product_view(pid):
    row = db.execute("SELECT name,file_id,file_name,zip_password FROM shop_products "
                     "WHERE id=? AND active=1", (pid,)).fetchone()
    if not row:
        return None
    name, file_id, file_name, pw = row
    text = (f"#{pid} {name}\nZIP: {(file_name[4:] if file_name and file_name.startswith('AI::') else file_name) if file_id else '❌ নেই'}\n"
            f"পাসওয়ার্ড: {password_state(pw)}")
    keys = [[("📤 ZIP আপলোড/বদল", f"adm:zip:{pid}"), ("🔐 পাসওয়ার্ড দিন", f"adm:pw:{pid}")],
            [("👁 পাসওয়ার্ড পরীক্ষা", f"adm:test:{pid}")],
            [("🗑 ZIP ডিলিট", f"adm:askzip:{pid}"), ("❌ প্রোডাক্ট ডিলিট", f"adm:askdel:{pid}")],
            [("⬅️ তালিকা", "adm:list")]]
    return text, _kb(keys)


@router.message(Command("admin"), ADMIN, PRIVATE)
async def admin_menu(message: Message):
    _waiting.pop(message.from_user.id, None)
    text, markup = _list_view()
    await message.answer(text, reply_markup=markup)


@router.callback_query(F.data.startswith("adm:"), ADMIN)
async def admin_click(query: CallbackQuery):
    await query.answer()
    uid = query.from_user.id
    _waiting.pop(uid, None)
    parts = query.data.split(":")
    action = parts[1]
    if action == "list":
        text, markup = _list_view()
        return await query.message.answer(text, reply_markup=markup)
    if action == "upload":
        text, markup = _list_view()
        markup.inline_keyboard.insert(0, _kb([[("➕ নতুন প্রোডাক্ট + ZIP", "adm:new")]]).inline_keyboard[0])
        return await query.message.answer("কোন প্রোডাক্টে ZIP দেবেন?\n\n" + text, reply_markup=markup)
    if action == "new":
        _waiting[uid] = ("new", 0)
        return await query.message.answer("পাসওয়ার্ড দেওয়া ZIP ফাইলটি পাঠান।")
    pid = int(parts[2])
    view = _product_view(pid)
    if not view:
        return await query.message.answer("প্রোডাক্টটি আর নেই।")
    if action == "view":
        return await query.message.answer(view[0], reply_markup=view[1])
    if action in ("pw", "zip"):
        _waiting[uid] = (action, pid)
        ask = ("এখন শুধু পাসওয়ার্ডটি লিখে পাঠান।" if action == "pw"
               else "এখন ZIP ফাইলটি পাঠান। ক্যাপশনে পাসওয়ার্ড লিখে দিতে পারেন।")
        return await query.message.answer(f"#{pid}: {ask}\nবাতিল করতে /admin")
    if action == "test":
        pw = db.execute("SELECT zip_password FROM shop_products WHERE id=?", (pid,)).fetchone()[0]
        if not password_state(pw).startswith("✅"):
            return await query.message.answer(f"পাসওয়ার্ড: {password_state(pw)}")
        return await query.message.answer(
            f"#{pid}-এ সেভ করা পাসওয়ার্ড:\n<code>{html.escape(_decrypt_password(pw))}</code>\n"
            "ZIP খুলে মিলিয়ে নিন, তারপর এই মেসেজ মুছে দিন।", parse_mode="HTML")
    if action in ("askzip", "askdel"):
        what = "ZIP" if action == "askzip" else "প্রোডাক্ট"
        do = "delzip" if action == "askzip" else "del"
        return await query.message.answer(
            f"#{pid}-এর {what} ডিলিট করবেন? আগের ক্রেতারা আর এই ফাইল ডাউনলোড করতে পারবে না।",
            reply_markup=_kb([[("হ্যাঁ, ডিলিট", f"adm:{do}:{pid}"), ("না", f"adm:view:{pid}")]]))
    if action == "delzip":
        db.execute("UPDATE shop_products SET file_id=NULL,file_name=NULL WHERE id=?", (pid,))
    elif action == "del":
        # অর্ডারের ইতিহাস ঠিক রাখতে সারি থাকে, ফাইল ও পাসওয়ার্ড মুছে প্রোডাক্ট বন্ধ হয়
        db.execute("UPDATE shop_products SET active=0,file_id=NULL,file_name=NULL,zip_password=NULL WHERE id=?", (pid,))
    else:
        return
    _audit(uid, f"admin_{action}", f"product={pid}")
    text, markup = _list_view()
    await query.message.answer("✅ ডিলিট হয়েছে।\n\n" + text, reply_markup=markup)


def _is_waiting_text(message: Message) -> bool:
    state = _waiting.get(message.from_user.id)
    return bool(state and state[0] == "pw" and message.text and not message.text.startswith("/"))


def _is_waiting_zip(message: Message) -> bool:
    state = _waiting.get(message.from_user.id)
    return bool(state and state[0] == "zip" and not (message.caption or "").startswith("/"))


def save_password(admin_id: int, pid: int, password: str):
    db.execute("UPDATE shop_products SET zip_password=? WHERE id=?",
               (_encrypt_password(password), pid))
    _audit(admin_id, "preset_password_set", f"product={pid}")


async def _hide(message: Message):
    try:  # চ্যাটে পাসওয়ার্ড পড়ে না থাকুক
        await message.delete()
    except TelegramAPIError:
        pass


@router.message(F.text, ADMIN, PRIVATE, _is_waiting_text)
async def take_password(message: Message):
    _, pid = _waiting.pop(message.from_user.id)
    save_password(message.from_user.id, pid, message.text.strip())
    await _hide(message)
    view = _product_view(pid)
    if view:
        await message.answer("✅ পাসওয়ার্ড সেভ হয়েছে।\n\n" + view[0], reply_markup=view[1])


def parse_new(caption: str):
    """'নাম | দাম | পাসওয়ার্ড' → (নাম, দাম, পাসওয়ার্ড) অথবা None।"""
    parts = [p.strip() for p in (caption or "").split("|", 2)]
    if len(parts) != 3 or not parts[0] or not parts[2]:
        return None
    try:
        price = float(parts[1])
    except ValueError:
        return None
    return (parts[0][:100], price, parts[2]) if 0 <= price < 1e7 else None


def _is_waiting_new(message: Message) -> bool:
    state = _waiting.get(message.from_user.id)
    return bool(state and state[0] == "new")


@router.message(F.document, ADMIN, PRIVATE, _is_waiting_new)
async def take_new(message: Message):
    doc, parsed = message.document, parse_new(message.caption)
    if not (doc.file_name or "").lower().endswith(".zip") or not parsed:
        return await message.answer(".zip ফাইল পাঠান, ক্যাপশন: নাম | দাম | পাসওয়ার্ড\nবাতিল করতে /admin")
    name, price, password = parsed
    _waiting.pop(message.from_user.id, None)
    cur = db.execute("INSERT INTO shop_products(category,name,price,is_free,file_id,file_name,created) "
                     "VALUES('Preset',?,?,?,?,?,?)",
                     (name, price, int(price == 0), doc.file_id, doc.file_name, time.time()))
    save_password(message.from_user.id, cur.lastrowid, password)
    await _hide(message)
    text, markup = _product_view(cur.lastrowid)
    await message.answer("✅ নতুন প্রোডাক্ট তৈরি হয়েছে।\n\n" + text, reply_markup=markup)


@router.message(F.document, ADMIN, PRIVATE, _is_waiting_zip)
async def take_zip(message: Message):
    doc = message.document
    if not (doc.file_name or "").lower().endswith(".zip"):
        return await message.answer("শুধু .zip ফাইল পাঠান। বাতিল করতে /admin")
    _, pid = _waiting.pop(message.from_user.id)
    # নতুন ফাইলে পুরনো পাসওয়ার্ড ভুল হতে পারে, তাই আগেরটা মুছে যায়
    db.execute("UPDATE shop_products SET file_id=?,file_name=?,zip_password=NULL WHERE id=?",
               (doc.file_id, doc.file_name, pid))
    _audit(message.from_user.id, "preset_file", f"product={pid} file={doc.file_name}")
    password = (message.caption or "").strip()
    if password:
        save_password(message.from_user.id, pid, password)
        await _hide(message)
    else:
        _waiting[message.from_user.id] = ("pw", pid)
        return await message.answer("✅ ZIP যুক্ত হয়েছে। এখন এই ZIP-এর পাসওয়ার্ড লিখে পাঠান।")
    view = _product_view(pid)
    if view:
        await message.answer("✅ ZIP ও পাসওয়ার্ড সেভ হয়েছে।\n\n" + view[0], reply_markup=view[1])
