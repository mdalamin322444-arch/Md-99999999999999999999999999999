"""অ্যাডমিনের Settings মেনু থেকে Telegram group/channel পরিচালনা।"""
import asyncio, re, time, logging
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message
from aiogram.exceptions import TelegramAPIError
from admins import ADMIN_IDS
from config import config
from db import db, get_setting

router = Router()
ADMIN = lambda m: bool(m.from_user and m.from_user.id in ADMIN_IDS)
PRIVATE = lambda m: m.chat.type == "private"


def _parse_public_target(raw: str):
    raw = (raw or '').strip()
    m = re.fullmatch(r'(?:https?://)?(?:www\.)?t\.me/([A-Za-z0-9_]{5,})/?', raw)
    if m: return '@' + m.group(1)
    if re.fullmatch(r'@[A-Za-z0-9_]{5,}', raw): return raw
    if re.fullmatch(r'-100\d{5,}', raw): return int(raw)
    raise ValueError('সঠিক পাবলিক t.me লিংক, @username অথবা -100… Chat ID দিন।')


@router.message(Command("target_add"), ADMIN, PRIVATE)
async def target_add(message: Message, bot):
    raw = (message.text or '').partition(' ')[2].strip()
    if not raw:
        return await message.answer('ব্যবহার: /target_add https://t.me/username')
    try:
        ident = _parse_public_target(raw)
        chat = await bot.get_chat(ident)
        if chat.type not in ('group', 'supergroup', 'channel'):
            return await message.answer('❌ এটি গ্রুপ বা চ্যানেল নয়।')
        # নিশ্চিত করি বটের অন্তত প্রয়োজনীয় পোস্ট/মেসেজ অ্যাক্সেস আছে
        try:
            member = await bot.get_chat_member(chat.id, bot.id)
            if member.status not in ('administrator', 'creator'):
                return await message.answer('❌ আগে বটকে এই গ্রুপ/চ্যানেলে অ্যাডমিন করুন, তারপর আবার যোগ করুন।')
        except TelegramAPIError:
            return await message.answer('❌ বটকে চ্যাটে যুক্ত করে প্রয়োজনীয় অ্যাডমিন অনুমতি দিন, তারপর আবার চেষ্টা করুন।')
        invite = chat.invite_link or (f'https://t.me/{chat.username}' if chat.username else '')
        db.execute('''INSERT INTO managed_chats(chat_id,title,username,chat_type,invite_link,added_at)
            VALUES(?,?,?,?,?,?) ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title,
            username=excluded.username,chat_type=excluded.chat_type,invite_link=excluded.invite_link''',
            (chat.id, chat.title or str(chat.id), chat.username or '', chat.type, invite, time.time()))
        await message.answer(f'✅ যুক্ত হয়েছে: {chat.title}\nধরন: {chat.type}\nChat ID: {chat.id}\nপ্রতি চ্যাটের সেটিং এই মেনু থেকেই বদলাতে পারবেন।')
    except ValueError as e:
        await message.answer('❌ ' + str(e))
    except TelegramAPIError as e:
        await message.answer('❌ Telegram চ্যাটটি খুঁজে পায়নি। পাবলিক username/link দিন; প্রাইভেট চ্যাটে আগে বটকে যুক্ত করে Chat ID দিন।')
    except Exception:
        logging.exception('target_add failed')
        await message.answer('❌ যোগ করা যায়নি। লিংক ও বটের অ্যাডমিন অনুমতি পরীক্ষা করুন।')


@router.message(Command("target_list"), ADMIN, PRIVATE)
async def target_list(message: Message):
    rows = db.execute('SELECT chat_id,title,chat_type,username,promo_on,reply_on,reaction_on,moderation_on,enabled,post_types FROM managed_chats ORDER BY added_at DESC').fetchall()
    if not rows: return await message.answer('এখনো কোনো গ্রুপ/চ্যানেল যোগ করা হয়নি। Settings → গ্রুপ ও চ্যানেল ম্যানেজার → যোগ করুন।')
    out = ['📋 যুক্ত গ্রুপ ও চ্যানেল:']
    for cid,title,typ,user,promo,reply,react,mod,enabled,post_types in rows:
        out.append(f'\n• {title} ({typ}) {"✅ চালু" if enabled else "⛔ বন্ধ"}\n  ID: {cid} {("@"+user) if user else ""}\n  Promo:{"ON" if promo else "OFF"} Reply:{"ON" if reply else "OFF"} Reaction:{"ON" if react else "OFF"} Moderation:{"ON" if mod else "OFF"}\n  পোস্টের ধরন: {post_types}')
    await message.answer('\n'.join(out)[:4000])


@router.message(Command("target_toggle"), ADMIN, PRIVATE)
async def target_toggle(message: Message):
    parts = (message.text or '').split()
    if len(parts) != 4 or not parts[1].lstrip('-').isdigit() or parts[2] not in ('promo','reply','reaction','moderation') or parts[3].lower() not in ('on','off'):
        return await message.answer('ব্যবহার: /target_toggle CHAT_ID promo|reply|reaction|moderation on|off')
    col = {'promo':'promo_on','reply':'reply_on','reaction':'reaction_on','moderation':'moderation_on'}[parts[2]]
    cur = db.execute(f'UPDATE managed_chats SET {col}=? WHERE chat_id=?', (int(parts[3].lower()=='on'), int(parts[1])))
    await message.answer('✅ সেটিং আপডেট হয়েছে।' if cur.rowcount else '❌ এই Chat ID তালিকায় নেই।')


@router.message(Command("target_remove"), ADMIN, PRIVATE)
async def target_remove(message: Message):
    raw = (message.text or '').partition(' ')[2].strip()
    if not raw.lstrip('-').isdigit(): return await message.answer('ব্যবহার: /target_remove CHAT_ID')
    cur = db.execute('DELETE FROM managed_chats WHERE chat_id=?', (int(raw),))
    await message.answer('✅ তালিকা থেকে সরানো হয়েছে।' if cur.rowcount else '❌ এই Chat ID তালিকায় নেই।')

# Extended per-target lifecycle, posting policy, activity and persistent schedules.
from datetime import datetime


def _activity(chat_id: int, action: str, status: str, details: str = ''):
    db.execute('INSERT INTO target_activity(chat_id,action,status,details,created) VALUES(?,?,?,?,?)',
               (int(chat_id), action, status, details[:500], time.time()))


@router.message(Command("target_enable"), ADMIN, PRIVATE)
async def target_enable(message: Message):
    raw = (message.text or '').partition(' ')[2].strip()
    if not raw.lstrip('-').isdigit(): return await message.answer('ব্যবহার: /target_enable CHAT_ID')
    cid = int(raw); cur = db.execute('UPDATE managed_chats SET enabled=1 WHERE chat_id=?', (cid,))
    if cur.rowcount: _activity(cid, 'enable', 'ok'); return await message.answer('✅ চ্যাট চালু করা হয়েছে।')
    await message.answer('❌ Chat ID তালিকায় নেই।')


@router.message(Command("target_disable"), ADMIN, PRIVATE)
async def target_disable(message: Message):
    raw = (message.text or '').partition(' ')[2].strip()
    if not raw.lstrip('-').isdigit(): return await message.answer('ব্যবহার: /target_disable CHAT_ID')
    cid = int(raw); cur = db.execute('UPDATE managed_chats SET enabled=0 WHERE chat_id=?', (cid,))
    if cur.rowcount: _activity(cid, 'disable', 'ok'); return await message.answer('⛔ চ্যাট বন্ধ করা হয়েছে; শিডিউলও পাঠানো হবে না।')
    await message.answer('❌ Chat ID তালিকায় নেই।')


@router.message(Command("target_edit"), ADMIN, PRIVATE)
async def target_edit(message: Message, bot):
    raw = (message.text or '').partition(' ')[2].strip().split(maxsplit=1)
    if len(raw) != 2 or not raw[0].lstrip('-').isdigit():
        return await message.answer('ব্যবহার: /target_edit CHAT_ID নতুন_শিরোনাম')
    cid, title = int(raw[0]), raw[1][:200]
    cur = db.execute('UPDATE managed_chats SET title=? WHERE chat_id=?', (title, cid))
    if cur.rowcount: _activity(cid, 'edit_title', 'ok', title); return await message.answer('✅ নাম আপডেট হয়েছে।')
    await message.answer('❌ Chat ID তালিকায় নেই।')


@router.message(Command("target_types"), ADMIN, PRIVATE)
async def target_types(message: Message):
    parts = (message.text or '').partition(' ')[2].split(maxsplit=1)
    if len(parts) != 2 or not parts[0].lstrip('-').isdigit():
        return await message.answer('ব্যবহার: /target_types CHAT_ID text,photo,video,document')
    allowed = {'text','photo','video','document','audio','animation'}
    types = [x.strip().lower() for x in parts[1].split(',') if x.strip()]
    if not types or set(types)-allowed:
        return await message.answer('সমর্থিত ধরন: '+', '.join(sorted(allowed)))
    cid=int(parts[0]); cur=db.execute('UPDATE managed_chats SET post_types=? WHERE chat_id=?', (','.join(sorted(set(types))),cid))
    if cur.rowcount: _activity(cid,'post_types','ok',','.join(types)); return await message.answer('✅ পোস্টের ধরন সংরক্ষিত হয়েছে।')
    await message.answer('❌ Chat ID তালিকায় নেই।')


@router.message(Command("target_activity"), ADMIN, PRIVATE)
async def target_activity(message: Message):
    raw=(message.text or '').partition(' ')[2].strip()
    if not raw.lstrip('-').isdigit(): return await message.answer('ব্যবহার: /target_activity CHAT_ID')
    rows=db.execute('SELECT action,status,details,created FROM target_activity WHERE chat_id=? ORDER BY id DESC LIMIT 20',(int(raw),)).fetchall()
    if not rows: return await message.answer('এখনো কোনো Activity Log নেই।')
    lines=['📊 Target Activity']
    for action,status,details,created in rows:
        lines.append(f"{datetime.fromtimestamp(created).strftime('%Y-%m-%d %H:%M')} · {action} · {status} · {details}")
    await message.answer('\n'.join(lines)[:3900])


def _route(cid, body):
    """Test Mode চালু থাকলে আসল Group/Channel-এ না গিয়ে শুধু Owner-এর কাছে যায়।"""
    if get_setting('test_mode','0')=='1':
        from config import config as _cfg
        return _cfg.admin_id, ('🧪 [TEST → %s]\n' % cid + body)[:4096]
    return cid, body[:4096]


def _allowed_types(cid: int) -> set:
    row = db.execute('SELECT post_types FROM managed_chats WHERE chat_id=?', (int(cid),)).fetchone()
    raw = (row[0] if row else '') or 'text,photo,video,document'
    return {x.strip() for x in raw.split(',') if x.strip()}


def _media_of(message: Message):
    """(ধরন, file_id) — শুধু ছবি/ভিডিও/ডকুমেন্ট/অডিও/অ্যানিমেশন; টেক্সট হলে ('text', None)।"""
    if message.photo: return 'photo', message.photo[-1].file_id
    if message.video: return 'video', message.video.file_id
    if message.animation: return 'animation', message.animation.file_id
    if message.audio: return 'audio', message.audio.file_id
    if message.document: return 'document', message.document.file_id
    return 'text', None


async def _send_kind(bot, cid, kind: str, file_id, body: str):
    """একটি টার্গেটে নির্দিষ্ট ধরনের পোস্ট পাঠায় (Test Mode চালু থাকলে শুধু Owner-এর কাছে)।"""
    target, text = _route(cid, body or '')
    if kind == 'text':
        return await bot.send_message(target, text)
    caption = text[:1024] or None
    send = {'photo': bot.send_photo, 'video': bot.send_video, 'animation': bot.send_animation,
            'audio': bot.send_audio, 'document': bot.send_document}[kind]
    return await send(target, file_id, caption=caption)


async def _broadcast(message: Message, bot, kind: str, file_id, body: str):
    rows = db.execute('SELECT chat_id,title FROM managed_chats WHERE enabled=1 ORDER BY added_at').fetchall()
    ok = failed = skipped = 0
    for cid, title in rows:
        if kind not in _allowed_types(cid):  # /target_types-এর নিয়ম এখন সত্যিই কার্যকর
            skipped += 1; _activity(cid, 'broadcast', 'skipped', f'{kind} অনুমোদিত নয়'); continue
        try:
            await _send_kind(bot, cid, kind, file_id, body); ok += 1; _activity(cid, 'broadcast', 'sent', f'{kind}: {body[:100]}')
        except Exception as exc:
            failed += 1; _activity(cid, 'broadcast', 'failed', str(exc)[:300]); logging.warning('Broadcast failed %s: %s', cid, exc)
    await message.answer(f'📣 Broadcast শেষ ({kind})। সফল: {ok} · ব্যর্থ: {failed} · ধরন-নিয়মে বাদ: {skipped} · মোট সক্রিয়: {len(rows)}')


@router.message(Command("target_broadcast"), ADMIN, PRIVATE)
async def target_broadcast(message: Message, bot):
    body = (message.text or '').partition(' ')[2].strip()
    if not body: return await message.answer('ব্যবহার: /target_broadcast আপনার পোস্টের লেখা\n(ছবি/ভিডিও/ফাইল পাঠাতে সেটি পাঠিয়ে ক্যাপশনে /target_broadcast লিখুন)')
    await _broadcast(message, bot, 'text', None, body)


@router.message(F.caption.startswith("/target_broadcast"), ADMIN, PRIVATE)
async def target_broadcast_media(message: Message, bot):
    kind, file_id = _media_of(message)
    if not file_id: return await message.answer('এই ধরনের ফাইল Broadcast করা যায় না।')
    await _broadcast(message, bot, kind, file_id, (message.caption or '').partition(' ')[2].strip())


def _next_monthly(send_at: float) -> float:
    import calendar
    dt = datetime.fromtimestamp(send_at, config.tz)
    year, month = dt.year + (dt.month // 12), dt.month % 12 + 1
    return dt.replace(year=year, month=month, day=min(dt.day, calendar.monthrange(year, month)[1])).timestamp()


@router.message(Command("target_schedule"), ADMIN, PRIVATE)
async def target_schedule(message: Message):
    # /target_schedule CHAT_ID YYYY-MM-DD HH:MM once|daily|weekly|monthly | text  (সময় বটের TIMEZONE অনুযায়ী)
    try:
        head, body = (message.text or '').partition('|')[::2]
        parts = head.strip().split(maxsplit=5)[1:] if head.strip().startswith('/') else head.strip().split(maxsplit=4)
        if len(parts) != 4 or not parts[0].lstrip('-').isdigit(): raise ValueError
        cid = int(parts[0])
        when = datetime.strptime(parts[1] + ' ' + parts[2], '%Y-%m-%d %H:%M').replace(tzinfo=config.tz).timestamp()
        repeat = parts[3].lower(); body = body.strip()
        if repeat not in {'once', 'daily', 'weekly', 'monthly'} or not body or when <= time.time(): raise ValueError
    except Exception:
        return await message.answer('ব্যবহার: /target_schedule CHAT_ID YYYY-MM-DD HH:MM once|daily|weekly|monthly | পোস্টের লেখা\n(সময় ভবিষ্যতের হতে হবে)')
    row = db.execute('SELECT title FROM managed_chats WHERE chat_id=? AND enabled=1', (cid,)).fetchone()
    if not row:
        return await message.answer('❌ চ্যাটটি নেই অথবা Disabled।')
    if 'text' not in _allowed_types(cid):
        return await message.answer('❌ এই চ্যাটে টেক্সট পোস্ট অনুমোদিত নয় (/target_types দেখুন)।')
    cur = db.execute('INSERT INTO target_schedules(chat_id,send_at,repeat_type,text,created_by,created) VALUES(?,?,?,?,?,?)',
                     (cid, when, repeat, body[:4096], message.from_user.id, time.time()))
    _activity(cid, 'schedule_create', 'ok', f'#{cur.lastrowid} {repeat}')
    shown = datetime.fromtimestamp(when, config.tz).strftime('%Y-%m-%d %H:%M')
    await message.answer(f'✅ শিডিউল তৈরি হয়েছে।\nID: {cur.lastrowid}\nচ্যাট: {row[0]} ({cid})\nসময়: {shown} ({config.tz.key}) · {repeat}\n'
                         f'লেখা: {body[:200]}\n\nভুল হলে মুছুন: /target_schedule_delete {cur.lastrowid} · বন্ধ: /target_schedule_toggle {cur.lastrowid} off')


@router.message(Command("target_schedule_delete"), ADMIN, PRIVATE)
async def target_schedule_delete(message: Message):
    raw = (message.text or '').partition(' ')[2].strip()
    if not raw.isdigit(): return await message.answer('ব্যবহার: /target_schedule_delete SCHEDULE_ID')
    row = db.execute('SELECT chat_id FROM target_schedules WHERE id=?', (int(raw),)).fetchone()
    if not row: return await message.answer('❌ ID পাওয়া যায়নি।')
    db.execute('DELETE FROM target_schedules WHERE id=?', (int(raw),))
    _activity(row[0], 'schedule_delete', 'ok', f'#{raw}')
    await message.answer('🗑 Schedule মুছে ফেলা হয়েছে।')


@router.message(Command("target_schedules"), ADMIN, PRIVATE)
async def target_schedules(message: Message):
    rows=db.execute('SELECT id,chat_id,send_at,repeat_type,enabled,text FROM target_schedules ORDER BY send_at LIMIT 30').fetchall()
    if not rows: return await message.answer('কোনো Target Schedule নেই।')
    await message.answer('\n'.join(f"#{i} · {cid} · {datetime.fromtimestamp(t).strftime('%Y-%m-%d %H:%M')} · {r} · {'ON' if en else 'OFF'} · {txt[:45]}" for i,cid,t,r,en,txt in rows)[:3900])


@router.message(Command("target_schedule_toggle"), ADMIN, PRIVATE)
async def target_schedule_toggle(message: Message):
    parts=(message.text or '').split()
    if len(parts)!=3 or not parts[1].isdigit() or parts[2].lower() not in {'on','off'}:
        return await message.answer('ব্যবহার: /target_schedule_toggle ID on|off')
    cur=db.execute('UPDATE target_schedules SET enabled=? WHERE id=?',(int(parts[2].lower()=='on'),int(parts[1])))
    await message.answer('✅ Schedule আপডেট হয়েছে।' if cur.rowcount else '❌ ID পাওয়া যায়নি।')


async def background(bot):
    """Persistent per-target schedules; retries transient failures and respects global emergency stop."""
    while True:
        if get_setting('emergency_stop','0')!='1':
            now=time.time()
            due=db.execute('''SELECT s.id,s.chat_id,s.send_at,s.repeat_type,s.text,c.enabled
                FROM target_schedules s JOIN managed_chats c ON c.chat_id=s.chat_id
                WHERE s.enabled=1 AND s.send_at<=? ORDER BY s.send_at LIMIT 50''',(now,)).fetchall()
            for sid,cid,send_at,repeat,body,enabled in due:
                if not enabled: continue
                if 'text' not in _allowed_types(cid):  # পরে টেক্সট বন্ধ করা হলে পাঠায় না, শিডিউল বন্ধ করে রাখে
                    db.execute('UPDATE target_schedules SET enabled=0 WHERE id=?', (sid,))
                    _activity(cid, 'scheduled_post', 'blocked', f'schedule #{sid}: টেক্সট অনুমোদিত নয়')
                    continue
                try:
                    await bot.send_message(*_route(cid,body))
                    _activity(cid,'scheduled_post','sent',f'schedule #{sid}')
                    if repeat=='once': db.execute('DELETE FROM target_schedules WHERE id=?',(sid,))
                    else:
                        step = {'daily': 86400, 'weekly': 604800}.get(repeat)
                        nxt = send_at + step if step else _next_monthly(send_at)
                        while nxt<=now: nxt = nxt + step if step else _next_monthly(nxt)
                        db.execute('UPDATE target_schedules SET send_at=?,attempts=0 WHERE id=?',(nxt,sid))
                except Exception as exc:
                    db.execute('UPDATE target_schedules SET attempts=attempts+1,send_at=? WHERE id=?',(now+min(3600,60*(2**min(5,db.execute('SELECT attempts FROM target_schedules WHERE id=?',(sid,)).fetchone()[0]))),sid))
                    _activity(cid,'scheduled_post','failed',str(exc)[:300])
                    logging.exception('Target schedule #%s failed',sid)
        await asyncio.sleep(10)
