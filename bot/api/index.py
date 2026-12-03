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
PENDING_INVOICES = {}
ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

# ==========================================
# هوامش الربح الصارمة والتقريب التجاري
# ==========================================
def calculate_selling_price(category, unit, cost_price):
    cost = float(cost_price or 0)
    if cost <= 0:
        return 0.0
    
    cat = str(category or "").strip()
    u = str(unit or "").strip()
    
    if "أسماك" in cat or "كائنات حية" in cat:
        margin = 2  # 100% للكائنات الحية
    elif "معدات" in cat or "أجهزة" in cat:
        margin = 1.50  # 50% للمعدات
    elif "كجم" in u or "كيلو" in u:
        margin = 1.25  # 25% لدراي فود التجزئة بالكيلو
    elif "طعام" in cat or "أغذية" in cat:
        margin = 1.20  # 20% للمعلبات والمغلفات
    else:
        margin = 1.40  # 40% للمستلزمات والرمل
        
    raw_selling = cost * margin
    if raw_selling > 50:
        return float(math.ceil(raw_selling / 5.0) * 5)
    return float(math.ceil(raw_selling))

# ==========================================
# قراءة المخزون والأسماء البديلة الحالية
# ==========================================
def load_inventory_metadata():
    now = time.time()
    if now - INVENTORY_CACHE["ts"] < 60 and INVENTORY_CACHE["items_map"]:
        return INVENTORY_CACHE["items_map"], INVENTORY_CACHE["aliases_map"]
        
    if not SHEET_CSV_URL:
        return {}, {}
        
    try:
        req = Request(SHEET_CSV_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(req, timeout=8) as resp:
            content = resp.read().decode("utf-8-sig", errors="ignore")
        reader = csv.DictReader(io.StringIO(content))
        
        items_map = {}
        aliases_map = {}
        lines = []
        
        for row in reader:
            clean = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
            prod = clean.get("المنتج", "")
            if not prod:
                continue
                
            cat = clean.get("القسم", "عام")
            price = clean.get("السعر", "0")
            status = clean.get("التوفر", "متوفر")
            aliases = clean.get("أسماء بديلة", "")
            specs = clean.get("مواصفات الغلاف", "")
            img_url = clean.get("رابط الصورة", "")
            
            items_map[prod.lower()] = {
                "name": prod, "category": cat, "price": price, "status": status
            }
            
            if aliases:
                for al in aliases.split(","):
                    al_clean = al.strip().lower()
                    if al_clean:
                        aliases_map[al_clean] = prod

            lines.append(f"- [{cat}] {prod} | السعر: {price} ج | الحالة: {status}" +
                         (f" | مواصفات: {specs}" if specs else "") +
                         (f" | رابط_الصورة: {img_url}" if img_url else ""))

        INVENTORY_CACHE["ts"] = now
        INVENTORY_CACHE["text"] = "\n".join(lines)[:4500]
        INVENTORY_CACHE["items_map"] = items_map
        INVENTORY_CACHE["aliases_map"] = aliases_map
        return items_map, aliases_map
    except Exception as e:
        print("INVENTORY_LOAD_ERROR:", repr(e), flush=True)
        return INVENTORY_CACHE["items_map"], INVENTORY_CACHE["aliases_map"]

# ==========================================
# قراءة الفاتورة وتجهيز مسودة المرحلة الوسيطة
# ==========================================
def parse_invoice_image(img_bytes, img_mime="image/jpeg"):
    items_map, aliases_map = load_inventory_metadata()
    known_samples = ", ".join(list(items_map.keys())[:30])
    b64 = base64.b64encode(img_bytes).decode("utf-8")
    
    prompt = f"""أنت مدقق ومحاسب فواتير لمحل «سوق الزينة».
استخرج بيانات الفاتورة المرفقة بدقة بصيغة JSON فقط:
1. type: "purchase" أو "sale".
2. invoice_number: رقم الفاتورة أو "".
3. date: تاريخ الفاتورة بصيغة YYYY/MM/DD.
4. party: اسم المورد أو الشركة.
5. items: مصفوفة بالبنود، كل بند يحتوي على:
   - raw_name: اسم الصنف كما هو مكتوب بالفاتورة تماماً.
   - qty: الكمية كرقم.
   - unit_price: سعر شراء الوحدة المطبوع.
   - total: الإجمالي للبند (qty * unit_price).
   - detected_weight_kg: الوزن بالكيلو إذا كان مكتوباً على الصنف (مثل 15 أو 10)، وإلا 0.
   - category_guess: تخمين التصنيف ("طعام", "معدات أحواض", "أسماك زينة", "مستلزمات").
6. printed_total: الإجمالي المطبوع أسفل الفاتورة.

أرجع JSON فقط:"""

    payload = json.dumps({
        "contents": [{"parts": [
            {"text": prompt},
            {"inlineData": {"mimeType": img_mime, "data": b64}}
        ]}],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"}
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
            print(f"OCR_ERROR ({model}):", repr(e), flush=True)
            continue
    return None

def process_and_stage_invoice(raw_data):
    items_map, aliases_map = load_inventory_metadata()
    staged_items = []
    
    for it in raw_data.get("items", []):
        raw_name = str(it.get("raw_name", "")).strip()
        raw_qty = float(it.get("qty", 1) or 1)
        raw_price = float(it.get("unit_price", 0) or 0)
        total = float(it.get("total", 0) or (raw_qty * raw_price))
        weight_kg = float(it.get("detected_weight_kg", 0) or 0)
        cat = it.get("category_guess", "طعام")
        
        # 1) فحص هل الصنف معروف بالاسم أو بالاسم البديل؟
        matched_name = None
        if raw_name.lower() in items_map:
            matched_name = items_map[raw_name.lower()]["name"]
        elif raw_name.lower() in aliases_map:
            matched_name = aliases_map[raw_name.lower()]
            
        is_known = bool(matched_name)
        final_name = matched_name or raw_name
        
        # 2) تطبيق قاعدة العبوات الكبيرة (10 كجم فأكثر) تلقائياً
        if weight_kg >= 10:
            final_unit = "كجم"
            calc_qty = raw_qty * weight_kg
            calc_cost = round(total / calc_qty, 2)
            if not matched_name:
                final_name = f"{raw_name} (شكارة {int(weight_kg)} كجم - بالكيلو)"
        else:
            final_unit = "علبة" if ("كنز" in raw_name or "can" in raw_name.lower()) else "قطعة"
            calc_qty = raw_qty
            calc_cost = raw_price
            
        selling_price = calculate_selling_price(cat, final_unit, calc_cost)
        
        staged_items.append({
            "raw_name": raw_name,
            "name": final_name,
            "qty": calc_qty,
            "unit": final_unit,
            "cost_price": calc_cost,
            "selling_price": selling_price,
            "total": total,
            "category": cat,
            "is_known": is_known
        })
        
    return {
        "invoice_number": raw_data.get("invoice_number", ""),
        "date": raw_data.get("date", datetime.now().strftime("%Y/%m/%d")),
        "party": raw_data.get("party", "مورد نقدي"),
        "type": raw_data.get("type", "purchase"),
        "printed_total": float(raw_data.get("printed_total", 0) or sum(x["total"] for x in staged_items)),
        "items": staged_items
    }

def build_staging_summary_message(invoice_meta):
    items = invoice_meta["items"]
    calc_total = sum(float(x["total"]) for x in items)
    pr_total = float(invoice_meta["printed_total"])
    is_match = abs(calc_total - pr_total) < 1.0
    
    msg = f"📋 *مسودة فاتورة شراء — {invoice_meta['party']}*\n"
    msg += f"التاريخ: {invoice_meta['date']} | رقم: {invoice_meta['invoice_number'] or 'بدون'}\n"
    msg += "──────────────────\n"
    
    needs_attention = []
    
    for idx, it in enumerate(items, 1):
        status_icon = "✅" if it["is_known"] else "❓ صنف جديد"
        msg += f"*{idx}. {it['name']}* [{status_icon}]\n"
        msg += f"   الكمية: {it['qty']} {it['unit']} | تكلفة: {it['cost_price']:.2f} ج | سعر البيع: {it['selling_price']:.0f} ج\n"
        if not it["is_known"]:
            needs_attention.append(str(idx))
            
    msg += "──────────────────\n"
    msg += f"💰 الإجمالي المحسوب: {calc_total:.2f} ج\n"
    msg += f"🧾 الإجمالي المطبوع: {pr_total:.2f} ج " + ("(مطابق ✅)" if is_match else "⚠️ (يوجد فرق)") + "\n\n"
    
    if needs_attention:
        msg += f"⚠️ الأصناف برقم ({', '.join(needs_attention)}) جديدة أو تحتاج ضبط وحدة البيع.\n"
        
    msg += "✏️ *للتعديل الموضعي، أرسل رقم البند والتصحيح:*\n"
    msg += "• مثال لتحديد الوزن والبيع بالكيلو: `1: 15 كجم فرط`\n"
    msg += "• مثال لتعديل سعر البيع: `2: بيع 85`\n"
    msg += "• مثال لتغيير الاسم: `3: دراي قطط رويال 10 كجم`\n\n"
    msg += "للاعتماد النهائي وحفظ المخزون، أرسل: 👉 *تأكيد*\n(أو *إلغاء* للتراجع)"
    return msg

# ==========================================
# محرك التعديل الموضعي السريع (Micro-Editor)
# ==========================================
def apply_micro_edit(item, edit_text):
    text = edit_text.strip()
    
    # 1. تعديل سعر البيع مباشرة (مثال: بيع 90 أو سعر 90)
    sell_match = re.search(r'(?:بيع|سعر البيع|سعر)\s*(\d+(?:\.\d+)?)', text)
    if sell_match:
        item["selling_price"] = float(sell_match.group(1))
        return f"تم تعديل سعر البيع إلى {item['selling_price']:.0f} ج."

    # 2. تحويل لشكارة بالكيلو فرط (مثال: 15 كجم فرط أو وزن 15 أو 10 كيلو)
    weight_match = re.search(r'(\d+)\s*(?:كجم|كيلو|kg)', text)
    if weight_match:
        w = float(weight_match.group(1))
        item["unit"] = "كجم"
        item["qty"] = w
        item["cost_price"] = round(item["total"] / w, 2)
        item["selling_price"] = calculate_selling_price(item["category"], "كجم", item["cost_price"])
        item["name"] = f"{item['raw_name']} (شكارة {int(w)} كجم - بالكيلو)"
        item["is_known"] = True
        return f"تم تحويل الصنف إلى {w} كجم بتكلفة {item['cost_price']:.2f} ج/كجم وسعر بيع {item['selling_price']:.0f} ج."

    # 3. تعديل اسم الصنف وتحديده
    item["name"] = text
    item["is_known"] = True
    return f"تم تحديث اسم الصنف إلى: {text}."

# ==========================================
# حفظ الفاتورة في Google Apps Script
# ==========================================
def save_invoice_to_apps_script(invoice_data, img_bytes):
    if not ORDER_WEBHOOK_URL:
        return False, "رابط ORDER_WEBHOOK_URL غير مضبوط في Vercel"
    try:
        payload = {
            "type": "purchase_invoice",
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
        with urlopen(req, timeout=16) as resp:
            res_data = json.loads(resp.read().decode("utf-8"))
            if res_data.get("status") == "success":
                return True, res_data.get("file_url", "")
            return False, res_data.get("message", "خطأ أثناء الحفظ")
    except Exception as e:
        return False, str(e)

# ==========================================
# دوال إرسال رسائل واتساب
# ==========================================
def send_whatsapp_text(to_number, text):
    url = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"
    payload = json.dumps({"messaging_product": "whatsapp", "to": to_number, "type": "text", "text": {"body": text[:4000]}}).encode("utf-8")
    req = Request(url, data=payload, headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}", "Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=10) as resp:
            return True
    except Exception as e:
        print("WA_SEND_ERROR:", repr(e), flush=True)
        return False

def send_whatsapp_image(to_number, image_url, caption=""):
    url = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"
    data_dict = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to_number, "type": "image", "image": {"link": image_url}}
    if caption: data_dict["image"]["caption"] = caption[:1000]
    req = Request(url, data=json.dumps(data_dict).encode("utf-8"), headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}", "Content-Type": "application/json"})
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

# ==========================================
# استدعاء الذكاء الاصطناعي لمحادثات العملاء
# ==========================================
def generate_ai_reply(prompt, img_bytes=None, img_mime=None):
    items_map, _ = load_inventory_metadata()
    inv_text = INVENTORY_CACHE.get("text", "")
    sys_prompt = f"""أنت المساعد الذكي لمحل «سوق الزينة» لأسماك الزينة ومستلزمات الأحواض والحيوانات الأليفة.
أسلوبك: ودود، لبق، خبير.
قواعد المخزون: اذكر السعر والمواصفات من القائمة أدناه، ولا تعرض أي منتج حالته (غير متوفر).
إذا توفرت صورة للمنتج المطلوب، ضع وسماً في نهاية الرد: [IMAGE: الرابط]
{inv_text}"""
    
    if not img_bytes and GROQ_API_KEY:
        for m in ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"]:
            try:
                url = "https://api.groq.com/openai/v1/chat/completions"
                payload = json.dumps({"model": m, "messages": [{"role": "system", "content": sys_prompt}, {"role": "user", "content": prompt}], "temperature": 0.2, "max_tokens": 800}).encode("utf-8")
                req = Request(url, data=payload, headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"})
                with urlopen(req, timeout=7) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    return data["choices"][0]["message"]["content"].strip()
            except Exception:
                continue

    if GEMINI_API_KEY:
        for model in ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.0-flash"]:
            try:
                parts = []
                if img_bytes:
                    b64 = base64.b64encode(img_bytes).decode("utf-8")
                    parts.append({"inlineData": {"mimeType": img_mime or "image/jpeg", "data": b64}})
                parts.append({"text": f"{sys_prompt}\n\nرسالة العميل: {prompt}"})
                payload = json.dumps({"contents": [{"parts": parts}], "generationConfig": {"temperature": 0.2, "maxOutputTokens": 800}}).encode("utf-8")
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
                req = Request(url, data=payload, headers={"Content-Type": "application/json"})
                with urlopen(req, timeout=9) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    res_parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                    text = "".join([p.get("text", "") for p in res_parts if not p.get("thought")]).strip()
                    if text: return text
            except Exception:
                continue

    return f"أهلاً بك في محل سوق الزينة 🐠\nيسعدنا تواصلك مع إدارة المحل مباشرة هنا:\nhttps://wa.me/{MAIN_SHOP_WHATSAPP}"

# ==========================================
# موجه Vercel ومعالجة الأحداث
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

                    # 1. استقبال صورة (تصوير فاتورة من المدير)
                    if msg_type == "image":
                        img_obj = msg.get("image", {})
                        media_id = img_obj.get("id")
                        caption = img_obj.get("caption", "").strip()
                        img_bytes, img_mime = download_whatsapp_image(media_id) if media_id else (None, None)

                        if is_admin and img_bytes:
                            send_whatsapp_text(sender, "⏳ جاري فحص الفاتورة ومطابقتها مع أصناف المحل وهوامش الربح...")
                            raw_inv = parse_invoice_image(img_bytes, img_mime)
                            if raw_inv and raw_inv.get("items"):
                                staged = process_and_stage_invoice(raw_inv)
                                PENDING_INVOICES[sender] = {
                                    "data": staged,
                                    "img_bytes": img_bytes,
                                    "ts": time.time()
                                }
                                summary_text = build_staging_summary_message(staged)
                                send_whatsapp_text(sender, summary_text)
                                continue
                            else:
                                send_whatsapp_text(sender, "تعذر قراءة بيانات الفاتورة بوضوح. يرجى تصويرها من زاوية مستقيمة وإعادة المحاولة.")
                                continue

                        if img_bytes:
                            reply = generate_ai_reply(caption or "افحص هذه الصورة", img_bytes, img_mime)
                            send_whatsapp_text(sender, reply)

                    # 2. استقبال الرسائل النصية
                    elif msg_type == "text":
                        text = msg.get("text", {}).get("body", "").strip()

                        # أ) أوامر المدير في المرحلة الوسيطة
                        if is_admin and sender in PENDING_INVOICES:
                            pending = PENDING_INVOICES[sender]

                            # الاعتماد النهائي
                            if text in ["تأكيد", "تاكيد", "حفظ", "موافق"]:
                                send_whatsapp_text(sender, "⏳ جاري حفظ الفاتورة وتحديث المخزون وقاعدة الأسماء البديلة...")
                                ok, res = save_invoice_to_apps_script(pending["data"], pending["img_bytes"])
                                if ok:
                                    send_whatsapp_text(sender, f"✅ تم حفظ الفاتورة بنجاح وتحديث الأسعار والمخزون!\n📁 رابط الأرشيف: {res}")
                                    PENDING_INVOICES.pop(sender, None)
                                else:
                                    send_whatsapp_text(sender, f"❌ حدث خطأ أثناء الحفظ: {res}")
                                continue

                            # الإلغاء
                            if text in ["إلغاء", "الغاء", "تراجع"]:
                                PENDING_INVOICES.pop(sender, None)
                                send_whatsapp_text(sender, "تم إلغاء مسودة الفاتورة.")
                                continue

                            # التعديل الموضعي (مثال: 1: بيع 90 أو 3: 15 كجم فرط)
                            edit_match = re.match(r"^(\d+)\s*[:：\-]\s*(.+)$", text)
                            if edit_match:
                                idx = int(edit_match.group(1)) - 1
                                edit_content = edit_match.group(2).strip()
                                items = pending["data"]["items"]
                                if 0 <= idx < len(items):
                                    note = apply_micro_edit(items[idx], edit_content)
                                    send_whatsapp_text(sender, f"✅ {note}")
                                    summary_text = build_staging_summary_message(pending["data"])
                                    send_whatsapp_text(sender, summary_text)
                                    continue

                        # ب) رسائل العملاء العادية
                        raw_reply = generate_ai_reply(text)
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
