"""Gemini-powered Telegram voice input and optional spoken replies (up to 5,000 words)."""
import base64, io, logging, os, re
import aiohttp
from aiogram import Router
from aiogram.types import Message, BufferedInputFile
from aiogram.exceptions import TelegramAPIError
from db import get_setting
from ai_brain import get_ai_reply_async

router = Router()
PRIORITY = 94


def _on(key, default='1'):
    try: return (get_setting(key, default) or default) == '1'
    except Exception: return default == '1'

def _key():
    return (get_setting('gemini_key', '') or os.getenv('GEMINI_API_KEY','')).strip()

def _words(text): return len(re.findall(r"\S+", text or ""))

def _limit(text):
    try: limit=max(100,min(5000,int(get_setting('voice_max_words','5000') or 5000)))
    except Exception: limit=5000
    return ' '.join((text or '').split()[:limit])

async def _gemini_audio_prompt(audio: bytes, mime: str, prompt: str, model: str):
    key=_key()
    if not key: raise RuntimeError('GEMINI_API_KEY সেট করা নেই।')
    payload={'contents':[{'role':'user','parts':[{'text':prompt},{'inline_data':{'mime_type':mime,'data':base64.b64encode(audio).decode()}}]}]}
    url=f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent'
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90)) as session:
        async with session.post(url,headers={'x-goog-api-key':key},json=payload) as resp:
            data=await resp.json(content_type=None)
            if resp.status!=200: raise RuntimeError(f'Gemini audio {resp.status}: {str(data)[:240]}')
            return ''.join(x.get('text','') for x in data['candidates'][0]['content']['parts']).strip()

async def _transcribe(audio: bytes, mime: str):
    model=(get_setting('gemini_audio_model',os.getenv('GEMINI_AUDIO_MODEL','gemini-3.8-flash')) or 'gemini-3.8-flash').strip()
    return await _gemini_audio_prompt(audio,mime,'Transcribe the speech accurately in the language spoken. Return only the transcript, without commentary.',model)

async def _speak(text: str):
    key=_key()
    if not key: raise RuntimeError('Gemini key নেই।')
    model=(get_setting('gemini_tts_model',os.getenv('GEMINI_TTS_MODEL','gemini-3.8-flash-tts')) or 'gemini-3.8-flash-tts').strip()
    payload={'contents':[{'parts':[{'text':_limit(text)}]}], 'generationConfig':{'responseModalities':['AUDIO'],'speechConfig':{'voiceConfig':{'prebuiltVoiceConfig':{'voiceName':'Kore'}}}}}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as session:
        async with session.post(f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent',headers={'x-goog-api-key':key},json=payload) as resp:
            data=await resp.json(content_type=None)
            if resp.status!=200: raise RuntimeError(f'Gemini TTS {resp.status}: {str(data)[:240]}')
    for part in data.get('candidates',[{}])[0].get('content',{}).get('parts',[]):
        inline=part.get('inlineData') or part.get('inline_data')
        if inline and inline.get('data'):
            raw=base64.b64decode(inline['data'])
            # Gemini typically returns raw PCM (24kHz, mono, 16-bit); wrap as WAV for Telegram.
            import wave
            buf=io.BytesIO()
            with wave.open(buf,'wb') as wav:
                wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(24000); wav.writeframes(raw)
            return buf.getvalue()
    raise RuntimeError('Gemini TTS audio response পাওয়া যায়নি।')

@router.message(lambda m: bool(getattr(m,'voice',None) or getattr(m,'audio',None)))
async def handle_voice(message: Message):
    if not _on('voice_input_on','1'): return
    if not message.from_user: return
    try:
        media=message.voice or message.audio
        if media.file_size and media.file_size>20*1024*1024:
            return await message.reply('ভয়েস ফাইল ২০ MB-এর কম হতে হবে।')
        file=await message.bot.get_file(media.file_id)
        stream=io.BytesIO()
        await message.bot.download_file(file.file_path,destination=stream)
        raw=stream.getvalue()
        mime='audio/ogg' if message.voice else (media.mime_type or 'audio/mpeg')
        transcript=await _transcribe(raw,mime)
        if not transcript: return await message.reply('কথা বুঝতে পারিনি। আরেকবার পরিষ্কারভাবে পাঠান।')
        transcript=_limit(transcript)
        await message.reply(f'🗣️ বুঝেছি: {transcript[:900]}')
        answer=await get_ai_reply_async(message.chat.id,transcript,message.from_user.id)
        if not answer: answer='দুঃখিত, এখন উত্তর তৈরি করা যাচ্ছে না।'
        answer=_limit(answer)
        await message.reply(answer[:4000])
        if _on('voice_reply_on','0'):
            try:
                wav=await _speak(answer)
                await message.answer_voice(BufferedInputFile(wav,filename='max-reply.wav'))
            except Exception as e:
                logging.warning('TTS unavailable: %s',e)
                await message.reply('লেখায় উত্তর দেওয়া হয়েছে; এই মুহূর্তে ভয়েস তৈরি করা যায়নি।')
    except Exception as e:
        logging.exception('Voice processing failed')
        await message.reply(f'ভয়েস প্রসেস করা যায়নি: {str(e)[:180]}')
