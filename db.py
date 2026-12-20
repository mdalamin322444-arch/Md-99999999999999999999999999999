import time
import json
import os
import sqlite3
import threading
from pathlib import Path

DB_PATH = os.getenv("DB_PATH") or "bot.db"
# কাস্টম DB_PATH-এর parent directory না থাকলে SQLite সংযোগ ব্যর্থ হয়।
_db_file = Path(DB_PATH)
if str(DB_PATH) != ":memory:":
    _db_file.parent.mkdir(parents=True, exist_ok=True)
_raw = sqlite3.connect(DB_PATH, isolation_level=None, check_same_thread=False)  # autocommit; aiogram সিঙ্ক ফিল্টার আলাদা থ্রেডে চালায়
_raw.execute("PRAGMA journal_mode=WAL")
_raw.execute("PRAGMA busy_timeout=5000")


class _SafeDB:
    """একটি সংযোগ সব থ্রেড থেকে নিরাপদে ব্যবহার করতে লক দিয়ে সিরিয়াল করে।"""

    def __init__(self, conn):
        self._conn = conn
        self._lock = threading.RLock()

    def execute(self, *args, **kwargs):
        with self._lock:
            cur = self._conn.execute(*args, **kwargs)
            if cur.description is not None:  # SELECT/RETURNING: ফলাফল লকের ভেতরেই পড়ে নিই
                rows = cur.fetchall()
                return _Rows(rows, cur.description, cur.rowcount, cur.lastrowid)
            return _Rows([], None, cur.rowcount, cur.lastrowid)

    def executemany(self, *args, **kwargs):
        with self._lock:
            return self._conn.executemany(*args, **kwargs)

    def executescript(self, *args, **kwargs):
        with self._lock:
            return self._conn.executescript(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._conn, name)


class _Rows:
    """cursor-এর মতো আচরণ (fetchone/fetchall/iter/rowcount/lastrowid) কিন্তু থ্রেড-নিরাপদ।"""

    def __init__(self, rows, description, rowcount, lastrowid):
        self._rows, self.description = list(rows), description
        self.rowcount, self.lastrowid, self._i = rowcount, lastrowid, 0

    def fetchone(self):
        if self._i < len(self._rows):
            self._i += 1
            return self._rows[self._i - 1]
        return None

    def fetchall(self):
        rest, self._i = self._rows[self._i:], len(self._rows)
        return rest

    def fetchmany(self, n=1):
        part = self._rows[self._i:self._i + n]
        self._i += len(part)
        return part

    def __iter__(self):
        return iter(self.fetchall())


db = _SafeDB(_raw)

SCHEMA = """
CREATE TABLE IF NOT EXISTS warnings(chat_id INT, user_id INT, count INT, PRIMARY KEY(chat_id, user_id));
CREATE TABLE IF NOT EXISTS posts(id INTEGER PRIMARY KEY, send_at REAL, every_min INT, text TEXT);
CREATE TABLE IF NOT EXISTS pending(chat_id INT, user_id INT, msg_id INT, deadline REAL, PRIMARY KEY(chat_id, user_id));
CREATE TABLE IF NOT EXISTS stats(name TEXT PRIMARY KEY, n INT);
CREATE TABLE IF NOT EXISTS ai_usage(user_id INT, day TEXT, n INT, PRIMARY KEY(user_id, day));
CREATE TABLE IF NOT EXISTS ai_metering(
 id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT NOT NULL, model TEXT DEFAULT '',
 user_id INTEGER, chat_id INTEGER, input_tokens INTEGER NOT NULL DEFAULT 0,
 output_tokens INTEGER NOT NULL DEFAULT 0, estimated_cost_usd REAL NOT NULL DEFAULT 0,
 created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_metering_created ON ai_metering(created);

CREATE TABLE IF NOT EXISTS queue(
    id INTEGER PRIMARY KEY, send_at REAL, every_min INT, from_chat INT, msg_id INT, button TEXT,
    kind TEXT DEFAULT '', body TEXT DEFAULT '', entities TEXT DEFAULT '', footer INT DEFAULT 1);
CREATE TABLE IF NOT EXISTS album_queue(
    id INTEGER PRIMARY KEY AUTOINCREMENT, send_at REAL NOT NULL, targets_json TEXT NOT NULL,
    items_json TEXT NOT NULL, caption TEXT DEFAULT '', created_by INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS users(user_id INT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS ai_memory(
    chat_id INTEGER NOT NULL, role TEXT NOT NULL CHECK(role IN ('user','model')),
    content TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_memory_expiry ON ai_memory(expires);
CREATE INDEX IF NOT EXISTS idx_ai_memory_chat ON ai_memory(chat_id, created);
CREATE TABLE IF NOT EXISTS managed_chats(
    chat_id INTEGER PRIMARY KEY, title TEXT NOT NULL, username TEXT DEFAULT '',
    chat_type TEXT NOT NULL, invite_link TEXT DEFAULT '', added_at REAL NOT NULL,
    promo_on INTEGER NOT NULL DEFAULT 1, reply_on INTEGER NOT NULL DEFAULT 1,
    reaction_on INTEGER NOT NULL DEFAULT 1, moderation_on INTEGER NOT NULL DEFAULT 1,
    enabled INTEGER NOT NULL DEFAULT 1, post_types TEXT NOT NULL DEFAULT 'text,photo,video,document'
);
CREATE TABLE IF NOT EXISTS target_activity(
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, action TEXT NOT NULL,
    status TEXT NOT NULL, details TEXT DEFAULT '', created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_target_activity_chat ON target_activity(chat_id,created);
CREATE TABLE IF NOT EXISTS target_schedules(
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, send_at REAL NOT NULL,
    repeat_type TEXT NOT NULL DEFAULT 'once', text TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
    attempts INTEGER NOT NULL DEFAULT 0, created_by INTEGER NOT NULL, created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_target_schedules_due ON target_schedules(enabled,send_at);
CREATE TABLE IF NOT EXISTS categories(id INTEGER PRIMARY KEY, name TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS content(
    id INTEGER PRIMARY KEY, cat_id INT, title TEXT, body TEXT, link TEXT, created REAL);
CREATE TABLE IF NOT EXISTS promo(
    id INTEGER PRIMARY KEY, kind TEXT DEFAULT 'text', body TEXT DEFAULT '', entities TEXT DEFAULT '',
    from_chat INT DEFAULT 0, msg_id INT DEFAULT 0, button TEXT DEFAULT '', created REAL);
CREATE TABLE IF NOT EXISTS feedback(
    id INTEGER PRIMARY KEY, user_id INT, name TEXT, text TEXT, created REAL);

CREATE TABLE IF NOT EXISTS shop_products(
    id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT NOT NULL, name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '', price REAL NOT NULL DEFAULT 0,
    file_id TEXT, file_name TEXT, preview_file_id TEXT, preview_type TEXT, zip_password TEXT,
    is_free INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS shop_orders(
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_code TEXT UNIQUE NOT NULL,
    user_id INTEGER NOT NULL, product_id INTEGER NOT NULL, amount REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'Pending', payment_status TEXT NOT NULL DEFAULT 'Pending',
    coupon_code TEXT, created REAL NOT NULL, updated REAL NOT NULL, delivered_at REAL,
    archive_sent INTEGER NOT NULL DEFAULT 0, password_sent INTEGER NOT NULL DEFAULT 0,
    password_first_at REAL, points_used INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY(product_id) REFERENCES shop_products(id)
);
CREATE TABLE IF NOT EXISTS shop_order_events(
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL,
    event TEXT NOT NULL, details TEXT DEFAULT '', created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS shop_payments(
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL, method TEXT NOT NULL, transaction_id TEXT,
    status TEXT NOT NULL DEFAULT 'Pending', created REAL NOT NULL,
    verified_by INTEGER, verified_at REAL, note TEXT,
    payer_number TEXT, submitted_amount REAL,
    FOREIGN KEY(order_id) REFERENCES shop_orders(id)
);
CREATE TABLE IF NOT EXISTS shop_payment_sessions(
    user_id INTEGER PRIMARY KEY, payment_id INTEGER NOT NULL, stage TEXT NOT NULL, created REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_shop_transaction_unique ON shop_payments(transaction_id) WHERE transaction_id IS NOT NULL AND transaction_id <> '';
CREATE TABLE IF NOT EXISTS shop_profiles(
    user_id INTEGER PRIMARY KEY, username TEXT, full_name TEXT, language TEXT DEFAULT 'bn',
    vip_level TEXT DEFAULT 'Regular', points INTEGER NOT NULL DEFAULT 0,
    promo_enabled INTEGER NOT NULL DEFAULT 1, joined REAL NOT NULL,
    total_spending REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS shop_coupon(
    code TEXT PRIMARY KEY, discount_type TEXT NOT NULL, discount_value REAL NOT NULL,
    expires REAL, max_uses INTEGER, uses INTEGER NOT NULL DEFAULT 0,
    product_id INTEGER, active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS shop_sms(
    trxid TEXT PRIMARY KEY, method TEXT NOT NULL, amount REAL NOT NULL,
    created REAL NOT NULL, used_payment INTEGER
);
CREATE TABLE IF NOT EXISTS shop_user_coupon(user_id INTEGER PRIMARY KEY, code TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS shop_coupon_uses(
    code TEXT NOT NULL, user_id INTEGER NOT NULL, order_id INTEGER NOT NULL,
    used REAL NOT NULL, PRIMARY KEY(code,user_id,order_id)
);
CREATE TABLE IF NOT EXISTS shop_referrals(
    referrer_id INTEGER NOT NULL, referred_id INTEGER PRIMARY KEY,
    created REAL NOT NULL, rewarded INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS shop_reviews(
    id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL, rating INTEGER NOT NULL, review TEXT DEFAULT '',
    created REAL NOT NULL, UNIQUE(product_id,user_id)
);
CREATE TABLE IF NOT EXISTS shop_tickets(
    id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_code TEXT UNIQUE NOT NULL,
    user_id INTEGER NOT NULL, text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Open',
    created REAL NOT NULL, updated REAL NOT NULL, admin_reply TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS shop_settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS shop_pw_delete(chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL, due REAL NOT NULL);
CREATE TABLE IF NOT EXISTS shop_pw_requests(
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, username TEXT DEFAULT '',
    order_id INTEGER, granted INTEGER NOT NULL DEFAULT 0, reason TEXT NOT NULL DEFAULT '',
    chat_type TEXT DEFAULT 'private', created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS shop_audit(
    id INTEGER PRIMARY KEY AUTOINCREMENT, admin_id INTEGER NOT NULL,
    action TEXT NOT NULL, details TEXT DEFAULT '', created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_knowledge(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope_chat_id INTEGER NOT NULL DEFAULT 0,
    question TEXT NOT NULL,
    normalized_question TEXT NOT NULL,
    answer TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER NOT NULL,
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_knowledge_scope ON ai_knowledge(scope_chat_id, active);
CREATE TABLE IF NOT EXISTS ai_identity_counts(
    chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(chat_id,user_id)
);
CREATE TABLE IF NOT EXISTS ai_security_events(
    id INTEGER PRIMARY KEY AUTOINCREMENT, event TEXT NOT NULL, actor_id INTEGER,
    chat_id INTEGER, details TEXT DEFAULT '', created REAL NOT NULL
);
"""


def init_db():
    """টেবিল বানায় ও পুরনো ডাটাবেস আপগ্রেড করে। রিস্টোরের পরেও চলে।"""
    db.executescript(SCHEMA)
    target_cols = {row[1] for row in db.execute("PRAGMA table_info(managed_chats)")}
    for col, ddl in (("enabled", "INTEGER NOT NULL DEFAULT 1"), ("post_types", "TEXT NOT NULL DEFAULT 'text,photo,video,document'")):
        if col not in target_cols:
            db.execute(f"ALTER TABLE managed_chats ADD COLUMN {col} {ddl}")
    cols = {row[1] for row in db.execute("PRAGMA table_info(queue)")}
    for col, ddl in (("kind", "TEXT DEFAULT ''"), ("body", "TEXT DEFAULT ''"),
                     ("entities", "TEXT DEFAULT ''"), ("footer", "INT DEFAULT 1")):
        if col not in cols:
            db.execute(f"ALTER TABLE queue ADD COLUMN {col} {ddl}")
    product_cols = {row[1] for row in db.execute("PRAGMA table_info(shop_products)")}
    if "zip_password" not in product_cols:
        db.execute("ALTER TABLE shop_products ADD COLUMN zip_password TEXT")
    payment_cols = {row[1] for row in db.execute("PRAGMA table_info(shop_payments)")}
    for col, ddl in (("payer_number", "TEXT"), ("submitted_amount", "REAL")):
        if col not in payment_cols:
            db.execute(f"ALTER TABLE shop_payments ADD COLUMN {col} {ddl}")
    shop_order_cols = {row[1] for row in db.execute("PRAGMA table_info(shop_orders)")}
    for col in ("archive_sent", "password_sent"):
        if col not in shop_order_cols:
            db.execute(f"ALTER TABLE shop_orders ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
    if shop_order_cols and "password_first_at" not in shop_order_cols:
        # প্রথমবার পাসওয়ার্ড যাওয়ার সময়; ২৪ ঘণ্টার ঘড়ি এখান থেকে শুরু
        db.execute("ALTER TABLE shop_orders ADD COLUMN password_first_at REAL")
    if shop_order_cols and "coupon_code" not in shop_order_cols:
        db.execute("ALTER TABLE shop_orders ADD COLUMN coupon_code TEXT")
    if "points_used" not in {r[1] for r in db.execute("PRAGMA table_info(shop_orders)")}:
        db.execute("ALTER TABLE shop_orders ADD COLUMN points_used INTEGER NOT NULL DEFAULT 0")
    try:  # পুরনো সাবস্ক্রাইবাররা যেন ইউজার তালিকায় থাকে
        db.execute("INSERT OR IGNORE INTO users SELECT user_id FROM subs")
    except sqlite3.OperationalError:  # নতুন ডাটাবেসে subs নেই
        pass


init_db()

# ডিফল্ট কম্বো প্যাক। দাম অ্যাডমিন ZIP দেওয়ার সময় বসান; তার আগে গ্রাহক দেখে না।
DEFAULT_COMBOS = ("৪০", "৬০", "৫০০")


def rename_old_combos(conn=None):
    """পুরনো ডাটাবেসের ডিফল্ট ৩টি প্যাক থেকে ছাড় ও দাম সরায়; ফাইল ও অর্ডার অপরিবর্তিত থাকে।"""
    for n in DEFAULT_COMBOS:
        (conn or db).execute(
            "UPDATE shop_products SET name=?,price=0,description='' "
            "WHERE is_free=0 AND name IN (?,?) AND description LIKE '🔥 এখন ৫০% ছাড় চলছে!%'",
            (f"{n}টির কম্বো প্যাক", f"{n}টি প্রিসেট কম্বো (৫০% ছাড়)", f"{n}টির কম্বো প্যাক"))


def seed_default_products(conn=None) -> int:
    """পণ্য তালিকা একদম ফাঁকা থাকলে ৩টি কম্বো প্যাক বসায়। আগে থেকে পণ্য থাকলে কিছুই করে না।"""
    conn = conn or db
    if conn.execute("SELECT COUNT(*) FROM shop_products").fetchone()[0]:
        return 0
    for n in DEFAULT_COMBOS:
        conn.execute("INSERT INTO shop_products(category,name,description,price,is_free,created) "
                     "VALUES('Combo',?,'',0,0,?)", (f"{n}টির কম্বো প্যাক", time.time()))
    return len(DEFAULT_COMBOS)


def repo_file(name: str) -> Path:
    """প্রজেক্টের সাথে আসা ডিফল্ট ফাইল (banned_words.txt, faq.json)।"""
    return Path(__file__).parent / name


def bump(name: str):
    db.execute("INSERT INTO stats VALUES(?,1) ON CONFLICT(name) DO UPDATE SET n=n+1", (name,))


def add_warning(chat_id: int, user_id: int) -> int:
    return db.execute(
        "INSERT INTO warnings VALUES(?,?,1) ON CONFLICT(chat_id,user_id) "
        "DO UPDATE SET count=count+1 RETURNING count", (chat_id, user_id)).fetchone()[0]


def get_setting(key: str, default=None):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def set_setting(key: str, value: str):
    db.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, value))


def get_json(key: str, default):
    """ডাটাবেসে রাখা JSON সেটিং; না থাকলে বা নষ্ট হলে default।"""
    raw = get_setting(key)
    if raw is None:
        return default
    try:
        return json.loads(raw)
    except ValueError:
        return default


def set_json(key: str, value):
    set_setting(key, json.dumps(value, ensure_ascii=False))
