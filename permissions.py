"""Runtime authorization guard for admin commands and admin callbacks."""
from aiogram import BaseMiddleware
from admins import ADMIN_IDS, is_owner, has_section_permission

COMMAND_SECTION = {
    # Shop / customer operations
    "admin": "shop", "preset_add": "shop", "preset_file": "shop", "preset_password": "shop",
    "preset_preview": "shop", "presets": "shop", "preset_hide": "shop", "files": "shop",
    "shop_payments": "shop", "shop_approve": "shop", "shop_reject": "shop", "shop_redeliver": "shop",
    "shop_dashboard": "shop", "shop_order_status": "shop", "shop_orders": "shop", "coupon_add": "shop",
    "shop_points": "shop", "vip_set": "shop", "shop_payment_report": "shop", "shop_payment_csv": "shop",
    "shop_analytics": "shop", "vip_list": "shop", "ticket_list": "shop", "ticket_reply": "shop",
    "ticket_status": "shop", "shop_audit": "shop", "pw_log": "shop", "pay_timeout": "shop",
    # Marketing / publishing
    "addpromo": "promo", "promos": "promo", "delpromo": "promo", "promo": "promo",
    "promointerval": "promo", "promotarget": "promo", "promomode": "promo", "promotest": "promo",
    "promonow": "promo", "schedule": "post", "posts": "post", "unschedule": "post",
    "post": "post", "queue": "post", "cancel": "post",
    # Moderation / content
    "addword": "mod", "delword": "mod", "addfaq": "content", "delfaq": "content",
    "addcat": "content", "delcat": "content", "addcontent": "content", "delcontent": "content",
    "contents": "content", "feedbacks": "content", "replyfb": "content",
    # AI / training
    "ai_persona": "ai", "ai_agents": "ai", "ai_train": "ai", "ai_forget": "ai",
    "ai_instruction": "ai", "ai_master": "ai", "ai_group": "ai", "ai_knowledge": "ai",
    "aitest": "ai", "ask": "ai",
    # Owner-only administration / data / secrets
    "admin_add": "admins", "admin_remove": "admins", "admin_list": "admins", "admin_permissions": "admins",
    "backup": "backup", "restore": "backup", "clear_all_data": "backup", "broadcast": "data",
    "smssetup": "sms", "smsstatus": "sms",
    # Group/channel configuration
    "setgroup": "group", "setfooter": "footer", "footer": "footer", "emergency_stop": "data", "emergency_resume": "data", "emergency_status": "data", "ai_usage": "ai",
    # V20 Ops Center
    "monitor": "data", "errors": "data", "dbcheck": "data", "testmode": "data", "update_check": "data",
    "sales_report": "shop", "preset_sales": "shop", "notify_update": "shop",
    # V20 audit: আগে এই অ্যাডমিন-কমান্ডগুলোর কোনো permission-বিভাগ ছিল না, তাই অনুমতি বন্ধ করা সহ-অ্যাডমিনও চালাতে পারত
    "target_add": "targets", "target_list": "targets", "target_toggle": "targets", "target_remove": "targets",
    "target_edit": "targets", "target_enable": "targets", "target_disable": "targets", "target_types": "targets",
    "target_activity": "targets", "target_broadcast": "targets", "target_schedule": "targets",
    "target_schedules": "targets", "target_schedule_toggle": "targets", "target_schedule_delete": "targets",
    "crm": "shop", "campaign_add": "promo", "campaign_roi": "promo",
    "cloudbackup": "backup", "cloudrestore": "backup",
    "buttons_preview": "buttons", "warns": "mod", "resetwarn": "mod", "ban": "mod", "mute": "mod",
}
OWNER_ONLY_COMMANDS = {"ai_persona", "ai_agents", "ai_instruction", "ai_master", "ai_group", "admin_add", "admin_remove", "admin_list", "admin_permissions", "backup", "restore", "clear_all_data", "broadcast", "smssetup", "smsstatus", "emergency_stop", "emergency_resume", "emergency_status", "ai_usage", "cloudbackup", "cloudrestore"}

class PermissionMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        uid = getattr(user, "id", None)
        if uid in ADMIN_IDS and not is_owner(uid):
            section = None
            if hasattr(event, "text") and event.text:
                first = event.text.strip().split()[0].split("@", 1)[0]
                if first.startswith("/"):
                    section = COMMAND_SECTION.get(first[1:].split("@", 1)[0])
            elif hasattr(event, "data") and event.data:
                payload = event.data
                if payload.startswith("ms:"):
                    bits = payload.split(":")
                    if len(bits) > 2 and bits[1] == "s":
                        section = bits[2]
                    elif len(bits) > 2 and bits[1] in {"t", "c", "i", "d"}:
                        from botset import BY_KEY
                        item = BY_KEY.get(bits[2])
                        section = item.section if item else None
                elif payload.startswith("adm:") or payload in {"shop:files"} or payload.startswith(("shop:del:", "shop:delyes:")):
                    section = "shop"
                elif payload.startswith("panel:"):
                    key = payload.split(":", 1)[1]
                    section = {"words": "mod", "faq": "content", "stats": "shop"}.get(key)
                elif payload.startswith("alb:") or payload.startswith("pub:"):
                    section = "post"
            if section and not has_section_permission(uid, section):
                answer = getattr(event, "answer", None)
                if answer:
                    await answer("⛔ এই কাজটি করার অনুমতি আপনার নেই। Owner-এর কাছে অনুমতি চান.")
                return None
            if hasattr(event, "text") and event.text:
                cmd = event.text.strip().split()[0].split("@", 1)[0].lstrip("/")
                if cmd in OWNER_ONLY_COMMANDS:
                    await event.answer("⛔ এই কমান্ডটি শুধু Owner ব্যবহার করতে পারবেন।")
                    return None
        return await handler(event, data)
