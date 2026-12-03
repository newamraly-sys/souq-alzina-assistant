import os
import io
import csv
import re
import json
import time
import base64
from datetime import datetime, timezone, timedelta, date
from urllib.request import urlopen, Request
from urllib.error import HTTPError
from flask import Flask, request, jsonify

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
MAIN_SHOP_WHATSAPP = os.environ.get("MAIN_SHOP_WHATSAPP", "201063512728")

PROCESSED_IDS = set()
INVENTORY_CACHE = {"ts": 0, "text": "", "items_count": 0}
ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

# ==========================================
# معالجة روابط الصور والمخزون
# ==========================================
def get_direct_drive_url(url):
    if not url or not isinstance(url, str):
        return ""
    clean = url.strip()
    match = re.search(r'[-\w]{25,}', clean)
    if match:
        return f"https://lh3.googleusercontent.com/d/{match.group(0)}"
    return clean

def is_offer_expired(expiry_str):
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
    now = time.time()
    if now - INVENTORY_CACHE["ts"] < 60 and INVENTORY_CACHE["text"]:
        return INVENTORY_CACHE["text"]
    if not SHEET_CSV_URL:
        return "قائمة المخزون غير متوفرة (SHEET_CSV_URL غير مضبوط)."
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

        text = "\n".join(lines)[:4500] or "لا توجد منتجات مسجلة في الشيت."
        INVENTORY_CACHE["ts"] = now
        INVENTORY_CACHE["text"] = text
        INVENTORY_CACHE["items_count"] = len(lines)
        return text
    except Exception as e:
        print("INVENTORY_FETCH_ERROR:", repr(e), flush=True)
        return f"خطأ في قراءة الشيت: {e}"

# ==========================================
# استدعاء نماذج الذكاء الاصطناعي مع إظهار التشخيص
# ==========================================
def call_gemini_direct(prompt, sys_prompt, img_bytes=None, img_mime=None):
    if not GEMINI_API_KEY:
        return None, "GEMINI_API_KEY فارغ في Vercel"
    models = ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.0-flash"]
    
    parts = []
    if img_bytes:
        b64 = base64.b64encode(img_bytes).decode("utf-8")
        parts.append({"inlineData": {"mimeType": img_mime or "image/jpeg", "data": b64}})
    parts.append({"text": f"{sys_prompt}\n\nرسالة العميل: {prompt}"})

    payload = json.dumps({
        "contents": [{"parts": parts}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 800}
    }).encode("utf-8")

    last_err = ""
    for model in models:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
            req = Request(url, data=payload, headers={
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0"
            })
            with urlopen(req, timeout=9) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                res_parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                text = "".join([p.get("text", "") for p in res_parts if not p.get("thought")]).strip()
                if text:
                    return text, None
        except HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")[:150]
            last_err = f"Gemini {model} (HTTP {e.code}): {err_body}"
        except Exception as e:
            last_err = f"Gemini {model}: {e}"
    return None, last_err

def call_groq_direct(prompt, sys_prompt):
    if not GROQ_API_KEY:
        return None, "GROQ_API_KEY فارغ في Vercel"
    models = ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"]
    last_err = ""
    for m in models:
        try:
            url = "https://api.groq.com/openai/v1/chat/completions"
            payload = json.dumps({
                "model": m,
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": prompt}
                ],
                "temperature": 0.2,
                "max_tokens": 800
            }).encode("utf-8")
            req = Request(url, data=payload, headers={
                "Authorization": f"Bearer {GROQ_API_KEY}",
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0"
            })
            with urlopen(req, timeout=7) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                text = data["choices"][0]["message"]["content"].strip()
                if text:
                    return text, None
        except HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")[:150]
            last_err = f"Groq {m} (HTTP {e.code}): {err_body}"
        except Exception as e:
            last_err = f"Groq {m}: {e}"
    return None, last_err

def run_self_diagnostic():
    """فحص فوري شامل لحالة الشيت والذكاء الاصطناعي"""
    inv = get_inventory_text()
    items_count = INVENTORY_CACHE.get("items_count", 0)
    sheet_ok = "✅ متصل (عدد المنتجات: " + str(items_count) + ")" if items_count > 0 else f"❌ خلل: {inv[:100]}"
    
    g_res, g_err = call_groq_direct("مرحبا", "أجب بكلمة: جاهز")
    groq_status = "✅ سليم" if g_res else f"❌ {g_err}"

    gem_res, gem_err = call_gemini_direct("مرحبا", "أجب بكلمة: جاهز")
    gemini_status = "✅ سليم" if gem_res else f"❌ {gem_err}"

    report = f"🔍 **تقرير فحص مساعد سوق الزينة:**\n"
    report += f"📊 الشيت: {sheet_ok}\n"
    report += f"⚡ Groq: {groq_status}\n"
    report += f"✨ Gemini: {gemini_status}\n"
    report += f"📱 الهاتف: {PHONE_NUMBER_ID[-4:]} | المفتاح: {'موجود' if WHATSAPP_TOKEN else 'مفقود'}"
    return report

def generate_ai_reply(prompt, img_bytes=None, img_mime=None):
    inv_text = get_inventory_text()
    sys_prompt = f"""أنت المساعد الذكي الرسمي لمحل «سوق الزينة» لأسماك الزينة ومستلزمات الأحواض والحيوانات الأليفة.
أسلوبك: ودود، موجز، خبير ومباشر.

قواعد المخزون الإلزامية:
1. انظر في جدول المنتجات أدناه؛ إذا سأل العميل عن منتج موجود، اذكر اسمه وسعره وتفاصيل غلافه المطبوعة فوراً.
2. لا تعرض أي صنف حالته (منتهي الصلاحية).
3. إرسال الصور: إذا كان للصنف المطلوب رابط صورة في الجدول، ضع في نهاية ردك حصراً:
[IMAGE: الرابط_الموجود_في_الجدول]

قائمة المنتجات والأسعار الحالية:
{inv_text}"""

    # فحص Groq أولاً
    if not img_bytes:
        res, err = call_groq_direct(prompt, sys_prompt)
        if res:
            return res

    # فحص Gemini
    res, err = call_gemini_direct(prompt, sys_prompt, img_bytes, img_mime)
    if res:
        return res

    return f"أهلاً بك في محل سوق الزينة 🐠\nيسعدنا تواصلك مع إدارة المحل مباشرة هنا:\nhttps://wa.me/{MAIN_SHOP_WHATSAPP}"

# ==========================================
# إرسال رسائل واتساب
# ==========================================
def send_whatsapp_text(to_number, text):
    url = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"
    payload = json.dumps({
        "messaging_product": "whatsapp",
        "to": to_number,
        "type": "text",
        "text": {"body": text[:4000]}
    }).encode("utf-8")
    req = Request(url, data=payload, headers={
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json"
    })
    try:
        with urlopen(req, timeout=10) as resp:
            return True
    except Exception as e:
        print("WA_SEND_ERROR:", repr(e), flush=True)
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
    req = Request(url, data=payload, headers={
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json"
    })
    try:
        with urlopen(req, timeout=10) as resp:
            return True
    except Exception as e:
        print("WA_IMAGE_ERROR:", repr(e), flush=True)
        return False

# ==========================================
# موجه Vercel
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
                        
                        # أمر الفحص التشخيصي المباشر
                        if text in ["/فحص", "فحص", "test", "/test"]:
                            report = run_self_diagnostic()
                            send_whatsapp_text(sender, report)
                            continue

                        raw_reply = generate_ai_reply(text)
                        image_tags = re.findall(r'\[IMAGE:\s*([^\s\]]+)\]', raw_reply)
                        clean_reply = re.sub(r'\[IMAGE:\s*[^\s\]]+\]', '', raw_reply).strip()

                        send_whatsapp_text(sender, clean_reply or raw_reply)

                        for raw_img in image_tags[:2]:
                            direct_url = get_direct_drive_url(raw_img)
                            if direct_url:
                                send_whatsapp_image(sender, direct_url)

    except Exception as e:
        print("WEBHOOK_ERROR:", repr(e), flush=True)

    return jsonify({"status": "ok"}), 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
