import os
import sys
import re
import json
import time
import base64
import hmac
import threading
from pathlib import Path
from datetime import datetime, timezone, timedelta
from urllib.request import urlopen, Request
from flask import Flask, request, jsonify
from groq import Groq
from google import genai
from google.genai import types

# === المنطق المشترك مع تطبيق Streamlit وبوت Vercel ===
_BOT_DIR = Path(__file__).resolve().parent / "bot"
if str(_BOT_DIR) not in sys.path:
    sys.path.insert(0, str(_BOT_DIR))

from shared_core import (  # noqa: E402
    DEFAULT_SHOP_WHATSAPP,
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
    classify_question,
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
    safe_error_summary,
    send_whatsapp_image_cloud,
    verify_meta_signature,
)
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

# === المتغيرات البيئية (تُضاف من لوحة Render) ===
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

PROCESSED_IDS = set()
LAST_PRODUCT_IMAGE_BY_SENDER = {}
INVENTORY_CACHE = {"ts": 0, "text": "", "items": [], "updated_at": 0}
INVOICE_VISION_MODELS = ["gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.6-flash"]
INVENTORY_TTL_SECONDS = 30
INVENTORY_MAX_CHARS = 60000

# قاعدة المعرفة تُحمَّل ديناميكياً عبر knowledge_engine من bot/knowledge/manifest.json.


def refresh_inventory_cache(force=False):
    """تحديث كاش المخزون مع تجاوز كاش Google والاحتفاظ بآخر نسخة سليمة."""
    now = time.time()
    if (
        not force
        and INVENTORY_CACHE["text"]
        and (now - INVENTORY_CACHE["ts"] < INVENTORY_TTL_SECONDS)
    ):
        return
    if not SHEET_CSV_URL:
        if not INVENTORY_CACHE["text"]:
            INVENTORY_CACHE["text"] = "لا توجد قائمة أسعار محدثة حالياً."
        INVENTORY_CACHE["ts"] = now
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
        with urlopen(req, timeout=10) as resp:
            content = resp.read().decode("utf-8-sig")
        items = parse_inventory_csv(content, today=get_egypt_today())
        text = format_inventory_text(
            prioritize_live_fish(items), max_chars=INVENTORY_MAX_CHARS
        )
        INVENTORY_CACHE["items"] = items
        INVENTORY_CACHE["text"] = text
        INVENTORY_CACHE["updated_at"] = now
        INVENTORY_CACHE["ts"] = now
    except Exception as e:
        print("INVENTORY_FETCH_ERROR:", safe_error_summary(e), flush=True)
        # نبقي آخر نسخة سليمة (إن وُجدت) ونمنع إعادة المحاولة مع كل رسالة خلال فترة الكاش.
        INVENTORY_CACHE["ts"] = now
        if not INVENTORY_CACHE["text"]:
            INVENTORY_CACHE["text"] = "تعذّر قراءة قائمة الأسعار مؤقتاً."


def get_inventory_snapshot():
    refresh_inventory_cache()
    return INVENTORY_CACHE.get("items") or [], INVENTORY_CACHE.get("text") or ""


def get_inventory_text():
    _, text = get_inventory_snapshot()
    return text or "لا توجد قائمة أسعار محدثة حالياً."

def log_question_to_sheet(question_text, has_image=False):
    if not ORDER_WEBHOOK_URL or not question_text:
        return
    try:
        payload = json.dumps({
            "type": "question",
            "category": classify_question(question_text),
            "question": f"[واتساب] {question_text[:450]}",
            "has_image": bool(has_image)
        }).encode("utf-8")
        req = Request(
            ORDER_WEBHOOK_URL,
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
            method="POST"
        )
        with urlopen(req, timeout=6) as _:
            pass
    except Exception:
        pass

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
        _, inventory_text = get_inventory_snapshot()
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
        items, _ = get_inventory_snapshot()
        return sanitize_reply_prices(text, items).text
    except Exception:
        return text


def _get_direct_guard_reply(prompt, img_bytes, history=None):
    """ردود مباشرة مدققة من الشيت (أسماك/طيور حية، طعام، حيوانات غير المباعة حية،
    والردود المحددة النطاق للتوفر/السعر مثل «أحواض للسمك» و«ديكور للحوض»)."""
    if img_bytes or not prompt:
        return None
    items, _ = get_inventory_snapshot()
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

def download_whatsapp_image(media_id):
    try:
        meta_url = f"https://graph.facebook.com/v21.0/{media_id}"
        req = Request(meta_url, headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"})
        with urlopen(req, timeout=10) as resp:
            media_info = json.loads(resp.read().decode("utf-8"))
        img_url = media_info.get("url")
        mime_type = media_info.get("mime_type", "image/jpeg")
        img_req = Request(img_url, headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"})
        with urlopen(img_req, timeout=15) as img_resp:
            return img_resp.read(), mime_type
    except Exception:
        return None, None

def generate_ai_reply(prompt, img_bytes=None, img_mime=None, history=None):
    # ردود مباشرة مدققة من الشيت قبل استدعاء النموذج:
    # الأسماك الحية، الطيور الحية، الطعام حسب نوع الحيوان، الحيوانات غير المباعة حية.
    guard_reply = _get_direct_guard_reply(prompt, img_bytes, history=history)
    if guard_reply:
        return guard_reply

    kb_text, _ = select_relevant_knowledge(
        prompt + (" صورة تشخيص مرض طحالب" if img_bytes else ""),
        max_chars=4000,
        history=history,
    )
    items, inv_text = get_inventory_snapshot()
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

    if groq_client:
        try:
            models = (
                ["qwen/qwen3.8-27b"]
                if img_bytes
                else [
                    "llama-3.3-70b-versatile",
                    "openai/gpt-oss-120b",
                    "llama-3.1-8b-instant",
                ]
            )
            history_msgs = _groq_history_messages(history)
            for m in models:
                try:
                    if img_bytes:
                        b64 = base64.b64encode(img_bytes).decode("utf-8")
                        user_content = [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:{img_mime};base64,{b64}"}}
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
                        max_tokens=900
                    )
                    if resp.choices and resp.choices[0].message.content:
                        return _sanitize_model_reply(
                            resp.choices[0].message.content.strip()
                        )
                except Exception as e:
                    print(f"GROQ_FAIL ({m}): {safe_error_summary(e)}", flush=True)
                    continue
        except Exception as e:
            print("GROQ_PROCESSING_FAIL:", safe_error_summary(e), flush=True)

    if gemini_client:
        history_contents = _gemini_history_contents(history)
        for m in ("gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.6-flash"):
            try:
                parts = [types.Part.from_text(text=prompt)]
                if img_bytes:
                    parts.append(types.Part.from_bytes(data=img_bytes, mime_type=img_mime or "image/jpeg"))
                gemini_cfg_kwargs = {
                    "system_instruction": sys_prompt,
                    "temperature": 0.3,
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
                    return _sanitize_model_reply(resp.text.strip())
            except Exception as e:
                print(f"GEMINI_FAIL ({m}): {safe_error_summary(e)}", flush=True)
                continue

    return f"أهلاً بك في محل «سوق الزينة» 🐠\nيوجد ضغط مؤقت الآن، يمكنك التواصل مباشرة مع الإدارة هنا:\nhttps://wa.me/{MAIN_SHOP_WHATSAPP}"


def send_whatsapp_text(to_number, text):
    url = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"
    payload = json.dumps({
        "messaging_product": "whatsapp",
        "to": to_number,
        "type": "text",
        "text": {"body": text[:4000]}
    }).encode("utf-8")
    req = Request(
        url,
        data=payload,
        headers={
            "Authorization": f"Bearer {WHATSAPP_TOKEN}",
            "Content-Type": "application/json"
        },
        method="POST"
    )
    try:
        with urlopen(req, timeout=12) as _:
            pass
    except Exception as e:
        print("WhatsApp send error:", safe_error_summary(e), flush=True)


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


def send_product_image_for_query(sender, prompt, history=None, assistant_reply=""):
    """إرسال صور المنتج المطابق من أعمدة «رابط الصورة» إن وُجدت وكانت متاحة.

    يدعم تعدد الصور: يرسل أول 3 صور عند السؤال عن المنتج أو المتابعة مثل
    «عايز الصورة»، ثم يرسل الباقي عند طلب «صور تانية / باقي الصور»، مع
    الاعتماد على سجل المحادثة وآخر منتج مذكور لنفس المرسل.
    """
    try:
        items, _ = get_inventory_snapshot()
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

def _load_whatsapp_history(sender, channel="whatsapp_render"):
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


def handle_message_async(sender, prompt, media_id=None):
    img_bytes, img_mime = (None, None)
    if media_id:
        img_bytes, img_mime = download_whatsapp_image(media_id)
    log_question_to_sheet(prompt, has_image=bool(img_bytes))
    store, chat_key, history = _load_whatsapp_history(sender)
    reply = generate_ai_reply(prompt, img_bytes, img_mime, history=history)
    send_whatsapp_text(sender, reply)
    _save_whatsapp_exchange(store, chat_key, prompt, reply)
    send_product_image_for_query(
        sender,
        prompt,
        history=history,
        assistant_reply=reply,
    )


def handle_invoice_async(sender, media_id):
    """مسار صور المدير: قراءة الفاتورة ثم ترحيلها إلى تبويب «فواتير الشراء»."""
    try:
        img_bytes, img_mime = download_whatsapp_image(media_id)
        if not img_bytes:
            send_whatsapp_text(
                sender,
                "تعذر تحميل الصورة من خوادم واتساب، يرجى إعادة إرسالها.",
            )
            return

        send_whatsapp_text(
            sender,
            "⏳ جاري فحص الفاتورة بدقة عبر محرك الرؤية المجاني...",
        )
        result = handle_purchase_invoice(
            img_bytes,
            img_mime or "image/jpeg",
            gemini_client=gemini_client,
            webhook_url=ORDER_WEBHOOK_URL,
            catalog_context=get_inventory_text(),
            vision_models=INVOICE_VISION_MODELS,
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
        send_whatsapp_text(sender, result.get("reply") or "تعذرت معالجة الفاتورة.")
    except Exception as inv_err:
        print("INVOICE_PROCESSING_ERROR:", safe_error_summary(inv_err), flush=True)
        try:
            send_whatsapp_text(
                sender, build_invoice_unexpected_error_reply(inv_err)
            )
        except Exception:
            pass


def handle_product_info_draft_async(sender, media_id, product_hint=""):
    """مسار صور المدير بتعليق «منتج ...»: قراءة ملصق المنتج وحفظ مسودته في المخزون."""
    try:
        img_bytes, img_mime = download_whatsapp_image(media_id)
        if not img_bytes:
            send_whatsapp_text(
                sender,
                "تعذر تحميل الصورة من خوادم واتساب، يرجى إعادة إرسالها.",
            )
            return

        send_whatsapp_text(
            sender,
            "⏳ جاري قراءة ملصق المنتج عبر محرك الرؤية المجاني...",
        )
        result = handle_product_info_draft(
            img_bytes,
            img_mime or "image/jpeg",
            product_hint=product_hint,
            gemini_client=gemini_client,
            webhook_url=ORDER_WEBHOOK_URL,
            vision_models=INVOICE_VISION_MODELS,
        )
        info_json = result.get("info") or {}
        if info_json:
            print("PARSED_PRODUCT_INFO:", info_json, flush=True)
        fwd_info = result.get("forward") or {}
        if fwd_info:
            print(
                "PRODUCT_INFO_FWD:",
                fwd_info.get("ok"),
                fwd_info.get("message"),
                flush=True,
            )
        send_whatsapp_text(
            sender, result.get("reply") or "تعذرت معالجة صورة المنتج."
        )
    except Exception as prod_err:
        print(
            "PRODUCT_INFO_PROCESSING_ERROR:",
            safe_error_summary(prod_err),
            flush=True,
        )
        try:
            send_whatsapp_text(
                sender, build_product_info_unexpected_error_reply(prod_err)
            )
        except Exception:
            pass


def run_self_diagnostics():
    """تقرير فحص سريع لحالة الشيت والمفاتيح وويب هوك الفواتير."""
    report = ["🔍 *تقرير الفحص الذاتي للنظام (بوت واتساب):*"]
    if not SHEET_CSV_URL:
        report.append("❌ *جدول المخزون (Sheets):* رابط SHEET_CSV_URL غير مضبوط.")
    else:
        refresh_inventory_cache(force=True)
        count = len(INVENTORY_CACHE.get("items") or [])
        updated_at = INVENTORY_CACHE.get("updated_at") or 0
        if count:
            updated_str = (
                time.strftime("%Y-%m-%d %H:%M", time.localtime(updated_at))
                if updated_at
                else "غير معروف"
            )
            report.append(
                f"✅ *جدول المخزون (Sheets):* متصل ({count} صنف مسجل — "
                f"آخر تحديث: {updated_str})."
            )
            unclassified_report = get_unclassified_aquarium_report(
                INVENTORY_CACHE.get("items") or []
            )
            if unclassified_report:
                report.append(unclassified_report)
        else:
            report.append(
                "⚠️ *جدول المخزون (Sheets):* تم الاتصال لكن لم تُقرأ أصناف؛ راجع الرابط والتبويب."
            )

    report.append(
        "✅ *محرك Groq:* المفتاح مضبوط."
        if GROQ_API_KEY
        else "❌ *محرك Groq:* المفتاح غير مسجل."
    )
    report.append(
        "✅ *محرك Gemini:* المفتاح مضبوط."
        if GEMINI_API_KEY
        else "❌ *محرك Gemini:* المفتاح غير مسجل."
    )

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

    # فحص ذاكرة المحادثة (Upstash Redis اختياري) دون طباعة أي مفاتيح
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

    report.append(f"📱 *رقم المدير المعتمد:* {ADMIN_PHONE or 'غير محدد'}")
    return "\n".join(report)


def handle_diagnostics_async(sender):
    send_whatsapp_text(sender, run_self_diagnostics())

@app.route("/", methods=["GET"])
def home():
    return "Al-Hamd Souq Alzina WhatsApp Bot is running.", 200

@app.route("/webhook", methods=["GET"])
def verify_webhook():
    mode = request.args.get("hub.mode")
    token = request.args.get("hub.verify_token") or ""
    challenge = request.args.get("hub.challenge")
    if mode == "subscribe":
        if VERIFY_TOKEN and hmac.compare_digest(token, VERIFY_TOKEN):
            return challenge or "", 200
        return "Forbidden", 403
    return "Al-Hamd Souq Alzina WhatsApp Bot is running.", 200

@app.route("/webhook", methods=["POST"])
def receive_webhook():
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
                        PROCESSED_IDS.clear()

                    sender = msg.get("from")
                    msg_type = msg.get("type")
                    if msg_type == "text":
                        text = (msg.get("text", {}) or {}).get("body", "").strip()
                        if not text:
                            continue
                        is_admin = (
                            bool(ADMIN_PHONE)
                            and normalize_msisdn(sender) == normalize_msisdn(ADMIN_PHONE)
                        )
                        if is_admin and normalize_arabic(text) in ("/فحص", "فحص", "تقرير الفحص"):
                            threading.Thread(
                                target=handle_diagnostics_async,
                                args=(sender,),
                                daemon=True,
                            ).start()
                        else:
                            threading.Thread(
                                target=handle_message_async,
                                args=(sender, text, None),
                                daemon=True,
                            ).start()
                    elif msg_type == "image":
                        img_obj = msg.get("image") or {}
                        media_id = img_obj.get("id")
                        raw_caption = (img_obj.get("caption") or "").strip()
                        if not media_id:
                            continue
                        is_admin = (
                            bool(ADMIN_PHONE)
                            and normalize_msisdn(sender) == normalize_msisdn(ADMIN_PHONE)
                        )
                        is_product_draft, product_hint = parse_product_info_caption(
                            raw_caption
                        )
                        if is_admin and is_product_draft:
                            threading.Thread(
                                target=handle_product_info_draft_async,
                                args=(sender, media_id, product_hint),
                                daemon=True,
                            ).start()
                        elif is_admin and not normalize_arabic(raw_caption).startswith("تشخيص"):
                            threading.Thread(
                                target=handle_invoice_async,
                                args=(sender, media_id),
                                daemon=True,
                            ).start()
                        else:
                            caption = (
                                raw_caption
                                or "افحص هذه الصورة: ما نوع السمكة أو المشكلة الظاهرة وما النصيحة المناسبة؟"
                            )
                            threading.Thread(
                                target=handle_message_async,
                                args=(sender, caption, media_id),
                                daemon=True,
                            ).start()
    except Exception as e:
        print("Webhook error:", safe_error_summary(e), flush=True)
    return jsonify({"status": "ok"}), 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
