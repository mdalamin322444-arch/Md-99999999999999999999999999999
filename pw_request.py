"""কেনা ZIP-এর পাসওয়ার্ড আবার চাওয়ার নিয়ম (শুধু বটের কোড, এআই নয়)।

নিয়ম:
- যে Telegram আইডির Approved অর্ডার আছে, শুধু সে-ই ওই অর্ডারের ZIP-এর পাসওয়ার্ড আবার চাইতে পারে।
- প্রথমবার পাসওয়ার্ড পাওয়ার মুহূর্ত থেকে ২৪ ঘণ্টার (PASSWORD_REQUEST_HOURS) মধ্যে আরও ৩ বার
  (PASSWORD_REQUEST_LIMIT) পাবে। প্রথমবারটা এই ৩ বারের হিসাবে ধরা হয় না।
- ২৪ ঘণ্টা পার হলে বা ৩ বার শেষ হলে আর পাবে না। অ্যাডমিন /shop_redeliver দিয়ে নিজে আবার পাঠাতে পারেন।
- প্রতিটি অনুরোধ shop_pw_requests টেবিলে লেখা থাকে (কে, কোন অর্ডার, কখন, ফল)।
"""
import os
import re
import time
import unicodedata

LIMIT = int(os.getenv("PASSWORD_REQUEST_LIMIT") or 3)
WINDOW_HOURS = int(os.getenv("PASSWORD_REQUEST_HOURS") or 24)

_BN_DIGITS = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")
ORDER_CODE_RE = re.compile(r"MAX-\d{6}-[0-9A-F]{6}", re.I)
MAX_TEXT_LEN = 150  # লম্বা মেসেজ (আলোচনা/অনুচ্ছেদ) পাসওয়ার্ড-অনুরোধ ধরা হবে না

# পাসওয়ার্ড লেখার বাংলা রকমফের (স্পেস বাদ দিয়ে মেলানো হয়)
_BN_WORDS = ("পাসওয়ার্ড", "পাসওয়ার্ড", "পাসওর্ড", "পাসওয়াড", "পাসোয়ার্ড", "পাসওয়ার্ড", "পাসওআর্ড",
             "পাসওয়ার্ড", "পাসওয়ার্ড", "পাসওয়ারড", "পাসওয়ার্ড")
_BN_RE = re.compile("|".join(sorted({unicodedata.normalize("NFC", w) for w in _BN_WORDS})))
_EN_RE = re.compile(
    r"(?<![a-z])(password|passwd|pasword|passward|passwrd|pasward|paswrd|passcode|pswd|pass|pw)(?![a-z])")


def bn(n) -> str:
    return str(n).translate(_BN_DIGITS)


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "")
    return text.replace("‌", "").replace("‍", "")


def looks_like_request(text: str) -> bool:
    """কেউ পাসওয়ার্ড চাইছে মনে হলে True (যেভাবেই লিখুক: বাংলা/English/বাংলিশ/বানান ভুল)।"""
    text = _norm(text).strip()
    if not text or len(text) > MAX_TEXT_LEN:
        return False
    if _EN_RE.search(text.lower()):
        return True
    return bool(_BN_RE.search(re.sub(r"\s+", "", text)))


def is_password_command(text: str) -> bool:
    return bool(re.match(r"^/password(@\w+)?(\s|$)", text or "", re.I))


def extract_order_code(text: str):
    m = ORDER_CODE_RE.search(text or "")
    return m.group(0).upper() if m else None


def rule_text() -> str:
    return f"{bn(WINDOW_HOURS)} ঘণ্টার মধ্যে আরও {bn(LIMIT)} বার"


def notice_text() -> str:
    """কাস্টমারকে আগেই জানানোর লেখা (পাসওয়ার্ড-মেসেজ ও ডেলিভারি-মেসেজে বসে)।"""
    return (f"হারিয়ে ফেললে {rule_text()} পাসওয়ার্ড চাইতে পারবেন (শুধু লিখুন: পাসওয়ার্ড)। "
            f"{bn(WINDOW_HOURS)} ঘণ্টা পার হলে বা {bn(LIMIT)} বার নেওয়া হয়ে গেলে আর পাবেন না।")


def time_left_text(seconds: float) -> str:
    seconds = max(0, int(seconds))
    h, m = seconds // 3600, (seconds % 3600) // 60
    if h:
        return f"{bn(h)} ঘণ্টা {bn(m)} মিনিট" if m else f"{bn(h)} ঘণ্টা"
    return f"{bn(max(m, 1))} মিনিট"


def decide(first_at, used: int, now: float, limit: int = None, hours: int = None) -> str:
    """'first' | 'ok' | 'expired' | 'limit'।
    first   = এই অর্ডারে পাসওয়ার্ড আগে কখনো যায়নি (এটাই প্রথম ডেলিভারি, গণনায় ধরা হয় না)
    ok      = ২৪ ঘণ্টার মধ্যে এবং ৩ বারের কম ব্যবহার হয়েছে
    expired = প্রথম পাসওয়ার্ডের পর ২৪ ঘণ্টা পার
    limit   = ২৪ ঘণ্টার মধ্যেই ৩ বার শেষ"""
    limit = LIMIT if limit is None else limit
    hours = WINDOW_HOURS if hours is None else hours
    if first_at is None:
        return "first"
    if now > first_at + hours * 3600:
        return "expired"
    if used >= limit:
        return "limit"
    return "ok"


def has_any_order(conn, user_id: int) -> bool:
    return bool(conn.execute("SELECT 1 FROM shop_orders WHERE user_id=? LIMIT 1", (user_id,)).fetchone())


def has_approved_order(conn, user_id: int) -> bool:
    return bool(conn.execute("SELECT 1 FROM shop_orders WHERE user_id=? AND payment_status='Approved' LIMIT 1",
                             (user_id,)).fetchone())


def locked_orders(conn, user_id: int) -> list:
    """এই আইডির Approved ও পাসওয়ার্ড-সুরক্ষিত অর্ডার: (id, code, নাম, encrypted_password, first_at, used)।"""
    return conn.execute(
        """SELECT o.id,o.order_code,p.name,p.zip_password,
                  COALESCE(o.password_first_at,
                           CASE WHEN o.password_sent=1 THEN COALESCE(o.delivered_at,o.updated) END),
                  (SELECT COUNT(*) FROM shop_pw_requests r
                    WHERE r.order_id=o.id AND r.granted=1 AND r.reason='repeat')
           FROM shop_orders o JOIN shop_products p ON p.id=o.product_id
           WHERE o.user_id=? AND o.payment_status='Approved' AND p.is_free=0
                 AND p.zip_password IS NOT NULL AND p.zip_password<>''
           ORDER BY o.id DESC""", (user_id,)).fetchall()


def record(conn, user_id: int, order_id, granted: bool, reason: str, username: str = "",
           chat_type: str = "private", now=None) -> int:
    """অনুরোধের রেকর্ড রাখে এবং রেকর্ডের rowid ফেরত দেয়।"""
    cur = conn.execute(
        "INSERT INTO shop_pw_requests(user_id,username,order_id,granted,reason,chat_type,created) VALUES(?,?,?,?,?,?,?)",
        (int(user_id), username or "", order_id, 1 if granted else 0, reason, chat_type,
         now if now is not None else time.time()))
    return cur.lastrowid


def refund(conn, rowid: int, reason: str = "send_failed") -> None:
    """পাঠানো ব্যর্থ হলে ওই অনুরোধ গণনা থেকে বাদ যায় (গ্রাহকের বার নষ্ট হয় না)।"""
    conn.execute("UPDATE shop_pw_requests SET granted=0,reason=? WHERE id=?", (reason, rowid))


def mark_first(conn, order_id: int, now=None) -> None:
    """প্রথম পাসওয়ার্ড যাওয়ার সময় একবারই বসে; ২৪ ঘণ্টার ঘড়ি এখান থেকে শুরু।"""
    conn.execute("UPDATE shop_orders SET password_first_at=COALESCE(password_first_at,?) WHERE id=?",
                 (now if now is not None else time.time(), order_id))


def recent(conn, limit: int = 20) -> list:
    return conn.execute(
        """SELECT r.created,r.user_id,r.username,o.order_code,r.granted,r.reason,r.chat_type
           FROM shop_pw_requests r LEFT JOIN shop_orders o ON o.id=r.order_id
           ORDER BY r.id DESC LIMIT ?""", (limit,)).fetchall()
