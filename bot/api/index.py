import os
import re
import csv
import io
import json
import requests
from datetime import datetime, date
from flask import Flask, request, jsonify

app = Flask(__name__)

# ==========================================
# متغيرات البيئة (تُقرأ من إعدادات Vercel)
# ==========================================
WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN", "")
PHONE_NUMBER_ID = os.getenv("PHONE_NUMBER_ID", "")
VERIFY_TOKEN = os.getenv("VERIFY_TOKEN", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
SHEET_CSV_URL = os.getenv("SHEET_CSV_URL", "")
ADMIN_PHONE = os.getenv("ADMIN_PHONE", "")  # رقم المدير للمراحل القادمة

GRAPH_API_URL = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"

# ==========================================
# الدوال المساعدة لروابط الصور والمخزون
# ==========================================
def get_direct_drive_url(url):
    """تحويل رابط مشاركة Google Drive إلى رابط صورة مباشر متوافق مع واتساب"""
    if not url or not isinstance(url, str):
        return ""
    url = url.strip()
    match = re.search(r'[-\w]{25,}', url)
    if match:
        file_id = match.group(0)
        # الرابط المباشر الأكثر استقراراً لخوادم Meta WhatsApp
        return f"https://lh3.googleusercontent.com/d/{file_id}"
    return url

def is_offer_expired(expiry_str):
    """فحص ما إذا كان العرض قد انتهت صلاحيته مقارنة بتاريخ اليوم"""
    if not expiry_str or not str(expiry_str).strip():
        return False
    clean_str = str(expiry_str).strip().replace('-', '/')
    try:
        parts = clean_str.split('/')
        if len(parts) == 3:
            # لو التاريخ بصيغة YYYY/MM/DD
            if len(parts[0]) == 4:
                exp_date = date(int(parts[0]), int(parts[1]), int(parts[2]))
            # لو التاريخ بصيغة DD/MM/YYYY
            elif len(parts[2]) == 4:
                exp_date = date(int(parts[2]), int(parts[1]), int(parts[0]))
            else:
                return False
            # يعتبر منتهياً إذا كان تاريخ الانتهاء قبل اليوم
            return exp_date < date.today()
    except Exception:
        return False
    return False

def get_inventory_context():
    """جلب بيانات المخزون من Google Sheets وتنسيقها مع المواصفات والصور والتواريخ"""
    if not SHEET_CSV_URL:
        return "بيانات المخزون غير متوفرة حالياً."

    try:
        response = requests.get(SHEET_CSV_URL, timeout=8)
        if response.status_code != 200:
            return "تعذر تحديث بيانات المخزون حالياً."

        content = response.content.decode('utf-8-sig', errors='ignore')
        reader = csv.DictReader(io.StringIO(content))
        
        items_summary = []
        today_str = date.today().strftime('%Y/%m/%d')

        for row in reader:
            # تنظيف مفاتيح الأعمدة
            clean_row = {k.strip(): v.strip() for k, v in row.items() if k}
            
            section = clean_row.get("القسم", "")
            product = clean_row.get("المنتج", "")
            price = clean_row.get("السعر", "")
            status = clean_row.get("التوفر", "متوفر")
            notes = clean_row.get("ملاحظات", "")
            expiry = clean_row.get("تاريخ الإنتهاء", "")
            img_url = clean_row.get("رابط الصورة", "")
            specs = clean_row.get("مواصفات الغلاف", "")

            if not product:
                continue

            # التحقق من صلاحية العروض
            if expiry and is_offer_expired(expiry):
                status = "منتهي الصلاحية (غير متوفر)"

            item_text = f"- الصنف: {product} | القسم: {section} | السعر: {price} ج | الحالة: {status}"
            if notes:
                item_text += f" | ملاحظات: {notes}"
            if specs:
                item_text += f" | مواصفات الغلاف: {specs}"
            if img_url:
                item_text += f" | رابط_الصورة: {img_url}"

            items_summary.append(item_text)

        inventory_data = "\n".join(items_summary)
        return f"تاريخ اليوم: {today_str}\n\nقائمة المنتجات والأسعار الحالية بالمحل:\n{inventory_data}"
    except Exception as e:
        print(f"Error reading sheet: {e}")
        return "تعذر جلب المخزون."

# ==========================================
# دوال إرسال رسائل واتساب (نص وصور)
# ==========================================
def send_whatsapp_message(to_number, text):
    """إرسال رسالة نصية عادية للعميل"""
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json"
    }
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to_number,
        "type": "text",
        "text": {"body": text}
    }
    try:
        r = requests.post(GRAPH_API_URL, headers=headers, json=payload, timeout=8)
        return r.status_code == 200
    except Exception as e:
        print(f"Error sending WhatsApp message: {e}")
        return False

def send_whatsapp_image(to_number, image_url, caption=""):
    """إرسال صورة منتج مع تعليق للعميل"""
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json"
    }
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to_number,
        "type": "image",
        "image": {
            "link": image_url
        }
    }
    if caption:
        payload["image"]["caption"] = caption

    try:
        r = requests.post(GRAPH_API_URL, headers=headers, json=payload, timeout=10)
        return r.status_code == 200
    except Exception as e:
        print(f"Error sending WhatsApp image: {e}")
        return False

# ==========================================
# استدعاء الذكاء الاصطناعي (Groq مع Gemini كبديل)
# ==========================================
def call_ai(user_msg, inventory_context):
    system_prompt = f"""أنت المساعد الذكي الرسمي لمحل «سوق الزينة» لأسماك الزينة ومستلزمات الأحواض والحيوانات الأليفة.
أسلوبك: ودود، لبق، مختصر، وخبير موثوق.

قواعد التعامل مع المخزون:
1. اعتمد كلياً على بيانات المخزون المرفقة أدناه للإجابة عن الأسعار والتوفر والمواصفات.
2. لا تعرض أي عرض مكتوب أمامه (منتهي الصلاحية).
3. عندما يسأل العميل عن منتج معين أو مواصفاته (مثل الفلاتر أو السخانات أو الأكل)، اذكر له السعر وأبرز مواصفات الغلاف المطبوعة من الشركة بأسلوب جذاب.
4. إرسال الصور: إذا كان للمنتج أو العرض المطلوب "رابط_الصورة" في الجدول، ضع في نهاية رسالتك تماماً وسماً بهذا الشكل:
[IMAGE: الرابط_المكتوب_في_الجدول]
(يمكنك وضع وسم أو وسمين بحد أقصى للرد الواحد إذا طلب العميل صوراً).

{inventory_context}"""

    # 1. المحاولة عبر Groq أولاً
    if GROQ_API_KEY:
        groq_models = ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"]
        for model in groq_models:
            try:
                res = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
                    json={
                        "model": model,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_msg}
                        ],
                        "temperature": 0.3,
                        "max_tokens": 600
                    },
                    timeout=8
                )
                if res.status_code == 200:
                    data = res.json()
                    return data["choices"][0]["message"]["content"].strip()
            except Exception:
                continue

    # 2. الاحتياطي عبر Gemini
    if GEMINI_API_KEY:
        gemini_models = ["gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-2.0-flash"]
        for g_model in gemini_models:
            try:
                g_url = f"https://generativelanguage.googleapis.com/v1beta/models/{g_model}:generateContent?key={GEMINI_API_KEY}"
                payload = {
                    "contents": [{"parts": [{"text": f"{system_prompt}\n\nرسالة العميل: {user_msg}"}]}],
                    "generationConfig": {"temperature": 0.3, "maxOutputTokens": 600}
                }
                res = requests.post(g_url, json=payload, timeout=8)
                if res.status_code == 200:
                    data = res.json()
                    parts = data["candidates"][0]["content"]["parts"]
                    text = "".join([p.get("text", "") for p in parts if not p.get("thought")]).strip()
                    if text:
                        return text
            except Exception:
                continue

    return "أهلاً بك في سوق الزينة 🐠 يسعدنا خدمتك، يرجى كتابة استفسارك وسيقوم أحد مسؤولي المحل بالرد عليك فوراً."

# ==========================================
# مسارات Webhook (الاستقبال والتحقق)
# ==========================================
@app.route("/", methods=["GET"])
@app.route("/api", methods=["GET"])
@app.route("/webhook", methods=["GET"])
def verify_webhook():
    mode = request.args.get("hub.mode")
    token = request.args.get("hub.verify_token")
    challenge = request.args.get("hub.challenge")

    if mode == "subscribe" and token == VERIFY_TOKEN:
        return challenge, 200
    return "Verification failed", 403

@app.route("/", methods=["POST"])
@app.route("/api", methods=["POST"])
@app.route("/webhook", methods=["POST"])
def webhook_handler():
    data = request.get_json(silent=True)
    if not data:
        return jsonify({"status": "no data"}), 200

    try:
        entry = data.get("entry", [])[0]
        changes = entry.get("changes", [])[0]
        value = changes.get("value", {})
        messages = value.get("messages", [])

        if not messages:
            return jsonify({"status": "no messages"}), 200

        msg = messages[0]
        from_number = msg.get("from")
        msg_type = msg.get("type")

        # معالجة الرسائل النصية من العملاء
        if msg_type == "text":
            user_text = msg.get("text", {}).get("body", "").strip()
            
            # جلب سياق المخزون والرد بالذكاء الاصطناعي
            inventory = get_inventory_context()
            raw_reply = call_ai(user_text, inventory)

            # استخراج روابط الصور وتنظيف النص الموجه للعميل
            image_tags = re.findall(r'\[IMAGE:\s*([^\s\]]+)\]', raw_reply)
            clean_reply = re.sub(r'\[IMAGE:\s*[^\s\]]+\]', '', raw_reply).strip()

            # 1. إرسال الرد النصي المكتوب
            if clean_reply:
                send_whatsapp_message(from_number, clean_reply)

            # 2. إرسال صور المنتجات إن وجدت
            for raw_img in image_tags[:2]:  # بحد أقصى صورتين لتفادي التأخير
                direct_url = get_direct_drive_url(raw_img)
                if direct_url:
                    send_whatsapp_image(from_number, direct_url)

        return jsonify({"status": "success"}), 200
    except Exception as e:
        print(f"Webhook processing error: {e}")
        return jsonify({"status": "error"}), 200

if __name__ == "__main__":
    app.run(debug=True, port=5000)
