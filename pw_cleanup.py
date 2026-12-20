"""কাস্টমারকে পাঠানো পাসওয়ার্ড-মেসেজ কিছুক্ষণ পর নিজে থেকে মুছে ফেলার তালিকা।
তালিকা ডাটাবেসে থাকে, তাই বট বন্ধ হয়ে আবার চালু হলেও মেয়াদ-শেষ মেসেজ মোছা হয়।"""
import os
import time

TTL_SECONDS = int(os.getenv("PASSWORD_DELETE_SECONDS") or 120)


def ttl_text(seconds=None) -> str:
    seconds = TTL_SECONDS if seconds is None else seconds  # মেনু থেকে বদলালে নতুন মান চলে
    return f"{seconds // 60} মিনিট" if seconds % 60 == 0 and seconds >= 60 else f"{seconds} সেকেন্ড"


def schedule(conn, chat_id: int, message_id: int, ttl=None, now=None) -> None:
    ttl = TTL_SECONDS if ttl is None else ttl
    conn.execute("INSERT INTO shop_pw_delete(chat_id,message_id,due) VALUES(?,?,?)",
                 (int(chat_id), int(message_id), (now if now is not None else time.time()) + ttl))


def due(conn, now=None) -> list:
    return conn.execute("SELECT rowid,chat_id,message_id FROM shop_pw_delete WHERE due<=?",
                        (now if now is not None else time.time(),)).fetchall()


def done(conn, rowid: int) -> None:
    conn.execute("DELETE FROM shop_pw_delete WHERE rowid=?", (rowid,))
