"""প্রিসেট-পোস্ট (promo.py) পরীক্ষা। আসল টেলিগ্রাম লাগে না; নকল বট ব্যবহার হয়।
aiogram ইনস্টল না থাকলে ছোট নকল মডিউল বসিয়ে চলে।"""
import asyncio
import os
import sys
import time
import types
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.update(BOT_TOKEN="1:test", ADMIN_ID="111", CHANNEL_ID="@chan", GROUP_ID="-1001",
                  DB_PATH=":memory:", GEMINI_API_KEY="")

try:
    import aiogram  # noqa: F401
except ImportError:  # শুধু পরীক্ষার জন্য নকল aiogram
    class _Any:
        def __getattr__(self, name): return _Any()
        def __call__(self, *a, **k): return _Any()
        def __eq__(self, other): return _Any()
        def __hash__(self): return 1
        __invert__ = __and__ = __or__ = lambda self, *a: _Any()

    class _Reg:
        def __call__(self, *a, **k): return lambda fn: fn
        def filter(self, *a, **k): return None

    class _Router:
        def __init__(self): self.message = self.callback_query = self.edited_message = _Reg()
        def __getattr__(self, name): return _Reg()

    class _APIError(Exception):
        def __init__(self, method=None, message="x"): super().__init__(message)

    class _Plain:
        url = None  # নকল বাটনেও .url/.callback_data থাকে (আসল aiogram-এর মতো)
        callback_data = None

        def __init__(self, *a, **k): self.__dict__.update(k)
        def model_copy(self, update=None):
            clone = type(self)(**self.__dict__)
            if update: clone.__dict__.update(update)
            return clone

    def _module(name, **attrs):
        mod = types.ModuleType(name)
        _classes = {}
        def _getattr(n):
            if n not in _classes:
                _classes[n] = type(n, (_Plain,), {})
            return _classes[n]
        mod.__getattr__ = _getattr
        mod.__dict__.update(attrs)
        sys.modules[name] = mod
        return mod

    _module("aiogram", Bot=_Plain, Dispatcher=_Plain, F=_Any(), Router=_Router)
    _module("aiogram.exceptions", TelegramAPIError=_APIError)
    _module("aiogram.filters", Command=lambda *a, **k: None,
            CommandObject=type("CommandObject", (), {}))
    _module("aiogram.types")

from aiogram.exceptions import TelegramAPIError  # noqa: E402

import promo  # noqa: E402
from db import db, get_setting, set_setting  # noqa: E402

CHANNEL, GROUP, ADMIN = "@chan", -1001, 111
_real_sleep = asyncio.sleep


async def _nosleep(_):
    await _real_sleep(0)


def api_error():
    try:
        return TelegramAPIError(method=None, message="Forbidden: bot is not a member")
    except TypeError:
        return TelegramAPIError("Forbidden")


class FakeBot:
    def __init__(self, fail=()):
        self.sent, self.fail = [], set(fail)

    async def send_message(self, chat, text, **kw):
        if chat in self.fail:
            raise api_error()
        self.sent.append((chat, "text", text))

    async def copy_message(self, chat, from_chat, msg_id, **kw):
        if chat in self.fail:
            raise api_error()
        self.sent.append((chat, "copy", (from_chat, msg_id, kw.get("caption"))))

    def to(self, chat):
        return [s for s in self.sent if s[0] == chat]


class FakeMessage:
    def __init__(self, text=None, reply=None, chat_type="private", chat_id=ADMIN, caption=None):
        self.text, self.caption, self.reply_to_message = text, caption, reply
        self.entities = self.caption_entities = None
        self.photo = self.video = self.document = self.animation = None
        self.audio = self.voice = None
        self.message_id = 777
        self.chat = SimpleNamespace(id=chat_id, type=chat_type)
        self.answers = []

    async def answer(self, text, **kw): self.answers.append(text)
    reply = answer


def cmd(args=None, name="x"):
    return SimpleNamespace(args=args, command=name)


class PromoTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        os.environ["GEMINI_API_KEY"] = ""
        patcher = patch.object(promo.asyncio, "sleep", _nosleep)
        patcher.start()
        self.addCleanup(patcher.stop)
        db.execute("DELETE FROM promo")
        db.execute("DELETE FROM settings")
        promo._last_error.clear()
        set_setting("footer_text", "— @alamineditz123")
        promo.seed_defaults()

    # ---- ডিফল্ট পোস্ট ----
    def test_seed_once(self):
        self.assertEqual(db.execute("SELECT COUNT(*) FROM promo").fetchone()[0], len(promo.DEFAULT_POSTS))
        db.execute("DELETE FROM promo")
        promo.seed_defaults()  # সব মুছে ফেললে আবার বসে না
        self.assertEqual(db.execute("SELECT COUNT(*) FROM promo").fetchone()[0], 0)

    def test_default_posts_make_no_price_claims(self):
        for text in promo.DEFAULT_POSTS:
            self.assertFalse(any(ch.isdigit() for ch in text), text)
            self.assertLessEqual(len(text), 300)

    # ---- আলাদা আলাদা পোস্ট ----
    async def test_channel_and_group_get_different_posts_every_round(self):
        bot = FakeBot()
        with patch.object(promo.asyncio, "sleep", _nosleep):
            for _ in range(25):
                await promo.run_round(bot)
        ch, gr = [s[2] for s in bot.to(CHANNEL)], [s[2] for s in bot.to(GROUP)]
        self.assertEqual((len(ch), len(gr)), (25, 25))
        for a, b in zip(ch, gr):  # একই রাউন্ডে একই পোস্ট নয়
            self.assertNotEqual(a, b)
        for seq in (ch, gr):  # পরপর একই পোস্ট নয়
            self.assertTrue(all(x != y for x, y in zip(seq, seq[1:])))
        self.assertEqual(len(set(ch)), len(promo.DEFAULT_POSTS))  # সবগুলো ঘোরে

    async def test_footer_is_appended(self):
        bot = FakeBot()
        with patch.object(promo.asyncio, "sleep", _nosleep):
            await promo.run_round(bot)
        self.assertTrue(all(s[2].endswith("— @alamineditz123") for s in bot.sent))

    async def test_media_post_is_copied(self):
        db.execute("DELETE FROM promo")
        db.execute("INSERT INTO promo(kind,body,entities,from_chat,msg_id) VALUES('media','ক্যাপশন','[]',111,55)")
        bot = FakeBot()
        await promo.send_to(bot, "channel", CHANNEL)
        chat, kind, (src, mid, caption) = bot.sent[0]
        self.assertEqual((chat, kind, src, mid), (CHANNEL, "copy", 111, 55))
        self.assertIn("ক্যাপশন", caption)

    async def test_deleted_post_keeps_rotation(self):
        bot = FakeBot()
        await promo.send_to(bot, "channel", CHANNEL)
        first_id = int(get_setting("promo_last_channel"))
        db.execute("DELETE FROM promo WHERE id=?", (first_id + 1,))
        await promo.send_to(bot, "channel", CHANNEL)
        self.assertEqual(int(get_setting("promo_last_channel")), first_id + 2)

    # ---- লক্ষ্য ও ত্রুটি ----
    async def test_group_failure_does_not_block_channel(self):
        bot = FakeBot(fail={GROUP})
        with patch.object(promo.asyncio, "sleep", _nosleep):
            r1 = await promo.run_round(bot)
            r2 = await promo.run_round(bot)
        self.assertEqual(r1, {"channel": True, "group": False})
        self.assertEqual(len(bot.to(CHANNEL)), 2)
        admin_msgs = bot.to(ADMIN)
        self.assertEqual(len(admin_msgs), 1)  # একই ত্রুটি বারবার জানায় না
        self.assertIn("গ্রুপ", admin_msgs[0][2])

    async def test_target_modes_and_missing_group(self):
        bot = FakeBot()
        set_setting("promo_target", "channel")
        self.assertEqual(await promo.run_round(bot), {"channel": True})
        set_setting("promo_target", "group")
        self.assertEqual(await promo.run_round(bot), {"group": True})
        set_setting("promo_target", "both")
        no_group = SimpleNamespace(channel_id=CHANNEL, group_id=0)
        with patch.object(promo, "config", no_group):
            self.assertEqual([n for n, _ in promo.active_targets()], ["channel"])
            self.assertEqual(await promo.run_round(bot), {"channel": True})

    async def test_setgroup_overrides_env(self):
        await promo.set_group(FakeMessage("/setgroup", chat_type="supergroup", chat_id=-555))
        self.assertEqual(promo.target_chat("group"), -555)

    # ---- সময়সূচি ----
    async def _run_loop(self, bot, ticks):
        count = 0

        async def fake_sleep(_):
            nonlocal count
            count += 1
            if count >= ticks:
                raise asyncio.CancelledError

        with patch.object(promo.asyncio, "sleep", fake_sleep):
            with self.assertRaises(asyncio.CancelledError):
                await promo.background(bot)

    async def test_loop_posts_when_due_then_waits_ten_minutes(self):
        set_setting("promo_next", str(time.time() - 1))
        bot = FakeBot()
        await self._run_loop(bot, 3)
        self.assertEqual((len(bot.to(CHANNEL)), len(bot.to(GROUP))), (1, 1))
        wait = float(get_setting("promo_next")) - time.time()
        self.assertTrue(9.5 * 60 < wait <= 10 * 60, wait)

    async def test_loop_does_nothing_before_due_time_or_when_off(self):
        bot = FakeBot()
        set_setting("promo_next", str(time.time() + 300))
        await self._run_loop(bot, 3)
        self.assertEqual(bot.sent, [])
        set_setting("promo_next", str(time.time() - 1))
        set_setting("promo_on", "0")
        await self._run_loop(bot, 3)
        self.assertEqual(bot.sent, [])

    async def test_first_start_schedules_first_post(self):
        bot = FakeBot()
        await self._run_loop(bot, 2)
        self.assertEqual(bot.sent, [])
        self.assertGreater(float(get_setting("promo_next")), time.time())

    # ---- AI নিজে থেকে পোস্ট বানায় ----
    def _ai(self, texts=None, fail=False, calls=None):
        texts = list(texts or [])
        counter = iter(range(10 ** 6))

        async def fake(angle, avoid=()):
            if calls is not None:
                calls.append((angle, tuple(avoid)))
            if fail:
                raise RuntimeError("Gemini 429: quota")
            return texts.pop(0) if texts else f"এআই পোস্ট নম্বর {next(counter)} — প্রিসেটে ছবির লুক বদলে ফেলুন, বটে মেসেজ করুন 📸"
        return patch.object(promo, "generate_promo_post", fake)

    async def test_ai_writes_each_post_by_itself_with_different_topics(self):
        os.environ["GEMINI_API_KEY"] = "k"
        calls, bot = [], FakeBot()
        with self._ai(calls=calls), patch.object(promo.asyncio, "sleep", _nosleep):
            for _ in range(6):
                await promo.run_round(bot)
        self.assertEqual(len(calls), 12)  # প্রতি রাউন্ডে দুই লক্ষ্যের জন্য দুটি
        ch, gr = [s[2] for s in bot.to(CHANNEL)], [s[2] for s in bot.to(GROUP)]
        self.assertEqual(len(set(ch + gr)), 12)  # সব আলাদা
        angles_ch, angles_gr = calls[0::2], calls[1::2]
        self.assertEqual(len({a for a, _ in angles_ch}), 6)  # বিষয় ঘোরে
        for (a, _), (b, _) in zip(angles_ch, angles_gr):  # একই রাউন্ডে দুই লক্ষ্যের বিষয় আলাদা
            self.assertNotEqual(a, b)
        self.assertTrue(all("আগের" not in a for a, _ in calls))  # কোনো ব্যবহারকারীর লেখা নেই
        self.assertTrue(all(s[2].endswith("— @alamineditz123") for s in bot.sent))

    async def test_ai_gets_recent_posts_to_avoid_repeating(self):
        os.environ["GEMINI_API_KEY"] = "k"
        calls, bot = [], FakeBot()
        with self._ai(calls=calls), patch.object(promo.asyncio, "sleep", _nosleep):
            await promo.run_round(bot)
            await promo.run_round(bot)
        self.assertEqual(calls[0][1], ())
        self.assertTrue(len(calls[2][1]) >= 2)  # দ্বিতীয় রাউন্ডে আগের পোস্ট জানানো হয়

    async def test_ai_failure_falls_back_to_ready_posts_and_warns_once(self):
        os.environ["GEMINI_API_KEY"] = "k"
        bot = FakeBot()
        with self._ai(fail=True), patch.object(promo.asyncio, "sleep", _nosleep):
            r1 = await promo.run_round(bot)
            r2 = await promo.run_round(bot)
        self.assertEqual(r1, {"channel": True, "group": True})
        self.assertIn(bot.to(CHANNEL)[0][2].split("\n")[0], promo.DEFAULT_POSTS)
        warnings = [m for m in bot.to(ADMIN) if "AI পোস্ট তৈরি হয়নি" in m[2]]
        self.assertEqual(len(warnings), 1)

    async def test_empty_ai_text_falls_back(self):
        os.environ["GEMINI_API_KEY"] = "k"
        bot = FakeBot()
        with self._ai(texts=["", ""]):
            await promo.run_round(bot)
        self.assertIn(bot.to(CHANNEL)[0][2].split("\n")[0], promo.DEFAULT_POSTS)

    async def test_pool_mode_and_no_key_never_call_ai(self):
        calls, bot = [], FakeBot()
        with self._ai(calls=calls):
            await promo.run_round(bot)  # key নেই
            os.environ["GEMINI_API_KEY"] = "k"
            set_setting("promo_mode", "pool")
            await promo.run_round(bot)
        self.assertEqual(calls, [])
        self.assertEqual(len(bot.sent), 4)

    async def test_order_button_added_when_whatsapp_set(self):
        os.environ["GEMINI_API_KEY"] = "k"
        seen = {}

        async def spy(bot, from_chat, msg_id, button, *a, **k):
            seen["button"] = button
            return False
        with self._ai(), patch.object(promo, "send_item", spy), \
                patch.object(promo, "_wa_link", lambda: "https://wa.me/8801700111222"):
            await promo.send_to(FakeBot(), "channel", CHANNEL)
        self.assertEqual(seen["button"], "📩 প্রিসেট নিতে মেসেজ করুন - https://wa.me/8801700111222")

    async def test_promotest_and_promomode_commands(self):
        msg = FakeMessage()
        await promo.promo_test(msg)
        self.assertIn("GEMINI_API_KEY", msg.answers[0])
        os.environ["GEMINI_API_KEY"] = "k"
        with self._ai(texts=["নমুনা পোস্ট — প্রিসেটে ছবি আরও সুন্দর করুন, বটে মেসেজ দিন 🎨"]):
            await promo.promo_test(msg)
        self.assertIn("নমুনা পোস্ট", msg.answers[1])
        with self._ai(fail=True):
            await promo.promo_test(msg)
        self.assertIn("বানাতে পারেনি", msg.answers[2])
        await promo.set_mode(msg, cmd("pool"))
        self.assertEqual(promo.mode(), "pool")
        await promo.set_mode(msg, cmd("xyz"))
        self.assertIn("ব্যবহার", msg.answers[-1])

    async def test_manual_post_still_goes_to_channel_by_default(self):
        import publisher
        bot = FakeBot()
        await publisher.send_item(bot, ADMIN, 1, "", "text", "হ্যালো", "[]", False)
        self.assertEqual([s[0] for s in bot.sent], [CHANNEL])

    # ---- কমান্ড ----
    async def test_addpromo_text_and_list_and_delete(self):
        msg = FakeMessage()
        await promo.add_promo(msg, cmd("নতুন প্রচার ✨"))
        self.assertIn("যোগ হয়েছে", msg.answers[0])
        new_id = db.execute("SELECT MAX(id) FROM promo").fetchone()[0]
        msg2 = FakeMessage()
        await promo.list_promos(msg2)
        self.assertIn("নতুন প্রচার", msg2.answers[0])
        msg3 = FakeMessage()
        await promo.del_promo(msg3, cmd(str(new_id)))
        self.assertIn("মুছে", msg3.answers[0])
        await promo.del_promo(msg3, cmd("abc"))
        self.assertIn("পাওয়া যায়নি", msg3.answers[1])

    async def test_addpromo_by_reply_stores_media(self):
        source = FakeMessage(caption="ছবির ক্যাপশন")
        source.photo = [object()]
        await promo.add_promo(FakeMessage(reply=source), cmd(""))
        row = db.execute("SELECT kind,body,from_chat,msg_id FROM promo ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(row, ("media", "ছবির ক্যাপশন", ADMIN, 777))

    async def test_addpromo_needs_text(self):
        msg = FakeMessage()
        await promo.add_promo(msg, cmd(""))
        self.assertIn("ব্যবহার", msg.answers[0])

    async def test_interval_validation(self):
        for bad in ("0", "1", "abc", "99999", ""):
            msg = FakeMessage()
            await promo.set_interval(msg, cmd(bad))
            self.assertIn("ব্যবহার", msg.answers[0], bad)
        msg = FakeMessage()
        await promo.set_interval(msg, cmd("১৫"))  # বাংলা সংখ্যাও চলে
        self.assertEqual(promo.interval_minutes(), 15)

    async def test_promo_on_off_and_status(self):
        msg = FakeMessage()
        await promo.promo_status(msg, cmd("off"))
        self.assertFalse(promo.enabled())
        self.assertIn("বন্ধ", msg.answers[0])
        await promo.promo_status(msg, cmd("on"))
        self.assertTrue(promo.enabled())
        self.assertIn("প্রতি 10 মিনিট", msg.answers[1])

    async def test_promonow_and_empty_pool(self):
        bot, msg = FakeBot(), FakeMessage()
        with patch.object(promo.asyncio, "sleep", _nosleep):
            await promo.promo_now(msg, bot)
        self.assertEqual((len(bot.to(CHANNEL)), len(bot.to(GROUP))), (1, 1))
        db.execute("DELETE FROM promo")
        msg2 = FakeMessage()
        await promo.promo_now(msg2, bot)
        self.assertIn("খালি", msg2.answers[0])


if __name__ == "__main__":
    unittest.main()
