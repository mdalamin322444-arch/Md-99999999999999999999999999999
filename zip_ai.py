"""Encrypted preset ZIP থেকে AI product name ও caption তৈরি। ZIP disk-এ extract হয় না."""
import base64
import io
import json
import logging
import re

try:
    import pyzipper
except ImportError:  # Runtime dependency is declared in requirements.txt.
    pyzipper = None

MAX_UNPACKED = 100 * 1024 * 1024
MAX_IMAGE_BYTES = 3 * 1024 * 1024
MAX_IMAGES = 3
IMAGE_EXT = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def safe_filename(name: str) -> str:
    value = re.sub(r"[\\/:*?\"<>|]+", " ", name or "")
    value = re.sub(r"\s+", " ", value).strip(" ._")
    return (value[:70].strip(" ._") or "Max-Preset") + ".zip"


def _archive_context(data: bytes, password: str):
    if pyzipper is None:
        raise RuntimeError("pyzipper dependency is not installed")
    images, names = [], []
    with pyzipper.AESZipFile(io.BytesIO(data)) as zf:
        zf.setpassword(password.encode("utf-8"))
        infos = [x for x in zf.infolist() if not x.is_dir()]
        if sum(max(0, x.file_size) for x in infos) > MAX_UNPACKED:
            raise ValueError("ZIP unpacked size exceeds limit")
        if infos:
            # ভুল পাসওয়ার্ড হলে যেন সাথে সাথে ব্যর্থ হয় (fail closed): প্রথম ফাইলের এনক্রিপ্টেড ডাটা যাচাই
            probe = min(infos, key=lambda x: x.file_size)
            zf.read(probe)
        for info in infos[:500]:
            basename = info.filename.replace("\\", "/").split("/")[-1]
            if basename:
                names.append(basename[:100])
            ext = "." + basename.rsplit(".", 1)[-1].lower() if "." in basename else ""
            if ext in IMAGE_EXT and len(images) < MAX_IMAGES and 0 < info.file_size <= MAX_IMAGE_BYTES:
                raw = zf.read(info)
                if raw:
                    images.append((IMAGE_EXT[ext], raw))
    return names[:100], images


async def generate_zip_metadata(data: bytes, password: str, original_filename: str = "") -> dict | None:
    from ai_brain import _gemini_key, GEMINI_FALLBACK_MODELS
    key = _gemini_key()
    if not key:
        return None
    names, images = _archive_context(data, password)
    parts = [{"text": (
        "তুমি Max Preset-এর Lightroom preset product manager ও বাংলা marketing copywriter। "
        "ZIP-এর preview image দেখো; থাকলে দৃশ্যমান বৈশিষ্ট্য থেকে সত্যনিষ্ঠ product name এবং বাংলা Telegram caption তৈরি করো। "
        "ছবি না থাকলে file names থেকে যতটুকু নিশ্চিত বোঝা যায় ততটুকুই ব্যবহার করবে। "
        "কোনো দাম, সংখ্যা, discount, guarantee বা অজানা feature বানাবে না। "
        "Caption ২-৪টি সংক্ষিপ্ত লাইন, স্বাভাবিক CTA-সহ, ৪৫০ অক্ষরের মধ্যে। "
        "শুধু valid JSON দেবে: {\"name\":\"...\",\"caption\":\"...\"}. "
        "Archive file names: " + ", ".join(names[:80]) + ". Original archive name: " + (original_filename or "unknown")
    )}]
    for mime, raw in images:
        parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(raw).decode("ascii")}})
    payload = {"system_instruction": {"parts": [{"text": "Output only valid JSON. Do not invent product claims. Use Bengali."}]},
               "contents": [{"role": "user", "parts": parts}],
               "generationConfig": {"temperature": 0.65, "responseMimeType": "application/json"}}
    import aiohttp
    from db import get_setting
    preferred = (get_setting("gemini_model") or "").strip()
    models = ([preferred] if preferred else []) + [m for m in GEMINI_FALLBACK_MODELS if m != preferred]
    last_error = "Gemini response unavailable"
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=75)) as session:
        for model in models[:3]:
            try:
                async with session.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    headers={"x-goog-api-key": key}, json=payload) as response:
                    body = await response.json(content_type=None)
                    if response.status != 200:
                        last_error = f"Gemini {response.status}: {(body.get('error') or {}).get('message', '')[:160]}"
                        continue
                    raw_text = "".join(p.get("text", "") for p in body["candidates"][0]["content"]["parts"]).strip()
                    parsed = json.loads(raw_text.strip().removeprefix("```json").removesuffix("```").strip())
                    name = re.sub(r"\s+", " ", str(parsed.get("name", ""))).strip()[:100]
                    caption = re.sub(r"\n{3,}", "\n\n", str(parsed.get("caption", ""))).strip()[:2500]
                    if len(name) < 3 or len(caption) < 20:
                        raise ValueError("AI returned incomplete name/caption")
                    return {"name": name, "caption": caption, "file_name": safe_filename(name)}
            except Exception as exc:
                last_error = str(exc)[:200]
                logging.warning("ZIP metadata AI attempt failed: %s", last_error)
    logging.error("ZIP metadata AI failed: %s", last_error)
    return None
