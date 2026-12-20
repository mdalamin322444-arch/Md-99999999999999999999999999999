"""চালুর আগে .env ঠিক আছে কিনা দেখে নেয়। কিছু বাকি থাকলে বাংলায় বলে দেয়।"""
import re
import sys
from pathlib import Path

env = {}
path = Path(__file__).with_name(".env")
if not path.exists():
    sys.exit("❌ .env ফাইল নেই। start.sh / start.bat চালিয়ে তিন-তথ্যের Setup Wizard ব্যবহার করুন, অথবা .env.example কপি করে .env বানান।")
for line in path.read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()

problems, notes = [], []

token = env.get("BOT_TOKEN", "")
if not token:
    problems.append("BOT_TOKEN ফাঁকা। Telegram-এ @BotFather → /newbot করে টোকেন নিয়ে `BOT_TOKEN=` এর পরে বসান।")
elif not re.fullmatch(r"\d{6,}:[A-Za-z0-9_-]{30,}", token):
    problems.append("BOT_TOKEN-এর ফরম্যাট ঠিক মনে হচ্ছে না (১২৩৪৫৬:ABC... এমন হওয়ার কথা)। ফাঁকা জায়গা বা কোটেশন থাকলে মুছুন।")

if not env.get("ADMIN_ID", "").lstrip("-").isdigit():
    problems.append("ADMIN_ID সংখ্যা হতে হবে।")

key = env.get("PRESET_PASSWORD_KEY", "")
if not key:
    notes.append("PRESET_PASSWORD_KEY ফাঁকা: সমস্যা নেই, BOT_TOKEN থেকে নিজে তৈরি হবে।")
else:
    try:
        from cryptography.fernet import Fernet
        Fernet(key.encode())
    except Exception:
        problems.append("PRESET_PASSWORD_KEY সঠিক Fernet key নয়। উপরের কমান্ড দিয়ে নতুন key বানান।")

if not env.get("GEMINI_API_KEY"):
    problems.append("GEMINI_API_KEY ফাঁকা। Google AI Studio থেকে Gemini API key নিয়ে GEMINI_API_KEY= এর পরে বসান। এই প্যাকেজের সহজ সেটআপে তিনটি আবশ্যক তথ্যের একটি এটি।")
notes.append("Groq/OpenAI, Group ID, Channel ID, payment gateway credentials ও অন্যান্য advanced environment মান ঐচ্ছিক; বটের Settings/Panel থেকে প্রয়োজনমতো কনফিগার করুন।")

for n in notes:
    print("ℹ️ ", n)
if problems:
    print()
    for p in problems:
        print("❌", p)
    sys.exit(1)
print("✅ সব ঠিক আছে, বট চালু হচ্ছে...")
