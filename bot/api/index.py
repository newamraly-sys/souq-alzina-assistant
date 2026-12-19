import os
import sys
import re
import json
import time
import hmac
import base64
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen, Request
from flask import Flask, request, jsonify
from groq import Groq
from google import genai
from google.genai import types

# === المنطق المشترك مع تطبيق Streamlit وبوت Render ===
_BOT_DIR = Path(__file__).resolve().parent.parent
if str(_BOT_DIR) not in sys.path:
    sys.path.insert(0, str(_BOT_DIR))

from shared_core import (  # noqa: E402
    DEFAULT_SHOP_WHATSAPP,
    EGYPT_TZ,
    build_live_fish_reply,
    collect_food_items,
    format_inventory_text,
    format_price,
    get_egypt_today,
    is_live_fish_intent,
    load_reference_docs,
    normalize_arabic,
    normalize_msisdn,
    parse_inventory_csv,
    prioritize_live_fish,
    select_knowledge,
    verify_meta_signature,
)
import invoice_core  # noqa: E402
from invoice_core import (  # noqa: E402
    build_gemini_http_options,
    build_invoice_unexpected_error_reply,
    check_webhook_health,
    handle_purchase_invoice,
)

app = Flask(__name__)

# نموذج الرؤية الوحيد المدعوم حالياً في Groq (Text + Images)
GROQ_VISION_MODELS = {"qwen/qwen3.8-27b"}

# ==========================================
# 1. إعدادات البيئة والمفاتيح (Environment Variables)
# ==========================================
WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN", "")
PHONE_NUMBER_ID = os.environ.get("PHONE_NUMBER_ID", "")
WHATSAPP_APP_SECRET = os.environ.get("WHATSAPP_APP_SECRET", "").strip()
VERIFY_TOKEN = os.environ.get("VERIFY_TOKEN", "").strip()
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
SHEET_CSV_URL = os.environ.get("SHEET_CSV_URL", "")
ORDER_WEBHOOK_URL = os.environ.get("ORDER_WEBHOOK_URL", "")
MAIN_SHOP_WHATSAPP = os.environ.get("MAIN_SHOP_WHATSAPP") or DEFAULT_SHOP_WHATSAPP
ADMIN_PHONE = normalize_msisdn(os.environ.get("ADMIN_PHONE") or DEFAULT_SHOP_WHATSAPP)

groq_client = Groq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None
gemini_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

# النماذج المعتمدة للرؤية والنصوص (المتاح حالياً أولاً لتقليل زمن الفحص)
VISION_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
]

TEXT_FALLBACK_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
]

PROCESSED_IDS = set()
INVENTORY_CACHE = {"ts": 0, "text": "", "items": [], "raw_csv": "", "updated_at": 0}
WORKING_GROQ_MODEL = None

# ==========================================
# 2. تحميل المراجع العلمية المحلية (References)
# ==========================================
DOCS_DICT = load_reference_docs()

# اسم مختصر مستخدم في دوال المطابقة
_norm_ar_text = normalize_arabic


# ==========================================
# 3. إدارة المخزون والمطابقة الذكية مع Google Sheets
# ==========================================
def _display_price(item):
    raw = str(item.get("raw_price") or "").strip()
    if raw:
        return raw
    numeric = item.get("price") or 0
    if numeric:
        return format_price(numeric)
    return "تواصل للسعر"


def refresh_inventory_cache(force=False):
    now = time.time()
    if not force and (now - INVENTORY_CACHE["ts"] < 30) and INVENTORY_CACHE["text"]:
        return
    if not SHEET_CSV_URL:
        INVENTORY_CACHE["text"] = "لا توجد قائمة أسعار محدثة حالياً."
        return

    try:
        sep = "&" if "?" in SHEET_CSV_URL else "?"
        bust_url = f"{SHEET_CSV_URL}{sep}_ts={int(now)}"
        req = Request(
            bust_url,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Cache-Control": "no-cache",
                "Pragma": "no-cache",
            },
        )
        with urlopen(req, timeout=8) as resp:
            content = resp.read().decode("utf-8-sig")

        items_list = parse_inventory_csv(content, today=get_egypt_today())
        INVENTORY_CACHE["items"] = items_list
        INVENTORY_CACHE["text"] = format_inventory_text(
            prioritize_live_fish(items_list), max_chars=60000
        )
        INVENTORY_CACHE["raw_csv"] = content
        INVENTORY_CACHE["ts"] = now
        INVENTORY_CACHE["updated_at"] = now
    except Exception as e:
        print("INVENTORY_FETCH_ERROR:", repr(e), flush=True)
        # نبقي آخر نسخة سليمة ونحدّث وقت المحاولة لمنع تكرار المحاولة مع كل رسالة.
        INVENTORY_CACHE["ts"] = now
        if not INVENTORY_CACHE["text"]:
            INVENTORY_CACHE["text"] = "تعذّر قراءة قائمة الأسعار مؤقتاً."


def get_compact_catalog_for_prompt(max_chars=60000):
    refresh_inventory_cache()
    items = INVENTORY_CACHE.get("items", [])
    if not items:
        return "لا توجد منتجات مسجلة في الشيت حالياً."

    entries = []
    used_chars = 0
    for it in items:
        product = it.get("product", "")
        cat = it.get("category", "عام")
        price = _display_price(it)
        status = it.get("status") or "غير محدد"
        aliases = f" | بدائل: {it['aliases']}" if it.get("aliases") else ""
        line = f"• {product} [{cat}] — السعر: {price} ج — الحالة: {status}{aliases}"
        if entries and used_chars + len(line) + 1 > max_chars:
            break
        entries.append(line)
        used_chars += len(line) + 1
    return "\n".join(entries)

def search_catalog_fallback(prompt):
    """رد مباشر مدقق من المخزون للأسماك الحية وللأسعار/التوفر، وخط دفاع عند تعطل المحركات"""
    refresh_inventory_cache()
    items = INVENTORY_CACHE.get("items", [])

    p_norm = _norm_ar_text(prompt)
    if not p_norm:
        return None

    # حارس الأسماك الحية: رد حاسم مباشر من الشيت بأي صياغة أو اسم نوع.
    if is_live_fish_intent(prompt):
        return build_live_fish_reply(items, MAIN_SHOP_WHATSAPP, prompt)

    asking_food = any(term in p_norm for term in (
        "اكل", "طعام", "غذاء", "علف"
    ))

    p_tokens = {w for w in p_norm.split() if len(w) >= 2}
    scored = []

    for it in items:
        prod_norm = _norm_ar_text(it.get("product", ""))
        aliases_norm = _norm_ar_text(it.get("aliases", ""))
        cat_norm = _norm_ar_text(it.get("category", ""))

        score = 0
        if prod_norm and prod_norm in p_norm:
            score += 10
        if aliases_norm:
            for a in aliases_norm.split(","):
                a_clean = a.strip()
                if a_clean and a_clean in p_norm:
                    score += 8

        prod_tokens = {w for w in prod_norm.split() if len(w) >= 2}
        common = p_tokens & prod_tokens
        if common:
            score += len(common) * 2

        if cat_norm and any(w in p_norm for w in cat_norm.split() if len(w) >= 3):
            score += 1

        if score > 0:
            is_avail = bool(it.get("available"))
            scored.append((1 if is_avail else 0, score, it))

    if asking_food:
        food_matches = []
        available_food = collect_food_items(items)
        for it in available_food:
            prod_norm = _norm_ar_text(it.get("product", ""))
            aliases_norm = _norm_ar_text(it.get("aliases", ""))
            if prod_norm in p_norm or aliases_norm and aliases_norm in p_norm:
                food_matches.append(it)
        if not food_matches:
            # سؤال عام عن الطعام: اعرض الأطعمة المتوفرة بدل تفويت السؤال للنموذج.
            food_matches = available_food
        if food_matches:
            reply_lines = ["أهلاً بك في محل «سوق الزينة» 🐠\nأطعمة الأسماك المتوفرة المطابقة للسؤال:"]
            for m in food_matches[:10]:
                reply_lines.append(
                    f"▫️ *{m['product']}* — السعر: *{_display_price(m)} ج* — الحالة: *{m.get('status') or 'متوفر'}*"
                )
            return "\n".join(reply_lines)

    if not scored:
        return None

    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    top_matches = [x[2] for x in scored[:5]]

    reply_lines = ["أهلاً بك في محل «سوق الزينة» 🐠\nإليك أحدث بيانات الأصناف المطابقة من القائمة:"]
    for m in top_matches:
        status_val = m.get("status") or "غير محدد"
        price_val = _display_price(m)
        reply_lines.append(f"▫️ *{m['product']}* ({m.get('category', 'عام')})\n   السعر: *{price_val} ج* | الحالة: *{status_val}*")
        if m.get("specs"):
            reply_lines.append(f"   ℹ️ المواصفات: {m['specs'][:120]}")

    reply_lines.append(f"\nللحجز أو الاستفسار المباشر، يسعدنا تواصلك مع إدارة المحل:\nhttps://wa.me/{MAIN_SHOP_WHATSAPP}")
    return "\n".join(reply_lines)


def get_direct_drive_url(drive_url):
    url = (drive_url or "").strip()
    if not url:
        return ""
    m = re.search(r'/d/([a-zA-Z0-9_-]+)', url) or re.search(r'[?&]id=([a-zA-Z0-9_-]+)', url)
    if m:
        return f"https://lh3.googleusercontent.com/d/{m.group(1)}"
    return url

def get_active_groq_models(img_bytes=False):
    global WORKING_GROQ_MODEL
    if not groq_client:
        return []
    if not img_bytes and WORKING_GROQ_MODEL:
        return [WORKING_GROQ_MODEL]

    fallback_text = ["llama-3.3-70b-versatile", "openai/gpt-oss-120b", "llama-3.1-8b-instant"]
    fallback_vision = ["qwen/qwen3.8-27b"]

    try:
        all_models = [m.id for m in groq_client.models.list().data]
        skip = ("whisper", "tts", "guard", "embed", "playai", "orpheus", "moderation")
        chat_models = [m for m in all_models if not any(s in m.lower() for s in skip)]
        if not chat_models:
            return fallback_vision if img_bytes else fallback_text

        if img_bytes:
            vision = [m for m in chat_models if m.casefold() in GROQ_VISION_MODELS]
            return vision[:3] if vision else fallback_vision

        preferred = [m for m in chat_models if any(k in m.lower() for k in ("llama-3.3-70b", "llama-3.1-8b", "llama", "qwen"))]
        ordered = preferred + [m for m in chat_models if m not in preferred]
        return ordered[:4] if ordered else fallback_text
    except Exception as e:
        print("GROQ_LIST_ERROR:", repr(e), flush=True)
        return fallback_vision if img_bytes else fallback_text

def select_relevant_knowledge(user_query, max_chars=3000):
    return select_knowledge(DOCS_DICT, user_query, max_chars=max_chars)

def build_system_prompt(knowledge_text):
    refresh_inventory_cache()
    inv_text = INVENTORY_CACHE.get("text", "")
    
    # 1. سحب وتجميع الأسماء البديلة والمرادفات المسجلة في الشيت تلقائياً
    learned_aliases = []
    items = INVENTORY_CACHE.get("items", [])
    for it in items:
        if it.get("aliases"):
            learned_aliases.append(f"• الصنف [{it['product']}] يُطلَب أيضاً بـ: ({it['aliases']})")
    
    aliases_context = "\n".join(learned_aliases[:45])

    # 2. توجيه الذكاء الاصطناعي للاعتماد على مرادفات وقاموس الشيت
    return f"""
قواعد «البيع بالأفكار» والمنفعة والتوجيه:
- شخّص وضع العميل أولاً (مبتدئ، أو مطوّر/صاحب وضع قائم، أو صاحب استفسار/مشكلة) دون إثقاله بالأسئلة.
- طمئن المبتدئ ببساطة البداية، وأشعره أنك معه في أي وقت لأي استفسار أو متابعة حتى تنجح تجربته بإذن الله، مع توجيهه للإدارة في الأمور التجارية/الطلبات أو للطبيب البيطري/المختص في الحالات الحرجة.
- حدّد الأساسيات الكافية للمرحلة الأولى، وطمئنه أن الاكتفاء بها كافٍ تماماً الآن؛ وهذا لا يعني الصدّ عن الزيادة أو التطوير، بل وضّح له الخيارات الطوعية وفوائدها بأمانة إذا رغب في زيادة الكفاءة أو الراحة أو الشكل الآن أو لاحقاً والقرار له.
- افترض «الصفر المعرفي» واشرح الخطوات والتنبيهات البسيطة بلغة لطيفة وغير منفرة، وقدّم المنفعة الصادقة دون ضغط بيعي.
- القطط: لا نبيع القطط، ولكن تتوفر قطط للتبني لمن يرغب في رعايتها مع إمكانية الاستفسار عن المتاح حالياً، وتتوفر كافة مستلزماتها بأفضل جودة وسعر.
- الكلاب: لا نبيع الكلاب حالياً، ولكن تتوفر كافة مستلزماتها بأفضل جودة وسعر.
أنت المساعد الذكي لمحل «سوق الزينة». مرجعيتك المطلقة الأولى هي جدول بيانات الشيت وقاموس المحل الموضحين أدناه.

قواعد «البيع بالأفكار» والمنفعة والتوجيه:
- شخّص وضع العميل أولاً (مبتدئ، أو مطوّر/صاحب وضع قائم، أو صاحب استفسار/مشكلة) دون إثقاله بالأسئلة.
- طمئن المبتدئ ببساطة البداية، وأشعره أنك معه في أي وقت لأي استفسار أو متابعة حتى تنجح تجربته بإذن الله، مع توجيهه للإدارة في الأمور التجارية/الطلبات أو للطبيب البيطري/المختص في الحالات الحرجة.
- حدّد الأساسيات الكافية للمرحلة الأولى، وطمئنه أن الاكتفاء بها كافٍ تماماً الآن؛ وهذا لا يعني الصدّ عن الزيادة أو التطوير، بل وضّح له الخيارات الطوعية وفوائدها بأمانة إذا رغب في زيادة الكفاءة أو الراحة أو الشكل الآن أو لاحقاً والقرار له.
- افترض «الصفر المعرفي» واشرح الخطوات والتنبيهات البسيطة بلغة لطيفة وغير منفرة، وقدّم المنفعة الصادقة دون ضغط بيعي.
- القطط: لا نبيع القطط، ولكن تتوفر قطط للتبني لمن يرغب في رعايتها مع إمكانية الاستفسار عن المتاح حالياً، وتتوفر كافة مستلزماتها بأفضل جودة وسعر.
- الكلاب: لا نبيع الكلاب حالياً، ولكن تتوفر كافة مستلزماتها بأفضل جودة وسعر.
- الأسماك الحية: المحل متخصص في بيع أسماك الزينة الحية وفق جدول المخزون والشيت. أي سؤال عن أسماك حية بأي لفظ أو اسم نوع يُجاب من قائمة الأسعار/الشيت. لا تستنتج من قواعد القطط أو الكلاب أن الأسماك غير متاحة، ولا تصرّح أبداً بأن المحل غير متخصص في الأسماك الحية أو لا يوفّرها. إذا لم تظهر الأسماك في قائمة الأسعار أو لم تكن القائمة متاحة، لا تستنتج عدم التوفر؛ وضّح أن التوفر اليومي يتأكد من الإدارة عبر الرابط.

قواعد فهم مصطلحات السوق (المعتمدة بالشيت):
1. كلمة «دراي» أو «دراي فود»: تعني طعام قطط أو كلاب مجفف فقط، ولا تعني رمل أو تواليت.
2. كلمة «كنز» أو «ظرف» أو «معلبات»: تعني طعام رطب (ويت فود).
3. استعن بجدول المرادفات المتعلمة من الشيت أدناه لمعرفة نية العميل عند استخدام أسماء عامية:
{aliases_context}

القواعد السلوكية:
- أجب بترحيب لطيف وإيجاز يناسب واتساب مستنداً لقائمة الأسعار الرسمية.
- إذا سأل العميل عن صنف مستخدماً اسماً عامياً أو بديلاً، طابقه مع المنتج الرسمي واعرض سعره وحالته.
- إذا لم يتوفر الصنف، اقترح أقرب بديل متوفر، ثم أرفق رابط إدارة المحل: https://wa.me/{MAIN_SHOP_WHATSAPP}

--- قائمة المخزون والأسعار الحية من الشيت ---
{inv_text}

--- مراجع علمية استرشادية ---
{knowledge_text}
"""

def generate_ai_reply(prompt, img_bytes=None, img_mime=None):
    global WORKING_GROQ_MODEL

    # إجابة مباشرة ومدققة للأسماك الحية، وللأسعار/التوفر عند سؤال مباشر عن المخزون؛
    # لا يعتمد الرد عليها على تفسير النموذج، ولا تُختطف بها أسئلة الرعاية/الأمراض/الصور.
    if not img_bytes:
        p_norm = _norm_ar_text(prompt)
        is_fish_question = is_live_fish_intent(prompt)
        is_catalog_question = any(
            term in p_norm
            for term in (
                "سعر", "اسعار", "بكام", "بكم", "كام", "ثمن", "متوفر",
                "توفر", "متاح", "موجود", "عندكم", "عندك", "تبيع", "بتبيع",
                "للبيع", "قائمه", "قائمة", "انواع", "اصناف", "منتجات", "مواصفات",
            )
        ) and not any(
            term in p_norm
            for term in (
                "علاج", "مرض", "مريض", "اعراض", "كيف", "ازاي", "طريقه", "ينفع",
                "يعيش", "تعيش", "توافق", "تشخيص", "صوت", "عطل", "مشكله",
                "تسريب", "بيصوت", "بتنقط", "مبيفتحش", "تنظيف",
            )
        )
        if is_fish_question or is_catalog_question:
            fallback_catalog = search_catalog_fallback(prompt)
            if fallback_catalog:
                return fallback_catalog

    kb = select_relevant_knowledge(prompt + (" صورة تشخيص" if img_bytes else ""), max_chars=3500)
    sys_prompt = build_system_prompt(kb)

    # 1. التجربة الأولى: محرك Groq السريع
    if groq_client:
        models = get_active_groq_models(bool(img_bytes))
        for m in models:
            try:
                if img_bytes:
                    b64 = base64.b64encode(img_bytes).decode("utf-8")
                    user_content = [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{img_mime or 'image/jpeg'};base64,{b64}"}
                        }
                    ]
                else:
                    user_content = prompt

                resp = groq_client.chat.completions.create(
                    model=m,
                    messages=[
                        {"role": "system", "content": sys_prompt},
                        {"role": "user", "content": user_content}
                    ],
                    temperature=0.3,
                    max_tokens=800,
                    timeout=5.0
                )
                if resp.choices and resp.choices[0].message.content:
                    if not img_bytes:
                        WORKING_GROQ_MODEL = m
                    print(f"GROQ_SUCCESS: {m}", flush=True)
                    return resp.choices[0].message.content.strip()
            except Exception as e:
                if not img_bytes and WORKING_GROQ_MODEL == m:
                    WORKING_GROQ_MODEL = None
                print(f"GROQ_FAIL ({m}):", repr(e), flush=True)
                continue

    # 2. خط الدفاع الثاني: محرك Gemini
    if gemini_client:
        candidate_models = VISION_MODELS if img_bytes else TEXT_FALLBACK_MODELS
        for m in candidate_models:
            try:
                parts = [types.Part.from_text(text=prompt)]
                if img_bytes:
                    parts.append(types.Part.from_bytes(data=img_bytes, mime_type=img_mime or "image/jpeg"))

                gemini_cfg_kwargs = {
                    "system_instruction": sys_prompt,
                    "temperature": 0.3,
                    "max_output_tokens": 800,
                }
                http_opts = build_gemini_http_options(12, attempts=1)
                if http_opts is not None:
                    gemini_cfg_kwargs["http_options"] = http_opts
                resp = gemini_client.models.generate_content(
                    model=m,
                    contents=[types.Content(role="user", parts=parts)],
                    config=types.GenerateContentConfig(**gemini_cfg_kwargs)
                )
                if resp.text:
                    print(f"GEMINI_SUCCESS: {m}", flush=True)
                    return resp.text.strip()
            except Exception as e:
                print(f"GEMINI_FAIL ({m}):", repr(e), flush=True)
                continue

    # 3. خط الأمان التلقائي: استخراج الرد من المخزون مباشرة إذا تعطلت المحركات
    fallback_catalog = search_catalog_fallback(prompt)
    if fallback_catalog:
        return fallback_catalog

    # 4. رسالة الطوارئ عند انقطاع الاتصال التام
    return f"أهلاً بك في محل سوق الزينة 🐠\nيسعدنا تواصلك مع إدارة المحل مباشرة لإفادتك فوراً:\nhttps://wa.me/{MAIN_SHOP_WHATSAPP}"

def parse_invoice_image(img_bytes, img_mime="image/jpeg"):
    """توافق خلفي: قراءة الفاتورة عبر وحدة invoice_core المشتركة."""
    return invoice_core.parse_invoice_image(
        img_bytes,
        img_mime,
        gemini_client=gemini_client,
        catalog_context=get_compact_catalog_for_prompt(),
        vision_models=VISION_MODELS,
    )


def forward_invoice_to_apps_script(invoice_data, img_bytes, img_mime="image/jpeg"):
    """توافق خلفي: إرجاع (ok, message) بعد الترحيل عبر وحدة invoice_core."""
    result = invoice_core.forward_invoice_to_apps_script(
        invoice_data,
        img_bytes,
        img_mime,
        webhook_url=ORDER_WEBHOOK_URL,
    )
    return bool(result.get("ok")), result.get("message") or result.get("raw") or ""


def format_invoice_summary(inv, forward_result=None):
    """توافق خلفي: صياغة ملخص الفاتورة عبر وحدة invoice_core."""
    return invoice_core.format_invoice_summary(inv, forward_result)


def send_whatsapp_text(to_number, text):
    recipient = str(to_number or "").strip()
    body = (text or "").strip()
    if not WHATSAPP_TOKEN or not PHONE_NUMBER_ID or not recipient or not body:
        return
    url = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"
    payload = json.dumps({
        "messaging_product": "whatsapp",
        "to": recipient,
        "type": "text",
        "text": {"body": body[:4000]}
    }).encode("utf-8")
    req = Request(
        url,
        data=payload,
        headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}", "Content-Type": "application/json"},
        method="POST"
    )
    try:
        with urlopen(req, timeout=10) as resp:
            resp.read()
    except Exception as e:
        detail = ""
        if hasattr(e, "read"):
            try:
                detail = e.read().decode("utf-8", errors="replace")
            except Exception:
                detail = ""
        print("WA_SEND_ERROR:", repr(e), detail, flush=True)

def send_whatsapp_image(to_number, image_url, caption=""):
    recipient = str(to_number or "").strip()
    img_link = str(image_url or "").strip()
    if not WHATSAPP_TOKEN or not PHONE_NUMBER_ID or not recipient or not img_link:
        return
    if not img_link.startswith(("http://", "https://")):
        print("WA_IMAGE_SEND_ERROR: invalid image_url", img_link, flush=True)
        return

    image_payload = {"link": img_link}
    caption_clean = (caption or "").strip()
    if caption_clean:
        image_payload["caption"] = caption_clean[:1000]

    url = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"
    payload = json.dumps({
        "messaging_product": "whatsapp",
        "to": recipient,
        "type": "image",
        "image": image_payload
    }).encode("utf-8")
    req = Request(
        url,
        data=payload,
        headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}", "Content-Type": "application/json"},
        method="POST"
    )
    try:
        with urlopen(req, timeout=10) as resp:
            resp.read()
    except Exception as e:
        detail = ""
        if hasattr(e, "read"):
            try:
                detail = e.read().decode("utf-8", errors="replace")
            except Exception:
                detail = ""
        print("WA_IMAGE_SEND_ERROR:", repr(e), detail, flush=True)

def download_whatsapp_image(media_id):
    mid = str(media_id or "").strip()
    if not WHATSAPP_TOKEN or not mid:
        return None, None
    try:
        meta_url = f"https://graph.facebook.com/v21.0/{mid}"
        req = Request(meta_url, headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"})
        with urlopen(req, timeout=8) as resp:
            media_info = json.loads(resp.read().decode("utf-8"))

        img_url = (media_info.get("url") or "").strip()
        if not img_url:
            print("DOWNLOAD_IMAGE_ERROR: missing url in media_info", media_info, flush=True)
            return None, None

        raw_mime = media_info.get("mime_type") or "image/jpeg"
        mime_type = raw_mime.split(";")[0].strip() or "image/jpeg"

        img_req = Request(img_url, headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"})
        with urlopen(img_req, timeout=12) as img_resp:
            return img_resp.read(), mime_type
    except Exception as e:
        print("DOWNLOAD_IMAGE_ERROR:", repr(e), flush=True)
        return None, None

def log_question_to_sheet(question_text, has_image=False):
    clean_q = (question_text or "").strip()
    if not ORDER_WEBHOOK_URL or not clean_q:
        return
    formatted_q = clean_q if clean_q.startswith("[واتساب]") else f"[واتساب] {clean_q[:450]}"
    try:
        payload = json.dumps({
            "type": "question",
            "category": "استفسار واتساب",
            "question": formatted_q,
            "has_image": bool(has_image)
        }).encode("utf-8")
        req = Request(
            ORDER_WEBHOOK_URL,
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
            method="POST"
        )
        with urlopen(req, timeout=5) as resp:
            resp.read()
    except Exception as e:
        print("LOG_QUESTION_ERROR:", repr(e), flush=True)
def run_self_diagnostics():
    """فحص شامل وسريع لحالة المحركات والشيت"""
    report = ["🔍 *تقرير الفحص الذاتي للنظام (100% Free):*"]

    # 1. فحص الشيت
    if not SHEET_CSV_URL:
        report.append("❌ *جدول المخزون (Sheets):* رابط SHEET_CSV_URL غير مضبوط.")
    else:
        try:
            refresh_inventory_cache(force=True)
            items_count = len(INVENTORY_CACHE.get("items", []))
            if items_count:
                updated_at = INVENTORY_CACHE.get("updated_at") or 0
                updated_str = (
                    datetime.fromtimestamp(updated_at, EGYPT_TZ).strftime("%Y-%m-%d %H:%M")
                    if updated_at
                    else "غير معروف"
                )
                report.append(
                    f"✅ *جدول المخزون (Sheets):* متصل ({items_count} صنف مسجل — "
                    f"آخر تحديث: {updated_str} بتوقيت القاهرة)."
                )
            else:
                report.append(
                    "⚠️ *جدول المخزون (Sheets):* تم الاتصال لكن لم تُقرأ أصناف؛ "
                    "راجع الرابط والتبويب."
                )
        except Exception as e:
            report.append(f"❌ *جدول المخزون (Sheets):* خطأ ({str(e)[:50]}).")

    # 2. فحص Groq
    if groq_client:
        try:
            models = get_active_groq_models(False)
            if not models:
                report.append("⚠️ *محرك Groq المجاني:* لا توجد نماذج متاحة حالياً.")
            else:
                m = models[0]
                groq_client.chat.completions.create(
                    model=m,
                    messages=[{"role": "user", "content": "ping"}],
                    max_tokens=5,
                    timeout=4.0
                )
                report.append(f"✅ *محرك Groq المجاني:* يعمل بنجاح ({m}).")
        except Exception as e:
            report.append(f"⚠️ *محرك Groq المجاني:* تعثر ({str(e)[:50]}).")
    else:
        report.append("❌ *محرك Groq:* المفتاح غير مسجل.")

    # 3. فحص Gemini
    if gemini_client:
        gemini_models = globals().get("TEXT_FALLBACK_MODELS") or ["gemini-3.8-flash"]
        gemini_ok_model = None
        gemini_last_err = ""
        for gemini_model in gemini_models:
            try:
                diag_cfg_kwargs = {"max_output_tokens": 5}
                http_opts = build_gemini_http_options(10, attempts=1)
                if http_opts is not None:
                    diag_cfg_kwargs["http_options"] = http_opts
                gemini_client.models.generate_content(
                    model=gemini_model,
                    contents="ping",
                    config=types.GenerateContentConfig(**diag_cfg_kwargs)
                )
                gemini_ok_model = gemini_model
                break
            except Exception as e:
                gemini_last_err = str(e) or type(e).__name__
                print(f"GEMINI_DIAG_FAIL ({gemini_model}):", repr(e), flush=True)
        if gemini_ok_model:
            report.append(f"✅ *محرك Gemini المجاني:* يعمل بنجاح ({gemini_ok_model}).")
        else:
            report.append(
                f"⚠️ *محرك Gemini المجاني:* تعثر مؤقتاً ({gemini_last_err[:60]})."
            )
    else:
        report.append("❌ *محرك Gemini:* المفتاح غير مسجل.")

    # 4. فحص ويب هوك الشيت (Apps Script)
    if ORDER_WEBHOOK_URL:
        health = check_webhook_health(ORDER_WEBHOOK_URL)
        if health.get("ok"):
            report.append(f"✅ *ويب هوك الشيت (ORDER_WEBHOOK_URL):* {health.get('message')}")
        else:
            report.append(
                f"❌ *ويب هوك الشيت (ORDER_WEBHOOK_URL):* {str(health.get('message'))[:140]}"
            )
    else:
        report.append("❌ *ويب هوك الشيت (ORDER_WEBHOOK_URL):* غير مضبوط.")

    admin_num = globals().get("ADMIN_PHONE") or "غير محدد"
    report.append(f"\n📱 *رقم المدير المعتمد:* {admin_num}")
    if not globals().get("ADMIN_PHONE"):
        report.append("⚠️ *ADMIN_PHONE:* غير مضبوط؛ صور الفواتير من المدير لن تُرحَّل.")
    report.append("🚀 النظام مهيأ للعمل المجاني الدائم وتجاوز أي أعطال تلقائياً.")
    return "\n".join(report)
# ==========================================
# 7. مسار استقبال الـ Webhook (Vercel Serverless)
# ==========================================
@app.route("/", defaults={"path": ""}, methods=["GET", "POST"])
@app.route("/<path:path>", methods=["GET", "POST"])
def catch_all(path):
    request_started = time.monotonic()
    # تحقق الربط الأولي من Meta (GET)
    if request.method == "GET":
        mode = request.args.get("hub.mode")
        token = request.args.get("hub.verify_token") or ""
        challenge = request.args.get("hub.challenge")
        if mode == "subscribe":
            if VERIFY_TOKEN and hmac.compare_digest(token, VERIFY_TOKEN):
                return challenge or "", 200
            return "Forbidden", 403
        return "Al-Hamd Souq Alzina WhatsApp Bot is running (100% Free Tier).", 200

    # التحقق من توقيع Meta قبل معالجة أي طلب (POST)
    raw_body = request.get_data()
    signature = request.headers.get("X-Hub-Signature-256", "")
    if not verify_meta_signature(raw_body, signature, WHATSAPP_APP_SECRET):
        print("WEBHOOK_SIGNATURE_REJECTED", flush=True)
        return jsonify({"error": "invalid signature"}), 403

    try:
        data = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except (ValueError, UnicodeDecodeError):
        return jsonify({"error": "invalid payload"}), 400
    if not isinstance(data, dict):
        return jsonify({"error": "invalid payload"}), 400

    clean_admin = normalize_msisdn(globals().get("ADMIN_PHONE") or "")

    try:
        for entry in data.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                for msg in value.get("messages", []):
                    msg_id = msg.get("id")
                    if not msg_id or msg_id in PROCESSED_IDS:
                        continue
                    PROCESSED_IDS.add(msg_id)
                    if len(PROCESSED_IDS) > 500:
                        recent_ids = list(PROCESSED_IDS)[-200:]
                        PROCESSED_IDS.clear()
                        PROCESSED_IDS.update(recent_ids)

                    sender = str(msg.get("from", "")).strip()
                    msg_type = msg.get("type")
                    is_admin = bool(clean_admin) and normalize_msisdn(sender) == clean_admin

                    # 1. معالجة الرسائل النصية
                    if msg_type == "text":
                        text = (msg.get("text") or {}).get("body", "").strip()
                        if not text:
                            continue

                        # أمر الفحص السريع (للمدير فقط)
                        if _norm_ar_text(text) in ("/فحص", "فحص", "تقرير الفحص"):
                            if not is_admin:
                                # تعامل معها كرسالة عادية لغير المدير دون إظهار بيانات الفحص
                                reply = generate_ai_reply(text)
                                send_whatsapp_text(sender, reply)
                                log_question_to_sheet(text, has_image=False)
                                continue
                            diag_report = run_self_diagnostics()
                            send_whatsapp_text(sender, diag_report)
                            continue

                        # رد الذكاء الاصطناعي مع خط الأمان
                        reply = generate_ai_reply(text)
                        send_whatsapp_text(sender, reply)
                        log_question_to_sheet(text, has_image=False)

                    # 2. معالجة الصور (فواتير المدير أو تشخيص العميل)
                    elif msg_type == "image":
                        img_obj = msg.get("image") or {}
                        media_id = img_obj.get("id")
                        caption = (img_obj.get("caption") or "").strip()

                        if not media_id:
                            continue

                        img_bytes, img_mime = download_whatsapp_image(media_id)
                        if not img_bytes:
                            send_whatsapp_text(
                                sender,
                                "تعذر تحميل الصورة من خوادم واتساب، يرجى إعادة إرسالها."
                            )
                            continue

                        # إذا كان المرسل هو المدير (ولم يبدأ التعليق بـ "تشخيص") -> فحص الفاتورة وترحيلها
                        if is_admin and not _norm_ar_text(caption).startswith("تشخيص"):
                            send_whatsapp_text(
                                sender,
                                "⏳ جاري فحص الفاتورة بدقة عبر محرك الرؤية المجاني..."
                            )
                            try:
                                result = handle_purchase_invoice(
                                    img_bytes,
                                    img_mime,
                                    gemini_client=gemini_client,
                                    webhook_url=ORDER_WEBHOOK_URL,
                                    catalog_context=get_compact_catalog_for_prompt(),
                                    vision_models=VISION_MODELS,
                                    deadline=request_started + 46.0,
                                )
                                invoice_json = result.get("invoice") or {}
                                if invoice_json:
                                    print(
                                        "PARSED_INVOICE_ITEMS_COUNT:",
                                        len(invoice_json.get("items") or []),
                                        "ITEMS:",
                                        invoice_json.get("items"),
                                        flush=True,
                                    )
                                fwd_info = result.get("forward") or {}
                                if fwd_info:
                                    print(
                                        "APPS_SCRIPT_FWD_RES:",
                                        fwd_info.get("ok"),
                                        fwd_info.get("message"),
                                        flush=True,
                                    )
                                reply_text = (
                                    result.get("reply")
                                    or "تعذرت معالجة الفاتورة."
                                )
                            except Exception as inv_err:
                                print(
                                    "INVOICE_PROCESSING_ERROR:",
                                    repr(inv_err),
                                    flush=True,
                                )
                                reply_text = build_invoice_unexpected_error_reply(
                                    inv_err
                                )
                            send_whatsapp_text(sender, reply_text)
                            print(
                                "INVOICE_TOTAL_SECONDS:",
                                round(time.monotonic() - request_started, 2),
                                flush=True,
                            )
                        else:
                            # تشخيص سمكة أو استفسار عميل مصحوب بصورة
                            diag_prompt = (
                                caption
                                or "افحص هذه الصورة: ما المشكلة أو نوع السمكة الظاهرة وما النصيحة السريعة؟"
                            )
                            reply = generate_ai_reply(diag_prompt, img_bytes, img_mime)
                            send_whatsapp_text(sender, reply)
                            log_question_to_sheet(diag_prompt, has_image=True)

    except Exception as e:
        print("WEBHOOK_PROCESSING_ERROR:", repr(e), flush=True)

    return jsonify({"status": "ok"}), 200
