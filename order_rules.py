"""অর্ডারের নিয়ম: রেট লিমিট, কুপন রিজার্ভ/ফেরত, পয়েন্ট ডিসকাউন্ট, মেয়াদ। (aiogram ছাড়া, তাই সহজে টেস্ট হয়)"""
import os
import time

MAX_PENDING = int(os.getenv("MAX_PENDING_ORDERS") or 3)
EXPIRE_HOURS = int(os.getenv("ORDER_EXPIRE_HOURS") or 24)
POINT_VALUE = float(os.getenv("POINT_VALUE") or 1)  # ১ পয়েন্ট = কত টাকা

_HAS_TXN = ("EXISTS(SELECT 1 FROM shop_payments p WHERE p.order_id=shop_orders.id "
            "AND COALESCE(p.transaction_id,'')<>'')")


def too_many_pending(db, user_id) -> bool:
    return db.execute("SELECT COUNT(*) FROM shop_orders WHERE user_id=? AND status='Pending' "
                      "AND payment_status='Pending'", (user_id,)).fetchone()[0] >= MAX_PENDING


def coupon_reserved(db, code) -> int:
    return db.execute("SELECT COUNT(*) FROM shop_orders WHERE coupon_code=? AND status='Pending' "
                      "AND payment_status='Pending'", (code,)).fetchone()[0]


def release(db, order_id):
    """বাতিল/রিজেক্ট হওয়া (টাকা অনুমোদিত হয়নি এমন) অর্ডারের কুপন ও পয়েন্ট ফেরত।"""
    row = db.execute("SELECT user_id,coupon_code,points_used,payment_status FROM shop_orders WHERE id=?",
                     (order_id,)).fetchone()
    if not row or row[3] == "Approved":
        return
    user_id, coupon, points, _ = row
    if coupon:
        db.execute("INSERT OR IGNORE INTO shop_user_coupon(user_id,code) VALUES(?,?)", (user_id, coupon))
    if points:
        db.execute("UPDATE shop_profiles SET points=points+? WHERE user_id=?", (points, user_id))
    db.execute("UPDATE shop_orders SET coupon_code=NULL,points_used=0 WHERE id=?", (order_id,))


def use_points(db, order_id, user_id) -> int:
    """পেমেন্ট শুরুর আগে পয়েন্ট দিয়ে দাম কমায় (অন্তত ৳১ বাকি থাকে)। ফেরত: খরচ হওয়া পয়েন্ট।"""
    order = db.execute("SELECT amount,points_used FROM shop_orders WHERE id=? AND user_id=? AND status='Pending' "
                       "AND payment_status='Pending' AND NOT " + _HAS_TXN, (order_id, user_id)).fetchone()
    profile = db.execute("SELECT points FROM shop_profiles WHERE user_id=?", (user_id,)).fetchone()
    if not order or order[1] or not profile or POINT_VALUE <= 0:
        return 0
    used = min(profile[0], int(max(0, order[0] - 1) // POINT_VALUE))
    if used <= 0:
        return 0
    db.execute("UPDATE shop_profiles SET points=points-? WHERE user_id=?", (used, user_id))
    db.execute("UPDATE shop_orders SET amount=amount-?,points_used=?,updated=? WHERE id=?",
               (used * POINT_VALUE, used, time.time(), order_id))
    return used


VIP_STEPS = ((3000, "Vip"), (1500, "Gold"), (500, "Silver"))
RANK = ("Regular", "Silver", "Gold", "Vip")


def upgrade_vip(db, user_id):
    """মোট খরচ দেখে লেভেল বাড়ায়; কখনো কমায় না।"""
    row = db.execute("SELECT total_spending,vip_level FROM shop_profiles WHERE user_id=?", (user_id,)).fetchone()
    if not row:
        return
    level = next((name for limit, name in VIP_STEPS if row[0] >= limit), "Regular")
    if row[1] in RANK and RANK.index(level) > RANK.index(row[1]):
        db.execute("UPDATE shop_profiles SET vip_level=? WHERE user_id=?", (level, user_id))


def to_remind(db, now=None):
    """৩ ঘণ্টা ধরে পেমেন্ট বাকি, এখনো রিমাইন্ডার পায়নি।"""
    now = now or time.time()
    return db.execute(
        "SELECT id,user_id,order_code FROM shop_orders WHERE status='Pending' AND payment_status='Pending' "
        "AND created<? AND NOT " + _HAS_TXN + " AND NOT EXISTS(SELECT 1 FROM shop_order_events e "
        "WHERE e.order_id=shop_orders.id AND e.event='reminded')", (now - 3 * 3600,)).fetchall()


def report(db, now=None) -> str:
    now = now or time.time()
    lines = ["📊 বিক্রির রিপোর্ট (অনুমোদিত)"]
    for label, days in (("২৪ ঘণ্টা", 1), ("৭ দিন", 7), ("৩০ দিন", 30)):
        n, total = db.execute("SELECT COUNT(*),COALESCE(SUM(amount),0) FROM shop_orders WHERE payment_status='Approved' "
                              "AND amount>0 AND created>=?", (now - days * 86400,)).fetchone()
        lines.append(f"{label}: {n}টি · ৳{total:,.0f}")
    top = db.execute("SELECT p.name,COUNT(*) n FROM shop_orders o JOIN shop_products p ON p.id=o.product_id "
                     "WHERE o.payment_status='Approved' AND o.amount>0 GROUP BY p.id ORDER BY n DESC LIMIT 5").fetchall()
    return "\n".join(lines + ["", "টপ প্রোডাক্ট:"] + [f"• {name}: {n}" for name, n in top])


def expire(db, now=None) -> int:
    """TrxID জমা হয়নি এমন পুরনো পেন্ডিং অর্ডার বাতিল করে।"""
    now = now or time.time()
    ids = [r[0] for r in db.execute(
        "SELECT id FROM shop_orders WHERE status='Pending' AND payment_status='Pending' "
        "AND created<? AND NOT " + _HAS_TXN, (now - EXPIRE_HOURS * 3600,)).fetchall()]
    for oid in ids:
        db.execute("UPDATE shop_orders SET status='Cancelled',updated=? WHERE id=?", (now, oid))
        db.execute("UPDATE shop_payments SET status='Cancelled' WHERE order_id=? AND status='Pending'", (oid,))
        release(db, oid)
    return len(ids)
