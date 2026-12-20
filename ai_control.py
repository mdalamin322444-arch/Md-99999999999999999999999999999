"""অ্যাডমিনের Custom AI Training & Knowledge Control।"""
import time

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from admins import ADMIN_IDS
from config import config
from db import db, get_setting, set_setting
from ai_brain import _normalize_question

router = Router()
PRIORITY = 8


def _admin(message: Message) -> bool:
    return bool(message.from_user and message.from_user.id in ADMIN_IDS)


def _scope(raw: str | None, message: Message) -> tuple[int, str]:
    """scope 0 = সব গ্রুপ; না দিলে বর্তমান গ্রুপ অথবা global."""
    if raw and raw.lstrip("-+").isdigit():
        return int(raw), ""
    return (message.chat.id if message.chat.type != "private" else 0), (raw or "")


@router.message(Command("ai_train"))
async def train(message: Message):
    if not _admin(message):
        return
    raw = (message.text or "").partition(" ")[2].strip()
    scope = 0
    if " " in raw and raw.split(" ", 1)[0].lstrip("-+").isdigit():
        first, raw = raw.split(" ", 1)
        scope = int(first)
    if "|" not in raw:
        return await message.reply(
            "ব্যবহার: /ai_train [CHAT_ID] প্রশ্ন | উত্তর\n"
            "সব গ্রুপের জন্য CHAT_ID বাদ দিন বা 0 দিন।"
        )
    question, answer = (part.strip() for part in raw.split("|", 1))
    normalized = _normalize_question(question)
    if not normalized or not answer:
        return await message.reply("প্রশ্ন ও উত্তর—দুটিই লিখুন।")
    now = time.time()
    db.execute(
        "INSERT INTO ai_knowledge(scope_chat_id,question,normalized_question,answer,active,created_by,created,updated) "
        "VALUES(?,?,?,?,1,?,?,?)",
        (scope, question[:300], normalized, answer[:3000], message.from_user.id, now, now),
    )
    await message.reply(f"✅ শেখানো তথ্য সংরক্ষিত হয়েছে।\nপরিধি: {'সব গ্রুপ' if scope == 0 else scope}\nপ্রশ্ন: {question[:300]}")


@router.message(Command("ai_knowledge"))
async def knowledge(message: Message):
    if not _admin(message):
        return
    rows = db.execute(
        "SELECT id,scope_chat_id,question FROM ai_knowledge WHERE active=1 ORDER BY id DESC LIMIT 30"
    ).fetchall()
    if not rows:
        return await message.reply("এখনো কোনো শেখানো তথ্য নেই।")
    lines = [f"{rid}. [{'সব গ্রুপ' if scope == 0 else scope}] {question}" for rid, scope, question in rows]
    await message.reply("📚 শেখানো তথ্য (সর্বশেষ ৩০টি):\n" + "\n".join(lines))


@router.message(Command("ai_forget"))
async def forget(message: Message):
    if not _admin(message):
        return
    arg = (message.text or "").partition(" ")[2].strip()
    if not arg.isdigit():
        return await message.reply("ব্যবহার: /ai_forget ID  (ID /ai_knowledge তালিকায় পাবেন)")
    cur = db.execute("UPDATE ai_knowledge SET active=0,updated=? WHERE id=? AND active=1", (time.time(), int(arg)))
    await message.reply("🗑 তথ্যটি নিষ্ক্রিয় করা হয়েছে।" if cur.rowcount else "এই ID-তে সক্রিয় তথ্য পাওয়া যায়নি।")


@router.message(Command("ai_instruction"))
async def instruction(message: Message):
    if not _admin(message):
        return
    value = (message.text or "").partition(" ")[2].strip()
    if not value:
        current = get_setting("ai_custom_instruction", "") or "(কোনো অতিরিক্ত নির্দেশনা নেই)"
        return await message.reply("বর্তমান নির্দেশনা:\n" + current[:2500] + "\n\nবদলাতে: /ai_instruction আপনার নির্দেশনা")
    set_setting("ai_custom_instruction", value[:2000])
    await message.reply("✅ AI-এর অতিরিক্ত নির্দেশনা সংরক্ষিত হয়েছে।")


@router.message(Command("ai_group"))
async def group_control(message: Message):
    if not _admin(message):
        return
    parts = (message.text or "").split()
    if len(parts) == 2 and parts[1].lower() in {"on", "off"}:
        chat_id, state = message.chat.id, parts[1].lower()
    elif len(parts) == 3 and parts[2].lower() in {"on", "off"}:
        try:
            chat_id, state = int(parts[1]), parts[2].lower()
        except ValueError:
            return await message.reply("CHAT_ID সঠিক সংখ্যা হতে হবে।")
    else:
        return await message.reply("ব্যবহার: /ai_group CHAT_ID on|off\nবর্তমান গ্রুপে: /ai_group on|off")
    set_setting(f"ai_group_{chat_id}", "1" if state == "on" else "0")
    await message.reply(f"✅ {chat_id} গ্রুপে AI Reply {'চালু' if state == 'on' else 'বন্ধ'}।")


@router.message(Command("ai_master"))
async def master_control(message: Message):
    if not _admin(message):
        return
    state = (message.text or "").partition(" ")[2].strip().lower()
    if state not in {"on", "off"}:
        current = get_setting("ai_master_on", "1") == "1"
        return await message.reply(f"AI Master: {'চালু' if current else 'বন্ধ'}\nচালু/বন্ধ: /ai_master on|off")
    set_setting("ai_master_on", "1" if state == "on" else "0")
    await message.reply(f"✅ পুরো AI সিস্টেম {'চালু' if state == 'on' else 'বন্ধ'}।")


@router.message(Command("aitest"))
async def ai_test(message: Message):
    """কোন এআই প্রোভাইডার সত্যিই চলছে তা পরীক্ষা করে (শুধু অ্যাডমিন)।"""
    if not _admin(message):
        return
    import ai_brain
    providers = ai_brain.configured_providers()
    if not providers:
        return await message.answer(
            "❌ কোনো এআই কী পাওয়া যায়নি, তাই বট শুধু ছোট তৈরি উত্তর দিচ্ছে।\n"
            "/settings → 🤖 এআই থেকে Gemini / Groq / OpenAI-র কী দিন (অথবা Render-এ GEMINI_API_KEY / GROQ_API_KEY / AI_API_KEY)।")
    lines = ["🧪 এআই পরীক্ষা:"]
    for name in providers:
        try:
            reply = await ai_brain.test_provider(name)
            lines.append(f"✅ {name}: চলছে — {reply[:80] or '(ফাঁকা)'}")
        except Exception as exc:
            lines.append(f"❌ {name}: {str(exc)[:200]}")
    lines.append("\nযেটি ✅, বট সেটিই ব্যবহার করবে; সবগুলো ❌ হলে গ্রুপে ছোট তৈরি উত্তর যাবে।")
    last = ai_brain._last_ai_error
    if last.get("text"):
        lines.append("\n⚠️ সর্বশেষ আসল ব্যর্থতা: " + last["text"][:300])
    await message.answer("\n".join(lines))
