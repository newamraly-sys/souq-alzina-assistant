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
INVENTORY_CACHE = {"ts": 0, "text": "", "items_catalog": []}
ACTIVE_GEMINI_MODELS = []

DISTINCT_KEYWORDS = [
    "علاجي", "لحم", "لحمه", "لحمة", "فراخ", "دجاج", "سلمون", "تونة", "تونا",
    "مكس", "خضار", "ارانب", "رومي", "سمك", "سبيشيال", "جونيور", "كيتن", "ادلت", "بالغ"
]

KNOWN_BRANDS = [
    "ريست", "دوبي", "شوفي", "ميجما", "مجما", "كيكي", "سيزار", "سيمبا",
    "سوبو", "جوسيرا", "مياو", "رويال", "هابي كات", "دكتور بت", "برافو"
]

def normalize_ar(text):
    if not text: return ""
    t = str(text).strip().lower()
    t = re.sub(r'[أإآ]', 'ا', t)
    t = re.sub(r'ة', 'ه', t)
    t = re.sub(r'ى', 'ي', t)
    t = re.sub(r'[\u064B-\u065F]', '', t)
    t = re.sub(r'[-_()\[\]/]', ' ', t)
    return re.sub(r'\s+', ' ', t).strip()

def extract_numbers_and_units(text):
    return set(re.findall(r'(\d+(?:\.\d+)?)\s*(?:لتر|كيلو|كجم|جم|واط|w|l|kg|gm)?', str(text).lower()))

def extract_brand(text):
    n = normalize_ar(text)
    for b in KNOWN_BRANDS:
        if b in n: return b
    return ""

def is_price_conflicting(cost1, cost2, threshold=0.25):
    c1, c2 = float(cost1 or 0), float(cost2 or 0)
    if c1 <= 0 or c2 <= 0: return False
    return (abs(c1 - c2) / max(c1, c2)) > threshold

def has_conflicting_attributes(name1, name2, cost1=0, cost2=0):
    n1, n2 = normalize_ar(name1), normalize_ar(name2)
    b1, b2 = extract_brand(n1), extract_brand(n2)
    if b1 and b2 and b1 != b2: return True
    nums1, nums2 = extract_numbers_and_units(n1), extract_numbers_and_units(n2)
    if nums1 and nums2 and nums1 != nums2: return True
    for kw in DISTINCT_KEYWORDS:
        if (kw in n1) != (kw in n2): return True
    if cost1 and cost2 and is_price_conflicting(cost1, cost2): return True
    return False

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

def fetch_fresh_inventory(force=False):
    now = time.time()
    if not force and (now - INVENTORY_CACHE["ts"] < 25) and INVENTORY_CACHE["items_catalog"]:
        return INVENTORY_CACHE["items_catalog"]
    if not SHEET_CSV_URL: return []

    try:
        sep = "&" if "?" in SHEET_CSV_URL else "?"
        bust_url = f"{SHEET_CSV_URL}{sep}_nocache={int(now)}"
        req = Request(bust_url, headers={"User-Agent": "Mozilla/5.0", "Cache-Control": "no-cache"})
        with urlopen(req, timeout=8) as resp:
            content = resp.read().decode("utf-8-sig", errors="ignore")
        reader = csv.DictReader(io.StringIO(content))
        catalog = []
        lines = []
        for row in reader:
            clean = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
            prod = clean.get("المنتج", "")
            if not prod: continue
            cat = clean.get("القسم", "عام")
            price = clean.get("السعر", "0")
            status = clean.get("التوفر", "متوفر")
            aliases = clean.get("أسماء بديلة", "")
            selling_val = float(re.sub(r'[^\d.]', '', price) or 0)
            approx_cost = round(selling_val / 1.35, 2) if selling_val else 0

            catalog.append({
                "official_name": prod,
                "norm_name": normalize_ar(prod),
                "category": cat,
                "selling_price": selling_val,
                "approx_cost": approx_cost,
                "aliases": [a.strip() for a in aliases.split(",") if a.strip()],
                "norm_aliases": [normalize_ar(a) for a in aliases.split(",") if a.strip()]
            })
            lines.append(f"- [{cat}] {prod} | السعر: {price} ج | الحالة: {status}")

        INVENTORY_CACHE["ts"] = now
        INVENTORY_CACHE["text"] = "\n".join(lines)[:4500]
        INVENTORY_CACHE["items_catalog"] = catalog
        return catalog
    except Exception as e:
        print("CSV_FETCH_ERROR:", repr(e), flush=True)
        return INVENTORY_CACHE["items_catalog"]

# ==============================================================
# كاشف الموديلات النشطة تلقائياً من خوادم Google AI Studio
# ==============================================================
def discover_active_gemini_models():
    global ACTIVE_GEMINI_MODELS
    if ACTIVE_GEMINI_MODELS:
        return ACTIVE_GEMINI_MODELS
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={GEMINI_API_KEY}"
        req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            available = []
            for m in data.get("models", []):
                methods = m.get("supportedGenerationMethods", [])
                if "generateContent" in methods:
                    name = m.get("name", "").replace("models/", "")
                    available.append(name)
            
            # ترتيب الموديلات: إعطاء الأولوية لموديلات flash الخفيفة والحديثة
            priority = ["gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.5-flash", "gemini-2.0-flash"]
            sorted_models = [p for p in priority if p in available]
            for a in available:
                if a not in sorted_models and "flash" in a.lower():
                    sorted_models.append(a)
            
            ACTIVE_GEMINI_MODELS = sorted_models if sorted_models else ["gemini-3.5-flash-lite", "gemini-3.8-flash"]
            print("DISCOVERED_GEMINI_MODELS:", ACTIVE_GEMINI_MODELS, flush=True)
            return ACTIVE_GEMINI_MODELS
    except Exception as e:
        print("DISCOVER_MODELS_ERR:", repr(e), flush=True)
        return ["gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.5-flash"]

# ==============================================================
# استخراج الفاتورة البصري (OCR)
# ==============================================================
def parse_invoice_image(img_bytes, img_mime="image/jpeg"):
    b64 = base64.b64encode(img_bytes).decode("utf-8")
    prompt = """أنت نظام قراءة فواتير عالي الدقة لمحل «سوق الزينة».
استخرج بيانات الفاتورة المرفقة واقرأ كافة الأسطر حتى وإن وُجدت خطوط شطب أو علامات تدقيق يدوية.
إذا وُجد كود إنجليزي للمورد (مثل mma13-301 أو mw12-587)، اعزل الكود في supplier_code، واكتب الاسم العربي في raw_name.

أرجع كود JSON فقط بالهيكل التالي:
{
  "invoice_number": "رقم الفاتورة",
  "date": "YYYY/MM/DD",
  "party": "اسم المورد",
  "printed_total": 0.0,
  "items": [
    {
      "supplier_code": "كود الصنف الإنجليزي أو فارغ",
      "raw_name": "اسم الصنف المكتوب",
      "qty": 1,
      "unit_price": 50.0,
      "total": 50.0,
      "detected_weight_kg": 0,
      "category": "معدات أحواض أو طعام أو رمل قطط أو مستلزمات"
    }
  ]
}"""

    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}, {"inlineData": {"mimeType": img_mime, "data": b64}}]}],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 3000, "responseMimeType": "application/json"}
    }).encode("utf-8")

    models_to_try = discover_active_gemini_models()
    last_err = ""

    for model in models_to_try:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
            req = Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urlopen(req, timeout=18) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                candidates = data.get("candidates", [])
                if not candidates: continue
                parts = candidates[0].get("content", {}).get("parts", [])
                
                # استخراج نصوص الإجابة وتجاوز أجزاء الـ thought
                text_parts = [p["text"] for p in parts if "text" in p and not p.get("thought", False)]
                if not text_parts:
                    text_parts = [p["text"] for p in parts if "text" in p]
                full_text = "".join(text_parts).strip()
                
                clean_json = re.sub(r'^```json\s*|\s*```$', '', full_text, flags=re.MULTILINE).strip()
                match = re.search(r'(\{[\s\S]*\})', clean_json)
                target_json = match.group(1) if match else clean_json
                target_json = re.sub(r',\s*([\]}])', r'\1', target_json)
                
                parsed_res = json.loads(target_json)
                if parsed_res and parsed_res.get("items"):
                    return parsed_res, ""
        except HTTPError as he:
            err_body = he.read().decode("utf-8", errors="ignore")
            last_err = f"HTTP {he.code}: {err_body[:120]}"
            print(f"API_ERR ({model}):", last_err, flush=True)
        except Exception as e:
            last_err = repr(e)
            print(f"PARSER_ERR ({model}):", last_err, flush=True)

    return None, last_err

# ==============================================================
# محرك بايثون الصارم: عزل الماركات وتطبيق القواعد المحاسبية
# ==============================================================
def process_invoice_items(raw_data):
    catalog = fetch_fresh_inventory(force=True)
    processed = []
    
    for it in raw_data.get("items", []):
        supplier_code = str(it.get("supplier_code", "")).strip()
        raw_name = str(it.get("raw_name", "")).strip()
        raw_qty = float(it.get("qty", 1) or 1)
        raw_price = float(it.get("unit_price", 0) or 0)
        total = float(it.get("total", 0) or (raw_qty * raw_price))
        weight_kg = float(it.get("detected_weight_kg", 0) or 0)
        cat = it.get("category", "معدات أحواض")

        # فك الاختصارات التجارية الشائعة
        clean_name = raw_name
        clean_name = re.sub(r'\bك\b', 'كبير', clean_name)
        clean_name = re.sub(r'\bص\b', 'صغير', clean_name)
        if "ترسه" in clean_name: clean_name = clean_name.replace("ترسه", "سلحفاة مائية")
        if "خناقه" in clean_name: clean_name = clean_name.replace("خناقه", "طوق كلاب جنزير")
        if "خرطوم بمب" in clean_name: clean_name = clean_name.replace("خرطوم بمب", "خرطوم سيفون لتنظيف الحوض")

        # قاعدة السعة الافتراضية لرمل القطط (5 لتر)
        if ("رمل" in clean_name or "رمل" in cat) and not re.search(r'\d+\s*(?:لتر|كيلو|كجم|l)', clean_name.lower()):
            clean_name = f"{clean_name} 5 لتر"

        final_name = None
        norm_clean = normalize_ar(clean_name)
        norm_code = normalize_ar(supplier_code)

        # المطابقة الدقيقة مع منع تعارض الماركة أو النكهة أو السعر
        for entry in catalog:
            if norm_code and norm_code in entry["norm_aliases"]:
                final_name = entry["official_name"]
                break
            if entry["norm_name"] == norm_clean or norm_clean in entry["norm_aliases"]:
                if not has_conflicting_attributes(clean_name, entry["official_name"], raw_price, entry["approx_cost"]):
                    final_name = entry["official_name"]
                    break

        if not final_name:
            final_name = clean_name

        if weight_kg >= 10:
            final_unit = "كجم"
            calc_qty = raw_qty * weight_kg
            calc_cost = round(total / calc_qty, 2)
            if "كيلو" not in final_name:
                final_name = f"{final_name} (شكارة {int(weight_kg)} كجم - بالكيلو)"
        else:
            final_unit = "علبة" if ("كنز" in clean_name or "can" in clean_name.lower()) else "قطعة"
            calc_qty = raw_qty
            calc_cost = raw_price

        selling_price = calculate_selling_price(cat, final_unit, calc_cost)

        aliases_to_save = []
        if supplier_code: aliases_to_save.append(supplier_code)
        if raw_name and raw_name != final_name: aliases_to_save.append(raw_name)

        processed.append({
            "supplier_code": supplier_code,
            "raw_name": ", ".join(aliases_to_save) or raw_name,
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
        with urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("status") == "success", data.get("file_url", "")
    except Exception as e:
        return False, str(e)

def send_whatsapp_text(to_number, text):
    url = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"
    payload = json.dumps({"messaging_product": "whatsapp", "to": to_number, "type": "text", "text": {"body": text[:4000]}}).encode("utf-8")
    req = Request(url, data=payload, headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}", "Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=10) as resp: return True
    except Exception: return False

def download_whatsapp_image(media_id):
    try:
        req = Request(f"https://graph.facebook.com/v21.0/{media_id}", headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"})
        with urlopen(req, timeout=8) as resp:
            media_info = json.loads(resp.read().decode("utf-8"))
        img_req = Request(media_info.get("url"), headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"})
        with urlopen(img_req, timeout=14) as img_resp:
            return img_resp.read(), media_info.get("mime_type", "image/jpeg")
    except Exception: return None, None

def generate_ai_reply(prompt):
    fetch_fresh_inventory(force=False)
    inv_text = INVENTORY_CACHE.get("text", "")
    sys_prompt = f"""أنت المساعد الذكي لمحل «سوق الزينة» لأسماك الزينة والحيوانات الأليفة.
أسلوبك: ودود، لبق، ومباشر. أجب من واقع قائمة المخزون الحالية:
{inv_text}"""
    if GROQ_API_KEY:
        try:
            req = Request("https://api.groq.com/openai/v1/chat/completions",
                          data=json.dumps({"model": "llama-3.3-70b-versatile", "messages": [{"role": "system", "content": sys_prompt}, {"role": "user", "content": prompt}], "temperature": 0.3, "max_tokens": 800}).encode("utf-8"),
                          headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"})
            with urlopen(req, timeout=7) as resp:
                return json.loads(resp.read().decode("utf-8"))["choices"][0]["message"]["content"].strip()
        except Exception: pass
    return f"أهلاً بك في محل سوق الزينة 🐠 يسعدنا تواصلك مع إدارة المحل مباشرة: https://wa.me/{MAIN_SHOP_WHATSAPP}"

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

                    # معالجة فاتورة الشراء من المدير
                    if msg_type == "image" and is_admin:
                        media_id = msg.get("image", {}).get("id")
                        img_bytes, img_mime = download_whatsapp_image(media_id) if media_id else (None, None)
                        if img_bytes:
                            send_whatsapp_text(sender, "⏳ جاري فحص الفاتورة عبر الموديل النشط وتدقيق الأصناف للشيت...")
                            raw_data, err_details = parse_invoice_image(img_bytes, img_mime)
                            if raw_data and raw_data.get("items"):
                                inv_processed = process_invoice_items(raw_data)
                                ok, res = save_to_apps_script_direct(inv_processed, img_bytes)
                                if ok:
                                    calc_total = sum(float(x["total"]) for x in inv_processed["items"])
                                    report = f"✅ *تم ترحيل الفاتورة بنجاح!*\n"
                                    report += f"🏢 المورد: {inv_processed['party']} | 💰 الإجمالي: {calc_total:.2f} ج\n"
                                    report += f"📦 عدد البنود: {len(inv_processed['items'])} صنف\n"
                                    report += "──────────────────\n"
                                    for idx, it in enumerate(inv_processed["items"], 1):
                                        code_txt = f" [{it['supplier_code']}]" if it.get("supplier_code") else ""
                                        report += f"{idx}. {it['name']}{code_txt} — {it['qty']} {it['unit']} (تكلفة: {it['cost_price']:.2f} ج)\n"
                                    report += "──────────────────\n"
                                    report += "💡 عزل الماركات والنكهات مفعل، وأي تعديل تدخله بالشيت يتعلمه النظام فوراً."
                                    send_whatsapp_text(sender, report)
                                else:
                                    send_whatsapp_text(sender, f"❌ حدث خطأ أثناء الترحيل: {res}")
                            else:
                                err_msg = f" (السبب التقني: {err_details})" if err_details else ""
                                send_whatsapp_text(sender, f"تعذر قراءة بيانات الفاتورة بوضوح{err_msg}.")
                        continue

                    # استفسارات العملاء
                    if msg_type == "text":
                        user_text = msg.get("text", {}).get("body", "").strip()
                        reply = generate_ai_reply(user_text)
                        clean_reply = re.sub(r'\[IMAGE:\s*[^\s\]]+\]', '', reply).strip()
                        send_whatsapp_text(sender, clean_reply or reply)

    except Exception as e:
        print("WEBHOOK_ERROR:", repr(e), flush=True)

    return jsonify({"status": "ok"}), 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
