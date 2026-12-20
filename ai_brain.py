# -*- coding: utf-8 -*-
"""Lightroom preset sales assistant: Gemini, Groq ও OpenAI-compatible multi-provider AI; key না থাকলে লোকাল উত্তর।"""
from __future__ import annotations

import logging
import os
import re
import time
import threading
from pathlib import Path

from filters import contains_word
from db import db, get_setting

BASE_DIR = Path(__file__).resolve().parent
MAX_INPUT_CHARS = 30000  # প্রায় ৫,০০০ শব্দের voice/text input
REACTION_COOLDOWN = 60
ADMIN_WHATSAPP = (os.getenv("ADMIN_WHATSAPP") or "01752734229").strip()
_history: dict[int, list[tuple[str, str]]] = {}
_last_reaction: dict[int, float] = {}
_lock = threading.Lock()
MEMORY_DAYS = 90
_memory_writes = 0

def _load_persistent_history(chat_id: int, limit: int = 10):
    """90 দিনের কথোপকথন ডেটাবেস থেকে আনে; expired তথ্য ছাড়া কিছু মুছে না।"""
    now = time.time()
    rows = db.execute("SELECT role,content FROM ai_memory WHERE chat_id=? AND expires>? ORDER BY created DESC LIMIT ?",
                      (int(chat_id), now, limit * 2)).fetchall()
    rows.reverse()
    result = []
    for i in range(0, len(rows) - 1, 2):
        if rows[i][0] == "user" and rows[i+1][0] == "model":
            result.append((rows[i][1], rows[i+1][1]))
    return result[-limit:]

def _save_persistent_turn(chat_id: int, question: str, answer: str):
    global _memory_writes
    now, expiry = time.time(), time.time() + MEMORY_DAYS * 86400
    db.execute("INSERT INTO ai_memory(chat_id,role,content,created,expires) VALUES(?,?,?,?,?)",
               (int(chat_id), "user", question[:MAX_INPUT_CHARS], now, expiry))
    db.execute("INSERT INTO ai_memory(chat_id,role,content,created,expires) VALUES(?,?,?,?,?)",
               (int(chat_id), "model", answer[:4000], now + 0.001, expiry))
    _memory_writes += 1
    if _memory_writes % 100 == 0:
        db.execute("DELETE FROM ai_memory WHERE expires<=?", (now,))

_PRICE_RE = re.compile(
    r"দাম|দর(?!কার)|মূল্য|মুল্য|টাকা|প্রাইস|রেট|কত\s*(পড়|লাগ|হবে|করে)|"
    r"price|cost|how much|\brate\b|\bdam\b|\bdaam\b|\btaka\b|\bkoto\b|\bpricing\b|discount|payment",
    re.IGNORECASE,
)


def _normalize_question(text: str) -> str:
    """বাংলা/ইংরেজি প্রশ্নের সহজ whitespace ও punctuation-normalized রূপ।"""
    value = (text or "").casefold().strip()
    value = re.sub(r"[^\w\u0980-\u09ff]+", " ", value, flags=re.UNICODE)
    return " ".join(value.split())[:300]


def _trained_answer(chat_id: int, text: str) -> str:
    """প্রথমে নির্দিষ্ট গ্রুপের জ্ঞান, তারপর global জ্ঞান; কেবল শক্ত exact match।"""
    normalized = _normalize_question(text)
    if not normalized:
        return ""
    rows = db.execute(
        "SELECT question,answer FROM ai_knowledge WHERE active=1 AND scope_chat_id IN (?,0) "
        "ORDER BY CASE WHEN scope_chat_id=? THEN 0 ELSE 1 END, id DESC LIMIT 300",
        (int(chat_id), int(chat_id)),
    ).fetchall()
    for question, answer in rows:
        if normalized == _normalize_question(question):
            return answer
    return ""


def _identity_step(chat_id: int, user_id: int, text: str) -> str:
    """পরিচয়ের প্রশ্ন: অ্যাডমিনের ঠিক করা সংখ্যক বার মজা করে এড়িয়ে, তারপর পরিচয়ের উত্তর (প্রতিজনের আলাদা গোনা)।"""
    try:
        delay = max(0, min(6, int(get_setting("ai_identity_delay", "0") or 0)))
    except ValueError:
        delay = 0
    row = db.execute("SELECT count FROM ai_identity_counts WHERE chat_id=? AND user_id=?",
                     (int(chat_id), int(user_id))).fetchone()
    count = (row[0] if row else 0) + 1
    db.execute("INSERT INTO ai_identity_counts(chat_id,user_id,count) VALUES(?,?,?) "
               "ON CONFLICT(chat_id,user_id) DO UPDATE SET count=excluded.count",
               (int(chat_id), int(user_id), count))
    if count <= delay:
        return "Haha, don't worry about that! 😊" if _reply_language() == "English" else "আরে বাদ দাও না! 😊"
    return identity_message()


def _ai_enabled(chat_id: int) -> bool:
    if get_setting("ai_master_on", "1") != "1":
        return False
    scoped = get_setting(f"ai_group_{int(chat_id)}")
    return scoped != "0"


# "তোমার নাম আফিয়া" / "আজ থেকে তোমার নাম হবে আফিয়া" / "your name is Afia" — বাক্যের শুরুতে থাকলেই নাম ধরা হয়।
_NAME_SENTENCE_RE = re.compile(
    r"^\s*(?:(?:আজ|এখন)\s*থেকে\s*)?(?:তোমার|তোমাদের|your)\s*(?:নাম|name)\s*"
    r"(?:হবে|হলো|হল|হচ্ছে|is|will\s+be|:|=)?\s*(.+?)\s*$", re.IGNORECASE)


_NAME_ANSWER_RE = re.compile(
    r"নাম\s*(?:জিজ্ঞেস|জিজ্ঞাসা|জানতে\s*চাইলে|চাইলে|জিজ্ঞেস\s*করলে)[^:：\n]{0,30}[:：]\s*(?:আমি|আমার\s*নাম)\s+([^\s,।.!?:;\"'“”]{2,40})")
_NAME_YOU_ARE_RE = re.compile(
    r"^\s*(?:তুমি|তুই|you\s+are)\s+([^\s,।.!?:;\"'“”\-]{2,40})\s*[,،।\-—]", re.IGNORECASE)
_NOT_A_NAME = {"একজন", "একটি", "এক", "খুব", "সবসময়", "সব", "আমার", "আমাদের", "এখন", "আজ", "অবশ্যই",
               "বন্ধুসুলভ", "মেয়ে", "ছেলে", "সহকারী", "বট", "এআই", "ai", "a", "an", "the"}


def name_from_text(text: str) -> str:
    """নির্দেশনার লেখা থেকে AI-এর নাম বের করে (বাক্য ধরে ধরে); না পেলে ''।"""
    value = (text or "")
    for sentence in re.split(r"[।.!?\n]+", value):
        match = _NAME_SENTENCE_RE.match(sentence)
        if match:
            name = match.group(1).strip(" \t'\"“”‘’,;:")
            if 1 <= len(name) <= 60:
                return name
    match = _NAME_ANSWER_RE.search(value)
    if match:
        return match.group(1).strip()
    for line in value.splitlines():
        match = _NAME_YOU_ARE_RE.match(line)
        if match and match.group(1).strip().casefold() not in _NOT_A_NAME:
            return match.group(1).strip()
    return ""


def _persona_name() -> str:
    """Settings-এ সংরক্ষিত AI নাম ফেরত দেয়; নাম বদলালে মেমোরি অক্ষত থাকে।

    নাম আলাদা করে সেট না থাকলে অ্যাডমিনের নির্দেশনায় "তোমার নাম ..." লেখা থাকলে সেটিই নাম।
    """
    try:
        name = (get_setting("ai_persona_name", "") or "").strip()
        if not name or name.casefold() == "max":
            name = name_from_text(get_setting("ai_custom_instruction", "") or "")
    except Exception:
        name = ""
    if not name or name.casefold() == "max":
        return "সহকারী"
    return name[:60]


def has_custom_name() -> bool:
    """অ্যাডমিন সত্যিই একটি নাম ঠিক করে দিয়েছেন কি (ডিফল্ট 'সহকারী' নয়)।"""
    return _persona_name() != "সহকারী"


_NAME_QUESTION_RE = re.compile(
    r"(?:তোমার|আপনার|তোর|তোমাদের|আপনাদের|apnar|apnader|tomar|your)\s*(?:নামটা|নাম|nam|name)\s*(?:টা)?\s*(?:কি|কী|ki|\?|বলো|বলেন|বলুন|\bis\b|\bplease\b|$)|"
    r"what(?:'|’)?s\s+your\s+name|what\s+is\s+your\s+name|may\s+i\s+know\s+your\s+name|"
    r"^\s*(?:তুমি|আপনি|tumi|apni|who\s+are\s+you)\s*(?:কে|ke)?\s*[?？]?\s*$|"
    r"(?:তুমি|আপনি)\s+কে\b", re.IGNORECASE)


def is_name_question(text: str) -> bool:
    return bool(_NAME_QUESTION_RE.search(text or ""))


def name_message() -> str:
    """নাম জিজ্ঞেস করলে সরাসরি নির্ধারিত নামে উত্তর (এআই কী না থাকলেও কাজ করে)।"""
    name = _persona_name()
    if _reply_language() == "English":
        return f"I'm {name} 😊"
    return f"আমি {name} 😊"


def clear_persona_memory() -> None:
    """শুধু AI কথোপকথনের মেমোরি পরিষ্কার করে; ব্যবসায়িক ডেটা স্পর্শ করে না।"""
    with _lock:
        _history.clear()
    db.execute("DELETE FROM ai_memory")


def _reply_language() -> str:
    """Global reply language; defaults to Bangla."""
    value = (get_setting("ai_reply_language", "bn") or "bn").strip().lower()
    return "English" if value == "en" else "Bangla"


def _custom_instruction() -> str:
    return (get_setting("ai_custom_instruction", "") or "").strip()[:2000]


def _admin_instruction_block() -> str:
    """অ্যাডমিনের নির্দেশনা: ডিফল্ট নিয়মের চেয়ে বেশি অগ্রাধিকার (শুধু সত্যবাদিতা ও নিরাপত্তা বাদে)।"""
    custom = _custom_instruction()
    if not custom:
        return ""
    return (
        "=== অ্যাডমিনের নির্দেশনা (সর্বোচ্চ অগ্রাধিকার) ===\n"
        "এই নির্দেশনা তোমার নাম, পরিচয়, ব্যক্তিত্ব, ভাষার ধরন ও উত্তরের স্টাইল ঠিক করে। "
        "উপরের ডিফল্ট নিয়মের সঙ্গে কোনো অংশের বিরোধ হলে এই নির্দেশনাই মানবে। "
        "শুধু সত্যবাদিতা ও নিরাপত্তা-নীতি অমান্য করবে না এবং পণ্যের তথ্য বানিয়ে বলবে না।\n"
        + custom + "\n=== নির্দেশনা শেষ ===\n\n")


def _wa_number() -> str:
    """অ্যাডমিনের নম্বরটি কাস্টমারকে দেখানোর উপযোগী করে ফেরত দেয়।"""
    digits = re.sub(r"\D", "", ADMIN_WHATSAPP)
    if digits.startswith("880"):
        return "0" + digits[3:]
    return digits


def _wa_link() -> str:
    digits = re.sub(r"\D", "", ADMIN_WHATSAPP)
    if digits.startswith("0"):
        digits = "880" + digits[1:]
    return "https://wa.me/" + digits if digits else ""


_CONTACT_RE = re.compile(
    r"নিজের?\s*(?:ফোন|মোবাইল|হোয়াটসঅ্যাপ|হোয়াটসঅ্যাপ)|"
    r"(?:ফোন|মোবাইল|হোয়াটসঅ্যাপ|হোয়াটসঅ্যাপ|whatsapp|যোগাযোগ|contact)\s*(?:নম্বর|নাম্বার|number|করব|করতে)|"
    r"(?:নম্বর|নাম্বার)\s*(?:দিন|দাও|দিবেন|পাব|কী|কি|টা|number)|"
    r"\b(?:phone number|mobile number|whatsapp number|contact number|your number)\b|"
    r"\b(?:phone|mobile|whatsapp|contact)\b|"
    # SMS / কল / নাম্বার চাইলেও একই WhatsApp নম্বর দেওয়া হবে
    r"\b(?:sms|text me|call me|call)\b|এস\s?এম\s?এস|টেক্সট|ফোন|কল\s*(?:করব|করতে|দিব|দিতে|করি)|"
    r"(?:আপনার|তোমার|তোমাদের|আপনাদের|ওনার|উনার|অ্যাডমিনের|এডমিনের|মালিকের|ম্যাক্সের|admin|owner|apnar|tomar|apnader)\s*(?:নম্বর|নাম্বার|নাম্বারটা|নম্বরটা|number|nombor|nambar|no\b)|"
    r"(?:নম্বর|নাম্বার|nambar|number)\s*(?:টা)?\s*(?:দাও|দেন|দেও|পাঠান|পাঠাও|লাগবে|চাই|dao|den|din|chai)|"
    r"^\s*(?:নম্বর|নাম্বার|number|nambar)\s*[?؟]?\s*$", re.IGNORECASE,
)


_IDENTITY_TERMS = r"(?:মানুষ|মানুষ|manush|human|person|robot|রোবট|বট|bot|এআই|এ\s?আই|ai|chatgpt|real)"
_IDENTITY_RE = re.compile(
    r"(?:আপনি|তুমি|আপনারা|তুই|apni|tumi|you|u|r u|are you|this is)\s*(?:কি|কী|ki|a|an|just a)?\s*(?:একজন|একটা|একটি|কোনো|কোন)?\s*" + _IDENTITY_TERMS + r"|"
    + _IDENTITY_TERMS + r"\s*(?:নাকি|না কি|naki|or)\s*" + _IDENTITY_TERMS + r"|"
    r"(?:মানুষ|মানুষ|human|real person)\s*(?:নাকি|না কি|naki|or|কি|কী)\s*(?:বট|রোবট|এআই|bot|ai|robot|machine)|"
    r"talking to a (?:bot|human|person|robot)|মানুষের সাথে কথা|সত্যিকারের মানুষ|আসল মানুষ|আসলেই মানুষ", re.IGNORECASE,
)


_AI_LABEL_RE = re.compile(
    r"(আমি\s+Max|I(?:'|’)?m\s+Max|I\s+am\s+Max)\s*,?\s*(?:একটি|একজন|এক জন|an?)?\s*"
    r"(?:AI|A\.I\.|এআই|এ\s?আই|কৃত্রিম\s+বুদ্ধিমত্তা(?:র)?)\s*(?:সহকারী|অ্যাসিস্ট্যান্ট|assistant|বট|bot)?",
    re.IGNORECASE,
)


def strip_ai_label(answer: str) -> str:
    """AI নিজে থেকে পরিচয়ের সঙ্গে AI/বট লেবেল জুড়ে দিলে তা সরায়।"""
    name = re.escape(_persona_name())
    dynamic = re.compile(
        rf"(আমি\s+{name}|I(?:'|’)?m\s+{name}|I\s+am\s+{name})\s*,?\s*"
        r"(?:একটি|একজন|এক জন|an?)?\s*(?:AI|A\.I\.|এআই|এ\s?আই|কৃত্রিম\s+বুদ্ধিমত্তা(?:র)?)"
        r"\s*(?:সহকারী|অ্যাসিস্ট্যান্ট|assistant|বট|bot)?",
        re.IGNORECASE,
    )
    return dynamic.sub(r"\1", answer or "")


# "কীভাবে সাহায্য করতে পারি" ধরনের বাড়তি বাক্য উত্তর থেকে কেটে ফেলার ফিল্টার
_FILLER_RE = re.compile(
    r"(?:আপনাকে|তোমাকে|আপনার|তোমার)?\s*(?:আমি\s*)?(?:কীভাবে|কিভাবে|কি\s*ভাবে|কী\s*ভাবে|কেমনে)\s*(?:আপনাকে\s*|তোমাকে\s*)?সাহায্য\s*(?:করতে\s*পারি|করব|করবো|করতে\s*পারব)|"
    r"সাহায্য\s*করতে\s*(?:প্রস্তুত|রেডি|এসেছি)|"
    r"how\s+(?:can|may|could)\s+i\s+(?:help|assist)(?:\s+you)?(?:\s+today)?|"
    r"(?:i(?:'|’)?m|i\s+am)\s+(?:here|ready)\s+to\s+help|"
    r"is\s+there\s+anything\s+(?:else\s+)?i\s+can\s+help", re.IGNORECASE)


def strip_filler(answer: str) -> str:
    """বাড়তি বাক্য ('আপনাকে কীভাবে সাহায্য করতে পারি?' ইত্যাদি) কেটে ফেলে; বাকি উত্তর অক্ষত থাকে।"""
    text = answer or ""
    if not _FILLER_RE.search(text):
        return text
    parts = re.split(r"(?<=[।?!.])\s+|\n+", text)
    out = []
    for part in parts:
        if not part.strip():
            continue
        if not _FILLER_RE.search(part):
            out.append(part.strip())
            continue
        cleaned = _FILLER_RE.sub("", part)
        cleaned = re.sub(r"\s*(?:বলুন|বলো|বলেন)\s*(?=[।?!.]|$)", "", cleaned)
        cleaned = re.sub(r"\s*[?？]+\s*$", "", cleaned)
        cleaned = re.sub(r"[\s,;:\-—]+$", "", cleaned).strip()
        if len(re.findall(r"[\w]{2,}", cleaned)) >= 2:  # অন্তত দুটি শব্দ বাকি থাকলে রাখো
            out.append(cleaned)
        elif cleaned and not re.search(r"\w", cleaned):
            out.append(cleaned)  # শুধু ইমোজি
    return " ".join(out).strip()


def is_identity_question(text: str) -> bool:
    return bool(_IDENTITY_RE.search(text or ""))


def identity_message() -> str:
    custom = (get_setting("ai_identity_reply", "") or "").strip()
    if custom:
        return custom.replace("{name}", _persona_name())[:500]
    link = _wa_link()
    if _reply_language() == "English":
        return (f"I'm {_persona_name()} 😄 Max Editz's virtual friend, not a human, but I'm great at chatting 🙈✨ "
                "For prices or orders, message the admin" + (f": {link}" if link else "."))
    return (f"আমি {_persona_name()} 😄 Max Editz-এর ভার্চুয়াল বন্ধু! মানুষ না, কিন্তু আড্ডা দিতে ওস্তাদ 🙈✨ "
            "দাম বা অর্ডার জানতে অ্যাডমিনকে মেসেজ করো" + (f": {link}" if link else "।"))


def is_contact_question(text: str) -> bool:
    return bool(_CONTACT_RE.search(text or ""))


def contact_message() -> str:
    number = _wa_number()
    link = _wa_link()
    if _reply_language() == "English":
        if number:
            return f"Admin's WhatsApp number: {number}\nPlease message on WhatsApp for a faster response." + (f"\n{link}" if link else "")
        return "The admin's contact number has not been set yet."
    if number:
        return f"অ্যাডমিনের নম্বর (WhatsApp): {number}\nSMS/কল নয়, WhatsApp-এ মেসেজ করলে দ্রুত উত্তর পাবেন।" + (f"\n{link}" if link else "")
    return "অ্যাডমিনের যোগাযোগের নম্বর এখনো সেট করা হয়নি।"


def price_redirect_message() -> str:
    """দামের প্রশ্নে কখনো দাম বলা হয় না: আগে অ্যাডমিনের সঙ্গে যোগাযোগ করতে বলা হয়, তারপর WhatsApp নম্বর ও লিংক।"""
    number = _wa_number()
    link = _wa_link()
    if _reply_language() == "English":
        if number:
            return (f"Please contact the admin first for prices and offers. Admin's WhatsApp: {number}"
                    + (f"\nMessage: {link}" if link else ""))
        return "Please contact the admin first for prices and offers."
    if number:
        return (f"দাম জানতে আগে অ্যাডমিনের সঙ্গে যোগাযোগ করুন। অ্যাডমিনের WhatsApp নম্বর: {number}"
                + (f"\nমেসেজ করুন: {link}" if link else ""))
    return "দাম জানতে আগে অ্যাডমিনের সঙ্গে যোগাযোগ করুন।"


def is_price_question(text: str) -> bool:
    return bool(_PRICE_RE.search(text or ""))


def _unfilled(line: str) -> bool:
    """'লেবেল: (উদাহরণ লেখা)' বা 'লেবেল:' ফাঁকা থাকলে সেই লাইন এখনও পূরণ করা হয়নি।"""
    _, sep, value = line.partition(":")
    value = value.strip()
    return bool(sep) and (not value or (value.startswith("(") and value.endswith(")")))


def _product_info(filled_only: bool = False) -> str:
    path = BASE_DIR / "product_info.txt"
    try:
        lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()
                 if line.strip() and not line.lstrip().startswith("#")]
    except OSError:
        return ""
    return "\n".join(l for l in lines if not (filled_only and _unfilled(l)))


def _product_answer() -> str:
    info = _product_info()
    if not info:
        return "আমাদের Lightroom preset সম্পর্কে বিস্তারিত তথ্য এখনো যোগ করা হয়নি। অনুগ্রহ করে অ্যাডমিনের সঙ্গে যোগাযোগ করুন।"
    # Keep the answer grounded in the seller-provided product facts.
    facts = []
    for line in info.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        value = value.strip()
        if not value or any(marker in value.lower() for marker in ("(যেমন", "(মোবাইল", "(সংখ্যা", "(পেমেন্ট", "(সংক্ষেপ", "(থাকলে", "লিখুন")):
            continue
        facts.append(f"{key.strip()}: {value}")
    if not facts:
        return "আমার কাছে থাকা Lightroom Preset-এর তথ্য এখনো সম্পূর্ণভাবে যোগ করা হয়নি। নির্দিষ্ট তথ্য অ্যাডমিন নিশ্চিত করবেন।"
    return "আমার কাছে যেসব Lightroom Preset পাওয়া যায়, তার তথ্য:\n" + "\n".join(facts[:6])


def _reply_for(text: str) -> str:
    q = (text or "").strip().lower()
    if not q:
        return "আপনার প্রশ্নটি লিখে পাঠান।"
    if is_identity_question(q):
        return identity_message()
    if is_contact_question(q):
        return contact_message()
    if is_price_question(q):
        return price_redirect_message()
    if contains_word(q, ("hello", "hi", "হ্যালো", "হাই", "আসসালামু", "সালাম", "আসসালামু আলাইকুম")):
        return f"ওয়ালাইকুমুস সালাম! ❤️ আমি {_persona_name()}। Lightroom Preset Shop-এ স্বাগতম। কীভাবে সাহায্য করতে পারি?" if any(k in q for k in ("আসসালামু", "সালাম")) else f"হ্যালো! ❤️ আমি {_persona_name()}। Lightroom Preset Shop-এ স্বাগতম। কীভাবে সাহায্য করতে পারি?"
    if any(k in q for k in ("কতগুলো", "কত গুলো", "কয়টা", "কয়টা", "কতটি", "how many", "number of presets")):
        for line in _product_info().splitlines():
            key, _, value = line.partition(":")
            value = value.strip()
            if "কয়টি প্রিসেট" in key and value and not value.startswith("("):
                return f"{key.strip()}: {value}"
        return "এক প্যাকে কয়টি প্রিসেট, সেই তথ্য এখনো যোগ করা হয়নি। অনুগ্রহ করে অ্যাডমিনের সঙ্গে যোগাযোগ করে নিশ্চিত হয়ে নিন।"
    if any(k in q for k in ("প্রিসেট কী", "preset ki", "what is a preset", "what are presets", "preset মানে")):
        return ("Lightroom preset হলো আগে থেকে তৈরি করা এডিটিং সেটিংসের সমষ্টি। এটি ছবিতে দ্রুত একটি নির্দিষ্ট রঙ ও টোনের লুক দিতে সাহায্য করে। "
                "ছবিভেদে Exposure ও White Balance সামান্য ঠিক করতে হতে পারে।")
    if any(k in q for k in ("ইনস্টল", "install", "ব্যবহার", "use kor", "কিভাবে লাগাব", "how to use", "apply preset")):
        return ("সাধারণভাবে Lightroom-এ প্রিসেট যোগ করার পর একটি ছবি খুলে Presets অংশ থেকে পছন্দের প্রিসেট বেছে নেওয়া যায়। "
                "তবে আপনার ফাইলের ধরন ও Lightroom সংস্করণ অনুযায়ী ধাপ আলাদা হতে পারে। নির্দিষ্ট নির্দেশনার জন্য অ্যাডমিনের দেওয়া প্যাকের তথ্য দেখুন।")
    if any(k in q for k in ("কী কী", "কি কি", "কোন ধরনের", "ধরন", "প্যাক", "কয়টা", "কয়টা", "কতগুলো", "কত গুলো", "mobile", "desktop", "মোবাইল", "ডেস্কটপ", "ডেলিভারি", "রিফান্ড", "refund", "delivery")):
        return _product_answer()
    if any(k in q for k in ("অর্ডার", "কিনতে", "কিনব", "নিতে চাই", "buy", "order", "purchase")):
        text = "অর্ডার করতে /start থেকে Preset Catalog খুলে পছন্দের Preset বেছে নিন।"
        return text + ("\nপ্রয়োজনে WhatsApp: " + _wa_link() if ADMIN_WHATSAPP else "")
    if any(k in q for k in ("ধন্যবাদ", "thanks", "thank you", "ভালো", "nice", "great")):
        return "আপনাকে স্বাগতম! 😊 Lightroom preset নিয়ে আর কোনো প্রশ্ন থাকলে লিখুন।"
    return (f"আমি {_persona_name()}। Lightroom preset সম্পর্কে সাহায্য করতে পারি। প্রিসেট কী, কীভাবে ব্যবহার বা ইনস্টল করবেন, "
            "অথবা প্যাকের তথ্য জানতে প্রশ্ন করুন। নির্দিষ্ট পণ্যের তথ্য না থাকলে অ্যাডমিন নিশ্চিত করবেন।")


def _is_english(text: str) -> bool:
    latin = sum(1 for ch in (text or '') if ('a' <= ch.lower() <= 'z'))
    bengali = sum(1 for ch in (text or '') if '\u0980' <= ch <= '\u09ff')
    banglish = ("apnar", "tomar", "nambar", "number dao", "number den", "dao", "den", "din", "koto", "kivabe", "kothay", "ache", "pabo", "chai", "ki ", "keno", "bhalo")
    return latin >= 3 and latin > bengali and not any(x in (text or '').lower() for x in banglish)

def _english_local_reply(text: str, fallback: str) -> str:
    """Gemini unavailable হলেও নির্বাচিত English ভাষায় উত্তর দেয়।"""
    q = (text or '').lower()
    if is_identity_question(text):
        return identity_message()
    if is_contact_question(text):
        return contact_message()
    if is_price_question(text):
        return price_redirect_message()
    if any(x in q for x in ('hello','hi','hey','good morning','good evening')):
        return f"Hello! ❤️ I am {_persona_name()}. Welcome to the Lightroom Preset Shop. How can I help you?"
    if any(x in q for x in ('price','cost','how much','payment')):
        return "For the latest preset prices and payment details, please contact the shop admin. I don't want to give you outdated information."
    if any(x in q for x in ('order','buy','purchase')):
        return "To place an order, open /start and choose a preset from the catalog. If you need help, contact the shop admin."
    if any(x in q for x in ('who are you','are you a bot','are you human','are you ai')):
        return f"I'm {_persona_name()} 😄 Max Editz's virtual friend, not a human!"
    if any(x in q for x in ('thank','thanks','ধন্যবাদ')):
        return "You're welcome! 😊 Let me know if you have any other questions about Lightroom presets."
    if any(x in q for x in ('what is a preset', 'what are presets', 'preset meaning', 'প্রিসেট কী', 'preset ki')):
        return ("A Lightroom preset is a saved set of photo-editing adjustments. It helps apply a consistent colour and tone style quickly. "
                "You may still need small exposure or white-balance adjustments for each photo.")
    if any(x in q for x in ('install', 'how to use', 'apply preset', 'ইনস্টল', 'ব্যবহার')):
        return ("After importing a preset into Lightroom, open a photo and choose the preset from the Presets section. "
                "The exact steps depend on your file type and Lightroom version.")
    if any(x in q for x in ('how many', 'number of presets', 'কতগুলো', 'কতটি', 'কয়টা')):
        return "Please check the product description or contact the admin to confirm how many presets are included in the pack."
    if any(x in q for x in ('mobile', 'desktop', 'delivery', 'refund', 'মোবাইল', 'ডেলিভারি', 'রিফান্ড')):
        return "For confirmed compatibility, delivery, and refund information, please check the product description or contact the shop admin."
    return f"I'm {_persona_name()}. I can help with Lightroom presets, installation, usage, and shop information. For exact product or payment details, please contact the admin."

def get_ai_reply(chat_id: int, text: str) -> str:
    """Compatibility function retained from the supplied module; uses local rules only."""
    text = (text or "").strip()[:MAX_INPUT_CHARS]
    if not text:
        return ""
    if _reply_language() == "English":
        answer = _english_local_reply(text, "")
    else:
        answer = _reply_for(text)
    with _lock:
        history = _history.setdefault(int(chat_id), [])
        history.append((text, answer))
        del history[:-5]
    _save_persistent_turn(chat_id, text, answer)
    return answer


def _live_catalog() -> str:
    """ডাটাবেসের চালু পণ্যের শুধু নাম। দাম কখনো এআই-কে দেওয়া হয় না, তাই সে দাম বলতেও পারে না।"""
    rows = db.execute("SELECT name FROM shop_products WHERE active=1 ORDER BY id DESC LIMIT 30").fetchall()
    if not rows:
        return ""
    return ("\nএখনকার পণ্যের নাম (দাম, ছাড় বা অফার কখনো বলবে না; কেউ জানতে চাইলে অ্যাডমিনের WhatsApp-এ যোগাযোগ করতে বলবে):\n"
            + "\n".join(f"- {name}" for (name,) in rows))


# ---------------------------------------------------------------------------
# বহু-প্রোভাইডার এআই: একটি ব্যর্থ হলে পরেরটি; সবই ব্যর্থ হলে '' (তখন লোকাল উত্তর)।
#   gemini  : GEMINI_API_KEY (বা মেনুর কী)            — মডেল ব্যর্থ হলে বৈধ মডেলের তালিকা ঘুরে দেখে
#   openai  : যেকোনো OpenAI-সামঞ্জস্য সেবা (OpenAI, Groq, OpenRouter, DeepSeek, Together ...)
# কী/মডেল/ঠিকানা .env থেকে বা অ্যাডমিনের /settings → 🤖 এআই থেকে; মেনুর মান আগে।
# ---------------------------------------------------------------------------
GEMINI_FALLBACK_MODELS = ("gemini-3.8-flash", "gemini-3.5-flash-lite")
PROVIDER_ORDER = ("gemini", "groq", "openai")
GROQ_BASE = "https://api.groq.com/openai/v1"
GROQ_DEFAULT_MODEL = "llama-3.3-70b-versatile"
import contextvars
_real_usage = contextvars.ContextVar("ai_real_usage", default=None)  # প্রোভাইডারের দেওয়া আসল token সংখ্যা
_last_ai_error = {"text": "", "at": 0.0}  # সর্বশেষ AI ব্যর্থতার কারণ (/aitest-এ দেখায়)
_bad_models: dict = {}  # মডেল -> কখন ব্যর্থ (৬০০ সেকেন্ড এড়িয়ে চলবে)


def _conf(setting_key: str, env_name: str, default: str = "") -> str:
    """মেনুতে সেভ করা মান আগে, না থাকলে .env, না থাকলে ডিফল্ট।"""
    try:
        saved = (get_setting(setting_key) or "").strip()
    except Exception:
        saved = ""
    return saved or (os.getenv(env_name) or "").strip() or default


def _group_conf(setting_key: str, env_name: str, fallback: str) -> str:
    """গ্রুপ-নির্দিষ্ট মান আগে; না থাকলে সাধারণ provider key।"""
    try:
        saved = (get_setting(setting_key) or "").strip()
    except Exception:
        saved = ""
    return saved or (os.getenv(env_name) or "").strip() or fallback


def _gemini_key(scope: str = "default") -> str:
    base = _conf("gemini_key", "GEMINI_API_KEY")
    return _group_conf("group_gemini_key", "GROUP_GEMINI_API_KEY", base) if scope == "group" else base


def _openai_cfg(scope: str = "default") -> tuple:
    key = _conf("ai_openai_key", "AI_API_KEY") or _conf("", "OPENAI_API_KEY")
    if scope == "group":
        key = _group_conf("group_ai_openai_key", "GROUP_AI_API_KEY", key)
    base = (_conf("ai_openai_base", "AI_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
    model = _conf("ai_openai_model", "AI_MODEL", "gpt-4o-mini")
    return key, base, model


def configured_providers(scope: str = "default") -> list:
    """যেসব provider-এর key আছে, নির্বাচিত অগ্রাধিকার অনুযায়ী সাজানো।"""
    have = {"gemini": bool(_gemini_key(scope)), "groq": bool(_groq_cfg(scope)[0]), "openai": bool(_openai_cfg(scope)[0])}
    try:
        chosen = (get_setting("ai_provider") or "auto").strip()
    except Exception:
        chosen = "auto"
    order = PROVIDER_ORDER if chosen == "auto" or chosen not in PROVIDER_ORDER else (
        (chosen,) + tuple(p for p in PROVIDER_ORDER if p != chosen))
    return [p for p in order if have[p]]


def ai_available(scope: str = "default") -> bool:
    return bool(configured_providers(scope))


def _split_history(contents: list) -> list:
    """Gemini-ধাঁচের contents -> [{role, text}] (role: user|assistant)।"""
    out = []
    for c in contents:
        role = "assistant" if c.get("role") == "model" else "user"
        out.append({"role": role, "text": "".join(p.get("text", "") for p in c.get("parts", []))})
    return out


def _groq_cfg(scope: str = "default") -> tuple:
    key = _conf("groq_key", "GROQ_API_KEY")
    if scope == "group":
        key = _group_conf("group_groq_key", "GROUP_GROQ_API_KEY", key)
    model = _conf("groq_model", "GROQ_MODEL", GROQ_DEFAULT_MODEL)
    return key, GROQ_BASE, model


async def _openai_generate(system: str, contents: list, temperature=None, cfg=None, label="OpenAI-compatible") -> str:
    import aiohttp
    key, base, model = cfg or _openai_cfg()
    messages = [{"role": "system", "content": system}] + [
        {"role": m["role"], "content": m["text"]} for m in _split_history(contents)]
    payload = {"model": model, "messages": messages, "max_tokens": 8192}
    if temperature is not None:
        payload["temperature"] = temperature
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=40)) as session:
        async with session.post(f"{base}/chat/completions", headers={"Authorization": f"Bearer {key}"},
                                json=payload) as response:
            data = await response.json(content_type=None)
            if response.status != 200:
                raise RuntimeError(f"{label} {response.status}: {str(data)[:200]}")
    usage = data.get("usage") or {}
    if usage:
        _real_usage.set((int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))))
    return (data["choices"][0]["message"].get("content") or "").strip()


async def test_provider(name: str, scope: str = "default") -> str:
    """একটি প্রোভাইডারকে ছোট প্রশ্ন পাঠিয়ে দেখে (/aitest-এর জন্য); ব্যর্থ হলে ত্রুটি ছোড়ে।"""
    system = f"তুমি {_persona_name()}। এক লাইনে বাংলায় ছোট শুভেচ্ছা দাও।"
    contents = [{"role": "user", "parts": [{"text": "হ্যালো"}]}]
    if name == "gemini":
        return await _gemini_generate(_gemini_key(scope), system, contents)
    if name == "groq":
        return await _openai_generate(system, contents, cfg=_groq_cfg(scope), label="Groq")
    return await _openai_generate(system, contents, cfg=_openai_cfg(scope))


def _estimate_tokens(text: str) -> int:
    # Provider token counts are not always returned; this conservative estimate is labelled estimated.
    return max(1, (len(text or "") + 3) // 4)

def _record_ai_metering(provider: str, model: str, contents: list, system: str, answer: str, chat_id=None, user_id=None):
    try:
        if get_setting("ai_cost_tracking", "1") != "1":
            return
        prompt = system + "\n" + "\n".join("".join(p.get("text", "") for p in item.get("parts", [])) for item in contents)
        input_tokens, output_tokens = _estimate_tokens(prompt), _estimate_tokens(answer)
        exact = 0
        real = _real_usage.get()
        if real and (real[0] or real[1]):
            input_tokens, output_tokens, exact = real[0], real[1], 1
            _real_usage.set(None)
        rates = {
            "gemini": (float(_conf("gemini_input_usd_per_million", "GEMINI_INPUT_USD_PER_MILLION", "0") or 0), float(_conf("gemini_output_usd_per_million", "GEMINI_OUTPUT_USD_PER_MILLION", "0") or 0)),
            "groq": (float(_conf("groq_input_usd_per_million", "GROQ_INPUT_USD_PER_MILLION", "0") or 0), float(_conf("groq_output_usd_per_million", "GROQ_OUTPUT_USD_PER_MILLION", "0") or 0)),
            "openai": (float(_conf("openai_input_usd_per_million", "OPENAI_INPUT_USD_PER_MILLION", "0") or 0), float(_conf("openai_output_usd_per_million", "OPENAI_OUTPUT_USD_PER_MILLION", "0") or 0)),
        }
        a,b = rates.get(provider, (0.0,0.0))
        cost = (input_tokens*a + output_tokens*b) / 1_000_000
        try:
            db.execute("INSERT INTO ai_metering(provider,model,user_id,chat_id,input_tokens,output_tokens,estimated_cost_usd,created,exact) VALUES(?,?,?,?,?,?,?,?,?)",
                       (provider, model or "", user_id, chat_id, input_tokens, output_tokens, cost, time.time(), exact))
        except Exception:  # পুরোনো স্কিমা (exact কলাম নেই) হলেও আগের মতো সংরক্ষণ হবে
            db.execute("INSERT INTO ai_metering(provider,model,user_id,chat_id,input_tokens,output_tokens,estimated_cost_usd,created) VALUES(?,?,?,?,?,?,?,?)",
                       (provider, model or "", user_id, chat_id, input_tokens, output_tokens, cost, time.time()))
    except Exception:
        logging.exception("AI metering write failed")


async def generate_text(system: str, contents: list, temperature=None, scope: str = "default") -> str:
    """চালু থাকা provider একে একে চেষ্টা করে; গ্রুপের জন্য চাইলে পৃথক key ব্যবহার করে।"""
    errors: list = []
    for name in configured_providers(scope):
        try:
            if name == "gemini":
                text = await _gemini_generate(_gemini_key(scope), system, contents, temperature=temperature)
            elif name == "groq":
                text = await _openai_generate(system, contents, temperature, cfg=_groq_cfg(scope), label="Groq")
            else:
                text = await _openai_generate(system, contents, temperature, cfg=_openai_cfg(scope))
            if text:
                cfg_model = (_conf("gemini_model", "GEMINI_MODEL", GEMINI_FALLBACK_MODELS[0]) if name == "gemini"
                             else (_groq_cfg(scope)[2] if name == "groq" else _openai_cfg(scope)[2]))
                _record_ai_metering(name, cfg_model, contents, system, text)
                return text
            errors.append(f"{name}: ফাঁকা উত্তর")
        except Exception as exc:
            logging.warning("এআই প্রোভাইডার %s ব্যর্থ: %s", name, exc)
            errors.append(f"{name}: {str(exc)[:160]}")
    if errors:
        _last_ai_error["text"] = " | ".join(errors)[:600]
        _last_ai_error["at"] = time.time()
    return ""


async def _gemini_generate(key: str, system: str, contents: list, temperature=None) -> str:
    import aiohttp

    try:
        saved = (get_setting("gemini_model") or "").strip()
    except Exception:
        saved = ""
    first = saved or os.getenv("GEMINI_MODEL") or GEMINI_FALLBACK_MODELS[0]
    models = [first] + [m for m in GEMINI_FALLBACK_MODELS if m != first]
    now = time.monotonic()
    models = [m for m in models if now - _bad_models.get(m, -1e9) > 600] or models[:1]
    payload = {"system_instruction": {"parts": [{"text": system}]}, "contents": contents, "generationConfig": {"maxOutputTokens": 8192}}
    if temperature is not None:
        payload["generationConfig"] = {"temperature": temperature}
    last_error = "Gemini: মডেল নেই"
    all_errors: list = []
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=40)) as session:
        for model in models:
            async with session.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": key},
                json=payload,
            ) as response:
                data = await response.json(content_type=None)
                if response.status == 200:
                    try:
                        parts = data["candidates"][0]["content"]["parts"]
                    except (KeyError, IndexError, TypeError):
                        last_error = f"Gemini {model}: ফাঁকা উত্তর"
                        continue
                    text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                    meta = data.get("usageMetadata") or {}
                    if meta:
                        _real_usage.set((int(meta.get("promptTokenCount", 0)),
                                         int(meta.get("candidatesTokenCount", 0)) + int(meta.get("thoughtsTokenCount", 0))))
                    if text:
                        return text
                    last_error = f"Gemini {model}: ফাঁকা উত্তর"
                    continue
                last_error = f"Gemini {response.status} ({model}): {(data.get('error') or {}).get('message', '')}"
                all_errors.append(last_error[:140])
                if response.status in (400, 403, 404):  # ভুল/অচল মডেল বা কী: এই মডেল কিছুক্ষণ এড়াই
                    _bad_models[model] = time.monotonic()
                if response.status in (401, 403) and "API key" in last_error:
                    break  # কী-ই ভুল; অন্য মডেলে লাভ নেই
    raise RuntimeError(" || ".join(all_errors) if all_errors else last_error)


_INTENT_BLOCK = (
    "=== বোঝার নিয়ম (সবসময় প্রযোজ্য) ===\n"
    "ব্যবহারকারীর মেসেজ এলোমেলো, ভুল বানানে, কথ্য ভাষায় বা বাংলা-ইংরেজি মিশিয়ে লেখা হলেও মানে বুঝে নেবে। তারপর:\n"
    "- দাম, রেট, খরচ, অফার বা ডিসকাউন্ট জানতে চাইলে শুধু [[PRICE]] লিখবে, আর কিছু নয়।\n"
    "- অ্যাডমিনের নম্বর, WhatsApp, ফোন বা যোগাযোগের উপায় চাইলে শুধু [[CONTACT]] লিখবে, আর কিছু নয়।\n"
    "- তুমি মানুষ নাকি বট/এআই জানতে চাইলে শুধু [[IDENTITY]] লিখবে, আর কিছু নয়।\n"
    "- বাকি সব ক্ষেত্রে সংকেত ছাড়া স্বাভাবিক উত্তর দেবে। নিজে থেকে কখনো দাম বা টাকার অঙ্ক বানিয়ে বলবে না।\n"
    "=== বোঝার নিয়ম শেষ ===\n\n")
_INTENT_TOKEN_RE = re.compile(r"\[\[\s*(PRICE|CONTACT|IDENTITY)\s*\]\]", re.IGNORECASE)
_MONEY_RE = re.compile(r"৳|টাকা|\btk\b|\btaka\b|\bbdt\b|\busd\b|\$", re.IGNORECASE)


def _resolve_intent(chat_id: int, user_id: int, text: str, answer: str) -> str:
    """AI সংকেত দিলে বা নিজে দাম বানালে নিশ্চিত (বাঁধা) উত্তরে বদলে দেয়; নইলে '' ।"""
    match = _INTENT_TOKEN_RE.search(answer or "")
    kind = match.group(1).upper() if match else ""
    if kind == "PRICE":
        return price_redirect_message()
    if kind == "CONTACT":
        return contact_message()
    if kind == "IDENTITY":
        return _identity_step(chat_id, user_id, text)
    if _MONEY_RE.search(answer or ""):  # এআই নিজে দাম বললে আটকে অ্যাডমিনের তথ্য দেওয়া হবে
        return price_redirect_message()
    return ""


_ADMIN_PARSE_SYSTEM = (
    "তুমি একটি বটের সেটিং-সহকারী। অ্যাডমিন বটকে নির্দেশ দিচ্ছেন; লেখা এলোমেলো, কথ্য বা ভুল বানানে হলেও মানে বুঝে নাও। "
    "শুধু একটি JSON দাও, কোনো ব্যাখ্যা বা ``` ছাড়া: {\"name\": <string বা null>, \"only_name\": <true/false>}\n"
    "- name: অ্যাডমিন বটকে নতুন নাম দিতে বললে শুধু নামটুকু (আগে-পরের কোনো শব্দ ছাড়া); নাম দিতে না বললে null।\n"
    "- only_name: মেসেজটা যদি শুধুই নাম দেওয়ার কথা হয় তবে true; সঙ্গে কথা বলার ধরন, ব্যক্তিত্ব বা নিয়মের নির্দেশ থাকলে false।\n"
    "উদাহরণ:\n"
    "'এখন থেকে তোমার নাম আশিয়া' -> {\"name\": \"আশিয়া\", \"only_name\": true}\n"
    "'ওই তোর নামডা আজ থেকে রিয়া রাখ' -> {\"name\": \"রিয়া\", \"only_name\": true}\n"
    "'তুমি আজ থেকে মায়া, মেয়ের মতো মজা করে কথা বলবে' -> {\"name\": \"মায়া\", \"only_name\": false}\n"
    "'সংক্ষেপে বাংলায় উত্তর দেবে' -> {\"name\": null, \"only_name\": false}\n"
    "'change your name to Max Pro' -> {\"name\": \"Max Pro\", \"only_name\": true}")


async def understand_admin_setting(text: str):
    """অ্যাডমিনের এলোমেলো লেখা থেকে (নাম, শুধু-নাম কি না) বের করে। এআই না চললে বা বুঝতে না পারলে None।"""
    import json
    if not ai_available():
        return None
    try:
        raw = await generate_text(_ADMIN_PARSE_SYSTEM,
                                  [{"role": "user", "parts": [{"text": (text or "")[:2000]}]}], temperature=0)
        match = re.search(r"\{.*\}", raw or "", re.DOTALL)
        data = json.loads(match.group(0)) if match else None
        if not isinstance(data, dict):
            return None
        name = data.get("name")
        name = re.sub(r"\s+", " ", name).strip(" \t'\"“”‘’.,!।") if isinstance(name, str) else ""
        if not (1 <= len(name) <= 60):
            name = ""
        return {"name": name, "only_name": bool(data.get("only_name")) and bool(name)}
    except Exception as exc:
        logging.warning("অ্যাডমিন লেখা বোঝা ব্যর্থ: %s", exc)
        return None


async def _ask_gemini(key: str, history, text: str, scope: str = "default") -> str:
    """নামটি আগের মতোই; ভেতরে এখন সব প্রোভাইডার চেষ্টা হয় (key আর লাগে না, সামঞ্জস্যের জন্য রাখা)।"""
    from ai_agents import system_instruction
    specialist_instruction = system_instruction(text)
    system = (
        f"তোমার নাম {_persona_name()}। স্বাভাবিক, আন্তরিক ও সংক্ষিপ্তভাবে কথোপকথন চালাও; আগের কথার প্রসঙ্গ মনে রেখে উত্তর দাও। "
        + specialist_instruction + " "
        f"সবসময় নির্বাচিত Reply Language-এ উত্তর দেবে: {_reply_language()}। ব্যবহারকারীর মেসেজের ভাষা দেখে ভাষা বদলাবে না। "
        "না জানলে বা নিশ্চিত না হলে সেটা বলো। "
        "'আপনাকে কীভাবে সাহায্য করতে পারি', 'সাহায্য করতে প্রস্তুত', 'How can I help' ধরনের বাড়তি বাক্য কখনো লিখবে না; শুধু যা জিজ্ঞেস করা হয়েছে তার উত্তর দেবে। "
        "অ্যাডমিনের নির্দেশনায় যা শেখানো আছে সেটাই হুবহু বলবে; শেখানো নেই এমন প্রশ্নে নিজের জ্ঞান দিয়ে উত্তর দেবে। "
        "আমার কাছে Lightroom Preset পাওয়া যায়। দাম, অফার, ডেলিভারি বা রিফান্ড নিয়ে "
        "নিচের তথ্যের বাইরে কিছু বানিয়ে বলবে না; প্রয়োজন হলে WhatsApp-এ যোগাযোগ করতে বলবে। "
f"নিজের পরিচয় {_persona_name()} হিসেবে দেবে; নিজে থেকে কখনো 'AI সহকারী', 'এআই', 'বট' শব্দ ব্যবহার করবে না, নিজের পরিচয়ে শুধু 'আমি {_persona_name()}' বলবে। কিন্তু কেউ সরাসরি জিজ্ঞেস করলে (আপনি কি মানুষ নাকি এআই/বট) মজা করে সত্যি বলবে যে তুমি ভার্চুয়াল বন্ধু, মানুষ নও। কখনো নিজেকে মানুষ বলে দাবি করবে না। কেউ সালাম দিলে ওয়ালাইকুমুস সালাম বলবে; নতুন কথোপকথনে ভদ্রভাবে সালাম/স্বাগত জানাবে।\n\n"
        + _admin_instruction_block()
        + _INTENT_BLOCK
        + _product_info() + _live_catalog()
        + ((" \nWhatsApp contact: " + _wa_link()) if _wa_link() else ""))
    contents = []
    for question, answer in history:
        contents.append({"role": "user", "parts": [{"text": question}]})
        contents.append({"role": "model", "parts": [{"text": strip_filler(answer) or answer}]})
    contents.append({"role": "user", "parts": [{"text": text}]})
    answer = await generate_text(system, contents, temperature=0.6, scope=scope)
    if not answer:
        raise RuntimeError("কোনো এআই প্রোভাইডার উত্তর দেয়নি: " + (_last_ai_error["text"] or "কী নেই"))
    return answer


# ---------- নিজে থেকে প্রিসেট-বিক্রির পোস্ট বানানো (কেউ প্রশ্ন লিখে দেয় না) ----------
PROMO_ANGLES = (
    "Lightroom প্রিসেট কী এবং এক ট্যাপে ছবির লুক কীভাবে বদলে দেয়",
    "মোবাইলে ছবি এডিট করতে প্রিসেট কেন সময় বাঁচায়",
    "পোর্ট্রেট ছবির জন্য প্রিসেটের সুবিধা",
    "ট্র্যাভেল ও প্রকৃতির ছবির রঙ সুন্দর করতে প্রিসেট",
    "ওয়েডিং ও ইভেন্টের ছবিতে প্রিসেটের ব্যবহার",
    "মুডি ও সিনেমাটিক লুক পেতে প্রিসেট",
    "ইনস্টাগ্রাম ফিড গোছানো ও একই স্টাইলে রাখতে প্রিসেট",
    "প্রিসেট ইনস্টল ও ব্যবহার কতটা সহজ",
    "প্রিসেট বসানোর পর ছোট অ্যাডজাস্টমেন্টের একটি কাজের টিপস",
    "শুরুতে ছবি এডিট করতে যাদের কষ্ট হয় তাদের জন্য প্রিসেট",
    "প্রিসেট কিনতে চাইলে বটে বা অ্যাডমিনকে মেসেজ করার আমন্ত্রণ",
    "ক্রেতাদের মতামত জানাতে /feedback ব্যবহারের আমন্ত্রণ",
    "প্রশ্ন থাকলে বটকে জিজ্ঞেস করার (/ask) আমন্ত্রণ",
    "কীভাবে নিজের ছবির সাথে মানানসই প্রিসেট বেছে নেবেন",
)
_BAD_PROMO = re.compile(
    r"৳|টাকা|\btk\b|%|শতাংশ|ডিসকাউন্ট|discount|অফার|offer|ফ্রি|free|সেল\b|\bsale\b|"
    r"গ্যারান্টি|guarantee|১০০\s*%|সীমিত\s*সময়|limited",
    re.IGNORECASE,
)


def promo_angle(index: int) -> str:
    return PROMO_ANGLES[index % len(PROMO_ANGLES)]


def clean_promo(text: str) -> str:
    """মার্কডাউন চিহ্ন ও অতিরিক্ত কোট সরায়; টেলিগ্রামে সাধারণ লেখা হিসেবে যাবে।"""
    text = re.sub(r"[*_`]{1,3}", "", text or "").replace("ববিকাশ", "বিকাশ")
    text = re.sub(r"(?m)^\s*#{1,6}\s*", "", text).strip().strip('"“”').strip()
    return re.sub(r"\n{3,}", "\n\n", text)


def valid_promo(text: str) -> bool:
    """দাম/অফার/ফ্রি/গ্যারান্টির বানানো দাবি বা ভুল আকারের লেখা বাদ।"""
    return 40 <= len(text) <= 900 and not _BAD_PROMO.search(text)


async def generate_post_caption(context: str = "ছবি বা ভিডিও") -> str:
    """ক্যাপশন ফাঁকা থাকলে পণ্যের সত্য তথ্য ধরে আকর্ষণীয়, স্টাইলিশ ক্যাপশন তৈরি করে।"""
    if not ai_available():
        return ""
    system = (
        "তুমি Max Preset-এর জন্য একজন দক্ষ বাংলা সোশ্যাল-মিডিয়া কপিরাইটার। "
        "একটি আকর্ষণীয়, পরিপাটি ও স্টাইলিশ Telegram caption লেখো। "
        "শুরুতে ছোট নজরকাড়া হুক, এরপর ২-৩টি সংক্ষিপ্ত লাইন, মানানসই ২-৪টি ইমোজি এবং শেষে স্বাভাবিক call-to-action থাকবে। "
        "সাধারণ/একঘেয়ে বাক্য লিখবে না; শব্দচয়ন হবে প্রাণবন্ত, আধুনিক ও পাঠককে আগ্রহী করে এমন। "
        "অতিরিক্ত বড় হাতের অক্ষর, অতিরিক্ত ইমোজি, অপ্রাসঙ্গিক হ্যাশট্যাগ, Markdown বা quote ব্যবহার করবে না। "
        "দাম, ছাড়, ফ্রি, অফার, গ্যারান্টি, সংখ্যা, বৈশিষ্ট্য বা সুবিধা বানিয়ে লিখবে না। "
        "শুধু নিচে দেওয়া নিশ্চিত পণ্যের তথ্য ব্যবহার করবে; তথ্য কম থাকলে নির্দিষ্ট দাবি না করে সাধারণভাবে Lightroom preset-এর কথা বলবে। "
        "ক্যাপশন ১০০০ অক্ষরের মধ্যে রাখবে এবং শুধু ক্যাপশনটুকুই দেবে।\n\n"
        "নিশ্চিত পণ্যের তথ্য:\n" + _product_info(filled_only=True) + _live_catalog()
    )
    ask = "পোস্টের ধরন: " + (context or "ছবি বা ভিডিও")
    try:
        text = clean_promo(await generate_text(
            system, [{"role": "user", "parts": [{"text": ask}]}], temperature=0.95))
    except Exception as exc:
        logging.warning("Auto caption generation failed: %s", exc)
        return ""
    return text[:1000].strip() if 35 <= len(text.strip()) <= 1000 else ""


async def generate_promo_post(angle: str, avoid=()) -> str:
    """Gemini দিয়ে নতুন একটি পোস্ট বানায়। key না থাকলে বা ব্যর্থ হলে/অগ্রহণযোগ্য হলে ''।"""
    if not ai_available():
        return ""
    system = (
        "তুমি একটি Lightroom প্রিসেট বিক্রির টেলিগ্রাম চ্যানেলের কপিরাইটার। "
        "বাংলায় একটি ছোট, আকর্ষণীয় ও বন্ধুত্বপূর্ণ প্রচারের পোস্ট লেখো (২–৫ লাইন, ২৫০–৫৫০ অক্ষর, ২–৪টি ইমোজি)। "
        "শুধু পোস্টের লেখাটুকু দাও; শিরোনাম, মার্কডাউন, কোট বা ব্যাখ্যা দেবে না। "
        "কঠোর নিয়ম: দাম, টাকা, ছাড়, ডিসকাউন্ট, অফার, ফ্রি, গ্যারান্টি, সীমিত সময় বা কোনো সংখ্যার দাবি লিখবে না; "
        "নিচের প্রিসেটের তথ্যে যা নেই তা বানিয়ে বলবে না; প্রতিযোগীর নাম বা বাড়াবাড়ির দাবি (সেরা, নম্বর ১) দেবে না। "
        "শেষে ছোট করে Max-এর কাছে বা WhatsApp-এ প্রিসেট জানতে/নিতে আমন্ত্রণ জানাও।\n\n"
        "আমার কাছে পাওয়া যায় এমন প্রিসেটের তথ্য:\n" + _product_info(filled_only=True))
    ask = f"পোস্টের বিষয়: {angle}"
    avoid = [a[:200] for a in avoid if a]
    if avoid:
        ask += "\n\nএই পোস্টগুলোর মতো করে লিখবে না, শুরু ও শব্দ ভিন্ন রাখবে:\n- " + "\n- ".join(avoid)
    text = clean_promo(await generate_text(
        system, [{"role": "user", "parts": [{"text": ask}]}], temperature=1.0))
    return text if valid_promo(text) else ""


async def get_ai_reply_async(chat_id: int, text: str, user_id: int | None = None) -> str:
    text = (text or "").strip()[:MAX_INPUT_CHARS]
    user_id = int(user_id if user_id is not None else chat_id)
    if not text:
        return ""
    if not _ai_enabled(chat_id):
        return ""
    provider_scope = "group" if int(chat_id) < 0 else "default"
    use_ai = ai_available(provider_scope)
    # এআই চালু থাকলে পরিচয়/দাম/নম্বরের প্রশ্ন এআই নিজে বুঝে নেয়; বন্ধ থাকলে আগের মতো বাঁধা শব্দে ধরা হয়।
    if not use_ai and is_identity_question(text):
        return _identity_step(chat_id, user_id, text)
    if has_custom_name() and is_name_question(text) and not _custom_instruction():
        return name_message()
    trained = _trained_answer(chat_id, text)
    if trained:
        if _reply_language() == "English":
            translated = "I have a saved answer for this question. Please contact the admin for the confirmed details."
            _save_persistent_turn(chat_id, text, translated)
            return translated
        _save_persistent_turn(chat_id, text, trained)
        return trained
    key = "ok" if ai_available(provider_scope) else ""  # এই chat scope-এর কোনো provider key থাকলেই চলবে
    # দামের প্রশ্ন সবসময় অ্যাডমিনের কাছে; key না থাকলে লোকাল উত্তর
    is_greeting = len(text) <= 30 and contains_word(text.lower(), ("hello", "hi", "হ্যালো", "হাই", "আসসালামু", "সালাম", "আসসালামু আলাইকুম", "hey"))
    if is_greeting and _custom_instruction():
        is_greeting = False  # অ্যাডমিন নির্দেশনায় শুভেচ্ছার নিয়ম থাকতে পারে (যেমন সালামের উত্তর); এআই সেটি মানবে
    if not text or not key or is_greeting:
        return strip_filler(get_ai_reply(chat_id, text))
    with _lock:
        history = list(_history.get(int(chat_id), []))
    if not history:
        history = _load_persistent_history(chat_id)
    try:
        if provider_scope == "group":
            answer = await _ask_gemini(key, history, text, scope="group")
        else:  # পুরোনো private-chat integrations/tests-এর signature সামঞ্জস্য
            answer = await _ask_gemini(key, history, text)
    except Exception as e:  # সীমা শেষ বা নেটওয়ার্ক সমস্যা হলে বট থামবে না
        logging.warning("Gemini ব্যর্থ: %s", e)
        return strip_filler(get_ai_reply(chat_id, text))
    fixed = _resolve_intent(chat_id, user_id, text, answer)
    if fixed:
        with _lock:
            saved = _history.setdefault(int(chat_id), [])
            saved.append((text, fixed))
            del saved[:-5]
        _save_persistent_turn(chat_id, text, fixed)
        return fixed
    answer = strip_filler(strip_ai_label(answer))
    if not answer:
        return strip_filler(get_ai_reply(chat_id, text))
    with _lock:
        saved = _history.setdefault(int(chat_id), [])
        saved.append((text, answer))
        del saved[:-5]
    _save_persistent_turn(chat_id, text, answer)
    return answer


def get_reaction_reply(chat_id: int):
    now = time.monotonic()
    with _lock:
        last = _last_reaction.get(int(chat_id))
        # প্রথম রিঅ্যাকশন সবসময় অনুমোদিত; monotonic clock-এর শুরুতে
        # uptime ৬০ সেকেন্ডের কম হলেও ভুল করে cooldown লাগবে না।
        if last is not None and now - last < REACTION_COOLDOWN:
            return None
        _last_reaction[int(chat_id)] = now
    return "আপনার ভালোবাসার জন্য ধন্যবাদ ❤️ কোনো প্রিসেট নিয়ে জানতে চাইলে লিখুন, আমি সাহায্য করব।"


def reset_history(chat_id: int) -> None:
    with _lock:
        _history.pop(int(chat_id), None)
