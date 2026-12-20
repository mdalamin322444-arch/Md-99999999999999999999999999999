"""পরীক্ষার সাহায্যকারী: aiogram/aiohttp ইনস্টল না থাকলে ছোট নকল মডিউল বসায়।
আসল সার্ভারে (requirements.txt ইনস্টল থাকলে) আসল প্যাকেজই ব্যবহার হয়; এটি কিছুই বদলায় না।
প্রতিটি টেস্ট ফাইলের শুরুতে `import testsupport` দিন।"""
import os
import sys
import types

os.environ.setdefault("DB_PATH", ":memory:")
os.environ.setdefault("BOT_TOKEN", "123456:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
os.environ.setdefault("ADMIN_ID", "1")

import test_promo  # noqa: E402,F401  (aiogram না থাকলে নকল aiogram বসায়)

try:
    import aiohttp  # noqa: F401
except ImportError:
    class _Response:
        def __init__(self, *a, text="", status=200, **k):
            self.text, self.status = text, status

    class _Dummy:
        def __init__(self, *a, **k): pass
        def __getattr__(self, name): return _Dummy()
        def __call__(self, *a, **k): return _Dummy()

    web = types.ModuleType("aiohttp.web")
    web.Response = _Response
    for _name in ("Application", "AppRunner", "TCPSite", "Request", "RouteTableDef"):
        setattr(web, _name, _Dummy)
    aio = types.ModuleType("aiohttp")
    aio.web = web
    aio.ClientSession = aio.ClientTimeout = _Dummy
    sys.modules["aiohttp"], sys.modules["aiohttp.web"] = aio, web

# Ensure the offline aiogram stub behaves as a package and exposes v3 method
# classes used by the i18n tests.  Without __path__, importlib treats the
# stub's dynamic __getattr__('__path__') result as a non-iterable type.
if "aiogram" in sys.modules and "aiogram.methods" not in sys.modules:
    _aiogram_stub = sys.modules["aiogram"]
    _aiogram_stub.__path__ = []
    _methods_stub = types.ModuleType("aiogram.methods")
    _base_stub = getattr(sys.modules.get("aiogram.types"), "Message", object)
    for _method_name in ("AnswerCallbackQuery", "SendDocument", "SendMessage", "SetMyCommands"):
        setattr(_methods_stub, _method_name, type(_method_name, (_base_stub,), {}))
    sys.modules["aiogram.methods"] = _methods_stub

if "aiogram.client.session.middlewares.base" not in sys.modules:
    _client = types.ModuleType("aiogram.client")
    _client.__path__ = []
    _session = types.ModuleType("aiogram.client.session")
    _session.__path__ = []
    _middlewares = types.ModuleType("aiogram.client.session.middlewares")
    _middlewares.__path__ = []
    _base = types.ModuleType("aiogram.client.session.middlewares.base")
    class BaseRequestMiddleware:
        async def __call__(self, make_request, bot, method):
            return await make_request(bot, method)
    _base.BaseRequestMiddleware = BaseRequestMiddleware
    sys.modules.update({
        "aiogram.client": _client,
        "aiogram.client.session": _session,
        "aiogram.client.session.middlewares": _middlewares,
        "aiogram.client.session.middlewares.base": _base,
    })
