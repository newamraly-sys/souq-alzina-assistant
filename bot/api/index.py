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
ADMIN_PHONE = os.environ.get("ADMIN_PHONE", "201063512728")

PROCESSED_IDS = set()
INVENTORY_CACHE = {"ts": 0, "text": "", "items_list": []}
PENDING_INVOICES = {}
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
        return "قائمة المخزون غير متوفرة."
    try:
        req = Request(SHEET_CSV_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(req, timeout=8) as resp:
            content = resp.read().decode("utf-8-sig", errors="ignore")
        reader = csv.DictReader(io.StringIO(content))
        lines = []
        prod_names = []
        for row in reader:
            clean = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
            product = clean.get("المنتج", "")
            if not product:
                continue
            prod_names.append(product)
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

        text = "\n".join(lines)[:4500] or "لا توجد منتجات مسجلة."
        INVENTORY_CACHE["ts"] = now
        INVENTORY_CACHE["text"] = text
        INVENTORY_CACHE["items_list"] = prod_names
        return text
    except Exception as e:
        print("INVENTORY_ERROR:", repr(e), flush=True)
        return INVENTORY_CACHE["text"] or "تعذر جلب المخزون."

# ==========================================
# قراءة الفواتير بالذكاء الاصطناعي مع قاعدة الوزن
# ==========================================
def parse_invoice_image(img_bytes, img_mime="image/jpeg"):
    inventory_items = ", ".join(INVENTORY_CACHE.get("items_list", [])[:40])
    b64 = base64.b64encode(img_bytes).decode("utf-8")
    
    prompt = f"""أنت خبير فواتير ومحاسب مخازن لمحل «سوق الزينة» المتخصص في أسماك الزينة والحيوانات الأليفة.
افحص صورة الفاتورة المرفقة واستخرج بياناتها بدقة بصيغة JSON فقط:
1. type: حدد هل هي "purchase" (شراء من مورد) أم "sale" (بيع).
2. invoice_number: رقم الفاتورة المطبوع.
3. date: تاريخ الفاتورة بصيغة YYYY/MM/DD.
4. party: اسم الشركة أو المورد (مثل: مكتب علاء عمرو شبين الكوم).
5. items: مصفوفة ببنود الفاتورة، كل بند يحتوي على:
   - raw_name: اسم الصنف الحرفي المطبوع في الفاتورة.
   - name: الاسم التجاري العربي الواضح المحدد لماهية الصنف.
   - category: تصنيف الصنف من بين: ("طعام", "مستلزمات قطط وكلاب", "معدات أحواض", "أسماك زينة").
   - unit: وحدة القياس ("كجم" أو "قطعة" أو "علبة").
   - qty: الكمية كرقم (انتبه لقاعدة الشكائر الكبيرة أدناه).
   - price: سعر تكلفة الوحدة كرقم (مقرب لأقرب قرشين).
   - total: إجمالي البند (qty * price).

⭐ قاعدة هامة جداً للعبوات والشكائر الكبيرة (10 كجم فأكثر):
- الشكائر والعبوات التي تباع فرط وتجزئة بالكيلو والنصف كيلو (مثل شكائر الدراي فود ورمل القطط والأعلاف التي تزن 10 كجم أو 15 كجم أو 20 كجم أو أكثر):
  * يتم تحويل الكمية إلى عدد الكيلوجرامات:
    qty = (عدد الشكائر × وزن الشكارة بالكيلو). مثال: شكارة واحدة 15 كجم -> qty = 15.
  * سعر الوحدة يكون سعر الكيلو جرام الواحد:
    price = (إجمالي ثمن الشكارة / عدد الكيلوجرامات). مثال: 520 / 15 = 34.67 ج.
  * total = يظل مطابقاً تماماً لإجمالي الفاتورة المطبوع (520).
  * name = يوضح أنه بالكيلو مع ذكر حجم الشكارة، مثال: "دراي كلاب سيزار (بالكيلو - شكارة 15 كجم)".
  * unit = "كجم".

- باقي الأصناف (المعلبات والكنز، الأكياس الصغيرة، المستلزمات، الفلاتر):
  * تبقى بوحدتها المعتادة (قطعة / علبة) بالكمية وسعر الوحدة المطبوعين بالفاتورة.

6. printed_total: الإجمالي النهائي المطبوع أسفل الفاتورة.

أرجع كود JSON صالح فقط دون أي شروحات خارج الكود."""

    payload = json.dumps({
        "contents": [{
            "parts": [
                {"text": prompt},
                {"inlineData": {"mimeType": img_mime, "data": b64}}
            ]
        }],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json"
        }
    }).encode("utf-8")

    models = ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.0-flash"]
    for model in models:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
            req = Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urlopen(req, timeout=14) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                clean_json = re.sub(r'^```json\s*|\s*```$', '', text, flags=re.MULTILINE).strip()
                return json.loads(clean_json)
        except Exception as e:
            print(f"INVOICE_PARSE_ERROR ({model}):", repr(e), flush=True)
            continue
    return None

def save_invoice_to_apps_script(invoice_data, img_bytes):
    if not ORDER_WEBHOOK_URL:
        return False, "رابط ORDER_WEBHOOK_URL غير مضبوط في Vercel"
    try:
        is_purchase = invoice_data.get("type", "purchase") == "purchase"
        payload = {
            "type": "purchase_invoice" if is_purchase else "sales_invoice",
            "invoice_number": invoice_data.get("invoice_number", ""),
            "date": invoice_data.get("date", datetime.now().strftime("%Y/%m/%d")),
            "party": invoice_data.get("party", "مورد نقدي"),
            "items": invoice_data.get("items", []),
            "image_base64": base64.b64encode(img_bytes).decode("utf-8") if img_bytes else ""
        }
        req = Request(
            ORDER_WEBHOOK_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"}
        )
        with urlopen(req, timeout=15) as resp:
            res_data = json.loads(resp.read().decode("utf-8"))
            if res_data.get("status") == "success":
                return True, res_data.get("file_url", "")
            return False, res_data.get("message", "خطأ غير معروف")
    except Exception as e:
        return False, str(e)

# ==========================================
# إرسال رسائل ووسائط واتساب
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
        print("DOWNLOAD_ERROR:", repr(e), flush=True)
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
        req = Request(ORDER_WEBHOOK_URL, data=payload, headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"})
        with urlopen(req, timeout=5) as _:
            pass
    except Exception:
        pass

# ==========================================
# استدعاء الذكاء الاصطناعي لمحادثات العملاء
# ==========================================
def call_groq_direct(prompt, sys_prompt):
    if not GROQ_API_KEY:
        return None
    models = ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"]
    for m in models:
        try:
            url = "https://api.groq.com/openai/v1/chat/completions"
            payload = json.dumps({
                "model": m,
                "messages": [{"role": "system", "content": sys_prompt}, {"role": "user", "content": prompt}],
                "temperature": 0.2, "max_tokens": 800
            }).encode("utf-8")
            req = Request(url, data=payload, headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json", "User-Agent": "Mozilla/5.0"})
            with urlopen(req, timeout=7) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data["choices"][0]["message"]["content"].strip()
        except Exception:
            continue
    return None

def call_gemini_direct(prompt, sys_prompt, img_bytes=None, img_mime=None):
    if not GEMINI_API_KEY:
        return None
    models = ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.0-flash"]
    parts = []
    if img_bytes:
        b64 = base64.b64encode(img_bytes).decode("utf-8")
        parts.append({"inlineData": {"mimeType": img_mime or "image/jpeg", "data": b64}})
    parts.append({"text": f"{sys_prompt}\n\nرسالة العميل: {prompt}"})
    payload = json.dumps({"contents": [{"parts": parts}], "generationConfig": {"temperature": 0.2, "maxOutputTokens": 800}}).encode("utf-8")
    for model in models:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
            req = Request(url, data=payload, headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"})
            with urlopen(req, timeout=9) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                res_parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                text = "".join([p.get("text", "") for p in res_parts if not p.get("thought")]).strip()
                if text:
                    return text
        except Exception:
            continue
    return None

def generate_ai_reply(prompt, img_bytes=None, img_mime=None):
    inv_text = get_inventory_text()
    sys_prompt = f"""أنت المساعد الذكي الرسمي لمحل «سوق الزينة» لأسماك الزينة ومستلزمات الأحواض والحيوانات الأليفة.
أسلوبك: ودود، موجز، خبير ومباشر.
قواعد المخزون:
1. انظر في جدول المنتجات أدناه؛ اذكر السعر والمواصفات المطبوعة فوراً.
2. لا تعرض أي صنف حالته (منتهي الصلاحية).
3. إرسال الصور: إذا كان للصنف رابط صورة في الجدول، ضع في نهاية الرد: [IMAGE: الرابط_الموجود_في_الجدول]
قائمة المنتجات الحالية:
{inv_text}"""
    if not img_bytes:
        res = call_groq_direct(prompt, sys_prompt)
        if res: return res
    res = call_gemini_direct(prompt, sys_prompt, img_bytes, img_mime)
    if res: return res
    return f"أهلاً بك في محل سوق الزينة 🐠\nيسعدنا تواصلك مع إدارة المحل مباشرة هنا:\nhttps://wa.me/{MAIN_SHOP_WHATSAPP}"

# ==========================================
# موجه Vercel ومعالجة الرسائل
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

                    sender = msg.get("from", "")
                    msg_type = msg.get("type")
                    is_admin = (sender.endswith(ADMIN_PHONE[-9:]) or sender.endswith(MAIN_SHOP_WHATSAPP[-9:]))

                    # ----------------------------------------------------
                    # 1. استقبال صورة (تصوير فاتورة للمدير أو استفسار للعميل)
                    # ----------------------------------------------------
                    if msg_type == "image":
                        img_obj = msg.get("image", {})
                        media_id = img_obj.get("id")
                        caption = img_obj.get("caption", "").strip()
                        img_bytes, img_mime = download_whatsapp_image(media_id) if media_id else (None, None)

                        if is_admin and img_bytes:
                            send_whatsapp_text(sender, "⏳ جاري فحص الفاتورة ومطابقتها حسابياً مع تحويل العبوات الكبيرة لوحدات الكيلو...")
                            inv_data = parse_invoice_image(img_bytes, img_mime)

                            if inv_data and inv_data.get("items"):
                                items = inv_data.get("items", [])
                                calc_total = sum(float(it.get("qty", 1)) * float(it.get("price", 0)) for it in items)
                                printed_total = float(inv_data.get("printed_total") or calc_total)
                                is_match = abs(calc_total - printed_total) < 1.0

                                inv_type_ar = "فاتورة شراء (مورد)" if inv_data.get("type") == "purchase" else "فاتورة بيع (عميل)"
                                summary = f"📋 **تقرير فحص {inv_type_ar}:**\n"
                                summary += f"🔹 الجهة: {inv_data.get('party', 'غير محدد')}\n"
                                summary += f"🔹 التاريخ: {inv_data.get('date', '')} | الرقم: {inv_data.get('invoice_number', 'بدون')}\n"
                                summary += "────────────────\n"
                                summary += "**الأصناف المحسوبة للمخزن:**\n"
                                for idx, it in enumerate(items, 1):
                                    q = it.get('qty', 1)
                                    p = it.get('price', 0)
                                    t = it.get('total', q * p)
                                    u = it.get('unit', 'وحدة')
                                    summary += f"{idx}. {it.get('name')} | كمية: {q} {u} | سعر {u}: {p:.2f} ج | إجمالي: {t:.2f} ج\n"
                                summary += "────────────────\n"
                                summary += f"💰 الإجمالي المحسوب: {calc_total:.2f} ج\n"
                                summary += f"🧾 الإجمالي المطبوع: {printed_total:.2f} ج " + ("(مطابق ✅)" if is_match else "⚠️ (يوجد فرق)") + "\n\n"
                                summary += "لحفظ الفاتورة وتحديث رصيد المخزون في الشيت، أرسل:\n👉 **تأكيد**\n(أو أرسل **إلغاء** للتراجع)"

                                PENDING_INVOICES[sender] = {
                                    "data": inv_data,
                                    "img_bytes": img_bytes,
                                    "ts": time.time()
                                }
                                send_whatsapp_text(sender, summary)
                                continue
                            else:
                                send_whatsapp_text(sender, "تعذر قراءة بيانات الفاتورة بوضوح. يرجى تصويرها من زاوية مستقيمة وإعادة المحاولة.")
                                continue

                        if img_bytes:
                            reply = generate_ai_reply(caption or "افحص هذه الصورة واشرح المشكلة والنصيحة المناسبة", img_bytes, img_mime)
                            send_whatsapp_text(sender, reply)
                            log_question_to_sheet(caption or "صورة", has_image=True)

                    # ----------------------------------------------------
                    # 2. استقبال الرسائل النصية
                    # ----------------------------------------------------
                    elif msg_type == "text":
                        text = msg.get("text", {}).get("body", "").strip()

                        if is_admin and text in ["تأكيد", "تاكيد", "حفظ", "موافق"]:
                            pending = PENDING_INVOICES.get(sender)
                            if pending and (time.time() - pending["ts"] < 600):
                                send_whatsapp_text(sender, "⏳ جاري حفظ الفاتورة في الشيت وأرشفة الصورة في Drive...")
                                ok, result = save_invoice_to_apps_script(pending["data"], pending["img_bytes"])
                                if ok:
                                    send_whatsapp_text(sender, f"✅ تم حفظ الفاتورة وتحديث المخزون بنجاح!\n📁 رابط الأرشيف: {result}")
                                else:
                                    send_whatsapp_text(sender, f"❌ حدث خطأ أثناء الحفظ: {result}")
                                PENDING_INVOICES.pop(sender, None)
                                continue
                            else:
                                send_whatsapp_text(sender, "لا توجد فاتورة معلقة بانتظار التأكيد.")
                                continue

                        if is_admin and text in ["إلغاء", "الغاء", "تراجع"]:
                            if sender in PENDING_INVOICES:
                                PENDING_INVOICES.pop(sender, None)
                                send_whatsapp_text(sender, "تم إلغاء حفظ الفاتورة.")
                                continue

                        raw_reply = generate_ai_reply(text)
                        image_tags = re.findall(r'\[IMAGE:\s*([^\s\]]+)\]', raw_reply)
                        clean_reply = re.sub(r'\[IMAGE:\s*[^\s\]]+\]', '', raw_reply).strip()

                        send_whatsapp_text(sender, clean_reply or raw_reply)
                        for raw_img in image_tags[:2]:
                            direct_url = get_direct_drive_url(raw_img)
                            if direct_url:
                                send_whatsapp_image(sender, direct_url)

                        log_question_to_sheet(text, has_image=False)

    except Exception as e:
        print("WEBHOOK_ERROR:", repr(e), flush=True)

    return jsonify({"status": "ok"}), 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
