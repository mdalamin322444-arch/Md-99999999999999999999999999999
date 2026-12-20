"""Owner AI usage and estimated-cost report."""
from aiogram import Router
from aiogram.filters import Command
from admins import is_owner
from db import db
router = Router()
@router.message(Command("ai_usage"))
async def ai_usage(message):
    if not message.from_user or not is_owner(message.from_user.id): return
    row=db.execute("SELECT COUNT(*),COALESCE(SUM(input_tokens),0),COALESCE(SUM(output_tokens),0),COALESCE(SUM(estimated_cost_usd),0) FROM ai_metering").fetchone()
    providers=db.execute("SELECT provider,COUNT(*),COALESCE(SUM(input_tokens),0),COALESCE(SUM(output_tokens),0),COALESCE(SUM(estimated_cost_usd),0) FROM ai_metering GROUP BY provider ORDER BY COUNT(*) DESC").fetchall()
    lines=[f'🤖 AI Usage (estimated)\nRequests: {row[0]}\nInput tokens: {row[1]}\nOutput tokens: {row[2]}\nEstimated cost: ${row[3]:.6f}', '', 'Provider breakdown:']
    lines += [f'{p}: {n} calls · {i} in / {o} out · ${c:.6f}' for p,n,i,o,c in providers]
    lines += ['', 'দ্রষ্টব্য: Gemini/Groq/OpenAI যে usage ফেরত দেয় সেটাই আসল token হিসেবে রাখা হয়; না পেলে আনুমানিক। Cost = token × আপনার দেওয়া rate (.env-এ *_INPUT/OUTPUT_USD_PER_MILLION); rate না দিলে $0। Provider invoice-এর বিকল্প নয়।']
    await message.answer('\n'.join(lines))
