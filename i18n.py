"""বটের ইন্টারফেস ভাষা: Reply Language "English" হলে মেনু, বোতাম, অ্যাডমিন প্যানেলসহ সব মেসেজ English-এ যায়।

কীভাবে কাজ করে
- ভাষা-সেটিং একটাই: /settings → 🌐 Reply Language (ডাটাবেসের ai_reply_language)।
- বট Telegram-এ যা পাঠায় (মেসেজ, ক্যাপশন, বোতামের লেখা, কমান্ডের বিবরণ), তা পাঠানোর ঠিক আগে
  এই মডিউল ধরে English করে দেয়। তাই কোনো ফিচার বা মডিউল আলাদা করে বদলাতে হয়নি।
- অনুবাদ চালায় আপনার নিজের এআই কী (Gemini/OpenAI-সামঞ্জস্য)। প্রতিটি অনুবাদ ডাটাবেসে জমা থাকে
  (i18n_cache), তাই একই লেখা দ্বিতীয়বার এআই ডাকে না, তাৎক্ষণিক আসে।
- নিরাপত্তা: ZIP পাসওয়ার্ড (<code>…</code>), অর্ডার/ট্রানজ্যাকশন কোড, লিংক, @ইউজারনেম, /কমান্ড ও HTML ট্যাগ
  অনুবাদের সময় লক করা থাকে; অনুবাদে এগুলোর একটিও বদলালে বা HTML ভেঙে গেলে মূল বাংলা লেখাই যায়।
- শুধু প্রাইভেট চ্যাটের (ইনবক্স ও অ্যাডমিন প্যানেল) মেসেজ অনুবাদ হয়। চ্যানেল/গ্রুপের পোস্ট বদলায় না
  (গ্রুপে এআই উত্তর আগের মতোই Reply Language মেনে চলে)।
- এআই কী না থাকলে বা অনুবাদ ব্যর্থ হলে বট থামে না; ওই লেখা বাংলাতেই যায়।
"""
import ast
import asyncio
import json
import logging
import re
import time
from collections import Counter
from pathlib import Path

from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.types import InlineKeyboardMarkup

from db import db, get_setting

BN = re.compile(r"[\u0980-\u09ff]")
_MEM: dict = {}        # masked বাংলা -> masked English (দ্রুত ক্যাশ)
_FAILED: dict = {}     # masked বাংলা -> ব্যর্থ হওয়ার সময় (১০ মিনিট আবার চেষ্টা নয়)
_RETRY_AFTER = 600
_ready = False
_warming = False
_warm_progress = {"done": 0, "total": 0, "running": False}

# যে Telegram মেথডের কোন ফিল্ড অনুবাদ হবে
_TEXT_METHODS = {"SendMessage": ("text", "entities", 4096), "EditMessageText": ("text", "entities", 4096)}
_CAPTION_METHODS = {"SendPhoto", "SendDocument", "SendVideo", "SendAnimation", "SendAudio", "SendVoice",
                    "EditMessageCaption", "CopyMessage"}
_MARKUP_METHODS = _CAPTION_METHODS | set(_TEXT_METHODS) | {"EditMessageReplyMarkup", "SendMediaGroup"}


def ui_lang() -> str:
    """'en' বা 'bn' — Reply Language সেটিং থেকে।"""
    try:
        value = (get_setting("ai_reply_language", "bn") or "bn").strip().lower()
    except Exception:
        return "bn"
    return "en" if value == "en" else "bn"


def _init() -> None:
    global _ready
    if not _ready:
        db.execute("CREATE TABLE IF NOT EXISTS i18n_cache(src TEXT PRIMARY KEY, en TEXT NOT NULL)")
        _ready = True


# ---------------- লক করা অংশ (অনুবাদে বদলানো চলবে না) ----------------
_PROTECT = re.compile(
    r"<(?:code|pre)\b[^>]*>.*?</(?:code|pre)>"                 # পাসওয়ার্ড/কোড ব্লক পুরোটা
    r"|</?[A-Za-z][^<>]*>"                                      # HTML ট্যাগ
    r"|https?://[^\s<>]+"                                       # লিংক
    r"|(?<![\w/])/[A-Za-z_][A-Za-z0-9_]*"                       # /কমান্ড
    r"|@\w{3,}"                                                 # @ইউজারনেম
    r"|(?=[A-Za-z0-9_\-.:+/=#]*[A-Za-z])(?=[A-Za-z0-9_\-.:+/=#]*\d)[A-Za-z0-9][A-Za-z0-9_\-.:+/=#]*"  # অর্ডার/TXID কোড
    r"|(?<![\w.])\d{6,}(?![\w.])",                              # লম্বা সংখ্যা (ফোন, আইডি)
    re.S)
_PH = re.compile(r"⟦(\d+)⟧")


def mask(text: str):
    """লক করা অংশ ⟦n⟧ চিহ্নে বদলে (masked, tokens) ফেরত দেয়।"""
    tokens = []

    def repl(match):
        tokens.append(match.group(0))
        return f"⟦{len(tokens)}⟧"
    return _PROTECT.sub(repl, text), tokens


def unmask(text: str, tokens) -> str:
    return _PH.sub(lambda m: tokens[int(m.group(1)) - 1] if 0 < int(m.group(1)) <= len(tokens) else m.group(0), text)


def _same_placeholders(src: str, out: str) -> bool:
    return Counter(_PH.findall(src)) == Counter(_PH.findall(out))


def _html_balanced(text: str) -> bool:
    stack = []
    for m in re.finditer(r"<(/?)([A-Za-z][A-Za-z0-9-]*)[^<>]*>", text):
        closing, name = m.group(1), m.group(2).lower()
        if closing:
            if not stack or stack.pop() != name:
                return False
        else:
            stack.append(name)
    return not stack


# ---------------- এআই-তে অনুবাদ ----------------
_SYSTEM = (
    "You are a professional UI translator for a Telegram bot that sells Lightroom presets (customer menus, "
    "shop orders, payments, and the shop admin's control panel). Translate every Bengali string in the JSON "
    "array into clear, natural, concise English. Rules: keep every emoji, line break, bullet and symbol exactly; "
    "keep every placeholder such as ⟦1⟧ ⟦2⟧ exactly as written, once each, never translate or remove them; "
    "keep brand and technical words unchanged (Lightroom, Max, Telegram, WhatsApp, bKash, Nagad, Rocket, TXID, "
    "ZIP, DNG, XMP, OTP, AI, Gemini, OpenAI); keep button labels short; do not add explanations. "
    "If part of a string is already English, leave that part as is. "
    "Return ONLY a JSON array of strings with exactly the same length and order as the input, no markdown fences."
)


def _parse_json_list(raw: str):
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.I).strip()
    try:
        data = json.loads(raw)
    except Exception:
        start, end = raw.find("["), raw.rfind("]")
        if start < 0 or end <= start:
            return None
        try:
            data = json.loads(raw[start:end + 1])
        except Exception:
            return None
    return data if isinstance(data, list) else None


async def _ai_translate(strings: list):
    """একসাথে কয়েকটি masked লেখা অনুবাদ করে; ব্যর্থ হলে None।"""
    import ai_brain
    if not ai_brain.ai_available():
        return None
    contents = [{"role": "user", "parts": [{"text": json.dumps(strings, ensure_ascii=False)}]}]
    try:
        raw = await asyncio.wait_for(ai_brain.generate_text(_SYSTEM, contents, temperature=0.1), 30)
    except Exception as exc:
        logging.warning("অনুবাদ ব্যর্থ: %s", exc)
        return None
    data = _parse_json_list(raw)
    if data is None or len(data) != len(strings):
        logging.warning("অনুবাদের ফলাফল ফরম্যাট ঠিক নয় (আশা %s, পেলাম %s)", len(strings), None if data is None else len(data))
        return None
    return [x if isinstance(x, str) else None for x in data]


def _lookup(masked: str):
    hit = _MEM.get(masked)
    if hit is not None:
        return hit
    row = db.execute("SELECT en FROM i18n_cache WHERE src=?", (masked,)).fetchone()
    if row:
        _MEM[masked] = row[0]
        return row[0]
    return None


def _store(masked: str, english: str) -> None:
    _MEM[masked] = english
    db.execute("INSERT INTO i18n_cache(src,en) VALUES(?,?) ON CONFLICT(src) DO UPDATE SET en=excluded.en",
               (masked, english))


async def _fill_cache(missing: list) -> None:
    """ক্যাশে না থাকা masked লেখাগুলো ব্যাচে অনুবাদ করে ক্যাশে রাখে।"""
    batch, size = [], 0
    chunks = []
    for item in missing:
        if batch and (len(batch) >= 30 or size + len(item) > 7000):
            chunks.append(batch)
            batch, size = [], 0
        batch.append(item)
        size += len(item)
    if batch:
        chunks.append(batch)
    for chunk in chunks:
        result = await _ai_translate(chunk)
        now = time.monotonic()
        for src, out in zip(chunk, result or [None] * len(chunk)):
            if out and out.strip() and _same_placeholders(src, out):
                _store(src, out.strip())
            else:
                _FAILED[src] = now


async def translate_many(texts: list) -> list:
    """বাংলা লেখাগুলোর English তালিকা (একই ক্রমে)। অনুবাদ সম্ভব না হলে ওই লেখা অপরিবর্তিত থাকে।"""
    _init()
    prepared = []
    for text in texts:
        if not isinstance(text, str) or not BN.search(text):
            prepared.append(None)
            continue
        masked, tokens = mask(text)
        prepared.append((text, masked, tokens) if BN.search(masked) else None)
    now = time.monotonic()
    missing = []
    for item in prepared:
        if item and item[1] not in missing and _lookup(item[1]) is None \
                and now - _FAILED.get(item[1], -1e9) > _RETRY_AFTER:
            missing.append(item[1])
    if missing:
        await _fill_cache(missing)
    out = []
    for text, item in zip(texts, prepared):
        if not item:
            out.append(text)
            continue
        original, masked, tokens = item
        english = _lookup(masked)
        if english is None:
            out.append(original)
            continue
        result = unmask(english, tokens)
        if "<" in original and not _html_balanced(result):
            result = original  # HTML ভেঙে গেলে মূল লেখা; যেন Telegram মেসেজ ফিরিয়ে না দেয়
        out.append(result)
    return out


# ---------------- Telegram মেথড ধরে অনুবাদ ----------------
def _is_private_target(chat_id) -> bool:
    try:
        return int(chat_id) > 0
    except (TypeError, ValueError):
        return False  # "@channel" ইত্যাদি


def _rebuild_markup(markup, translated: dict):
    rows = []
    for row in markup.inline_keyboard:
        rows.append([b.model_copy(update={"text": translated.get(b.text, b.text)}) for b in row])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _lang_for_method(chat_id) -> str:
    """প্রাইভেট চ্যাটে ওই ব্যবহারকারীর নিজের ভাষা; চ্যাট-আইডি না থাকলে বর্তমান ব্যবহারকারীর; তাও না থাকলে সবার ডিফল্ট।"""
    try:
        import user_lang
        if chat_id is not None and _is_private_target(chat_id):
            return user_lang.lang_for(chat_id)
        if chat_id is None and user_lang.CURRENT_USER.get() is not None:
            return user_lang.lang_for(user_lang.CURRENT_USER.get())
    except Exception:
        logging.exception("ব্যবহারকারীর ভাষা পড়া যায়নি; ডিফল্ট ধরা হলো")
    return ui_lang()


async def translate_method(method) -> None:
    """পাঠানোর আগে মেথডের ফিল্ড English করে (শুধু ওই ব্যবহারকারীর ভাষা English এবং প্রাইভেট চ্যাট হলে)।"""
    name = type(method).__name__
    chat_id = getattr(method, "chat_id", None)
    if _lang_for_method(chat_id) != "en":
        return
    if chat_id is not None and not _is_private_target(chat_id):
        return  # চ্যানেল/গ্রুপের পোস্ট বদলায় না
    jobs = []  # (kind, ref, text, limit)
    if name in _TEXT_METHODS:
        field, ents, limit = _TEXT_METHODS[name]
        value = getattr(method, field, None)
        if isinstance(value, str) and BN.search(value) and not getattr(method, ents, None):
            jobs.append(("attr", field, value, limit))
    if name in _CAPTION_METHODS:
        value = getattr(method, "caption", None)
        if isinstance(value, str) and BN.search(value) and not getattr(method, "caption_entities", None):
            jobs.append(("attr", "caption", value, 1024))
    if name == "AnswerCallbackQuery":
        value = getattr(method, "text", None)
        if isinstance(value, str) and BN.search(value):
            jobs.append(("attr", "text", value, 200))
    if name == "SendMediaGroup":
        for index, media in enumerate(getattr(method, "media", None) or []):
            value = getattr(media, "caption", None)
            if isinstance(value, str) and BN.search(value) and not getattr(media, "caption_entities", None):
                jobs.append(("media", index, value, 1024))
    if name == "SetMyCommands":
        for index, command in enumerate(getattr(method, "commands", None) or []):
            if BN.search(command.description or ""):
                jobs.append(("command", index, command.description, 256))
    markup = getattr(method, "reply_markup", None) if name in _MARKUP_METHODS else None
    button_texts = []
    if isinstance(markup, InlineKeyboardMarkup):
        button_texts = sorted({b.text for row in markup.inline_keyboard for b in row if BN.search(b.text or "")})
    if not jobs and not button_texts:
        return
    results = await translate_many([j[2] for j in jobs] + button_texts)
    for (kind, ref, original, limit), new in zip(jobs, results):
        if new == original or len(new) > limit:
            continue
        if kind == "attr":
            setattr(method, ref, new)
        elif kind == "media":
            method.media[ref] = method.media[ref].model_copy(update={"caption": new})
        elif kind == "command":
            method.commands[ref] = method.commands[ref].model_copy(update={"description": new})
    if button_texts:
        mapping = dict(zip(button_texts, results[len(jobs):]))
        method.reply_markup = _rebuild_markup(markup, mapping)


class TranslateMiddleware(BaseRequestMiddleware):
    """aiogram-এর বাইরে যাওয়া প্রতিটি অনুরোধ ধরে (ভাষা English হলে) অনুবাদ করে পাঠায়।"""

    async def __call__(self, make_request, bot, method):
        try:
            await translate_method(method)
        except Exception:  # অনুবাদে সমস্যা হলে মেসেজ আটকাবে না; মূল বাংলাই যাবে
            logging.exception("অনুবাদ স্তরে ত্রুটি; মূল লেখা পাঠানো হলো")
        return await make_request(bot, method)


# ---------------- আগে থেকে অনুবাদ (ভাষা English করার পর ব্যাকগ্রাউন্ডে) ----------------
_SKIP_FILES = {"ai_brain.py", "check_env.py", "secret_key.py", "patch.py", "config.py", "run_tests.py",
               "testsupport.py", "i18n.py", "filters.py", "pw_request.py"}


def source_strings() -> list:
    """কোডে লেখা স্থির বাংলা মেনু/বোতামের লেখাগুলো (ডকস্ট্রিং ও f-string-এর টুকরো বাদে)।"""
    found = {}
    for path in sorted(Path(__file__).resolve().parent.glob("*.py")):
        if path.name in _SKIP_FILES or path.name.startswith("test_"):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf8"))
        except Exception:
            continue
        skip = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
                first = node.body[0]
                if isinstance(first, ast.Expr) and isinstance(getattr(first, "value", None), ast.Constant):
                    skip.add(id(first.value))
            if isinstance(node, ast.JoinedStr):
                skip.update(id(v) for v in node.values if isinstance(v, ast.Constant))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
                value = node.value
                if BN.search(value) and 2 <= len(value.strip()) <= 700:
                    found[value] = 1
    return list(found)


def warmup_status() -> dict:
    return dict(_warm_progress)


async def warmup(bot=None, notify_chat=None, pause: float = 3.0) -> dict:
    """সব স্থির বাংলা লেখা আগেভাগে অনুবাদ করে ক্যাশে রাখে, যেন মেনু প্রথমবারেই দ্রুত খোলে।"""
    global _warming
    if _warming:
        return warmup_status()
    _warming = True
    _init()
    strings = source_strings()
    todo = []
    for text in strings:
        masked, _ = mask(text)
        if BN.search(masked) and _lookup(masked) is None:
            todo.append(text)
    _warm_progress.update(done=0, total=len(todo), running=True)
    failures = 0
    try:
        for start in range(0, len(todo), 30):
            part = todo[start:start + 30]
            await translate_many(part)
            gained = sum(1 for t in part if _lookup(mask(t)[0]) is not None)
            _warm_progress["done"] = min(len(todo), start + len(part))
            if gained == 0:
                failures += 1
                if failures >= 3:  # কী নেই/সীমা শেষ: থেমে যাই; বাকি লেখা ব্যবহারের সময় অনুবাদ হবে
                    break
            else:
                failures = 0
            await asyncio.sleep(pause)
    except Exception:
        logging.exception("English মেনু প্রস্তুতি ব্যর্থ")
    finally:
        _warm_progress["running"] = False
        _warming = False
    if bot is not None and notify_chat:
        try:
            ok = failures < 3
            await bot.send_message(
                notify_chat,
                "✅ English menus are ready. Everything now opens instantly in English."
                if ok else
                "⚠️ English menus could only be prepared partly (AI key missing or limit reached). "
                "The rest will be translated on first use. Check /settings → AI.")
        except Exception:
            logging.exception("English প্রস্তুতির খবর পাঠানো যায়নি")
    return warmup_status()
