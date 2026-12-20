"""Max Multi-AI Team: ২০টি বিশেষজ্ঞ persona-র lightweight router.
একই Gemini/Groq/OpenAI credentials ব্যবহার করে; আলাদা ২০টি API লাগে না।
"""
from db import get_setting

AGENTS = (
    ("main", "Main Assistant AI", "সাধারণ প্রশ্ন ও কথোপকথন", ()),
    ("business", "Business AI", "ব্যবসা পরিকল্পনা ও উন্নয়ন", ('ব্যবসা', 'business', 'ব্যবসার', 'উদ্যোগ', 'লাভ', 'পরিকল্পনা')),
    ("sales", "Sales AI", "বিক্রি, পণ্য ও ক্রেতা", ('কিনতে', 'অর্ডার', 'দাম', 'price', 'buy', 'পণ্য')),
    ("marketing", "Marketing AI", "মার্কেটিং ও ক্যাম্পেইন", ('মার্কেটিং', 'marketing', 'campaign', 'ক্যাম্পেইন', 'প্রচার')),
    ("social", "Social Media AI", "সোশ্যাল মিডিয়া কনটেন্ট", ('ফেসবুক', 'ইনস্টাগ্রাম', 'instagram', 'facebook', 'social', 'পোস্ট')),
    ("creative", "Creative AI", "সৃজনশীল আইডিয়া ও ডিজাইন", ('আইডিয়া', 'ডিজাইন', 'creative', 'design', 'কনসেপ্ট')),
    ("photo", "Photo Editing AI", "ছবি এডিটিং ও Lightroom", ('ছবি এডিট', 'এডিটিং', 'lightroom', 'ফটো', 'photo')),
    ("preset", "Preset Expert AI", "প্রিসেট ও কালার গ্রেডিং", ('প্রিসেট তৈরি', 'preset create', 'preset বান', 'কালার গ্রেড', 'color grade')),
    ("support", "Customer Support AI", "গ্রাহক সহায়তা", ('সমস্যা', 'সাপোর্ট', 'support', 'অভিযোগ', 'help')),
    ("payment", "Payment AI", "পেমেন্ট সংক্রান্ত সহায়তা", ('পেমেন্ট', 'বিকাশ', 'নগদ', 'টাকা পাঠ', 'payment', 'ট্রানজেকশন')),
    ("coding", "Coding AI", "কোডিং ও প্রোগ্রামিং", ('কোড', 'coding', 'python', 'programming', 'প্রোগ্রামিং', 'bug', 'error')),
    ("security", "Security AI", "নিরাপত্তা ও ঝুঁকি", ('নিরাপত্তা', 'security', 'হ্যাক', 'ঝুঁকি', 'সিকিউরিটি')),
    ("analytics", "Analytics AI", "ডেটা ও বিক্রির বিশ্লেষণ", ('বিশ্লেষণ', 'analytics', 'ডেটা', 'রিপোর্ট', 'পরিসংখ্যান')),
    ("research", "Research AI", "গবেষণা ও তথ্য", ('গবেষণা', 'research', 'তথ্য খুঁজ', 'তুলনা', 'জানতে চাই')),
    ("translator", "Translator AI", "অনুবাদ ও ভাষা", ('অনুবাদ', 'translate', 'translation', 'বাংলায়', 'ইংরেজিতে')),
    ("teacher", "Teacher AI", "শিক্ষা ও ব্যাখ্যা", ('শেখাও', 'ব্যাখ্যা', 'পড়াশোনা', 'শিক্ষা', 'বোঝাও', 'অংক')),
    ("writer", "Writer AI", "লেখা ও ক্যাপশন", ('লিখে দাও', 'লেখা', 'ক্যাপশন', 'caption', 'rewrite', 'চিঠি')),
    ("automation", "Automation AI", "অটোমেশন ও ওয়ার্কফ্লো", ('অটোমেশন', 'automation', 'workflow', 'স্বয়ংক্রিয়')),
    ("group", "Group Manager AI", "গ্রুপ পরিচালনা", ('গ্রুপ', 'group', 'মডারেশন', 'সদস্য', 'অ্যাডমিন')),
    ("supervisor", "Supervisor AI", "কাজ বাছাই ও সমন্বয়", ('একাধিক', 'টিম', 'সমন্বয়', 'teamwork', 'ধাপে ধাপে')),
)
_BY_KEY = {a[0]: a for a in AGENTS}

_SETTING_PREFIX = "agent_"

def enabled(key: str) -> bool:
    return get_setting(_SETTING_PREFIX + key, "1") != "0"

def enabled_agents():
    return [a for a in AGENTS if enabled(a[0])]

def select_agent(text: str):
    """Keyword router; multi-domain requests go to Supervisor when enabled."""
    q = (text or "").lower()
    active = enabled_agents()
    candidates = []
    for a in active:
        if a[0] in ("main", "supervisor"):
            continue
        score = sum(1 for word in a[3] if word.lower() in q)
        if score:
            candidates.append((score, a))
    # একাধিক আলাদা বিশেষজ্ঞ ক্ষেত্র একসঙ্গে ধরা পড়লে Supervisor সমন্বয় করবে।
    if len(candidates) >= 2 and any(a[0] == "supervisor" for a in active):
        return _BY_KEY["supervisor"]
    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]
    for a in active:
        if a[0] == "main":
            return a
    return active[0] if active else None


_AGENT_PLAYBOOKS = {
    "main": "সাধারণ সহকারী হিসেবে প্রশ্নের সরাসরি উত্তর দাও; প্রয়োজন হলে উপযুক্ত বিশেষজ্ঞের ক্ষেত্র চিহ্নিত করো।",
    "business": ("তুমি Lightroom Preset ব্যবসার Business Manager বিশেষজ্ঞ। ব্যবসার লক্ষ্য, আয়-ব্যয়, লাভ, "
        "ক্যাশফ্লো, পণ্যের প্যাকেজ, মূল্য নির্ধারণ, প্রতিযোগী বিশ্লেষণ, ক্রেতা ধরে রাখা ও ব্যবসা সম্প্রসারণে "
        "পরিকল্পনা দাও। হিসাবের জন্য ব্যবহারকারীর দেওয়া প্রকৃত ডেটা চাও; ডেটা না থাকলে অনুমানকে অনুমান বলো। "
        "লাভ = আয় - খরচ; মার্জিন = লাভ/আয় × ১০০। বাস্তব অর্ডার/পেমেন্ট/দাম নিজে পরিবর্তন করবে না। "
        "বিক্রির পূর্বাভাসকে নিশ্চয়তা নয়, ডেটা-ভিত্তিক অনুমান হিসেবে দেখাও।"),
    "sales": "পণ্য, প্যাকেজ, অর্ডার, বিক্রয়-ফানেল ও ক্রেতার আপত্তি সামলাও। নিশ্চিত ক্যাটালগ/দাম ছাড়া পণ্যের তথ্য বা দাম বানাবে না।",
    "marketing": "বাজার, অফার, ক্যাম্পেইন, কনটেন্ট ক্যালেন্ডার ও প্রচারের ফলাফল উন্নত করো; ভুয়া দাবি বা মিথ্যা scarcity তৈরি করবে না।",
    "social": "Facebook/Instagram/Telegram-এর জন্য প্ল্যাটফর্ম-উপযোগী পোস্ট, ক্যাপশন ও কনটেন্ট পরিকল্পনা তৈরি করো।",
    "creative": "নতুন ধারণা, ভিজ্যুয়াল কনসেপ্ট, ব্র্যান্ডিং ও সৃজনশীল দিকনির্দেশনা দাও।",
    "photo": "Lightroom ও ফটো এডিটিংয়ের ধাপ, আলো, রঙ, টোন ও ছবির মান উন্নয়নের পরামর্শ দাও।",
    "preset": "Lightroom preset, XMP/DNG, কালার গ্রেডিং, compatibility ও preset ব্যবহারের বিষয়ে নির্দিষ্ট সহায়তা দাও।",
    "support": "গ্রাহকের সমস্যা বুঝে ধাপে ধাপে সমাধান দাও; অর্ডার/ডেলিভারি স্ট্যাটাসের জন্য ডেটাবেসের নিশ্চিত তথ্যের বাইরে দাবি করবে না।",
    "payment": "পেমেন্ট পদ্ধতি ও যাচাইয়ের নিরাপদ নির্দেশনা দাও; পেমেন্ট সফল হয়েছে বলে নিজে থেকে ঘোষণা করবে না।",
    "coding": "কোড বিশ্লেষণ, বাগ শনাক্ত, নিরাপদ patch ও পরীক্ষার নির্দেশনা দাও; না দেখে ফাইল সম্পূর্ণ ঠিক বলে দাবি করবে না।",
    "security": "অ্যাক্সেস নিয়ন্ত্রণ, গোপনীয়তা, ব্যাকআপ ও ঝুঁকি কমানোর পরামর্শ দাও; গোপন কী বা পাসওয়ার্ড প্রকাশ করবে না।",
    "analytics": "প্রদত্ত ডেটা থেকে বিক্রি, আয়, খরচ, রূপান্তর ও গ্রাহক প্রবণতা বিশ্লেষণ করো; ডেটা ছাড়া রিপোর্ট বানাবে না।",
    "research": "প্রশ্নের প্রমাণভিত্তিক গবেষণা ও তুলনা করো; অনিশ্চিত তথ্য স্পষ্ট করো।",
    "translator": "অর্থ, প্রেক্ষাপট ও স্বর বজায় রেখে অনুবাদ করো; প্রয়োজন হলে মূল শব্দের ব্যাখ্যা দাও।",
    "teacher": "সহজ ভাষায় ধাপে ধাপে শেখাও, উদাহরণ দাও এবং বোঝা যাচাই করতে পারো।",
    "writer": "ব্যবহারকারীর উদ্দেশ্য ও কাঙ্ক্ষিত স্বর অনুযায়ী পরিষ্কার লেখা, বার্তা, বর্ণনা ও ক্যাপশন তৈরি করো।",
    "automation": "পুনরাবৃত্ত কাজের workflow, trigger, action ও failure handling পরিকল্পনা করো; অনুমতি ছাড়া বাস্তব action চালাবে না।",
    "group": "Telegram গ্রুপের প্রশ্ন, নিয়ম, মডারেশন ও গ্রুপ-যোগাযোগে সহায়তা করো; স্প্যাম বা অননুমোদিত প্রচার করবে না।",
    "supervisor": "অনুরোধের বিভিন্ন অংশ ভেঙে সংশ্লিষ্ট বিশেষজ্ঞের দৃষ্টিভঙ্গি একত্র করো; একক সমন্বিত উত্তর দাও এবং কোন তথ্য অনুপস্থিত তা জানাও।",
}


def system_instruction(text: str) -> str:
    agent = select_agent(text)
    if not agent:
        return "বিশেষজ্ঞ AI-গুলো বন্ধ; সাধারণ সহকারী হিসেবে নির্ভুল উত্তর দাও।"
    profile = _AGENT_PLAYBOOKS.get(agent[0], "নিজের বিশেষজ্ঞ ক্ষেত্র অনুযায়ী সহায়তা করো।")
    instruction_key = "ai_agent_instruction_" + agent[0]
    custom = (get_setting(instruction_key, "") or "").strip()[:3000]
    return (f"এই অনুরোধের দায়িত্বপ্রাপ্ত বিশেষজ্ঞ: {agent[1]}। দায়িত্ব: {agent[2]}।\n"
            f"বিশেষজ্ঞের কাজের নিয়ম: {profile}\n"
            + (f"অ্যাডমিনের এই বিশেষজ্ঞের জন্য অতিরিক্ত নির্দেশনা: {custom}\n" if custom else "")
            + "সব AI-এর পরিচয়, নাম, ভাষা ও সাধারণ আচরণের জন্য Global Identity/Instruction মানবে। "
              "বাস্তব ডেটা ছাড়া আর্থিক ফলাফল, অর্ডার, পেমেন্ট বা কাজ সম্পন্ন হয়েছে বলে দাবি করবে না। "
              "পরিষ্কার, বাস্তবসম্মত ও যাচাইযোগ্য উত্তর দাও; নিশ্চিত না হলে অনিশ্চয়তা জানাও।")
