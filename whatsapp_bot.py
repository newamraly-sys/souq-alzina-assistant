import os
import io
import csv
import re
import json
import time
import base64
import threading
from datetime import datetime, timezone, timedelta
from urllib.request import urlopen, Request
from flask import Flask, request, jsonify
from pypdf import PdfReader
from groq import Groq
from google import genai
from google.genai import types

app = Flask(__name__)

# === المتغيرات البيئية (تُضاف من لوحة Render) ===
WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN", "")
PHONE_NUMBER_ID = os.environ.get("PHONE_NUMBER_ID", "")
VERIFY_TOKEN = os.environ.get("VERIFY_TOKEN", "souq_alzina_2026")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
SHEET_CSV_URL = os.environ.get("SHEET_CSV_URL", "")
ORDER_WEBHOOK_URL = os.environ.get("ORDER_WEBHOOK_URL", "")
MAIN_SHOP_WHATSAPP = os.environ.get("MAIN_SHOP_WHATSAPP", "201XXXXXXXXX")

groq_client = Groq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None
gemini_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
PROCESSED_IDS = set()
INVENTORY_CACHE = {"ts": 0, "text": ""}

def load_all_references():
    docs = {}
    ignored = {"requirements.txt", "readme.md"}
    seen = set()
    for folder in (".", "references"):
        if not os.path.isdir(folder):
            continue
        for fname in sorted(os.listdir(folder)):
            if fname.lower() in ignored or fname.startswith("."):
                continue
            fpath = os.path.join(folder, fname)
            if not os.path.isfile(fpath) or fpath in seen:
                continue
            seen.add(fpath)
            try:
                if fname.lower().endswith(".txt"):
                    with open(fpath, "r", encoding="utf-8") as f:
                        txt = f.read().strip()
                    if txt:
                        docs[fname] = f"=== مرجع: {fname} ===\n{txt}"
                elif fname.lower().endswith(".pdf"):
                    reader = PdfReader(fpath)
                    txt = "\n".join(p.extract_text() or "" for p in reader.pages).strip()
                    if txt:
                        docs[fname] = f"=== مرجع PDF: {fname} ===\n{txt}"
            except Exception:
                continue
    return docs

DOCS_DICT = load_all_references()

def get_egypt_today():
    return datetime.now(timezone(timedelta(hours=2))).date()

def parse_expiry_date(raw_val):
    if not raw_val:
        return None
    cleaned = str(raw_val).translate(ARABIC_DIGITS).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None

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
        reader = csv.DictReader(io.StringIO(content))
        today = get_egypt_today()
        lines = []
        for row in reader:
            clean = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
            product = clean.get("المنتج", "")
            if not product:
                continue
            exp = parse_expiry_date(clean.get("تاريخ الانتهاء", ""))
            if exp and exp < today:
                continue
            cat = clean.get("القسم", "عام")
            price = clean.get("السعر", "تواصل للسعر")
            status = clean.get("التوفر", "متوفر")
            notes = clean.get("ملاحظات", "")
            note_str = f" ({notes})" if notes else ""
            lines.append(f"- [{cat}] {product} | السعر: {price} | الحالة: {status}{note_str}")
        text = "\n".join(lines)[:3500] or "لا توجد منتجات مسجلة حالياً."
        INVENTORY_CACHE["ts"] = now
        INVENTORY_CACHE["text"] = text
        return text
    except Exception:
        return INVENTORY_CACHE["text"] or "تعذّر قراءة قائمة الأسعار مؤقتاً."

def classify_question(q_text):
    q = q_text.lower()
    categories = [
        ("الأسعار والعروض", ["سعر", "أسعار", "بكام", "بكم", "عرض", "عروض", "متوفر", "توصيل", "شراء", "موجود"]),
        ("أمراض وعلاج", ["مرض", "أمراض", "علاج", "نقط", "تعفن", "فطريات", "استسقاء", "مثانة", "مات", "خمول", "صورة", "تشخيص"]),
        ("توافق الأسماك", ["توافق", "ينفع", "مع بعض", "في نفس الحوض", "يأكل", "يضرب", "شراسة"]),
        ("تأسيس وفلترة ومياه", ["فلتر", "ميديا", "نيتروجين", "أمونيا", "كلور", "تغيير", "سخان", "حوض جديد", "تأسيس", "كهرباء"]),
        ("نباتات وطحالب", ["نبات", "مزروع", "طحالب", "طحلب", "إضاءة", "سماد", "تربة", "عكر", "أخضر"]),
        ("تغذية وتفريخ", ["أكل", "طعام", "تغذية", "تفريخ", "تزاوج", "بيض", "ولادة", "حامل", "زريعة"]),
        ("قطط وطيور وسلاحف", ["قط", "قطة", "كلب", "طائر", "طيور", "بادجي", "كوكتيل", "كناري", "سلحفاة", "سلاحف"]),
    ]
    for cat_name, keywords in categories:
        if any(w in q for w in keywords):
            return cat_name
    return "استفسار عام"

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
    q = user_query.lower()
    selected, used = [], set()
    for k, v in DOCS_DICT.items():
        if "shop" in k.lower() or "01_" in k.lower():
            selected.append(v)
            used.add(k)
    routes = [
        (["قط", "قطة", "كلب", "طائر", "طيور", "سلحفاة", "سلاحف"], ["pet", "cat", "bird", "03_", "06_"]),
        (["مرض", "علاج", "نقط", "تعفن", "فطريات", "مات", "صورة", "تشخيص"], ["disease", "05_", "02_"]),
        (["فلتر", "ميديا", "نيتروجين", "أمونيا", "كلور", "تغيير"], ["water", "filtration", "07_", "02_"]),
        (["نبات", "مزروع", "طحالب", "إضاءة", "سماد"], ["planted", "algae", "08_"]),
        (["أكل", "طعام", "تغذية", "تفريخ", "بيض", "ولادة"], ["nutrition", "breeding", "09_"]),
        (["حساب", "لتر", "سخان", "واط", "كهرباء", "انقطاع"], ["equipment", "emergencies", "10_"]),
        (["جمبري", "روبيان", "قواقع", "حلزون"], ["shrimp", "snails", "11_"]),
        (["مالح", "بحري", "شعاب", "مرجان", "نيمو"], ["marine", "reef", "12_"]),
        (["سمك", "أسماك", "جولدن", "جوبي", "فايتر", "توافق"], ["fish", "compat", "02_", "04_"]),
    ]
    for keywords, tags in routes:
        if any(w in q for w in keywords):
            for k, v in DOCS_DICT.items():
                if k not in used and any(t in k.lower() for t in tags):
                    selected.append(v)
                    used.add(k)
    if len(selected) <= 1:
        for k, v in DOCS_DICT.items():
            if k not in used:
                selected.append(v)
    return "\n\n".join(selected)[:max_chars]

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
            models = ["meta-llama/llama-4-scout-17b-16e-instruct"] if img_bytes else ["llama-3.3-70b-versatile", "meta-llama/llama-4-scout-17b-16e-instruct"]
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
        for m in ("gemini-2.5-flash", "gemini-2.5-flash-lite"):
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
    token = request.args.get("hub.verify_token")
    challenge = request.args.get("hub.challenge")
    if mode == "subscribe" and token == VERIFY_TOKEN:
        return challenge, 200
    return "Forbidden", 403

@app.route("/webhook", methods=["POST"])
def receive_webhook():
    data = request.get_json(silent=True) or {}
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
