"""প্রথমবার চালুর সময় শুধু BOT_TOKEN, ADMIN_ID ও GEMINI_API_KEY নিয়ে .env তৈরি করে।

- Token/Key টার্মিনালে লুকিয়ে (getpass) নেওয়া হয়; কখনো Telegram চ্যাটে বা লগে ছাপা হয় না।
- নেটওয়ার্ক থাকলে Token (Telegram getMe) ও Gemini Key সত্যিই কাজ করে কিনা যাচাই করে।
- নেটওয়ার্ক না থাকলে শুধু ফরম্যাট যাচাই হয় এবং সেটা জানিয়ে দেওয়া হয়।
- Owner যাচাই: ADMIN_ID-ই Owner; বট চালু হলে সেই আইডি থেকে /start ও /panel দিলে Super Admin Panel খোলে।
"""
from pathlib import Path
import getpass
import json
import re
import sys
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent
ENV = ROOT / ".env"

TOKEN_RE = re.compile(r"\d{6,}:[A-Za-z0-9_-]{30,}")


def check_formats(token: str, admin: str, gemini: str) -> list:
    errors = []
    if not TOKEN_RE.fullmatch(token):
        errors.append("BOT_TOKEN ফরম্যাট সঠিক নয়; @BotFather থেকে পুরো token নিন.")
    if not re.fullmatch(r"\d{1,20}", admin) or int(admin or 0) <= 0:
        errors.append("ADMIN_ID অবশ্যই আপনার Telegram numeric user ID হতে হবে (@userinfobot থেকে জানা যায়).")
    if len(gemini) < 10 or any(ch.isspace() for ch in gemini):
        errors.append("GEMINI_API_KEY খালি বা ভুল ফরম্যাটের.")
    return errors


def _get(url: str, headers=None, timeout=12):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def live_checks(token: str, gemini: str) -> list:
    """ফেরত: (লেভেল, বার্তা) তালিকা। লেভেল: ok | bad | skip। Token/Key কখনো বার্তায় নেই।"""
    out = []
    try:
        data = _get(f"https://api.telegram.org/bot{token}/getMe")
        out.append(("ok", f"Bot Token সঠিক (@{data['result'].get('username', '?')})") if data.get("ok")
                   else ("bad", "Telegram এই Bot Token গ্রহণ করেনি।"))
    except urllib.error.HTTPError as e:
        out.append(("bad", "Bot Token ভুল (Telegram 401/404)।") if e.code in (401, 404)
                   else ("skip", f"Token যাচাই করা যায়নি (HTTP {e.code})।"))
    except Exception:
        out.append(("skip", "নেটওয়ার্ক নেই/বন্ধ, তাই Bot Token অনলাইনে যাচাই হয়নি।"))
    try:
        _get("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1", {"x-goog-api-key": gemini})
        out.append(("ok", "Gemini API Key কাজ করছে।"))
    except urllib.error.HTTPError as e:
        out.append(("bad", "Gemini API Key ভুল বা অনুমতি নেই।") if e.code in (400, 401, 403)
                   else ("skip", f"Gemini Key যাচাই করা যায়নি (HTTP {e.code})।"))
    except Exception:
        out.append(("skip", "নেটওয়ার্ক নেই/বন্ধ, তাই Gemini Key অনলাইনে যাচাই হয়নি।"))
    return out


def write_env(token: str, admin: str, gemini: str) -> None:
    ENV.write_text(
        "# ব্যক্তিগত গোপন কনফিগারেশন — কাউকে শেয়ার করবেন না\n"
        f"BOT_TOKEN={token}\nADMIN_ID={admin}\nGEMINI_API_KEY={gemini}\n",
        encoding="utf-8",
    )
    try:
        ENV.chmod(0o600)
    except OSError:
        pass


def main():
    if ENV.exists():
        print(".env আগে থেকেই আছে; সেটি পরিবর্তন করা হয়নি.")
        return 0
    if not sys.stdin.isatty():
        print(".env নেই। .env.example কপি করে .env বানিয়ে BOT_TOKEN, ADMIN_ID, GEMINI_API_KEY দিন.")
        return 1

    print("\n=== Max Preset Bot — প্রথমবারের সেটআপ ===")
    print("শুধু ৩টি তথ্য লাগবে। Token/API Key কাউকে দেবেন না, Telegram চ্যাটেও পাঠাবেন না।")
    print("(টাইপ করার সময় অক্ষর স্ক্রিনে দেখা যাবে না — এটা স্বাভাবিক)\n")
    token = getpass.getpass("1/3 Telegram BOT_TOKEN: ").strip()
    admin = input("2/3 আপনার Telegram ADMIN_ID (শুধু সংখ্যা): ").strip()
    gemini = getpass.getpass("3/3 Gemini GEMINI_API_KEY: ").strip()

    errors = check_formats(token, admin, gemini)
    if errors:
        print("\n".join("❌ " + e for e in errors))
        return 1

    bad = False
    for level, msg in live_checks(token, gemini):
        print({"ok": "✅ ", "bad": "❌ ", "skip": "ℹ️  "}[level] + msg)
        bad = bad or level == "bad"
    if bad:
        print("\nভুল তথ্য দিয়ে .env তৈরি করা হয়নি। সঠিক তথ্য নিয়ে আবার চালান.")
        return 1

    write_env(token, admin, gemini)
    print("\n✅ .env তৈরি হয়েছে (শুধু আপনার ডিভাইসে, গোপনে)।")
    print("এখন বট চালু হবে। Telegram-এ আপনার (Owner) অ্যাকাউন্ট থেকে /start ও /panel দিন.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
