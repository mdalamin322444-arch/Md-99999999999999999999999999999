"""অ্যাডমিন: ZIP পাঠান → পাসওয়ার্ড যাচাই → (AI বা নিজে) নাম ও ক্যাপশন → দাম → প্রোডাক্ট।

AI লেখার পর ✏️ নাম/ক্যাপশন এডিট, 🔁 আবার AI, 🗑 বাদ দিয়ে নিজে লেখা — তারপর ✅ রাখুন।

সব ধাপ শেষ না হওয়া পর্যন্ত ডাটাবেসে কিছু লেখা হয় না, তাই Cancel করলে আগের কিছু বদলায় না।
"""
import asyncio
import html
import io
import re
import time

import pyzipper
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import CommandObject, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

import admin_menu
import commerce
import post_buttons
from admins import ADMIN_IDS, is_admin
from config import config
from db import db, get_setting

router = Router()
PRIORITY = 5
ADMIN = lambda event: is_admin(getattr(getattr(event, "from_user", None), "id", None))
PRIVATE = F.chat.type == "private"
MAX_DOWNLOAD = 20 * 1024 * 1024   # Telegram Bot API-র ডাউনলোড সীমা
MAX_UNPACKED = 500 * 1024 * 1024  # zip bomb থেকে সুরক্ষা
_state = {}  # admin_id -> dict


def check_zip(data: bytes, password: str) -> str:
    """ফেরত: ok | wrong | nopassword | broken | toobig"""
    try:
        with pyzipper.AESZipFile(io.BytesIO(data)) as zf:
            files = [i for i in zf.infolist() if not i.is_dir()]
            locked = [i for i in files if i.flag_bits & 1]
            if not locked:
                return "nopassword"
            if sum(i.file_size for i in files) > MAX_UNPACKED:
                return "toobig"
            zf.setpassword(password.encode())
            try:
                for info in locked:
                    with zf.open(info) as f:
                        while f.read(1 << 20):
                            pass
            except Exception:
                return "wrong"
        return "ok"
    except Exception:
        return "broken"


def _kb(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows])


CANCEL = [("❌ Cancel", "wiz:cancel")]


def _review_text(state: dict) -> str:
    """AI-র তৈরি নাম ও ক্যাপশন দেখানোর লেখা; অ্যাডমিন এখান থেকে এডিট বা বাদ দিতে পারেন।"""
    return ("✅ AI নাম ও ক্যাপশন তৈরি করেছে। চাইলে এডিট করুন, না চাইলে বাদ দিন।\n\n"
            f"📦 ZIP-এর নাম: {html.escape(str(state.get('file_name') or '').removeprefix('AI::'))}\n"
            f"🎨 প্রোডাক্টের নাম: {html.escape(state.get('name', ''))}\n\n"
            f"📝 ক্যাপশন:\n{html.escape(state.get('desc', ''))}")


def _review_kb() -> InlineKeyboardMarkup:
    return _kb([("✅ এভাবেই রাখুন", "wiz:keep")],
               [("✂️ লাইন বাছাই (রাখুন/বাদ)", "wiz:lines")],
               [("🔤 শব্দ/অক্ষর বদলান বা মুছুন", "wiz:find")],
               [("✏️ নাম এডিট", "wiz:editname"), ("✏️ পুরো ক্যাপশন নতুন লিখুন", "wiz:editdesc")],
               [("🔁 আবার AI দিয়ে লিখুন", "wiz:regen")],
               [("🗑 AI-র লেখা বাদ, নিজে লিখব", "wiz:discard")], CANCEL)


MAX_LINES = 30
FIND_HELP = (
    "🔤 ক্যাপশনের যেটুকু বদলাতে বা মুছতে চান, প্রতি লাইনে একটি করে লিখে পাঠান:\n\n"
    "• বদলাতে:  পুরোনো => নতুন\n"
    "• মুছতে:  - যে শব্দ/অক্ষর মুছবেন\n"
    "• শেষে নতুন লাইন যোগ:  + নতুন লাইন\n"
    "• শুরুতে নতুন লাইন যোগ:  ^ নতুন লাইন\n\n"
    "উদাহরণ:\n"
    "আকর্ষণীয় => সুন্দর\n"
    "- আজই সংগ্রহ করুন\n"
    "+ 📩 অর্ডার করতে ইনবক্স করুন\n\n"
    "একসাথে অনেক লাইন পাঠাতে পারবেন।")


def apply_find_edits(desc: str, text: str):
    """'পুরোনো => নতুন', '- মুছুন', '+ শেষে যোগ', '^ শুরুতে যোগ' নিয়মে ক্যাপশন বদলায়। (নতুন ক্যাপশন, রিপোর্ট) ফেরত দেয়।"""
    report = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if "=>" in line:
            old, new = (x.strip() for x in line.split("=>", 1))
            if not old:
                report.append(f"⚠️ বোঝা যায়নি: {line}")
            elif old not in desc:
                report.append(f"❌ পাওয়া যায়নি: {old}")
            else:
                n = desc.count(old)
                desc = desc.replace(old, new)
                report.append(f"✅ বদলেছে ({n}টি): {old} → {new}")
        elif line[0] == "-":
            old = line[1:].strip()
            if not old:
                report.append(f"⚠️ বোঝা যায়নি: {line}")
            elif old not in desc:
                report.append(f"❌ পাওয়া যায়নি: {old}")
            else:
                n = desc.count(old)
                desc = desc.replace(old, "")
                report.append(f"✅ মুছেছে ({n}টি): {old}")
        elif line[0] == "+" and line[1:].strip():
            desc = desc.rstrip("\n") + "\n" + line[1:].strip()
            report.append(f"✅ শেষে যোগ: {line[1:].strip()}")
        elif line[0] == "^" and line[1:].strip():
            desc = line[1:].strip() + "\n" + desc.lstrip("\n")
            report.append(f"✅ শুরুতে যোগ: {line[1:].strip()}")
        else:
            report.append(f"⚠️ বোঝা যায়নি: {line}")
    desc = re.sub(r"[ \t]+\n", "\n", desc)
    desc = re.sub(r"[ \t]{2,}", " ", desc)
    desc = re.sub(r"\n{3,}", "\n\n", desc).strip()
    return desc[:2500], report


def _lines_kb(state: dict) -> InlineKeyboardMarkup:
    rows = []
    for i, line in enumerate(state["lines"]):
        short = line if len(line) <= 38 else line[:37] + "…"
        rows.append([(("✅ " if state["keep"][i] else "❌ ") + short, f"wiz:ln:{i}")])
    rows += [[("✔️ সম্পন্ন (✅ লাইনগুলো থাকবে)", "wiz:lndone")], [("↩️ ফিরে যান", "wiz:back")], CANCEL]
    return _kb(*rows)


async def _show_review(message, state: dict):
    state["step"] = "ai_review"
    return await message.answer(_review_text(state), parse_mode="HTML", reply_markup=_review_kb())


def _step(message: Message) -> str:
    uid = message.from_user.id
    if admin_menu._waiting.get(uid) and admin_menu._waiting[uid][0] != "new":
        return ""  # অ্যাডমিন মেনুর কাজ চলছে
    return _state.get(uid, {}).get("step", "")


def _is_new_zip(message: Message) -> bool:
    waiting = admin_menu._waiting.get(message.from_user.id)
    name = (message.document.file_name or "").lower()
    return name.endswith(".zip") and not (message.caption or "").startswith("/")


@router.message(F.document, ADMIN, PRIVATE, _is_new_zip)
async def got_zip(message: Message, bot: Bot):
    uid, doc = message.from_user.id, message.document
    waiting = admin_menu._waiting.pop(uid, None)
    pid = waiting[1] if waiting and waiting[0] == "zip" else 0  # আগের প্রোডাক্টে ZIP যোগ
    _state.pop(uid, None)
    if (doc.file_size or 0) > MAX_DOWNLOAD:
        return await message.answer("❌ ZIP ২০ MB-এর বড়, তাই পাসওয়ার্ড যাচাই করা যাবে না। ছোট ZIP দিন।")
    try:
        buf = await bot.download(doc.file_id)
    except TelegramAPIError:
        return await message.answer("❌ ফাইলটি ডাউনলোড করা যায়নি। আবার পাঠান।")
    data = buf.read()
    state = check_zip(data, "")
    if state == "nopassword":
        return await message.answer("❌ এই ZIP-এ পাসওয়ার্ড নেই। পাসওয়ার্ড দেওয়া ZIP পাঠান।")
    if state in ("broken", "toobig"):
        return await message.answer("❌ ZIP ফাইলটি খোলা যাচ্ছে না বা অতিরিক্ত বড়।")
    _state[uid] = {"step": "password", "data": data, "file_id": doc.file_id, "file_name": doc.file_name, "pid": pid}
    await message.answer("🔐 এই ZIP-এর পাসওয়ার্ড লিখে পাঠান।", reply_markup=_kb(CANCEL))


@router.message(F.text, ADMIN, PRIVATE, lambda m: bool(_step(m)) and not m.text.startswith("/"))
async def got_text(message: Message):
    uid = message.from_user.id
    s, text = _state[uid], message.text.strip()
    step = s["step"]
    if step == "password":
        try:
            await message.delete()  # চ্যাটে পাসওয়ার্ড না থাকুক
        except TelegramAPIError:
            pass
        result = await asyncio.to_thread(check_zip, s["data"], text)
        if _state.get(uid) is not s:  # যাচাই চলাকালে Cancel হয়েছে
            return
        if result != "ok":
            return await message.answer("❌ পাসওয়ার্ড ভুল। আবার লিখুন।", reply_markup=_kb(CANCEL))
        s["password"] = text
        if s["pid"]:  # আগের প্যাক: শুধু দাম লাগবে
            s.pop("data", None)
            s["step"] = "price"
            return await message.answer("✅ পাসওয়ার্ড সঠিক।\n💰 দাম লিখুন (ফ্রি হলে 0)।", reply_markup=_kb(CANCEL))
        s["step"] = "caption_mode"
        if (get_setting("zip_ai_upload_enabled", "1") or "1") == "1":
            rows = [[("🤖 AI দিয়ে নাম ও ক্যাপশন লিখুন", "wiz:ai")],
                    [("✍️ নিজে নাম ও ক্যাপশন লিখব", "wiz:manual")], CANCEL]
        else:
            rows = [[("✍️ নিজে নাম ও ক্যাপশন লিখব", "wiz:manual")], CANCEL]
        return await message.answer("✅ ZIP পাসওয়ার্ড সঠিক।\n\nক্যাপশন ও প্রোডাক্টের নাম কীভাবে তৈরি করবেন?",
                                    reply_markup=_kb(*rows))
    if step == "caption_mode":
        return await message.answer("নিচের দুটি বোতামের একটি নির্বাচন করুন।", reply_markup=_kb([("🤖 AI দিয়ে নাম ও ক্যাপশন লিখুন", "wiz:ai"), ("✍️ নিজে লিখব", "wiz:manual")], CANCEL))
    if step == "ai_review":
        return await message.answer("নিচের বোতাম থেকে বেছে নিন: রাখুন, এডিট করুন বা বাদ দিন।", reply_markup=_review_kb())
    if step == "ai_lines":
        return await message.answer("উপরের বোতামে চেপে লাইন রাখুন/বাদ দিন, তারপর ✔️ সম্পন্ন চাপুন।")
    if step == "edit_find":
        s["desc"], report = apply_find_edits(s.get("desc", ""), text)
        await message.answer("\n".join(report) or "কিছু বদলায়নি।")
        return await _show_review(message, s)
    if step == "edit_name":
        s["name"] = text[:100]
        return await _show_review(message, s)
    if step == "edit_desc":
        s["desc"] = text[:2500]
        return await _show_review(message, s)
    if step == "name":
        s.update(name=text[:100], step="price")
        return await message.answer("💰 দাম লিখুন (ফ্রি হলে 0)।", reply_markup=_kb(CANCEL))
    if step == "price":
        try:
            price = float(text)
            if not 0 <= price < 1e7:
                raise ValueError
        except ValueError:
            return await message.answer("শুধু সংখ্যা লিখুন, যেমন 0 বা 150।", reply_markup=_kb(CANCEL))
        s["price"] = price
        if s["pid"]:
            _state.pop(uid)
            pid = s["pid"]
            db.execute("UPDATE shop_products SET file_id=?,file_name=?,price=?,is_free=? WHERE id=?",
                       (s["file_id"], s["file_name"], price, int(price == 0), pid))
            admin_menu.save_password(uid, pid, s["password"])
            return await message.answer(
                f"✅ ZIP ও দাম যুক্ত হয়েছে।\n\n{post_text(pid)}", parse_mode="HTML",
                reply_markup=_kb([("📢 চ্যানেল ও গ্রুপে পোস্ট করুন", f"wiz:post:{pid}")]))
        if s.get("desc"):  # AI (বা এডিট করা) ক্যাপশন আছে: আবার বিবরণ না চেয়ে সেটাই সেভ হবে
            return await _save(message, uid, s["desc"])
        s["step"] = "desc"
        return await message.answer("📄 বিবরণ লিখুন, অথবা Skip চাপুন।",
                                    reply_markup=_kb([("⏭ Skip", "wiz:skip")], CANCEL))
    await _save(message, uid, text)


async def _save(message: Message, uid: int, desc: str):
    s = _state.pop(uid)
    cur = db.execute(
        "INSERT INTO shop_products(category,name,description,price,is_free,file_id,file_name,created) "
        "VALUES('Preset',?,?,?,?,?,?,?)",
        (s["name"], desc[:2500], s["price"], int(s["price"] == 0), s["file_id"], s["file_name"], time.time()))
    pid = cur.lastrowid
    admin_menu.save_password(uid, pid, s["password"])
    await message.answer(f"✅ প্রোডাক্ট তৈরি হয়েছে। ID: {pid}\n\n{post_text(pid)}", parse_mode="HTML",
                         reply_markup=_kb([("📢 চ্যানেল ও গ্রুপে পোস্ট করুন", f"wiz:post:{pid}")]))


def post_text(pid: int) -> str:
    row = db.execute("SELECT name,description,price,is_free FROM shop_products WHERE id=? AND active=1 AND (is_free=1 OR price>0)",
                     (pid,)).fetchone()
    if not row:
        return ""
    name, desc, price, free = row
    cost = "সম্পূর্ণ ফ্রি" if free or price <= 0 else f"৳{price:,.0f}"
    desc = (desc or "").strip()[:600]
    return ("✨🔥 <b>NEW PRESET</b> 🔥✨\n━━━━━━━━━━━━━━\n"
            f"🎨 <b>{html.escape(name)}</b>\n"
            f"💰 দাম: <b>{cost}</b>\n"
            + (f"\n📝 {html.escape(desc)}\n" if desc else "")
            + "━━━━━━━━━━━━━━\n👇 অর্ডার করতে নিচের বোতাম চাপুন")


@router.callback_query(F.data.startswith("wiz:"), ADMIN)
async def wizard_click(query: CallbackQuery, bot: Bot):
    await query.answer()
    uid, parts = query.from_user.id, query.data.split(":")
    if parts[1] == "cancel":
        done = _state.pop(uid, None)
        return await query.message.answer("❌ বাতিল হয়েছে। কিছু সেভ হয়নি।" if done else "চলমান কোনো কাজ নেই।")
    if parts[1] == "manual":
        state = _state.get(uid)
        if not state or state.get("step") != "caption_mode":
            return await query.message.answer("চলমান ZIP আপলোড পাওয়া যায়নি। আবার ZIP পাঠান।")
        state.pop("data", None)
        state["step"] = "name"
        return await query.message.answer("📝 প্রোডাক্টের নাম লিখুন।", reply_markup=_kb(CANCEL))
    if parts[1] in ("ai", "regen"):
        if (get_setting("zip_ai_upload_enabled", "1") or "1") != "1":
            return await query.message.answer("Owner সেটিংসে AI ZIP metadata বন্ধ আছে।")
        state = _state.get(uid)
        need = "caption_mode" if parts[1] == "ai" else "ai_review"
        if not state or state.get("step") != need or "data" not in state:
            return await query.message.answer("চলমান ZIP আপলোড পাওয়া যায়নি। আবার ZIP পাঠান।")
        await query.message.answer("🤖 AI ZIP-এর ভেতরের ছবি ও ফাইলের নাম পরীক্ষা করে নাম ও ক্যাপশন তৈরি করছে। একটু অপেক্ষা করুন…")
        try:
            import zip_ai
            generated = await zip_ai.generate_zip_metadata(state["data"], state["password"], state.get("orig_file_name") or state.get("file_name", ""))
        except Exception as exc:
            import logging
            logging.warning("ZIP AI metadata generation failed: %s", exc)
            generated = None
        if _state.get(uid) is not state:
            return
        if not generated:
            rows = [[("✍️ নিজে লিখব", "wiz:discard")], CANCEL] if parts[1] == "ai" else [[("✏️ নাম/ক্যাপশন এডিট করুন", "wiz:back")], CANCEL]
            return await query.message.answer(
                "❌ AI দিয়ে নাম/ক্যাপশন তৈরি করা যায়নি। Gemini API Key ও ইন্টারনেট সংযোগ পরীক্ষা করুন।\n"
                "আপনি চাইলে নিজে লিখতে পারবেন।", reply_markup=_kb(*rows))
        state.setdefault("orig_file_name", state.get("file_name"))
        state["name"] = generated["name"][:100]
        state["desc"] = generated["caption"][:2500]
        if (get_setting("zip_ai_filename_enabled", "1") or "1") == "1":
            state["file_name"] = "AI::" + generated["file_name"]
        return await _show_review(query.message, state)
    state = _state.get(uid)
    editing = ("ai_review", "edit_name", "edit_desc", "ai_lines", "edit_find")
    if parts[1] in ("lines", "find", "ln", "lndone"):
        if not state or state.get("step") not in editing or "desc" not in state:
            return await query.message.answer("চলমান ZIP আপলোড পাওয়া যায়নি। আবার ZIP পাঠান।")
        if parts[1] == "find":
            state["step"] = "edit_find"
            return await query.message.answer(FIND_HELP + f"\n\nবর্তমান ক্যাপশন:\n<code>{html.escape(state['desc'])}</code>", parse_mode="HTML",
                                              reply_markup=_kb([("↩️ ফিরে যান", "wiz:back")], CANCEL))
        if parts[1] == "lines":
            lines = [x.strip() for x in state["desc"].splitlines() if x.strip()]
            if not lines or len(lines) > MAX_LINES:
                return await query.message.answer("এই ক্যাপশনে লাইন বাছাই করা যাচ্ছে না। 🔤 শব্দ/অক্ষর বদলান বা মুছুন ব্যবহার করুন।")
            state.update(step="ai_lines", lines=lines, keep=[True] * len(lines))
            return await query.message.answer("✂️ যে লাইন রাখবেন না সেটায় চাপুন (❌ হবে)। আবার চাপলে ✅ ফিরবে। শেষে ✔️ সম্পন্ন চাপুন।",
                                              reply_markup=_lines_kb(state))
        if state.get("step") != "ai_lines" or "lines" not in state:
            return await query.message.answer("লাইন বাছাই চলছে না। আবার ✂️ লাইন বাছাই চাপুন।")
        if parts[1] == "ln":
            try:
                i = int(parts[2])
                state["keep"][i] = not state["keep"][i]
            except (ValueError, IndexError):
                return
            try:
                await query.message.edit_reply_markup(reply_markup=_lines_kb(state))
            except TelegramAPIError:
                pass
            return
        kept = [x for x, k in zip(state["lines"], state["keep"]) if k]
        if not kept:
            return await query.message.answer("কমপক্ষে একটি লাইন রাখতে হবে।")
        state["desc"] = "\n".join(kept)[:2500]
        state.pop("lines", None); state.pop("keep", None)
        return await _show_review(query.message, state)
    if parts[1] in ("keep", "editname", "editdesc", "discard", "back"):
        ok_steps = editing if parts[1] in ("keep", "back", "editname", "editdesc") else editing + ("caption_mode",)
        if not state or state.get("step") not in ok_steps:
            return await query.message.answer("চলমান ZIP আপলোড পাওয়া যায়নি। আবার ZIP পাঠান।")
        state.pop("lines", None); state.pop("keep", None)
        if parts[1] == "back":
            return await _show_review(query.message, state)
        if parts[1] == "keep":
            state.pop("data", None)
            state["step"] = "price"
            return await query.message.answer("✅ রাখা হলো।\n💰 এখন দাম লিখুন (ফ্রি হলে 0)।", reply_markup=_kb(CANCEL))
        if parts[1] == "editname":
            state["step"] = "edit_name"
            return await query.message.answer(f"✏️ নতুন প্রোডাক্টের নাম লিখুন।\nবর্তমান: {html.escape(state.get('name', ''))}",
                                              parse_mode="HTML", reply_markup=_kb([("↩️ ফিরে যান", "wiz:back")], CANCEL))
        if parts[1] == "editdesc":
            state["step"] = "edit_desc"
            return await query.message.answer("✏️ নতুন ক্যাপশন লিখুন (আগেরটা সম্পূর্ণ বদলে যাবে)। বর্তমান ক্যাপশনটি কপি করে এডিট করেও পাঠাতে পারেন:\n\n"
                                              f"<code>{html.escape(state.get('desc', ''))}</code>", parse_mode="HTML",
                                              reply_markup=_kb([("↩️ ফিরে যান", "wiz:back")], CANCEL))
        # discard: AI-র লেখা ফেলে দিয়ে নিজে লেখার ধাপে যান
        for k in ("name", "desc"):
            state.pop(k, None)
        if state.get("orig_file_name") is not None:
            state["file_name"] = state["orig_file_name"]
        state.pop("data", None)
        state["step"] = "name"
        return await query.message.answer("🗑 AI-র লেখা বাদ দেওয়া হয়েছে।\n📝 প্রোডাক্টের নাম লিখুন।", reply_markup=_kb(CANCEL))
    if parts[1] == "skip":
        if _state.get(uid, {}).get("step") == "desc":
            await _save(query.message, uid, "")
        return
    if parts[1] == "post":
        pid = int(parts[2])
        text = post_text(pid)
        if not text:
            return await query.message.answer("প্রোডাক্টটি আর নেই।")
        keys = await post_buttons.markup(bot, start=f"p_{pid}")
        chats = {"চ্যানেল": config.channel_id, "গ্রুপ": get_setting("group_id") or config.group_id}
        result = []
        for label, chat in chats.items():
            if not chat:
                continue
            try:
                await bot.send_message(chat, text, parse_mode="HTML", reply_markup=keys)
                result.append(f"✅ {label}")
            except TelegramAPIError as exc:
                result.append(f"❌ {label}: {exc}")
        await query.message.answer("\n".join(result) or "চ্যানেল বা গ্রুপ সেট করা নেই।")


@router.message(CommandStart(deep_link=True), PRIVATE, F.text.regexp(r"^/start(@\w+)? (shop|p_\d+)$"))
async def from_post(message: Message, command: CommandObject):
    commerce._profile(message.from_user)
    if command.args.startswith("p_"):
        pid = int(command.args[2:])
        text = post_text(pid)
        if text:
            return await message.answer(text, parse_mode="HTML",
                                        reply_markup=_kb([("🛒 Order Now", f"shop:buy:{pid}")]))
    await message.answer("🛍 Preset Catalog:", reply_markup=commerce._catalog())
