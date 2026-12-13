import os
import io
import csv
import re
import json
import time
import base64
from datetime import datetime, timezone, timedelta
from urllib.request import urlopen, Request
from flask import Flask, request, jsonify
from pypdf import PdfReader
from groq import Groq
from google import genai
from google.genai import types

app = Flask(__name__)

# ==========================================
# 1. إعدادات البيئة والمفاتيح (Environment Variables)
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

groq_client = Groq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None
gemini_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

# النماذج المعتمدة للرؤية والنصوص (gemini-3.8-flash يعمل مجاناً ويدعم الصور)
VISION_MODELS = [
    "gemini-3.8-flash",
    "gemini-2.5-flash",
    "gemini-2.0-flash",
]

TEXT_FALLBACK_MODELS = [
    "gemini-3.8-flash",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.0-flash",
]

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
PROCESSED_IDS = set()
INVENTORY_CACHE = {"ts": 0, "text": "", "items": [], "raw_csv": ""}
WORKING_GROQ_MODEL = None

# ==========================================
# 2. تحميل المراجع العلمية المحلية (References)
# ==========================================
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

# ==========================================
# 3. إدارة المخزون والمطابقة الذكية مع Google Sheets
# ==========================================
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

def refresh_inventory_cache(force=False):
    now = time.time()
    if not force and (now - INVENTORY_CACHE["ts"] < 30) and INVENTORY_CACHE["text"]:
        return
    if not SHEET_CSV_URL:
        INVENTORY_CACHE["text"] = "لا توجد قائمة أسعار محدثة حالياً."
        return

    try:
        sep = "&" if "?" in SHEET_CSV_URL else "?"
        bust_url = f"{SHEET_CSV_URL}{sep}_ts={int(now)}"
        req = Request(bust_url, headers={"User-Agent": "Mozilla/5.0", "Cache-Control": "no-cache"})
        with urlopen(req, timeout=8) as resp:
            content = resp.read().decode("utf-8-sig")

        reader = csv.DictReader(io.StringIO(content))
        today = get_egypt_today()
        lines = []
        items_list = []

        for row in reader:
            clean = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
            product = clean.get("المنتج", "")
            if not product:
                continue

            exp = parse_expiry_date(clean.get("تاريخ الانتهاء") or clean.get("تاريخ الإنتهاء") or "")
            if exp and exp < today:
                continue

            cat = clean.get("القسم") or "عام"
            price = clean.get("السعر") or "تواصل للسعر"
            status = clean.get("التوفر") or "متوفر"
            notes = clean.get("ملاحظات") or ""
            img_url = clean.get("رابط الصورة") or ""
            specs = clean.get("مواصفات الغلاف") or ""
            aliases = clean.get("أسماء بديلة") or ""

            items_list.append({
                "product": product,
                "category": cat,
                "price": price,
                "status": status,
                "notes": notes,
                "image": img_url,
                "specs": specs,
                "aliases": aliases
            })

            note_str = f" ({notes})" if notes else ""
            spec_str = f" [مواصفات: {specs[:80]}]" if specs else ""
            lines.append(f"- [{cat}] {product} | السعر: {price} ج | الحالة: {status}{note_str}{spec_str}")

        INVENTORY_CACHE["items"] = items_list
        INVENTORY_CACHE["text"] = "\n".join(lines)[:8000] or "لا توجد منتجات مسجلة حالياً."
        INVENTORY_CACHE["raw_csv"] = content
        INVENTORY_CACHE["ts"] = now
    except Exception as e:
        print("INVENTORY_FETCH_ERROR:", repr(e), flush=True)

def get_compact_catalog_for_prompt():
    refresh_inventory_cache()
    items = INVENTORY_CACHE.get("items", [])
    if not items:
        return "لا توجد منتجات مسجلة في الشيت حالياً."

    entries = []
    for it in items[:150]:
        product = it.get("product", "")
        cat = it.get("category", "عام")
        price = it.get("price", "تواصل للسعر")
        status = it.get("status", "متوفر")
        aliases = f" | بدائل: {it['aliases']}" if it.get("aliases") else ""
        entries.append(f"• {product} [{cat}] — السعر: {price} ج — الحالة: {status}{aliases}")
    return "\n".join(entries)

def _norm_ar_text(s: str) -> str:
    s = (s or "").translate(ARABIC_DIGITS).lower().strip()
    s = re.sub(r"[إأآا]", "ا", s)
    s = s.replace("ة", "ه").replace("ى", "ي")
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()

def search_catalog_fallback(prompt):
    """خط دفاع مجاني: الرد المباشر بأسعار وتوفر الأصناف عند تعطل الذكاء الاصطناعي"""
    refresh_inventory_cache()
    items = INVENTORY_CACHE.get("items", [])
    if not items:
        return None

    p_norm = _norm_ar_text(prompt)
    if not p_norm:
        return None

    p_tokens = {w for w in p_norm.split() if len(w) >= 2}
    scored = []

    for it in items:
        prod_norm = _norm_ar_text(it.get("product", ""))
        aliases_norm = _norm_ar_text(it.get("aliases", ""))
        cat_norm = _norm_ar_text(it.get("category", ""))

        score = 0
        if prod_norm and prod_norm in p_norm:
            score += 10
        if aliases_norm:
            for a in aliases_norm.split(","):
                a_clean = a.strip()
                if a_clean and a_clean in p_norm:
                    score += 8

        prod_tokens = {w for w in prod_norm.split() if len(w) >= 2}
        common = p_tokens & prod_tokens
        if common:
            score += len(common) * 2

        if cat_norm and any(w in p_norm for w in cat_norm.split() if len(w) >= 3):
            score += 1

        if score > 0:
            is_avail = "غير" not in (it.get("status") or "")
            scored.append((1 if is_avail else 0, score, it))

    if not scored:
        return None

    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    top_matches = [x[2] for x in scored[:5]]

    reply_lines = ["أهلاً بك في محل «سوق الزينة» 🐠\nإليك أحدث بيانات الأصناف المطابقة من القائمة:"]
    for m in top_matches:
        status_val = m.get("status") or "متوفر"
        price_val = m.get("price") or "تواصل للسعر"
        reply_lines.append(f"▫️ *{m['product']}* ({m.get('category', 'عام')})\n   السعر: *{price_val} ج* | الحالة: *{status_val}*")
        if m.get("specs"):
            reply_lines.append(f"   ℹ️ المواصفات: {m['specs'][:120]}")

    reply_lines.append(f"\nللحجز أو الاستفسار المباشر، يسعدنا تواصلك مع إدارة المحل:\nhttps://wa.me/{MAIN_SHOP_WHATSAPP}")
    return "\n".join(reply_lines)

def get_direct_drive_url(drive_url):
    url = (drive_url or "").strip()
    if not url:
        return ""
    m = re.search(r'/d/([a-zA-Z0-9_-]+)', url) or re.search(r'[?&]id=([a-zA-Z0-9_-]+)', url)
    if m:
        return f"https://lh3.googleusercontent.com/d/{m.group(1)}"
    return url

def get_active_groq_models(img_bytes=False):
    global WORKING_GROQ_MODEL
    if not groq_client:
        return []
    if not img_bytes and WORKING_GROQ_MODEL:
        return [WORKING_GROQ_MODEL]

    fallback_text = ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"]
    fallback_vision = ["meta-llama/llama-4-scout-17b-16e-instruct"]

    try:
        all_models = [m.id for m in groq_client.models.list().data]
        skip = ("whisper", "tts", "guard", "embed", "playai", "orpheus")
        chat_models = [m for m in all_models if not any(s in m.lower() for s in skip)]
        if not chat_models:
            return fallback_vision if img_bytes else fallback_text

        if img_bytes:
            vision = [m for m in chat_models if any(k in m.lower() for k in ("vision", "llama-4", "scout", "maverick"))]
            return vision[:3] if vision else fallback_vision

        preferred = [m for m in chat_models if any(k in m.lower() for k in ("llama-3.3-70b", "llama-3.1-8b", "llama", "qwen"))]
        ordered = preferred + [m for m in chat_models if m not in preferred]
        return ordered[:4] if ordered else fallback_text
    except Exception as e:
        print("GROQ_LIST_ERROR:", repr(e), flush=True)
        return fallback_vision if img_bytes else fallback_text

def select_relevant_knowledge(user_query, max_chars=3000):
    q = _norm_ar_text(user_query)
    selected, used = [], set()

    for k, v in DOCS_DICT.items():
        kl = k.lower()
        if "shop" in kl or "01_" in kl:
            selected.append(v)
            used.add(k)

    routes = [
        (["قط", "قطه", "كلب", "طائر", "طيور", "سلحفاه", "سلاحف"], ["pet", "cat", "bird", "03_", "06_"]),
        (["مرض", "علاج", "نقط", "تعفن", "فطريات", "مات", "صوره", "تشخيص"], ["disease", "05_", "02_"]),
        (["فلتر", "ميديا", "نيتروجين", "امونيا", "كلور", "تغيير"], ["water", "filtration", "07_", "02_"]),
        (["نبات", "مزروع", "طحالب", "اضاءه", "سماد"], ["planted", "algae", "08_"]),
        (["اكل", "طعام", "تغذيه", "تفريخ", "بيض", "ولاده"], ["nutrition", "breeding", "09_"]),
        (["حساب", "لتر", "سخان", "واط", "كهرباء", "انقطاع"], ["equipment", "emergencies", "10_"]),
        (["سمك", "اسماك", "جولدن", "جوبي", "فايتر", "توافق"], ["fish", "compat", "02_", "04_"]),
    ]

    for keywords, tags in routes:
        if any(w in q for w in keywords):
            for k, v in DOCS_DICT.items():
                if k not in used and any(t in k.lower() for t in tags):
                    selected.append(v)
                    used.add(k)

    if len(selected) <= 1:
        for k, v in DOCS_DICT.items():
            if k not in used and any(t in k.lower() for t in ("02_", "07_", "10_")):
                selected.append(v)
                used.add(k)
                if len(selected) >= 3:
                    break

    return "\n\n".join(selected)[:max_chars]

def build_system_prompt(knowledge_text):
    refresh_inventory_cache()
    inv_text = INVENTORY_CACHE.get("text", "")
    
    # 1. سحب وتجميع الأسماء البديلة والمرادفات المسجلة في الشيت تلقائياً
    learned_aliases = []
    items = INVENTORY_CACHE.get("items", [])
    for it in items:
        if it.get("aliases"):
            learned_aliases.append(f"• الصنف [{it['product']}] يُطلَب أيضاً بـ: ({it['aliases']})")
    
    aliases_context = "\n".join(learned_aliases[:45])

    # 2. توجيه الذكاء الاصطناعي للاعتماد على مرادفات وقاموس الشيت
    return f"""
قواعد «البيع بالأفكار» والمنفعة والتوجيه:
- شخّص وضع العميل أولاً (مبتدئ، أو مطوّر/صاحب وضع قائم، أو صاحب استفسار/مشكلة) دون إثقاله بالأسئلة.
- طمئن المبتدئ ببساطة البداية، وأشعره أنك معه في أي وقت لأي استفسار أو متابعة حتى تنجح تجربته بإذن الله، مع توجيهه للإدارة في الأمور التجارية/الطلبات أو للطبيب البيطري/المختص في الحالات الحرجة.
- حدّد الأساسيات الكافية للمرحلة الأولى، وطمئنه أن الاكتفاء بها كافٍ تماماً الآن؛ وهذا لا يعني الصدّ عن الزيادة أو التطوير، بل وضّح له الخيارات الطوعية وفوائدها بأمانة إذا رغب في زيادة الكفاءة أو الراحة أو الشكل الآن أو لاحقاً والقرار له.
- افترض «الصفر المعرفي» واشرح الخطوات والتنبيهات البسيطة بلغة لطيفة وغير منفرة، وقدّم المنفعة الصادقة دون ضغط بيعي.
- القطط: لا نبيع القطط، ولكن تتوفر قطط للتبني لمن يرغب في رعايتها مع إمكانية الاستفسار عن المتاح حالياً، وتتوفر كافة مستلزماتها بأفضل جودة وسعر.
- الكلاب: لا نبيع الكلاب حالياً، ولكن تتوفر كافة مستلزماتها بأفضل جودة وسعر.
أنت المساعد الذكي لمحل «سوق الزينة». مرجعيتك المطلقة الأولى هي جدول بيانات الشيت وقاموس المحل الموضحين أدناه.

قواعد فهم مصطلحات السوق (المعتمدة بالشيت):
1. كلمة «دراي» أو «دراي فود»: تعني طعام قطط أو كلاب مجفف فقط، ولا تعني رمل أو تواليت.
2. كلمة «كنز» أو «ظرف» أو «معلبات»: تعني طعام رطب (ويت فود).
3. استعن بجدول المرادفات المتعلمة من الشيت أدناه لمعرفة نية العميل عند استخدام أسماء عامية:
{aliases_context}

القواعد السلوكية:
- أجب بترحيب لطيف وإيجاز يناسب واتساب مستنداً لقائمة الأسعار الرسمية.
- إذا سأل العميل عن صنف مستخدماً اسماً عامياً أو بديلاً، طابقه مع المنتج الرسمي واعرض سعره وحالته.
- إذا لم يتوفر الصنف، اقترح أقرب بديل متوفر، ثم أرفق رابط إدارة المحل: https://wa.me/{MAIN_SHOP_WHATSAPP}

--- قائمة المخزون والأسعار الحية من الشيت ---
{inv_text}

--- مراجع علمية استرشادية ---
{knowledge_text}
"""

def generate_ai_reply(prompt, img_bytes=None, img_mime=None):
    global WORKING_GROQ_MODEL
    kb = select_relevant_knowledge(prompt + (" صورة تشخيص" if img_bytes else ""), max_chars=3500)
    sys_prompt = build_system_prompt(kb)

    # 1. التجربة الأولى: محرك Groq السريع
    if groq_client:
        models = get_active_groq_models(bool(img_bytes))
        for m in models:
            try:
                if img_bytes:
                    b64 = base64.b64encode(img_bytes).decode("utf-8")
                    user_content = [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{img_mime or 'image/jpeg'};base64,{b64}"}
                        }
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
                    max_tokens=800,
                    timeout=5.0
                )
                if resp.choices and resp.choices[0].message.content:
                    if not img_bytes:
                        WORKING_GROQ_MODEL = m
                    print(f"GROQ_SUCCESS: {m}", flush=True)
                    return resp.choices[0].message.content.strip()
            except Exception as e:
                if not img_bytes and WORKING_GROQ_MODEL == m:
                    WORKING_GROQ_MODEL = None
                print(f"GROQ_FAIL ({m}):", repr(e), flush=True)
                continue

    # 2. خط الدفاع الثاني: محرك Gemini
    if gemini_client:
        candidate_models = VISION_MODELS if img_bytes else TEXT_FALLBACK_MODELS
        for m in candidate_models:
            try:
                parts = [types.Part.from_text(text=prompt)]
                if img_bytes:
                    parts.append(types.Part.from_bytes(data=img_bytes, mime_type=img_mime or "image/jpeg"))

                resp = gemini_client.models.generate_content(
                    model=m,
                    contents=[types.Content(role="user", parts=parts)],
                    config=types.GenerateContentConfig(
                        system_instruction=sys_prompt,
                        temperature=0.3,
                        max_output_tokens=800
                    )
                )
                if resp.text:
                    print(f"GEMINI_SUCCESS: {m}", flush=True)
                    return resp.text.strip()
            except Exception as e:
                print(f"GEMINI_FAIL ({m}):", repr(e), flush=True)
                continue

    # 3. خط الأمان التلقائي: استخراج الرد من المخزون مباشرة إذا تعطلت المحركات
    fallback_catalog = search_catalog_fallback(prompt)
    if fallback_catalog:
        return fallback_catalog

    # 4. رسالة الطوارئ عند انقطاع الاتصال التام
    return f"أهلاً بك في محل سوق الزينة 🐠\nيسعدنا تواصلك مع إدارة المحل مباشرة لإفادتك فوراً:\nhttps://wa.me/{MAIN_SHOP_WHATSAPP}"

def parse_invoice_image(img_bytes, img_mime="image/jpeg"):
    """قراءة وتحليل الفواتير بدقة عبر نماذج الرؤية المعتمدة مع إخراج JSON"""
    if not gemini_client:
        return None, "مفتاح GEMINI_API_KEY غير مضبوط بالسيرفر."

    catalog_context = get_compact_catalog_for_prompt()
    prompt = f"""
أنت مدقق حسابات ومخازن خبير لمحل «سوق الزينة».
اقرأ صورة الفاتورة المرفقة بدقة تامة واستخرج بنودها في كائن JSON مطابق تماماً للهيكل الآتي:
{{
  "invoice_number": "رقم الفاتورة أو فارغ",
  "date": "التاريخ بصيغة YYYY-MM-DD أو اليوم",
  "party": "اسم المورد أو الشركة",
  "items": [
    {{
      "supplier_code": "كود الصنف الإنجليزي إن وجد مثل mma13-301 أو فارغ",
      "raw_name": "اسم الصنف المطبوع بالفاتورة نصاً",
      "name_ar": "الاسم العربي التجاري الواضح المحدد لماهية الصنف",
      "brand_arabic": "النطق العربي للماركة مثل سوبو أو دودزي",
      "matched_existing_name": "اسم الصنف المطابق تماماً من دليل المحل أدناه إذا وجد تطابق وإلا فارغ",
      "qty": 1,
      "unit_price": 0.0,
      "total": 0.0,
      "detected_weight_kg": 0,
      "detected_wattage": 0,
      "category_guess": "معدات أحواض أو طعام أو أسماك زينة أو مستلزمات"
    }}
  ],
  "printed_total": 0.0
}}

القواعد الصارمة:
1. تجاهل أي شخبطة أو خطوط قلم جاف مارة فوق الأرقام والبنود.
2. اعزل كود المورد في supplier_code ولا تدمج ماركات مختلفة أبداً.
3. استخرج قدرة الواط (W) في detected_wattage إذا كان الصنف جهازاً كهربائياً (سخان، كشاف، فلتر).
4. فرّق بدقة بين أطعمة القطط والكلاب.
5. لا تضع قيمة في matched_existing_name إلا إذا كان الصنف مطابقاً بوضوح لصنف في دليل المحل أدناه.

دليل الأصناف المعتمدة حالياً للربط:
{catalog_context}
"""
    last_err = ""
    for model_name in VISION_MODELS:
        try:
            parts = [
                types.Part.from_text(text=prompt),
                types.Part.from_bytes(data=img_bytes, mime_type=img_mime or "image/jpeg")
            ]
            resp = gemini_client.models.generate_content(
                model=model_name,
                contents=[types.Content(role="user", parts=parts)],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.0
                )
            )
            raw_text = (resp.text or "").strip()
            if raw_text:
                clean_json = re.sub(r'^```json\s*|\s*```$', '', raw_text, flags=re.MULTILINE).strip()
                data = json.loads(clean_json)
                if isinstance(data, dict):
                    items = data.get("items")
                    if not isinstance(items, list):
                        items = []
                    normalized_items = []
                    for it in items:
                        if not isinstance(it, dict):
                            continue
                        item_copy = dict(it)
                        name_val = str(
                            item_copy.get("name_ar")
                            or item_copy.get("name")
                            or item_copy.get("raw_name")
                            or ""
                        ).strip()
                        raw_val = str(item_copy.get("raw_name") or name_val).strip()
                        if name_val:
                            item_copy["name_ar"] = name_val
                            item_copy["raw_name"] = raw_val
                            item_copy.setdefault("name", name_val)
                            normalized_items.append(item_copy)
                    data["items"] = normalized_items
                    return data, None
        except Exception as e:
            last_err = str(e)
            print(f"INVOICE_OCR_ERROR ({model_name}):", repr(e), flush=True)
            if "429" in last_err:
                return None, "⚠️ تم الوصول للحد المؤقت لطلبات فحص الصور المجاني. برجاء الانتظار دقيقة واحدة وإعادة المحاولة."
            continue

    return None, f"تعذر قراءة الفاتورة بوضوح (السبب التقني: {last_err})"


def forward_invoice_to_apps_script(invoice_data, img_bytes, img_mime):
    if not ORDER_WEBHOOK_URL:
        return False, "رابط ORDER_WEBHOOK_URL غير مضبوط في متغيرات البيئة."
    try:
        payload = json.dumps({
            "type": "invoice",
            "invoice": invoice_data or {},
            "image_base64": base64.b64encode(img_bytes).decode("utf-8") if img_bytes else "",
            "image_mime": img_mime or "image/jpeg"
        }).encode("utf-8")
        req = Request(
            ORDER_WEBHOOK_URL,
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
            method="POST"
        )
        with urlopen(req, timeout=22) as resp:
            body = resp.read().decode("utf-8", errors="replace").strip()

        compact_body = body.lower().replace(" ", "")
        if (
            not body
            or '"ok":false' in compact_body
            or '"success":false' in compact_body
            or '"status":"error"' in compact_body
        ):
            print("APPS_SCRIPT_BODY_ERROR:", body, flush=True)
            return False, body or "استجابة غير ناجحة من Apps Script."

        try:
            refresh_inventory_cache(force=True)
        except Exception:
            pass
        return True, body
    except Exception as e:
        print("APPS_SCRIPT_FORWARD_ERROR:", repr(e), flush=True)
        return False, str(e)

def forward_invoice_to_apps_script(invoice_data, img_bytes, img_mime="image/jpeg"):
    if not ORDER_WEBHOOK_URL:
        return False, "رابط ORDER_WEBHOOK_URL غير مضبوط في متغيرات البيئة."
    try:
        inv_obj = invoice_data if isinstance(invoice_data, dict) else {}
        items = inv_obj.get("items") or []
        if not items:
            return False, "قائمة الأصناف المستخرجة (items) فارغة."

        payload = json.dumps({
            "type": "purchase_invoice",
            "invoice": inv_obj,
            "image_base64": base64.b64encode(img_bytes).decode("utf-8") if img_bytes else "",
            "image_mime": img_mime or "image/jpeg"
        }).encode("utf-8")

        req = Request(
            ORDER_WEBHOOK_URL,
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
            method="POST"
        )
        with urlopen(req, timeout=22) as resp:
            body = resp.read().decode("utf-8", errors="replace").strip()

        print("APPS_SCRIPT_FWD_RES:", body, flush=True)

        parsed = None
        try:
            parsed = json.loads(body) if body else None
        except Exception:
            parsed = None

        if not isinstance(parsed, dict):
            return False, f"رد غير صالح من Apps Script: {body[:160]}"

        if parsed.get("status") != "success":
            return False, parsed.get("message") or body[:160]

        rows_added = int(parsed.get("rows_added") or 0)
        if rows_added <= 0:
            return False, f"تم الاستلام لكن لم تُضاف صفوف (items_count={parsed.get('items_count')}, rows_added={rows_added})."

        try:
            refresh_inventory_cache(force=True)
        except Exception:
            pass
        return True, body
    except Exception as e:
        print("APPS_SCRIPT_FORWARD_ERROR:", repr(e), flush=True)
        return False, str(e)

def _to_float(val, default=0.0):
    if val is None or val == "":
        return default
    try:
        cleaned = str(val).translate(ARABIC_DIGITS).replace(",", "").strip()
        return float(cleaned)
    except (ValueError, TypeError):
        return default

def format_invoice_summary(inv):
    inv = inv if isinstance(inv, dict) else {}
    party = inv.get("party") or "مورد عام"
    inv_no = inv.get("invoice_number") or "بدون رقم"
    date = inv.get("date") or "اليوم"
    lines = [
        "🧾 *تم استلام وقراءة الفاتورة بنجاح*",
        f"🏢 *المورد:* {party} | *رقم:* {inv_no}",
        f"📅 *التاريخ:* {date}\n",
        "📋 *البنود المستخرجة:*"
    ]
    items = inv.get("items") or []
    total_calc = 0.0
    for idx, it in enumerate(items, 1):
        if not isinstance(it, dict):
            continue
        name = it.get("name_ar") or it.get("raw_name") or f"بند {idx}"
        qty = _to_float(it.get("qty"), 1.0)
        price = _to_float(it.get("unit_price"), 0.0)
        raw_tot = it.get("total")
        tot = _to_float(raw_tot, qty * price) if raw_tot not in (None, "") else (qty * price)
        total_calc += tot
        code_str = f" [كود: {it['supplier_code']}]" if it.get("supplier_code") else ""
        lines.append(f"{idx}. {name}{code_str}\n   الكمية: {qty:g} | السعر: {price:.2f} ج | الإجمالي: {tot:.2f} ج")

    lines.append(f"\n💰 *مجموع البنود المحسوب:* {total_calc:.2f} ج")
    printed_raw = inv.get("printed_total")
    if printed_raw not in (None, "", 0, "0"):
        printed_val = _to_float(printed_raw, 0.0)
        lines.append(f"📑 *الإجمالي المطبوع:* {printed_val:.2f} ج")
        if abs(total_calc - printed_val) > 0.5:
            lines.append("⚠️ *تنبيه:* يوجد فرق بين مجموع البنود المحسوب والإجمالي المطبوع، يُرجى مراجعة الفاتورة.")

    lines.append("\n✅ تم ترحيل الفاتورة وتحديث المخزون وأرشفة صورتها في Google Drive.")
    lines.append("💡 *يمكنك تعديل أي صنف في الشيت وسيتعلم النظام التسمية تلقائياً.*")
    return "\n".join(lines)
def send_whatsapp_text(to_number, text):
    recipient = str(to_number or "").strip()
    body = (text or "").strip()
    if not WHATSAPP_TOKEN or not PHONE_NUMBER_ID or not recipient or not body:
        return
    url = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"
    payload = json.dumps({
        "messaging_product": "whatsapp",
        "to": recipient,
        "type": "text",
        "text": {"body": body[:4000]}
    }).encode("utf-8")
    req = Request(
        url,
        data=payload,
        headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}", "Content-Type": "application/json"},
        method="POST"
    )
    try:
        with urlopen(req, timeout=10) as resp:
            resp.read()
    except Exception as e:
        detail = ""
        if hasattr(e, "read"):
            try:
                detail = e.read().decode("utf-8", errors="replace")
            except Exception:
                detail = ""
        print("WA_SEND_ERROR:", repr(e), detail, flush=True)

def send_whatsapp_image(to_number, image_url, caption=""):
    recipient = str(to_number or "").strip()
    img_link = str(image_url or "").strip()
    if not WHATSAPP_TOKEN or not PHONE_NUMBER_ID or not recipient or not img_link:
        return
    if not img_link.startswith(("http://", "https://")):
        print("WA_IMAGE_SEND_ERROR: invalid image_url", img_link, flush=True)
        return

    image_payload = {"link": img_link}
    caption_clean = (caption or "").strip()
    if caption_clean:
        image_payload["caption"] = caption_clean[:1000]

    url = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"
    payload = json.dumps({
        "messaging_product": "whatsapp",
        "to": recipient,
        "type": "image",
        "image": image_payload
    }).encode("utf-8")
    req = Request(
        url,
        data=payload,
        headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}", "Content-Type": "application/json"},
        method="POST"
    )
    try:
        with urlopen(req, timeout=10) as resp:
            resp.read()
    except Exception as e:
        detail = ""
        if hasattr(e, "read"):
            try:
                detail = e.read().decode("utf-8", errors="replace")
            except Exception:
                detail = ""
        print("WA_IMAGE_SEND_ERROR:", repr(e), detail, flush=True)

def download_whatsapp_image(media_id):
    mid = str(media_id or "").strip()
    if not WHATSAPP_TOKEN or not mid:
        return None, None
    try:
        meta_url = f"https://graph.facebook.com/v21.0/{mid}"
        req = Request(meta_url, headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"})
        with urlopen(req, timeout=8) as resp:
            media_info = json.loads(resp.read().decode("utf-8"))

        img_url = (media_info.get("url") or "").strip()
        if not img_url:
            print("DOWNLOAD_IMAGE_ERROR: missing url in media_info", media_info, flush=True)
            return None, None

        raw_mime = media_info.get("mime_type") or "image/jpeg"
        mime_type = raw_mime.split(";")[0].strip() or "image/jpeg"

        img_req = Request(img_url, headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}"})
        with urlopen(img_req, timeout=12) as img_resp:
            return img_resp.read(), mime_type
    except Exception as e:
        print("DOWNLOAD_IMAGE_ERROR:", repr(e), flush=True)
        return None, None

def log_question_to_sheet(question_text, has_image=False):
    clean_q = (question_text or "").strip()
    if not ORDER_WEBHOOK_URL or not clean_q:
        return
    formatted_q = clean_q if clean_q.startswith("[واتساب]") else f"[واتساب] {clean_q[:450]}"
    try:
        payload = json.dumps({
            "type": "question",
            "category": "استفسار واتساب",
            "question": formatted_q,
            "has_image": bool(has_image)
        }).encode("utf-8")
        req = Request(
            ORDER_WEBHOOK_URL,
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
            method="POST"
        )
        with urlopen(req, timeout=5) as resp:
            resp.read()
    except Exception as e:
        print("LOG_QUESTION_ERROR:", repr(e), flush=True)
def run_self_diagnostics():
    """فحص شامل وسريع لحالة المحركات والشيت"""
    report = ["🔍 *تقرير الفحص الذاتي للنظام (100% Free):*"]

    # 1. فحص الشيت
    try:
        refresh_inventory_cache(force=True)
        items_count = len(INVENTORY_CACHE.get("items", []))
        report.append(f"✅ *جدول المخزون (Sheets):* متصل ({items_count} صنف مسجل).")
    except Exception as e:
        report.append(f"❌ *جدول المخزون (Sheets):* خطأ ({str(e)[:50]}).")

    # 2. فحص Groq
    if groq_client:
        try:
            models = get_active_groq_models(False)
            if not models:
                report.append("⚠️ *محرك Groq المجاني:* لا توجد نماذج متاحة حالياً.")
            else:
                m = models[0]
                groq_client.chat.completions.create(
                    model=m,
                    messages=[{"role": "user", "content": "ping"}],
                    max_tokens=5,
                    timeout=4.0
                )
                report.append(f"✅ *محرك Groq المجاني:* يعمل بنجاح ({m}).")
        except Exception as e:
            report.append(f"⚠️ *محرك Groq المجاني:* تعثر ({str(e)[:50]}).")
    else:
        report.append("❌ *محرك Groq:* المفتاح غير مسجل.")

    # 3. فحص Gemini
    if gemini_client:
        try:
            gemini_model = TEXT_FALLBACK_MODELS[0] if globals().get("TEXT_FALLBACK_MODELS") else "gemini-3.8-flash"
            gemini_client.models.generate_content(
                model=gemini_model,
                contents="ping",
                config=types.GenerateContentConfig(max_output_tokens=5)
            )
            report.append(f"✅ *محرك Gemini المجاني:* يعمل بنجاح ({gemini_model}).")
        except Exception as e:
            report.append(f"⚠️ *محرك Gemini المجاني:* تعثر ({str(e)[:50]}).")
    else:
        report.append("❌ *محرك Gemini:* المفتاح غير مسجل.")

    admin_num = globals().get("ADMIN_PHONE") or "غير محدد"
    report.append(f"\n📱 *رقم المدير المعتمد:* {admin_num}")
    report.append("🚀 النظام مهيأ للعمل المجاني الدائم وتجاوز أي أعطال تلقائياً.")
    return "\n".join(report)
# ==========================================
# 7. مسار استقبال الـ Webhook (Vercel Serverless)
# ==========================================
@app.route("/", defaults={"path": ""}, methods=["GET", "POST"])
@app.route("/<path:path>", methods=["GET", "POST"])
def catch_all(path):
    # تحقق الربط الأولي من Meta (GET)
    if request.method == "GET":
        mode = request.args.get("hub.mode")
        token = request.args.get("hub.verify_token")
        challenge = request.args.get("hub.challenge")
        if mode == "subscribe" and token == VERIFY_TOKEN:
            return challenge or "", 200
        return "Al-Hamd Souq Alzina WhatsApp Bot is running (100% Free Tier).", 200

    # استقبال الرسائل وتوجيهها (POST)
    data = request.get_json(silent=True) or {}
    clean_admin = "".join(ch for ch in str(globals().get("ADMIN_PHONE") or "") if ch.isdigit())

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
                        recent_ids = list(PROCESSED_IDS)[-200:]
                        PROCESSED_IDS.clear()
                        PROCESSED_IDS.update(recent_ids)

                    sender = str(msg.get("from", "")).strip()
                    clean_sender = "".join(ch for ch in sender if ch.isdigit())
                    msg_type = msg.get("type")
                    is_admin = bool(
                        clean_admin
                        and clean_sender
                        and (
                            clean_sender == clean_admin
                            or clean_sender.endswith(clean_admin)
                            or clean_admin.endswith(clean_sender)
                        )
                    )

                    # 1. معالجة الرسائل النصية
                    if msg_type == "text":
                        text = (msg.get("text") or {}).get("body", "").strip()
                        if not text:
                            continue

                        # أمر الفحص السريع (للمدير فقط)
                        if _norm_ar_text(text) in ("/فحص", "فحص", "تقرير الفحص"):
                            if not is_admin:
                                # تعامل معها كرسالة عادية لغير المدير دون إظهار بيانات الفحص
                                reply = generate_ai_reply(text)
                                send_whatsapp_text(sender, reply)
                                log_question_to_sheet(text, has_image=False)
                                continue
                            diag_report = run_self_diagnostics()
                            send_whatsapp_text(sender, diag_report)
                            continue

                        # رد الذكاء الاصطناعي مع خط الأمان
                        reply = generate_ai_reply(text)
                        send_whatsapp_text(sender, reply)
                        log_question_to_sheet(text, has_image=False)

                    # 2. معالجة الصور (فواتير المدير أو تشخيص العميل)
                    elif msg_type == "image":
                        img_obj = msg.get("image") or {}
                        media_id = img_obj.get("id")
                        caption = (img_obj.get("caption") or "").strip()

                        if not media_id:
                            continue

                        img_bytes, img_mime = download_whatsapp_image(media_id)
                        if not img_bytes:
                            send_whatsapp_text(
                                sender,
                                "تعذر تحميل الصورة من خوادم واتساب، يرجى إعادة إرسالها."
                            )
                            continue

                        # إذا كان المرسل هو المدير (ولم يبدأ التعليق بـ "تشخيص") -> فحص الفاتورة وترحيلها
                        if is_admin and not _norm_ar_text(caption).startswith("تشخيص"):
                            send_whatsapp_text(
                                sender,
                                "⏳ جاري فحص الفاتورة بدقة عبر محرك الرؤية المجاني..."
                            )
                            invoice_json, err = parse_invoice_image(img_bytes, img_mime)
                            if err or not invoice_json:
                                send_whatsapp_text(
                                    sender,
                                    f"تعذر قراءة بيانات الفاتورة:\n{err}"
                                )
                            else:
                                print(
                                    "PARSED_INVOICE_ITEMS_COUNT:",
                                    len(invoice_json.get("items") or []),
                                    "ITEMS:",
                                    invoice_json.get("items"),
                                    flush=True,
                                )
                                ok, fwd_res = forward_invoice_to_apps_script(
                                    invoice_json, img_bytes, img_mime
                                )
                                print("APPS_SCRIPT_FWD_RES:", ok, fwd_res, flush=True)
                                summary = format_invoice_summary(invoice_json)
                                if not ok:
                                    summary += (
                                        "\n\n⚠️ *ملاحظة:* تمت قراءة الفاتورة، لكن تعذر "
                                        f"تأكيد الترحيل التلقائي للشيت ({str(fwd_res)[:120]})."
                                    )
                                send_whatsapp_text(sender, summary)
                        else:
                            # تشخيص سمكة أو استفسار عميل مصحوب بصورة
                            diag_prompt = (
                                caption
                                or "افحص هذه الصورة: ما المشكلة أو نوع السمكة الظاهرة وما النصيحة السريعة؟"
                            )
                            reply = generate_ai_reply(diag_prompt, img_bytes, img_mime)
                            send_whatsapp_text(sender, reply)
                            log_question_to_sheet(diag_prompt, has_image=True)

    except Exception as e:
        print("WEBHOOK_PROCESSING_ERROR:", repr(e), flush=True)

    return jsonify({"status": "ok"}), 200
