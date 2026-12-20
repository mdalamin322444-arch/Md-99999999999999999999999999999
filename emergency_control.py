"""Owner-only global pause/resume for scheduled and promotional publishing."""
from aiogram import Router
from aiogram.filters import Command
from admins import is_owner
from db import get_setting, set_setting
router = Router()
async def _allowed(m):
    return bool(m.from_user and is_owner(m.from_user.id))
@router.message(Command("emergency_stop"))
async def emergency_stop(message):
    if not await _allowed(message): return
    set_setting('emergency_stop','1')
    await message.answer('🛑 Emergency Stop চালু। অটো-প্রমো, নির্ধারিত পোস্ট ও অ্যালবাম পাঠানো সাময়িক বন্ধ। অর্ডার/সাপোর্ট চালু থাকবে।')
@router.message(Command("emergency_resume"))
async def emergency_resume(message):
    if not await _allowed(message): return
    set_setting('emergency_stop','0')
    await message.answer('▶️ Automation আবার চালু হয়েছে।')
@router.message(Command("emergency_status"))
async def emergency_status(message):
    if not await _allowed(message): return
    await message.answer('অবস্থা: '+('🛑 বন্ধ' if get_setting('emergency_stop','0')=='1' else '▶️ চালু'))
