import os
import io
import csv
import re
import json
import base64
from datetime import datetime, timezone, timedelta
from urllib.request import urlopen, Request
from urllib.parse import quote
import streamlit as st
from pypdf import PdfReader
from groq import Groq
from google import genai
from google.genai import types

# === عدّل رقم واتساب المحل هنا (بكود الدولة بدون +) ===
WHATSAPP_NUMBER = "201XXXXXXXXX"
WHATSAPP_URL = f"https://wa.me/{WHATSAPP_NUMBER}?text={quote('السلام عليكم ورحمة الله وبركاته، أرغب في الاستفسار من محل سوق الزينة')}"

st.set_page_config(
    page_title="مساعد محل سوق الزينة الذكي",
    page_icon="🐠",
    layout="centered"
)

st.markdown("""
<style>
html, body, [class*="css"], .stApp, .stMarkdown, .stChatMessage, textarea, input, button, a, .stTabs {
    direction: rtl !important;
    text-align: right !important;
}
.block-container {
    padding-top: 3.5rem !important;
}
h1 {
    text-align: center !important;
    font-size: 2rem !important;
    padding-top: 0.5rem !important;
    margin-bottom: 0.25rem !important;
}
.subtitle {
    text-align: center !important;
    margin-bottom: 1rem !important;
}
.stButton > button, .stLinkButton > a {
    width: 100%;
    text-align: center !important;
    justify-content: center !important;
    border-radius: 10px !important;
}
div[data-testid="stMetricValue"], div[data-testid="stMetricLabel"] {
    text-align: right !important;
}
.stMarkdown ul, .stMarkdown ol {
    padding-right: 1.2rem !important;
    padding-left: 0 !important;
    margin-right: 0 !important;
    list-style-position: inside !important;
}
.stMarkdown li {
    text-align: right !important;
    direction: rtl !important;
}
.stMarkdown li > p {
    display: inline !important;
}
</style>
""", unsafe_allow_html=True)

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

def get_egypt_today():
    return datetime.now(timezone(timedelta(hours=2))).date()

def parse_price(raw_val):
    if not raw_val:
        return 0.0
    cleaned = str(raw_val).translate(ARABIC_DIGITS).replace(",", "")
    match = re.search(r"\d+(\.\d+)?", cleaned)
    return float(match.group()) if match else 0.0

def parse_int(raw_val):
    if not raw_val:
        return 0
    cleaned = str(raw_val).translate(ARABIC_DIGITS).replace(",", "")
    match = re.search(r"\d+", cleaned)
    return int(match.group()) if match else 0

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

def format_price(num):
    return str(int(num)) if num == int(num) else f"{num:.2f}"

def is_offer_category(cat_name):
    return any(w in cat_name for w in ["عروض", "عرض", "باقات", "توفير"])

@st.cache_resource
def get_live_order_boost():
    return {}

def log_order_to_sheet(webhook_url, product_names):
    boost = get_live_order_boost()
    for name in product_names:
        boost[name] = boost.get(name, 0) + 1
    if not webhook_url or not product_names:
        return
    try:
        payload = json.dumps({"products": product_names}).encode("utf-8")
        req = Request(
            webhook_url,
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
            method="POST"
        )
        with urlopen(req, timeout=6) as _:
            pass
    except Exception:
        pass

@st.cache_data(ttl=120)
def load_inventory_from_sheet(csv_url):
    if not csv_url:
        return []
    try:
        req = Request(csv_url, headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(req, timeout=10) as resp:
            content = resp.read().decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(content))
        today = get_egypt_today()
        items = []
        for idx, row in enumerate(reader):
            clean_row = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
            product = clean_row.get("المنتج", "")
            if not product:
                continue
            exp_date = parse_expiry_date(clean_row.get("تاريخ الانتهاء", ""))
            # إخفاء العروض أو الأصناف المنتهية الصلاحية تلقائياً
            if exp_date and exp_date < today:
                continue

            category = clean_row.get("القسم", "عام") or "عام"
            raw_price = clean_row.get("السعر", "")
            price_num = parse_price(raw_price)
            status = clean_row.get("التوفر", "متوفر")
            notes = clean_row.get("ملاحظات", "")
            orders_count = parse_int(clean_row.get("عدد الطلبات", "0"))
            is_available = not any(w in status for w in ["غير متوفر", "نفد", "نفذ", "منتهي", "لا"])

            items.append({
                "id": f"item_{idx}",
                "category": category,
                "product": product,
                "raw_price": raw_price,
                "price": price_num,
                "status": status or "متوفر",
                "available": is_available,
                "notes": notes,
                "expiry": exp_date.strftime("%Y-%m-%d") if exp_date else "",
                "orders": orders_count,
            })
        return items
    except Exception:
        return []

def build_inventory_text(items, max_chars=3500):
    if not items:
        return "لا توجد قائمة أسعار محدثة حالياً؛ وجّه العميل للتواصل عبر زر الواتساب للسؤال عن السعر والتوفر."
    lines = []
    for it in items:
        price_str = f"{format_price(it['price'])} جنيه" if it["price"] > 0 else (it["raw_price"] or "حسب الحجم")
        note_str = f" ({it['notes']})" if it["notes"] else ""
        exp_str = f" | ساري حتى: {it['expiry']}" if it["expiry"] else ""
        lines.append(f"- [{it['category']}] {it['product']} | السعر: {price_str} | الحالة: {it['status']}{exp_str}{note_str}")
    return "\n".join(lines)[:max_chars]

@st.cache_resource
def load_all_references():
    docs = {}
    ignored_files = {"requirements.txt", "readme.md"}
    search_dirs = [".", "references"]
    seen_paths = set()

    for folder in search_dirs:
        if not os.path.isdir(folder):
            continue
        for fname in sorted(os.listdir(folder)):
            if fname.lower() in ignored_files or fname.startswith("."):
                continue
            fpath = os.path.join(folder, fname)
            if not os.path.isfile(fpath) or fpath in seen_paths:
                continue
            seen_paths.add(fpath)

            if fname.lower().endswith(".txt"):
                with open(fpath, "r", encoding="utf-8") as f:
                    text = f.read().strip()
                if text:
                    docs[fname] = f"=== مرجع: {fname} ===\n{text}"
            elif fname.lower().endswith(".pdf"):
                reader = PdfReader(fpath)
                pages_text = [page.extract_text() or "" for page in reader.pages]
                text = "\n".join(pages_text).strip()
                if text:
                    docs[fname] = f"=== مرجع PDF: {fname} ===\n{text}"

    return docs

@st.cache_data(ttl=3600)
def get_active_groq_models(_client, vision_only=False):
    try:
        models_resp = _client.models.list()
        excluded = (
            "whisper", "tts", "playai", "orpheus", "guard",
            "safeguard", "embed", "rerank", "moderation", "audio"
        )
        active = [
            m.id for m in models_resp.data
            if not any(bad in m.id.lower() for bad in excluded)
        ]
        if vision_only:
            vision_models = [m for m in active if "llama-4" in m.lower() or "vision" in m.lower()]
            return sorted(vision_models)[:3]

        priority = ("llama-4", "qwen", "gpt-oss", "llama", "kimi", "deepseek", "gemma", "mistral")
        def sort_key(mid):
            ml = mid.lower()
            for idx, kw in enumerate(priority):
                if kw in ml:
                    return (idx, ml)
            return (len(priority), ml)
        return sorted(active, key=sort_key)[:4]
    except Exception:
        return []

docs_dict = load_all_references()
sheet_csv_url = st.secrets.get("SHEET_CSV_URL") if "SHEET_CSV_URL" in st.secrets else os.environ.get("SHEET_CSV_URL", "")
order_webhook_url = st.secrets.get("ORDER_WEBHOOK_URL") if "ORDER_WEBHOOK_URL" in st.secrets else os.environ.get("ORDER_WEBHOOK_URL", "")

inventory_items = load_inventory_from_sheet(sheet_csv_url)
inventory_text = build_inventory_text(inventory_items)
