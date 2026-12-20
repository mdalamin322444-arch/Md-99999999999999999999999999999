"""টেলিগ্রাম ছাড়াই টেস্ট করা যায় এমন যাচাই ফাংশন।"""
import time
import unicodedata
import re
from collections import defaultdict, deque
from urllib.parse import urlparse

_hits = defaultdict(deque)


def normalize(text: str) -> str:
    # অদৃশ্য অক্ষর দিয়ে ফিল্টার ফাঁকি দেওয়া ঠেকায়
    text = re.sub("[\u200b-\u200d\ufeff]", "", text)
    return unicodedata.normalize("NFC", text).casefold()


def contains_word(text: str, words) -> bool:
    # বাংলা কার-চিহ্নে \b ঠিকমতো কাজ করে না, তাই নিজস্ব সীমানা
    edge = r"[\w\u0980-\u09FF]"
    text = normalize(text)
    return any(re.search(f"(?<!{edge}){re.escape(normalize(w))}(?!{edge})", text)
               for w in words)


def is_allowed_url(url: str, domains) -> bool:
    if "://" not in url:
        url = "http://" + url
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return any(host == d or host.endswith("." + d) for d in domains)


def is_flood(key, limit=5, seconds=10, now=None) -> bool:
    now = time.monotonic() if now is None else now
    q = _hits[key]
    q.append(now)
    while q and now - q[0] > seconds:
        q.popleft()
    return len(q) > limit


def parse_chat(value):
    """CHANNEL_ID: সংখ্যা (-100...) বা @ইউজারনেম, দুটোই চলে। খালি হলে 0।"""
    value = (value or "").strip()
    if not value:
        return 0
    if value.lstrip("-").isdigit():
        return int(value)
    value = value.removeprefix("https://t.me/").removeprefix("t.me/").lstrip("@")
    return f"@{value}"


def bn_digits(value) -> str:
    return str(value).translate(str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯"))


def duration_label(minutes: int) -> str:
    if minutes % 1440 == 0:
        return f"{bn_digits(minutes // 1440)} দিন"
    if minutes % 60 == 0:
        return f"{bn_digits(minutes // 60)} ঘণ্টা"
    return f"{bn_digits(minutes)} মিনিট"


def escalate(count: int, mute_after: int, ban_after: int, base_minutes: int = 60):
    """সতর্কতার সংখ্যা থেকে ধাপ ঠিক করে: ("warn"|"mute"|"ban", মিউটের মিনিট)।
    মিউট প্রতি ধাপে দ্বিগুণ হয়, সর্বোচ্চ ৭ দিন।"""
    if count >= ban_after:
        return "ban", 0
    if count >= mute_after:
        return "mute", min(base_minutes * 2 ** (count - mute_after), 7 * 24 * 60)
    return "warn", 0


def add_footer(text: str, footer: str, limit: int):
    """text-এর নিচে footer বসায়। ফুটার না থাকলে text-ই ফেরত; limit পেরোলে None।"""
    if not footer:
        return text
    joined = f"{text}\n\n{footer}" if text else footer
    return joined if len(joined) <= limit else None


def search_rank(items, query: str):
    """items: (id, শিরোনাম, বিবরণ, ক্যাটাগরি)। সব শব্দ মিললে ফল; শিরোনামে মিল থাকলে আগে।"""
    words = normalize(query).split()
    if not words:
        return []
    scored = []
    for item_id, title, body, category in items:
        in_title = normalize(title)
        rest = normalize(f"{body} {category}")
        if all(w in in_title or w in rest for w in words):
            scored.append((-sum(w in in_title for w in words), item_id))
    return [item_id for _, item_id in sorted(scored)]
