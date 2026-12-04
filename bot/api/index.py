import os
import io
import csv
import re
import json
import time
import base64
import math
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
INVENTORY_CACHE = {"ts": 0, "text": "", "items_map": {}, "aliases_map": {}}

# ==========================================
# هوامش الربح الصارمة والتقريب التجاري
# ==========================================
def calculate_selling_price(category, unit, cost_price):
    cost = float(cost_price or 0)
    if cost <= 0: return 0.0
    cat, u = str(category or "").strip(), str(unit or "").strip()
    if "أسماك" in cat or "كائنات حية" in cat: margin = 1.70
    elif "معدات" in cat or "أجهزة" in cat: margin = 1.25
    elif "كجم" in u or "كيلو" in u: margin = 1.35
    elif "طعام" in cat or "أغذية" in cat: margin = 1.25
    else: margin = 1.40
    raw = cost * margin
    return float(math.ceil(raw / 5.0) * 5) if raw > 50 else float(math.ceil(raw))

def load_inventory_metadata():
    now = time.time()
    if now - INVENTORY_CACHE["ts"] < 60 and INVENTORY_CACHE["items_map"]:
        return INVENTORY_CACHE["items_map"], INVENTORY_CACHE["aliases_map"]
    if not SHEET_CSV_URL: return {}, {}
    try:
        req = Request(SHEET_CSV_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(req, timeout=8) as resp:
            content = resp.read().decode("utf-8-sig", errors="ignore")
        reader = csv.DictReader(io.StringIO(content))
        items_map, aliases_map, lines = {}, {}, []
        for row in reader:
            clean = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
            prod = clean.get("المنتج", "")
            if not prod: continue
            cat = clean.get("القسم", "عام")
            price = clean.get("السعر", "0")
            status = clean.get("التوفر", "متوفر")
            aliases = clean.get("أسماء بديلة", "")
            specs = clean.get("مواصفات الغلاف", "")
            img_url = clean.get("رابط الصورة", "")

            items_map[prod.lower()] = {"name": prod, "category": cat, "price": price, "status": status}
            if aliases:
                for al in aliases.split(","):
                    al_clean = al.strip().lower()
                    if al_clean: aliases_map[al_clean] = prod

            lines.append(f"- [{cat}] {prod} | السعر: {price} ج | الحالة: {status}" +
                         (f" | مواصفات: {specs}" if specs else "") +
                         (f" | بدائل_وبحث: {aliases}" if aliases else "") +
                         (f" | رابط_الصورة: {img_url}" if img_url else ""))

        INVENTORY_CACHE["ts"] = now
        INVENTORY_CACHE["text"] = "\n".join(lines)[:4500]
        INVENTORY_CACHE["items_map"] = items_map
        INVENTORY_CACHE["aliases_map"] = aliases_map
        return items_map, aliases_map
    except Exception:
        return INVENTORY_CACHE["items_map"], INVENTORY_CACHE["aliases_map"]

# ==========================================
# قراءة الفاتورة مع استخراج التعريب الصوتي للماركات
# ==========================================
def parse_invoice_image(img_bytes, img_mime="image/jpeg"):
    items_map, aliases_map = load_inventory_metadata()
    existing_items_names = list(items_map.keys())
    existing_aliases_names = list(aliases_map.keys())
    sample_known = ", ".join((existing_items_names + existing_aliases_names)[:60])

    b64 = base64.b64encode(img_bytes).decode("utf-8")
    prompt = f"""أنت مدقق فواتير لمحل «سوق الزينة». استخرج بيانات الفاتورة بصيغة JSON فقط:
1. invoice_number: رقم الفاتورة أو "".
2. date: تاريخ الفاتورة بصيغة YYYY/MM/DD.
3. party: اسم المورد.
4. items: مصفوفة بالبنود، كل بند يحتوي على:
   - raw_name: اسم الصنف الحرفي المطبوع في الفاتورة.
   - name_ar: الاسم التجاري العربي الواضح المحدد للصنف.
   - brand_arabic: النطق العربي الصوتي للماركة (مثل Doodzy -> دودزي).
   - matched_existing_name: إذا كان هذا الصنف يطابق أو يشبه أي صنف موجود بالفعل في قائمة المحل التالية: [{sample_known}]، فاكتب الاسم المسجل في المحل بالضبط هنا. وإذا كان صنفاً جديداً تماماً اكتب "".
   - qty: الكمية كرقم.
   - unit_price: سعر شراء الوحدة.
   - total: الإجمالي للبند.
   - detected_weight_kg: الوزن بالكيلو إذا وجد (مثل 15 أو 10)، وإلا 0.
   - category_guess: القسم ("طعام", "معدات أحواض", "أسماك زينة", "مستلزمات").
5. printed_total: الإجمالي المطبوع أسفل الفاتورة.

أرجع كود JSON فقط دون شروحات خارجية:"""

    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}, {"inlineData": {"mimeType": img_mime, "data": b64}}]}],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"}
    }).encode("utf-8")

    for model in ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.0-flash"]:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
            req = Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urlopen(req, timeout=14) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                clean_json = re.sub(r'^```json\s*|\s*```$', '', text, flags=re.MULTILINE).strip()
                return json.loads(clean_json)
        except Exception:
            continue
    return None

def process_invoice_items(raw_data):
    items_map, aliases_map = load_inventory_metadata()
    processed = []
    for it in raw_data.get("items", []):
        raw_name = str(it.get("raw_name", "")).strip()
        name_ar = str(it.get("name_ar", "")).strip() or raw_name
        brand_ar = str(it.get("brand_arabic", "")).strip()
        raw_qty = float(it.get("qty", 1) or 1)
        raw_price = float(it.get("unit_price", 0) or 0)
        total = float(it.get("total", 0) or (raw_qty * raw_price))
        weight_kg = float(it.get("detected_weight_kg", 0) or 0)
        cat = it.get("category_guess", "طعام")

        # مطابقة الاسم الحالي أو بالأسماء البديلة
        matched_name = items_map.get(raw_name.lower(), {}).get("name") or aliases_map.get(raw_name.lower())
        if not matched_name and brand_ar:
            matched_name = items_map.get(brand_ar.lower(), {}).get("name") or aliases_map.get(brand_ar.lower())

        final_name = matched_name or name_ar

        if weight_kg >= 10:
            final_unit = "كجم"
            calc_qty = raw_qty * weight_kg
            calc_cost = round(total / calc_qty, 2)
            if not matched_name:
                final_name = f"{name_ar} (شكارة {int(weight_kg)} كجم - بالكيلو)"
        else:
            final_unit = "علبة" if ("كنز" in raw_name or "can" in raw_name.lower()) else "قطعة"
            calc_qty = raw_qty
            calc_cost = raw_price

        selling_price = calculate_selling_price(cat, final_unit, calc_cost)

        # دمج الاسم الخام مع التعريب الصوتي ليُحفظ في عمود أسماء بديلة
        alias_tokens = [raw_name]
        if brand_ar and brand_ar not in alias_tokens:
            alias_tokens.append(brand_ar)
        combined_alias = ", ".join(alias_tokens)

        processed.append({
            "raw_name": combined_alias,
            "name": final_name,
            "qty": calc_qty,
            "unit": final_unit,
            "cost_price": calc_cost,
            "selling_price": selling_price,
            "total": total,
            "category": cat
        })

    return {
        "invoice_number": raw_data.get("invoice_number", ""),
        "date": raw_data.get("date", datetime.now().strftime("%Y/%m/%d")),
        "party": raw_data.get("party", "مورد نقدي"),
        "type": "purchase_invoice",
        "printed_total": float(raw_data.get("printed_total", 0) or sum(x["total"] for x in processed)),
        "items": processed
    }

def save_to_apps_script_direct(invoice_data, img_bytes):
    if not ORDER_WEBHOOK_URL: return False, "رابط الـ Webhook غير مضبوط"
    try:
        payload = {
            "type": "purchase_invoice",
            "invoice_number": invoice_data.get("invoice_number", ""),
            "date": invoice_data.get("date", ""),
            "party": invoice_data.get("party", ""),
            "items": invoice_data.get("items", []),
            "image_base64": base64.b64encode(img_bytes).decode("utf-8") if img_bytes else ""
        }
        req = Request(ORDER_WEBHOOK_URL, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"})
        with urlopen(req, timeout=18) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("status") == "success", data.get("file_url", "")
    except Exception as e:
        return False, str(e)

# ==========================================
# استدعاء الذكاء الاصطناعي مع المطابقة الصوتية للعملاء
# ==========================================
def generate_ai_reply(prompt):
    load_inventory_metadata()
    inv_text = INVENTORY_CACHE.get("text", "")
    
    sys_prompt = f"""أنت المساعد الذكي لمحل «سوق الزينة» لأسماك الزينة ومستلزمات الأحواض والحيوانات الأليفة.
أسلوبك: ودود، لبق، مختصر، وتتحدث بالعربية الفصحى المبسطة.

قواعد الأسماء والتعريب الصوتي الصارمة:
1. المنتجات في جدول المخزون مسجلة بأسماء رسمية وبعضها بأسماء إنجليزية (مثل: Doodzy, CEZAR, SOBO, WP-1000F, Josera, Me-O).
2. العملاء يكتبون في واتساب بالنطق الصوتي العربي فقط (مثل: "دودزي", "سيزار", "سوبو", "جوسيرا", "مياو", "دراي كنز", إلخ).
3. واجبك مطابقة كلمة العميل العربية فوراً مع الصنف الإنجليزي أو المعرب الموجود في المخزون (مثال: العميل يسأل عن "دودزي" -> يطابق فوراً "Doodzy Cat").
4. في ردك على العميل: اكتب اسم الصنف بالعربية دائماً وبنطقه الصوتي المألوف، ويمكنك وضع الاسم الإنجليزي بين قوسين للتوضيح، مثل:
   - "طعام قطط دودزي (Doodzy)"
   - "دراي كلاب سيزار (CEZAR)"
   - "فلتر باور هيد سوبو (SOBO)"
   ممنوع مخاطبة العميل بمصطلحات إنجليزية مجردة أو جافة دون تعريبها.
5. اذكر السعر وحالة التوفر، ولا تعرض أي صنف غير متوفر.
6. إذا كان للصنف رابط صورة في الجدول، ضع في نهاية ردك: [IMAGE: الرابط]

قائمة المخزون الحالية:
{inv_text}"""

    # محاولة Groq السريعة
    if GROQ_API_KEY:
        for m in ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"]:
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
                req = Request(url, data=payload, headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"})
                with urlopen(req, timeout=7) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    return data["choices"][0]["message"]["content"].strip()
            except Exception:
                continue

    # بديل Gemini
    if GEMINI_API_KEY:
        for model in ["gemini-3.5-flash-lite", "gemini-3.5-flash"]:
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
                payload = json.dumps({
                    "contents": [{"parts": [{"text": f"{sys_prompt}\n\nرسالة العميل: {prompt}"}]}],
                    "generationConfig": {"temperature": 0.2, "maxOutputTokens": 800}
                }).encode("utf-8")
                req = Request(url, data=payload, headers={"Content-Type": "application/json"})
                with urlopen(req, timeout=9) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    res_parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                    return "".join([p.get("text", "") for p in res_parts if not p.get("thought")]).strip()
            except Exception:
                continue

    return f"أهلاً بك في محل سوق الزينة 🐠 يسعدنا تواصلك مع إدارة المحل مباشرة: https://wa.me/{MAIN_SHOP_WHATSAPP}"

# ==========================================
# دوال إرسال واستقبال رسائل واتساب
# ==========================================
def send_whatsapp_text(to_number, text):
    url = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"
    payload = json.dumps({"messaging_product": "whatsapp", "to": to_number, "type": "text", "text": {"body": text[:4000]}}).encode("utf-8")
    req = Request(url, data=payload, headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}", "Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=10) as resp: return True
    except Exception: return False

def send_whatsapp_image(to_number, image_url, caption=""):
    url = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"
    data_dict = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to_number, "type": "image", "image": {"link": image_url}}
    if caption: data_dict["image"]["caption"] = caption[:1000]
    req = Request(url, data=json.dumps(data_dict).encode("utf-8"), headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}", "Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=10) as resp: return True
    except Exception: return False

def download_whatsapp_image(media_id):
    try:
        req = Request(f"https://graph.facebook.com/v21.0/{media_id}", headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"})
        with urlopen(req, timeout=8) as resp:
            media_info = json.loads(resp.read().decode("utf-8"))
        img_req = Request(media_info.get("url"), headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"})
        with urlopen(img_req, timeout=12) as img_resp:
            return img_resp.read(), media_info.get("mime_type", "image/jpeg")
    except Exception: return None, None

# ==========================================
# موجه Vercel
# ==========================================
@app.route("/", defaults={"path": ""}, methods=["GET", "POST"])
@app.route("/<path:path>", methods=["GET", "POST"])
def catch_all(path):
    if request.method == "GET":
        mode, token, challenge = request.args.get("hub.mode"), request.args.get("hub.verify_token"), request.args.get("hub.challenge")
        if mode == "subscribe" and token == VERIFY_TOKEN: return challenge, 200
        return "Al-Hamd Souq Alzina WhatsApp Bot is running on Vercel.", 200

    data = request.get_json(silent=True) or {}
    try:
        for entry in data.get("entry", []):
            for change in entry.get("changes", []):
                for msg in change.get("value", {}).get("messages", []):
                    msg_id = msg.get("id")
                    if not msg_id or msg_id in PROCESSED_IDS: continue
                    PROCESSED_IDS.add(msg_id)
                    if len(PROCESSED_IDS) > 500: PROCESSED_IDS.clear()

                    sender = msg.get("from", "")
                    msg_type = msg.get("type")
                    is_admin = (sender.endswith(ADMIN_PHONE[-9:]) or sender.endswith(MAIN_SHOP_WHATSAPP[-9:]))

                    # 1. إرسال صورة فاتورة من المدير -> ترحيل فوري للشيت
                    if msg_type == "image" and is_admin:
                        media_id = msg.get("image", {}).get("id")
                        img_bytes, img_mime = download_whatsapp_image(media_id) if media_id else (None, None)
                        if img_bytes:
                            send_whatsapp_text(sender, "⏳ جاري فحص الفاتورة والتعريب الصوتي للأصناف وأرشفة الصورة للشيت...")
                            raw_data = parse_invoice_image(img_bytes, img_mime)
                            if raw_data and raw_data.get("items"):
                                inv_processed = process_invoice_items(raw_data)
                                ok, res = save_to_apps_script_direct(inv_processed, img_bytes)
                                if ok:
                                    calc_total = sum(float(x["total"]) for x in inv_processed["items"])
                                    report = f"✅ *تم ترحيل الفاتورة للشيت وأرشفة صورتها بنجاح!*\n"
                                    report += f"🏢 المورد: {inv_processed['party']} | 💰 الإجمالي: {calc_total:.2f} ج\n"
                                    report += f"📦 عدد البنود: {len(inv_processed['items'])} صنف معرّب صوتياً\n"
                                    report += "──────────────────\n"
                                    report += "💡 *تنبيه التعلّم الذاتي:*\nتم حفظ الأسماء البديلة بالعربية والإنجليزية تلقائياً؛ ويمكنك مراجعة وتعديل أي صنف في الشيت وسيتعلم النظام تعديلاتك فوراً!"
                                    send_whatsapp_text(sender, report)
                                else:
                                    send_whatsapp_text(sender, f"❌ حدث خطأ أثناء الترحيل للشيت: {res}")
                            else:
                                send_whatsapp_text(sender, "تعذر استخراج بيانات الفاتورة بوضوح. يرجى إعادة تصويرها.")
                        continue

                    # 2. رسائل واستفسارات العملاء
                    if msg_type == "text":
                        user_text = msg.get("text", {}).get("body", "").strip()
                        raw_reply = generate_ai_reply(user_text)
                        
                        clean_reply = re.sub(r'\[IMAGE:\s*[^\s\]]+\]', '', raw_reply).strip()
                        send_whatsapp_text(sender, clean_reply or raw_reply)

                        image_tags = re.findall(r'\[IMAGE:\s*([^\s\]]+)\]', raw_reply)
                        for r_img in image_tags[:2]:
                            match = re.search(r'[-\w]{25,}', r_img)
                            if match:
                                send_whatsapp_image(sender, f"https://lh3.googleusercontent.com/d/{match.group(0)}")

    except Exception as e:
        print("WEBHOOK_ERROR:", repr(e), flush=True)

    return jsonify({"status": "ok"}), 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
