import os
import io
import csv
import re
import json
import time
import base64
from datetime import datetime, timezone, timedelta, date
from urllib.request import urlopen, Request
from flask import Flask, request, jsonify
from groq import Groq
from google import genai
from google.genai import types

app = Flask(__name__)

# ==========================================
# متغيرات البيئة
# ==========================================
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

PROCESSED_IDS = set()
INVENTORY_CACHE = {"ts": 0, "text": ""}
ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

# ==========================================
# معالجة روابط Drive والتواريخ والمخزون
# ==========================================
def get_direct_drive_url(url):
    """تحويل رابط مشاركة Google Drive لرابط صورة مباشر يقبله واتساب"""
    if not url or not isinstance(url, str):
        return ""
    clean = url.strip()
    match = re.search(r'[-\w]{25,}', clean)
    if match:
        return f"https://lh3.googleusercontent.com/d/{match.group(0)}"
    return clean

def is_offer_expired(expiry_str):
    """فحص انتهاء صلاحية العرض مقارنة بتاريخ اليوم في مصر"""
    if not expiry_str or not str(expiry_str).strip():
        return False
    cleaned = str(expiry_str).translate(ARABIC_DIGITS).strip().replace('-', '/')
    parts = cleaned.split('/')
    try:
        if len(parts) == 3:
            if len(parts[0]) == 4:
                exp_date = date(int(parts[0]), int(parts[1]), int(parts[2]))
            elif len(parts[2]) == 4:
                exp_date = date(int(parts[2]), int(parts[1]), int(parts[0]))
            else:
                return False
            egypt_today = datetime.now(timezone(timedelta(hours=2))).date()
            return exp_date < egypt_today
    except Exception:
        return False
    return False

def get_inventory_text():
    """جلب وتنسيق المخزون مع المواصفات وروابط الصور وفلترة الصلاحية"""
    now = time.time()
    if now - INVENTORY_CACHE["ts"] < 60 and INVENTORY_CACHE["text"]:
        return INVENTORY_CACHE["text"]
    if not SHEET_CSV_URL:
        return "قائمة المخزون غير متوفرة حالياً."
    try:
        req = Request(SHEET_CSV_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(req, timeout=8) as resp:
            content = resp.read().decode("utf-8-sig", errors="ignore")
        reader = csv.DictReader(io.StringIO(content))
        lines = []
        for row in reader:
            clean = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
            product = clean.get("المنتج", "")
            if not product:
                continue
            
            section = clean.get("القسم", "عام")
            price = clean.get("السعر", "تواصل للسعر")
            status = clean.get("التوفر", "متوفر")
            notes = clean.get("ملاحظات", "")
            expiry = clean.get("تاريخ الإنتهاء", "")
            img_url = clean.get("رابط الصورة", "")
            specs = clean.get("مواصفات الغلاف", "")

            if expiry and is_offer_expired(expiry):
                status = "منتهي الصلاحية (غير متوفر)"

            line = f"- [{section}] {product} | السعر: {price} ج | الحالة: {status}"
            if notes:
                line += f" | ملاحظات: {notes}"
            if specs:
                line += f" | مواصفات الغلاف: {specs}"
            if img_url:
                line += f" | رابط_الصورة: {img_url}"
            lines.append(line)

        text = "\n".join(lines)[:4500] or "لا توجد منتجات مسجلة حالياً."
        INVENTORY_CACHE["ts"] = now
        INVENTORY_CACHE["text"] = text
        return text
    except Exception as e:
        print("INVENTORY_FETCH_ERROR:", repr(e), flush=True)
        return INVENTORY_CACHE["text"] or "تعذر جلب المخزون."

# ==========================================
# دوال إرسال واستقبال رسائل واتساب
# ==========================================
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
        with urlopen(req, timeout=10) as resp:
            print("WA_SEND_OK:", resp.read().decode("utf-8", errors="ignore"), flush=True)
            return True
    except Exception as e:
        err_body = getattr(e, "read", lambda: b"")().decode("utf-8", errors="ignore")
        print("WA_SEND_ERROR:", repr(e), err_body, flush=True)
        return False

def send_whatsapp_image(to_number, image_url, caption=""):
    url = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"
    data_dict = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to_number,
        "type": "image",
        "image": {"link": image_url}
    }
    if caption:
        data_dict["image"]["caption"] = caption[:1000]
    payload = json.dumps(data_dict).encode("utf-8")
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
        with urlopen(req, timeout=10) as resp:
            print("WA_IMAGE_OK:", resp.read().decode("utf-8", errors="ignore"), flush=True)
            return True
    except Exception as e:
        err_body = getattr(e, "read", lambda: b"")().decode("utf-8", errors="ignore")
        print("WA_IMAGE_ERROR:", repr(e), err_body, flush=True)
        return False

def download_whatsapp_image(media_id):
    try:
        meta_url = f"https://graph.facebook.com/v21.0/{media_id}"
        req = Request(meta_url, headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"})
        with urlopen(req, timeout=8) as resp:
            media_info = json.loads(resp.read().decode("utf-8"))
        img_url = media_info.get("url")
        mime_type = media_info.get("mime_type", "image/jpeg")
        img_req = Request(img_url, headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"})
        with urlopen(img_req, timeout=12) as img_resp:
            return img_resp.read(), mime_type
    except Exception as e:
        print("DOWNLOAD_IMAGE_ERROR:", repr(e), flush=True)
        return None, None

def log_question_to_sheet(question_text, has_image=False):
    if not ORDER_WEBHOOK_URL or not question_text:
        return
    try:
        payload = json.dumps({
            "type": "question",
            "category": "استفسار",
            "question": f"[واتساب] {question_text[:450]}",
            "has_image": bool(has_image)
        }).encode("utf-8")
        req = Request(
            ORDER_WEBHOOK_URL,
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
            method="POST"
        )
        with urlopen(req, timeout=5) as _:
            pass
    except Exception:
        pass

# ==========================================
# محرك الذكاء الاصطناعي
# ==========================================
def generate_ai_reply(prompt, img_bytes=None, img_mime=None):
    inv_text = get_inventory_text()
    sys_prompt = f"""أنت المساعد الذكي الرسمي لمحل «سوق الزينة» لأسماك الزينة ومستلزمات الأحواض والحيوانات الأليفة.
أسلوبك: ودود، موجز، خبير ومباشر.

قواعد التعامل مع المخزون والأسعار:
1. اعتمد كلياً على قائمة المنتجات الحية أدناه؛ ولا تخمّن أسعاراً أو منتجات غير مذكورة.
2. لا تعرض أي صنف حالته (منتهي الصلاحية).
3. عند السؤال عن مواصفات أو تفاصيل صنف (مثل الفلاتر أو السخانات)، اذكر السعر وأبرز المواصفات المقروءة من الغلاف بأسلوب منسق.
4. إرسال الصور: إذا كان للمنتج أو العرض المطلوب "رابط_الصورة" في القائمة، ضع وسماً في نهاية ردك بالشكل التالي:
[IMAGE: الرابط_المكتوب_في_الجدول]

قائمة المنتجات والأسعار الحالية:
{inv_text}"""

    # محاولة Groq
    if groq_client:
        models = (
            ["meta-llama/llama-4-scout-17b-16e-instruct"]
            if img_bytes
            else ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"]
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
                    max_tokens=800
                )
                if resp.choices and resp.choices[0].message.content:
                    print("GROQ_OK:", m, flush=True)
                    return resp.choices[0].message.content.strip()
            except Exception as e:
                print(f"GROQ_ERROR ({m}):", repr(e), flush=True)
                continue

    # بديل Gemini
    if gemini_client:
        for m in ("gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash"):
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
                    print("GEMINI_OK:", m, flush=True)
                    return resp.text.strip()
            except Exception as e:
                print(f"GEMINI_ERROR ({m}):", repr(e), flush=True)
                continue

    return f"أهلاً بك في محل سوق الزينة 🐠\nيسعدنا تواصلك مع إدارة المحل مباشرة هنا:\nhttps://wa.me/{MAIN_SHOP_WHATSAPP}"

# ==========================================
# موجه Vercel الصائد لكافة المسارات
# ==========================================
@app.route("/", defaults={"path": ""}, methods=["GET", "POST"])
@app.route("/<path:path>", methods=["GET", "POST"])
def catch_all(path):
    if request.method == "GET":
        mode = request.args.get("hub.mode")
        token = request.args.get("hub.verify_token")
        challenge = request.args.get("hub.challenge")
        if mode == "subscribe" and token == VERIFY_TOKEN:
            return challenge, 200
        return "Al-Hamd Souq Alzina WhatsApp Bot is running on Vercel.", 200

    data = request.get_json(silent=True) or {}
    print("INCOMING_WEBHOOK:", json.dumps(data, ensure_ascii=False)[:600], flush=True)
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
                    print("PROCESSING_MSG:", sender, msg_type, flush=True)

                    if msg_type == "text":
                        text = msg.get("text", {}).get("body", "").strip()
                        if text:
                            raw_reply = generate_ai_reply(text)
                            
                            # استخراج روابط الصور وتنظيف النص المرسل للعميل
                            image_tags = re.findall(r'\[IMAGE:\s*([^\s\]]+)\]', raw_reply)
                            clean_reply = re.sub(r'\[IMAGE:\s*[^\s\]]+\]', '', raw_reply).strip()

                            # 1. إرسال النص
                            send_whatsapp_text(sender, clean_reply or raw_reply)

                            # 2. إرسال الصور التابعة
                            for raw_img in image_tags[:2]:
                                direct_url = get_direct_drive_url(raw_img)
                                if direct_url:
                                    send_whatsapp_image(sender, direct_url)

                            log_question_to_sheet(text, has_image=False)

                    elif msg_type == "image":
                        img_obj = msg.get("image", {})
                        media_id = img_obj.get("id")
                        caption = img_obj.get("caption", "").strip() or "افحص هذه الصورة واشرح لي ما يظهر فيها من تشخيص أو نصيحة للأحواض."
                        if media_id:
                            img_bytes, img_mime = download_whatsapp_image(media_id)
                            reply = generate_ai_reply(caption, img_bytes, img_mime)
                            send_whatsapp_text(sender, reply)
                            log_question_to_sheet(caption, has_image=bool(img_bytes))

    except Exception as e:
        print("WEBHOOK_ERROR:", repr(e), flush=True)

    return jsonify({"status": "ok"}), 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
