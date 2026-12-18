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
    classify_question,
    format_inventory_text,
    load_reference_docs,
    parse_inventory_csv,
    select_knowledge,
    verify_meta_signature,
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

groq_client = Groq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None
gemini_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

PROCESSED_IDS = set()
INVENTORY_CACHE = {"ts": 0, "text": ""}

DOCS_DICT = load_reference_docs()

def get_inventory_text():
    now = time.time()
    if now - INVENTORY_CACHE["ts"] < 120 and INVENTORY_CACHE["text"]:
        return INVENTORY_CACHE["text"]
    if not SHEET_CSV_URL:
        return "لا توجد قائمة أسعار محدثة حالياً."
    try:
        req = Request(SHEET_CSV_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(req, timeout=10) as resp:
            content = resp.read().decode("utf-8-sig")
        items = parse_inventory_csv(content)
        text = format_inventory_text(items, max_chars=3500)
        INVENTORY_CACHE["ts"] = now
        INVENTORY_CACHE["text"] = text
        return text
    except Exception:
        return INVENTORY_CACHE["text"] or "تعذّر قراءة قائمة الأسعار مؤقتاً."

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

def select_relevant_knowledge(user_query, max_chars=8000):
    return select_knowledge(DOCS_DICT, user_query, max_chars=max_chars)

def build_system_prompt(knowledge_text):
    inv = get_inventory_text()
    return f"""
أنت المساعد الذكي الرسمي لـ «الحمد - محل سوق الزينة» المتخصص في أسماك الزينة والحيوانات الأليفة ومستلزماتها.
القواعد:
1. أجب بلطف واختصار مناسب لرسائل واتساب باللغة العربية الفصحى المبسطة وفي نقاط واضحة.
2. استند أولاً إلى قاعدة المعرفة وقائمة الأسعار الحية أدناه، ولا تخمّن أي سعر غير موجود.
3. إذا طلب العميل إتمام شراء أو توصيل أو التحدث للإدارة، أرسل له رابط رقم المحل الرئيسي مباشرة: https://wa.me/{MAIN_SHOP_WHATSAPP}
4. عند تحليل صورة، اذكر أن التشخيص مبدئي وقدّم الإسعاف الآمن، وفي الحالات الخطيرة وجّهه لطبيب بيطري مختص.

--- قائمة الأسعار والتوفر الحالية ---
{inv}

--- قاعدة المعرفة المعتمدة ---
{knowledge_text}
"""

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

def generate_ai_reply(prompt, img_bytes=None, img_mime=None):
    kb = select_relevant_knowledge(prompt + (" صورة تشخيص مرض طحالب" if img_bytes else ""))
    sys_prompt = build_system_prompt(kb)

    if groq_client:
        try:
            models = (
                ["qwen/qwen3.8-27b"]
                if img_bytes
                else ["llama-3.3-70b-versatile", "openai/gpt-oss-120b"]
            )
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
                    resp = groq_client.chat.completions.create(
                        model=m,
                        messages=[
                            {"role": "system", "content": sys_prompt},
                            {"role": "user", "content": user_content}
                        ],
                        temperature=0.3,
                        max_tokens=900
                    )
                    if resp.choices and resp.choices[0].message.content:
                        return resp.choices[0].message.content.strip()
                except Exception:
                    continue
        except Exception:
            pass

    if gemini_client:
        for m in ("gemini-3.8-flash", "gemini-3.5-flash-lite"):
            try:
                parts = [types.Part.from_text(text=prompt)]
                if img_bytes:
                    parts.append(types.Part.from_bytes(data=img_bytes, mime_type=img_mime or "image/jpeg"))
                resp = gemini_client.models.generate_content(
                    model=m,
                    contents=[types.Content(role="user", parts=parts)],
                    config=types.GenerateContentConfig(system_instruction=sys_prompt, temperature=0.3)
                )
                if resp.text:
                    return resp.text.strip()
            except Exception:
                continue

    return f"أهلاً بك في محل سوق الزينة 🐠\nيوجد ضغط مؤقت الآن، يمكنك التواصل مباشرة مع الإدارة هنا:\nhttps://wa.me/{MAIN_SHOP_WHATSAPP}"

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
        print("WhatsApp send error:", e)

def handle_message_async(sender, prompt, media_id=None):
    img_bytes, img_mime = (None, None)
    if media_id:
        img_bytes, img_mime = download_whatsapp_image(media_id)
    log_question_to_sheet(prompt, has_image=bool(img_bytes))
    reply = generate_ai_reply(prompt, img_bytes, img_mime)
    send_whatsapp_text(sender, reply)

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
                        text = msg.get("text", {}).get("body", "").strip()
                        if text:
                            threading.Thread(target=handle_message_async, args=(sender, text, None), daemon=True).start()
                    elif msg_type == "image":
                        img_obj = msg.get("image", {})
                        media_id = img_obj.get("id")
                        caption = img_obj.get("caption", "").strip() or "افحص هذه الصورة: ما نوع السمكة أو المشكلة الظاهرة وما النصيحة المناسبة؟"
                        if media_id:
                            threading.Thread(target=handle_message_async, args=(sender, caption, media_id), daemon=True).start()
    except Exception as e:
        print("Webhook error:", e)
    return jsonify({"status": "ok"}), 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
