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
    INVENTORY_PROMPT_MAX_CHARS,
    build_care_guard_reply,
    build_food_reply,
    build_live_bird_reply,
    build_live_fish_reply,
    build_no_sale_animal_reply,
    build_product_features_reply,
    build_prompt_inventory_text,
    build_scoped_catalog_reply,
    build_setup_guard_reply,
    format_inventory_text,
    format_price,
    format_product_image_caption,
    get_egypt_today,
    get_unclassified_aquarium_report,
    is_food_query_intent,
    is_live_bird_intent,
    is_live_fish_intent,
    is_no_sale_animal_intent,
    normalize_arabic,
    normalize_msisdn,
    parse_inventory_csv,
    plan_product_image_send,
    PRODUCT_IMAGE_SEND_BUDGET_SECONDS,
    prioritize_live_fish,
    resolve_catalog_scope,
    safe_error_summary,
    select_items_for_scope,
    send_whatsapp_image_cloud,
    verify_meta_signature,
)
# استيراد صريح حتى تُضمَّن وحدتا فهم النطاق وبناء التجهيزة في حزمة دالة Vercel
# (shared_core يستوردهما محلياً وقت التشغيل لتفادي الاستيراد الدائري).
import catalog_scope  # noqa: E402,F401
import setup_builder  # noqa: E402,F401
from knowledge_engine import build_knowledge_prompt  # noqa: E402
from assistant_policy import (  # noqa: E402
    build_conversation_context,
    build_system_prompt as build_policy_system_prompt,
    sanitize_reply_prices,
)
from conversation_store import (  # noqa: E402
    DEFAULT_MAX_MESSAGES,
    DEFAULT_MODEL_HISTORY_MAX_CHARS,
    DEFAULT_MODEL_HISTORY_MESSAGE_CHARS,
    DEFAULT_MODEL_HISTORY_MESSAGES,
    DEFAULT_MODEL_HISTORY_MIN_MESSAGES,
    get_conversation_store,
    make_chat_key,
    select_recent_messages,
)
import invoice_core  # noqa: E402
from invoice_core import (  # noqa: E402
    build_gemini_http_options,
    build_invoice_unexpected_error_reply,
    build_product_info_unexpected_error_reply,
    check_webhook_health,
    handle_product_info_draft,
    handle_purchase_invoice,
    parse_product_info_caption,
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
LAST_PRODUCT_IMAGE_BY_SENDER = {}

# ==========================================
# 2. قاعدة المعرفة المعتمدة
# ==========================================
# تُحمَّل ديناميكياً عبر knowledge_engine من bot/knowledge/manifest.json
# (لا تُقرأ ملفات TXT قديمة من الجذر).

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
        print("INVENTORY_FETCH_ERROR:", safe_error_summary(e), flush=True)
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

def get_direct_guard_reply(prompt, items, history=None):
    """ردود مباشرة مدققة من الشيت (الأسماك/الطيور الحية، الطعام، الحيوانات غير المباعة حية،
    والردود المحددة النطاق للتوفر/السعر مثل «أحواض للسمك» و«ديكور للحوض»)."""
    if not prompt:
        return None
    # رفيق الرعاية بعد الشراء أولاً (حتمي، ولا يخترق أسئلة التوفر/السعر).
    care_reply = build_care_guard_reply(
        items, MAIN_SHOP_WHATSAPP, prompt, history=history
    )
    if care_reply:
        return care_reply
    if is_live_fish_intent(prompt):
        return build_live_fish_reply(items, MAIN_SHOP_WHATSAPP, prompt, history=history)
    if is_live_bird_intent(prompt):
        return build_live_bird_reply(items, MAIN_SHOP_WHATSAPP, prompt, history=history)
    if is_food_query_intent(prompt):
        return build_food_reply(items, MAIN_SHOP_WHATSAPP, prompt, history=history)
    if is_no_sale_animal_intent(prompt):
        return build_no_sale_animal_reply(items, MAIN_SHOP_WHATSAPP, prompt, history=history)
    setup_reply = build_setup_guard_reply(
        items, MAIN_SHOP_WHATSAPP, prompt, history=history
    )
    if setup_reply:
        return setup_reply
    features_reply = build_product_features_reply(
        items, MAIN_SHOP_WHATSAPP, prompt, history=history
    )
    if features_reply:
        return features_reply
    scoped_reply = build_scoped_catalog_reply(
        items, MAIN_SHOP_WHATSAPP, prompt, history=history
    )
    if scoped_reply:
        return scoped_reply
    return None


def search_catalog_fallback(prompt, history=None):
    """رد مباشر مدقق من المخزون للأسماك الحية وللأسعار/التوفر، وخط دفاع عند تعطل المحركات"""
    refresh_inventory_cache()
    items = INVENTORY_CACHE.get("items", [])

    p_norm = _norm_ar_text(prompt)
    if not p_norm:
        return None

    guard_reply = get_direct_guard_reply(prompt, items, history=history)
    if guard_reply:
        return guard_reply

    scope = resolve_catalog_scope(prompt, history=history)
    scope_allowed_ids = None
    if (
        scope is not None
        and scope.facets
        and not scope.is_advice
        and not scope.general_catalog
    ):
        scoped_items = select_items_for_scope(items, scope, prompt)
        if not scoped_items:
            return None
        scope_allowed_ids = {id(it) for it in scoped_items}

    p_tokens = {w for w in p_norm.split() if len(w) >= 2}
    scored = []

    for it in items:
        if scope_allowed_ids is not None and id(it) not in scope_allowed_ids:
            continue
        prod_norm = _norm_ar_text(it.get("product", ""))
        aliases_norm = _norm_ar_text(it.get("aliases", ""))
        cat_norm = _norm_ar_text(it.get("category", ""))

        score = 0
        if prod_norm and prod_norm in p_norm:
            score += 10
        if aliases_norm:
            for a in re.split(r"[,،;؛\n]+", str(it.get("aliases") or "")):
                a_clean = _norm_ar_text(a.strip())
                if a_clean and len(a_clean) >= 3 and a_clean in p_norm:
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

def send_product_image_for_query(sender, prompt, history=None, assistant_reply=""):
    """إرسال صور المنتج المطابق من أعمدة «رابط الصورة» إن وُجدت وكانت متاحة.

    يدعم تعدد الصور: يرسل أول 3 صور عند السؤال عن المنتج أو المتابعة مثل
    «عايز الصورة»، ثم يرسل الباقي عند طلب «صور تانية / باقي الصور»، مع
    الاعتماد على سجل المحادثة وآخر منتج مذكور لنفس المرسل.
    """
    try:
        refresh_inventory_cache()
        items = INVENTORY_CACHE.get("items") or []
        cache_key = make_chat_key("last_product", sender)
        fallback_item = LAST_PRODUCT_IMAGE_BY_SENDER.get(cache_key)
        plan = plan_product_image_send(
            prompt,
            items,
            history=history,
            assistant_reply=assistant_reply,
            fallback_item=fallback_item,
        )
        if not plan:
            return
        item = plan.get("item") or {}
        if len(LAST_PRODUCT_IMAGE_BY_SENDER) > 1000:
            LAST_PRODUCT_IMAGE_BY_SENDER.clear()
        LAST_PRODUCT_IMAGE_BY_SENDER[cache_key] = item

        images = plan.get("images") or []
        total = int(plan.get("total_images") or len(images))
        start_index = int(plan.get("start_index") or 1)
        if not images:
            if plan.get("more_requested") and WHATSAPP_TOKEN and PHONE_NUMBER_ID:
                send_whatsapp_text(
                    sender,
                    f"مفيش صور إضافية متاحة للمنتج «{item.get('product', '').strip()}» حالياً.",
                )
            return

        started_at = time.monotonic()
        sent_count = 0
        for offset, image_url in enumerate(images):
            if (
                offset
                and time.monotonic() - started_at > PRODUCT_IMAGE_SEND_BUDGET_SECONDS
            ):
                print("WA_PRODUCT_IMAGE_SKIPPED: time budget", flush=True)
                break
            caption = format_product_image_caption(
                item, index=start_index + offset, total=total
            )
            if send_whatsapp_image(sender, image_url, caption=caption):
                sent_count += 1
        if not sent_count and WHATSAPP_TOKEN and PHONE_NUMBER_ID:
            send_whatsapp_text(
                sender,
                f"صور {item.get('product', '').strip()}:\n"
                + "\n".join(images),
            )
    except Exception as e:
        print("WA_PRODUCT_IMAGE_ERROR:", safe_error_summary(e), flush=True)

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

        priority = (
            "llama-3.3-70b-versatile",
            "gpt-oss-120b",
            "gpt-oss",
            "llama-3.1-8b-instant",
            "llama-3.3",
            "llama",
            "qwen",
            "kimi",
            "deepseek",
            "gemma",
            "mistral",
        )

        def sort_key(model_id):
            model_lower = model_id.casefold()
            for index, keyword in enumerate(priority):
                if keyword in model_lower:
                    return index, model_lower
            return len(priority), model_lower

        ordered = sorted(chat_models, key=sort_key)
        return ordered[:4] if ordered else fallback_text
    except Exception as e:
        print("GROQ_LIST_ERROR:", safe_error_summary(e), flush=True)
        return fallback_vision if img_bytes else fallback_text

def select_relevant_knowledge(user_query, max_chars=4000, history=None):
    """استرجاع المقاطع الموثوقة من قاعدة المعرفة الجديدة (مع ترويسة المصادر)."""
    return build_knowledge_prompt(
        user_query,
        max_chars=max_chars,
        max_chunks=5,
        history=history,
    )


def build_system_prompt(
    knowledge_text,
    inventory_text=None,
    *,
    has_image=False,
    conversation_context=None,
):
    """موجّه النظام الموحد من السياسة المشتركة لقناة واتساب."""
    if inventory_text is None:
        refresh_inventory_cache()
        inventory_text = INVENTORY_CACHE.get("text", "")
    return build_policy_system_prompt(
        knowledge_text,
        inventory_text=inventory_text,
        channel="whatsapp",
        has_image=has_image,
        shop_whatsapp=MAIN_SHOP_WHATSAPP,
        conversation_context=conversation_context,
    )


def _sanitize_model_reply(reply_text):
    """فحص برمجي للأسعار الواردة في رد النموذج ومطابقتها بالمخزون."""
    text = str(reply_text or "")
    try:
        refresh_inventory_cache()
        return sanitize_reply_prices(text, INVENTORY_CACHE.get("items", [])).text
    except Exception:
        return text


def _model_history_window(history):
    """نافذة سجل النموذج الموسعة (حتى 21 رسالة/~8000 حرف مع آخر 4 على الأقل)."""
    return select_recent_messages(
        history,
        max_messages=DEFAULT_MODEL_HISTORY_MESSAGES,
        max_chars=DEFAULT_MODEL_HISTORY_MAX_CHARS,
        min_messages=DEFAULT_MODEL_HISTORY_MIN_MESSAGES,
        max_message_chars=DEFAULT_MODEL_HISTORY_MESSAGE_CHARS,
    )


def _groq_history_messages(history):
    messages = []
    for item in _model_history_window(history):
        messages.append({
            "role": "assistant" if item["role"] == "assistant" else "user",
            "content": item["content"],
        })
    return messages


def _gemini_history_contents(history):
    contents = []
    for item in _model_history_window(history):
        role = "model" if item["role"] == "assistant" else "user"
        contents.append(
            types.Content(
                role=role,
                parts=[types.Part.from_text(text=item["content"])],
            )
        )
    return contents


def generate_ai_reply(prompt, img_bytes=None, img_mime=None, history=None):
    global WORKING_GROQ_MODEL

    # إجابات مباشرة مدققة من الشيت (الأسماك/الطيور الحية، الطعام، الحيوانات غير المباعة حية،
    # والأسعار/التوفر عند سؤال مباشر عن المخزون)؛ لا تعتمد على تفسير النموذج.
    if not img_bytes:
        refresh_inventory_cache()
        guard_reply = get_direct_guard_reply(
            prompt,
            INVENTORY_CACHE.get("items", []),
            history=history,
        )
        if guard_reply:
            return guard_reply
        p_norm = _norm_ar_text(prompt)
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
        if is_catalog_question:
            fallback_catalog = search_catalog_fallback(prompt, history=history)
            if fallback_catalog:
                return fallback_catalog

    kb_text, _ = select_relevant_knowledge(
        prompt + (" صورة تشخيص" if img_bytes else ""),
        max_chars=4000,
        history=history,
    )
    items = INVENTORY_CACHE.get("items", [])
    prompt_inventory_text = build_prompt_inventory_text(
        items,
        prompt,
        history=history,
        max_chars=INVENTORY_PROMPT_MAX_CHARS,
    )
    sys_prompt = build_system_prompt(
        kb_text,
        inventory_text=prompt_inventory_text,
        has_image=bool(img_bytes),
        conversation_context=build_conversation_context(history),
    )

    # 1. التجربة الأولى: محرك Groq السريع
    if groq_client:
        models = get_active_groq_models(bool(img_bytes))
        history_msgs = _groq_history_messages(history)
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

                messages = [{"role": "system", "content": sys_prompt}]
                messages.extend(history_msgs)
                messages.append({"role": "user", "content": user_content})

                resp = groq_client.chat.completions.create(
                    model=m,
                    messages=messages,
                    temperature=0.3,
                    max_tokens=800,
                    timeout=5.0
                )
                if resp.choices and resp.choices[0].message.content:
                    if not img_bytes:
                        WORKING_GROQ_MODEL = m
                    print(f"GROQ_SUCCESS: {m}", flush=True)
                    return _sanitize_model_reply(
                        resp.choices[0].message.content.strip()
                    )
            except Exception as e:
                if not img_bytes and WORKING_GROQ_MODEL == m:
                    WORKING_GROQ_MODEL = None
                print(f"GROQ_FAIL ({m}): {safe_error_summary(e)}", flush=True)
                continue

    # 2. خط الدفاع الثاني: محرك Gemini
    if gemini_client:
        candidate_models = VISION_MODELS if img_bytes else TEXT_FALLBACK_MODELS
        history_contents = _gemini_history_contents(history)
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
                contents = list(history_contents)
                contents.append(types.Content(role="user", parts=parts))
                resp = gemini_client.models.generate_content(
                    model=m,
                    contents=contents,
                    config=types.GenerateContentConfig(**gemini_cfg_kwargs)
                )
                if resp.text:
                    print(f"GEMINI_SUCCESS: {m}", flush=True)
                    return _sanitize_model_reply(resp.text.strip())
            except Exception as e:
                print(f"GEMINI_FAIL ({m}): {safe_error_summary(e)}", flush=True)
                continue

    # 3. خط الأمان التلقائي: استخراج الرد من المخزون مباشرة إذا تعطلت المحركات
    fallback_catalog = search_catalog_fallback(prompt, history=history)
    if fallback_catalog:
        return fallback_catalog

    # 4. رسالة الطوارئ عند انقطاع الاتصال التام
    return f"أهلاً بك في محل «سوق الزينة» 🐠\nيسعدنا تواصلك مع إدارة المحل مباشرة لإفادتك فوراً:\nhttps://wa.me/{MAIN_SHOP_WHATSAPP}"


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
        print("WA_SEND_ERROR:", safe_error_summary(e), detail[:300], flush=True)

def send_whatsapp_image(to_number, image_url, caption=""):
    recipient = str(to_number or "").strip()
    if not WHATSAPP_TOKEN or not PHONE_NUMBER_ID or not recipient or not image_url:
        return False
    return send_whatsapp_image_cloud(
        WHATSAPP_TOKEN,
        PHONE_NUMBER_ID,
        recipient,
        image_url,
        caption=caption,
    )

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
            print("DOWNLOAD_IMAGE_ERROR: missing url in media_info", flush=True)
            return None, None

        raw_mime = media_info.get("mime_type") or "image/jpeg"
        mime_type = raw_mime.split(";")[0].strip() or "image/jpeg"

        img_req = Request(img_url, headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"})
        with urlopen(img_req, timeout=12) as img_resp:
            return img_resp.read(), mime_type
    except Exception as e:
        print("DOWNLOAD_IMAGE_ERROR:", safe_error_summary(e), flush=True)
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
        print("LOG_QUESTION_ERROR:", safe_error_summary(e), flush=True)
def _load_whatsapp_history(sender, channel="whatsapp_vercel"):
    """قراءة آخر 24 رسالة للمحادثة من Upstash (أو البديل المؤقت) دون كشف أي مفاتيح."""
    try:
        store = get_conversation_store()
        chat_key = make_chat_key(channel, sender)
        return store, chat_key, store.get_history(chat_key, limit=DEFAULT_MAX_MESSAGES)
    except Exception:
        return None, "", []


def _save_whatsapp_exchange(store, chat_key, user_text, assistant_text):
    if store is None or not chat_key:
        return
    try:
        store.append_exchange(chat_key, user_text, assistant_text)
    except Exception:
        pass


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
                unclassified_report = get_unclassified_aquarium_report(
                    INVENTORY_CACHE.get("items", [])
                )
                if unclassified_report:
                    report.append(unclassified_report)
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
            report.append(
                f"⚠️ *محرك Groq المجاني:* تعثر ({safe_error_summary(e, limit=80)})."
            )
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
                gemini_last_err = safe_error_summary(e, limit=80)
                print(f"GEMINI_DIAG_FAIL ({gemini_model}): {safe_error_summary(e)}", flush=True)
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

    # 5. فحص ذاكرة المحادثة (Upstash Redis اختياري)
    try:
        store_state = get_conversation_store().ping()
        if store_state.get("ok"):
            if store_state.get("backend") == "upstash":
                report.append("✅ *ذاكرة المحادثة (Upstash Redis):* متصلة وتعمل.")
            else:
                report.append(
                    "✅ *ذاكرة المحادثة:* بديل مؤقت في الذاكرة "
                    "(مفاتيح Upstash غير مضبوطة)."
                )
        else:
            report.append(
                "⚠️ *ذاكرة المحادثة (Upstash Redis):* تعذر الفحص "
                f"({str(store_state.get('message') or 'خطأ')[:60]})."
            )
    except Exception as e:
        report.append(f"⚠️ *ذاكرة المحادثة:* تعذر الفحص ({type(e).__name__}).")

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
                                store, chat_key, history = _load_whatsapp_history(sender)
                                reply = generate_ai_reply(text, history=history)
                                send_whatsapp_text(sender, reply)
                                _save_whatsapp_exchange(store, chat_key, text, reply)
                                log_question_to_sheet(text, has_image=False)
                                send_product_image_for_query(
                                    sender,
                                    text,
                                    history=history,
                                    assistant_reply=reply,
                                )
                                continue
                            diag_report = run_self_diagnostics()
                            send_whatsapp_text(sender, diag_report)
                            continue

                        # رد الذكاء الاصطناعي مع خط الأمان
                        store, chat_key, history = _load_whatsapp_history(sender)
                        reply = generate_ai_reply(text, history=history)
                        send_whatsapp_text(sender, reply)
                        _save_whatsapp_exchange(store, chat_key, text, reply)
                        log_question_to_sheet(text, has_image=False)
                        send_product_image_for_query(
                            sender,
                            text,
                            history=history,
                            assistant_reply=reply,
                        )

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

                        # تعليق يبدأ بـ «منتج» من المدير -> مسودة معلومات منتج من صورة العبوة
                        is_product_draft, product_hint = parse_product_info_caption(
                            caption
                        )
                        if is_admin and is_product_draft:
                            send_whatsapp_text(
                                sender,
                                "⏳ جاري قراءة ملصق المنتج عبر محرك الرؤية المجاني...",
                            )
                            try:
                                result = handle_product_info_draft(
                                    img_bytes,
                                    img_mime,
                                    product_hint=product_hint,
                                    gemini_client=gemini_client,
                                    webhook_url=ORDER_WEBHOOK_URL,
                                    vision_models=VISION_MODELS,
                                    deadline=request_started + 46.0,
                                )
                                reply_text = (
                                    result.get("reply")
                                    or "تعذرت معالجة صورة المنتج."
                                )
                            except Exception as prod_err:
                                print(
                                    "PRODUCT_INFO_PROCESSING_ERROR:",
                                    safe_error_summary(prod_err),
                                    flush=True,
                                )
                                reply_text = build_product_info_unexpected_error_reply(
                                    prod_err
                                )
                            send_whatsapp_text(sender, reply_text)
                        # إذا كان المرسل هو المدير (ولم يبدأ التعليق بـ "تشخيص") -> فحص الفاتورة وترحيلها
                        elif is_admin and not _norm_ar_text(caption).startswith("تشخيص"):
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
                                    safe_error_summary(inv_err),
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
                            store, chat_key, history = _load_whatsapp_history(sender)
                            reply = generate_ai_reply(
                                diag_prompt,
                                img_bytes,
                                img_mime,
                                history=history,
                            )
                            send_whatsapp_text(sender, reply)
                            _save_whatsapp_exchange(store, chat_key, diag_prompt, reply)
                            log_question_to_sheet(diag_prompt, has_image=True)
                            send_product_image_for_query(
                                sender,
                                diag_prompt,
                                history=history,
                                assistant_reply=reply,
                            )

    except Exception as e:
        print("WEBHOOK_PROCESSING_ERROR:", safe_error_summary(e), flush=True)

    return jsonify({"status": "ok"}), 200
